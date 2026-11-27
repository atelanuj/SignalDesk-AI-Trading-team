"""Service contract checks use a fake predictor; live model inference is verified separately."""
import unittest
from unittest.mock import patch
import pandas as pd
from fastapi import HTTPException
import server


class FakePredictor:
    def predict(self,**kwargs):
        assert kwargs['sample_count']==3
        dates=kwargs['y_timestamp']
        return pd.DataFrame({'open':100.,'high':102.,'low':99.,'close':101.,'volume':1000.},index=dates)


class ForecastContract(unittest.TestCase):
    def request(self,market='US',symbol='AAPL',sessions=5):
        dates=pd.bdate_range(end='2026-11-25',periods=90)
        return server.Request(market=market,symbol=symbol,sessions=sessions,bars=[{'date':d.date().isoformat(),'open':100.,'high':102.,'low':99.,'close':101.,'volume':1000.} for d in dates])

    def test_exchange_calendar_provenance_and_bounded_path(self):
        with patch.object(server,'predictor',FakePredictor()):
            result=server.forecast(self.request())
        self.assertEqual(result['status'],'available')
        self.assertEqual(len(result['candles']),5)
        self.assertEqual(result['calendar'],'NYSE')
        self.assertNotIn('2026-11-26',[c['date'] for c in result['candles']])  # Thanksgiving
        self.assertEqual(result['seed'],7)
        self.assertEqual(result['model_revision'],server.MODEL_REVISION)

    def test_indian_calendar_and_all_horizons(self):
        for sessions in [5,21,63]:
            with patch.object(server,'predictor',FakePredictor()):
                r=server.forecast(self.request('IN','TCS.NS',sessions))
            self.assertEqual(len(r['candles']),sessions)
            self.assertEqual(r['calendar'],'NSE')
        with patch.object(server,'predictor',FakePredictor()):
            self.assertEqual(server.forecast(self.request('IN','500325.BO'))['calendar'],'BSE')

    def test_invalid_observed_geometry_is_rejected(self):
        r=self.request();r.bars[-1].high=50
        with patch.object(server,'predictor',FakePredictor()),self.assertRaises(HTTPException) as caught:
            server.forecast(r)
        self.assertEqual(caught.exception.status_code,422)

    def test_duplicate_dates_are_rejected(self):
        r=self.request();r.bars[-1].date=r.bars[-2].date
        with patch.object(server,'predictor',FakePredictor()),self.assertRaises(HTTPException):
            server.forecast(r)

    def test_invalid_generated_geometry_is_withheld(self):
        class Bad(FakePredictor):
            def predict(self,**kwargs):
                r=super().predict(**kwargs);r['high']=1;return r
        with patch.object(server,'predictor',Bad()),self.assertRaises(HTTPException) as caught:
            server.forecast(self.request())
        self.assertEqual(caught.exception.status_code,503)

    def test_busy_service_refuses_without_queue(self):
        server.lock.acquire()
        try:
            with self.assertRaises(HTTPException) as caught:server.forecast(self.request())
            self.assertEqual(caught.exception.status_code,429)
        finally:server.lock.release()


if __name__=='__main__':unittest.main()
