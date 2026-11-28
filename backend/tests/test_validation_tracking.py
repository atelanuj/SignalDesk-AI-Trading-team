from copy import deepcopy
from datetime import datetime,timezone
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete,select
from app.main import app
from app.db import ForecastRecord,Session
from app import forecast_tracking as tracking
from app.benchmarks import buy_hold_curve,add_benchmarks
from app.validation import walk_forward
from app import backtest
from test_backtest import bars


def prediction():
    return {'symbol':'TRACKTEST.NS','status':'available','currency':'INR','as_of':'2025-01-02','observed_close':100.,'input_sha256':'input-one',
            'model':'Kronos-test','model_revision':'fixture','tokenizer_revision':'fixture','upstream_revision':'fixture','seed':7,'sample_count':3,
            'candles':[{'step':i+1,'date':d,'open':100.,'high':max(100.,p)+1,'low':min(100.,p)-1,'close':p,'volume':1000.} for i,(d,p) in enumerate([('2025-01-03',200.),('2025-01-06',110.),('2025-01-07',95.),('2025-01-08',100.)])]}


def actuals():
    return [{'date':d,'open':p,'high':p+1,'low':p-1,'close':p,'volume':1000.} for d,p in [('2025-01-02',50.),('2025-01-03',100.),('2025-01-06',60.),('2025-01-07',45.),('2025-01-08',50.)]]


def test_forward_metrics_exclude_known_and_current_sessions_and_rebase_adjustments():
    result=tracking.evaluate_prediction(prediction(),datetime(2025,1,3,6,tzinfo=timezone.utc),'IN',actuals(),datetime(2025,1,8,12,tzinfo=timezone.utc))
    assert result['status']=='partial' and result['excluded_sessions']==1 and result['scored_sessions']==2
    assert [p['date'] for p in result['points']]==['2025-01-06','2025-01-07']
    assert result['adjustment_factor']==2
    assert result['mae']==7.5 and result['baseline_mae']==15
    assert result['direction_accuracy_pct']==100
    assert result['mape_pct']==pytest.approx((10/120+5/90)*50,abs=.0001)


def test_no_future_data_means_pending_and_missing_anchor_means_unavailable():
    issued=datetime(2025,1,3,6,tzinfo=timezone.utc)
    assert tracking.evaluate_prediction(prediction(),issued,'IN',actuals()[:1],datetime(2025,1,4,tzinfo=timezone.utc))['status']=='pending'
    assert tracking.evaluate_prediction(prediction(),issued,'IN',actuals()[1:],datetime(2025,1,9,tzinfo=timezone.utc))['status']=='unavailable'
    assert tracking.evaluate_prediction(prediction(),datetime(2025,2,1,tzinfo=timezone.utc),'IN',actuals())['status']=='not_eligible'


def test_market_local_issuance_date_and_flat_direction():
    # UTC Jan 3 is already Jan 4 in India; same-date forecasts must not score.
    row=prediction();row['candles']=[{'step':1,'date':'2025-01-04','close':100.},{'step':2,'date':'2025-01-08','close':100.}]
    result=tracking.evaluate_prediction(row,datetime(2025,1,3,22,tzinfo=timezone.utc),'IN',actuals(),datetime(2025,1,9,tzinfo=timezone.utc))
    assert result['excluded_sessions']==1 and result['scored_sessions']==1 and result['direction_accuracy_pct']==100


def test_tracking_is_deduplicated_and_original_prediction_never_rewritten(monkeypatch):
    ids=[]
    with TestClient(app):
        try:
            first=tracking.record_forecast(prediction(),actuals(),'IN','1w');ids.append(first)
            changed=prediction();changed['candles'][-1]['close']=999.
            assert tracking.record_forecast(changed,actuals(),'IN','1w')==first
            with Session() as db:
                saved=db.get(ForecastRecord,first)
                assert saved.prediction['candles'][-1]['close']==100.
                assert saved.input_bars==actuals()
        finally:
            with Session.begin() as db:db.execute(delete(ForecastRecord).where(ForecastRecord.id.in_(ids)))


def test_tracking_api_refresh_persists_realized_metrics_and_handles_failures(monkeypatch):
    ids=[]
    try:
        with TestClient(app) as client:
            rid=tracking.record_forecast(prediction(),actuals(),'IN','1m');ids.append(rid)
            with Session.begin() as db:
                saved=db.get(ForecastRecord,rid);saved.issued_at=datetime(2025,1,3,6,tzinfo=timezone.utc);saved.evaluation={}
            monkeypatch.setattr(tracking,'history',lambda symbol,refresh:{'bars':actuals()})
            monkeypatch.setattr(tracking,'now',lambda:datetime(2025,1,9,tzinfo=timezone.utc))
            refreshed=client.post('/api/forecasts/evaluate',json={'market':'IN'})
            assert refreshed.status_code==200 and refreshed.json()['updated']>=1
            data=client.get('/api/forecasts?market=IN').json()
            record=next(r for r in data['items'] if r['id']==rid)
            assert record['evaluation']['status']=='complete' and record['evaluation']['scored_sessions']==3
            assert record['prediction']==prediction()
            assert client.get('/api/forecasts?market=US').json()['items']==[]
            assert client.get('/api/forecasts/'+rid).json()['id']==rid
            partial=tracking.evaluate_prediction(prediction(),datetime(2025,1,3,6,tzinfo=timezone.utc),'IN',actuals()[:3],datetime(2025,1,7,tzinfo=timezone.utc))
            with Session.begin() as db:db.get(ForecastRecord,rid).evaluation=partial
            def fail(*a):raise RuntimeError('Provider down')
            monkeypatch.setattr(tracking,'history',fail)
            assert 'TRACKTEST.NS' in client.post('/api/forecasts/evaluate',json={'market':'IN'}).json()['unavailable_symbols']
            retained=client.get('/api/forecasts/'+rid).json()['evaluation']
            assert retained['points']==partial['points'] and retained['mae']==partial['mae'] and retained.get('last_attempt_at')
            assert client.post('/api/forecasts/evaluate',json={'market':'bad'}).status_code==422
    finally:
        with Session.begin() as db:db.execute(delete(ForecastRecord).where(ForecastRecord.id.in_(ids)))


def test_matched_buy_hold_keeps_idle_cash_and_same_costs():
    data=bars(2);data[-1].update(high=200.,close=200.)
    result=buy_hold_curve(data,[b['date'] for b in data],1000,250,0,0,False)
    assert result['quantity']==2.5 and result['return_pct']==25 and result['ending_value']==1250
    whole=buy_hold_curve(data,[b['date'] for b in data],1000,250,0,0,True)
    assert whole['quantity']==2 and whole['return_pct']==20
    costed=buy_hold_curve(data,[b['date'] for b in data],1000,250,10,10,False)
    assert costed['return_pct']<25
    with pytest.raises(ValueError):buy_hold_curve(data,[data[0]['date'],'2099-01-01'],1000,250,0,0,False)


def test_benchmark_provider_failure_keeps_stock_comparison(monkeypatch):
    monkeypatch.setattr(backtest,'analyze',lambda *a,**kw:{'signal':'BUY','indicators':{'atr14':1}})
    data=bars(230)
    result=backtest.simulate('TCS.NS',data,['trend'],horizon='1w')
    compared=add_benchmarks(result,data,'IN',None)
    assert compared['comparisons']['stock_matched']['status']=='available'
    assert compared['comparisons']['stock_matched']['initial_allocation_pct']==25
    assert compared['comparisons']['market_matched']['status']=='unavailable'
    assert all('stock_matched' in p for p in compared['equity_curve'])
    assert all('market_matched' not in p for p in compared['equity_curve'])


def test_walk_forward_uses_expanding_history_gaps_and_nonoverlapping_test_windows(monkeypatch):
    seen=[]
    def rule(symbol,prefix,selected,**kw):
        assert prefix[-1]['date']==kw['as_of_date'].isoformat()
        seen.append(len(prefix))
        return {'signal':'HOLD','indicators':{'atr14':1}}
    monkeypatch.setattr(backtest,'analyze',rule)
    data=bars(510)
    result=walk_forward('TCS.NS',data,['trend'],'IN',horizon='3m')
    assert result['status']=='available' and len(result['folds'])==3
    previous=None
    for fold in result['folds']:
        assert fold['train_end']<fold['test_start'] and fold['gap_sessions']==63 and fold['test_sessions']==63
        if previous:assert previous<fold['test_start']
        previous=fold['test_end']
    assert max(seen)<len(data)
    assert 'no return ranking' in result['note']
    short=walk_forward('TCS.NS',data[:225],['trend'],'IN')
    assert short['status']=='insufficient_history' and short['summary']['mean_fold_return_pct'] is None


def test_future_bars_cannot_change_an_earlier_fold(monkeypatch):
    monkeypatch.setattr(backtest,'analyze',lambda *a,**kw:{'signal':'BUY','indicators':{'atr14':1}})
    data=bars(500)
    first=walk_forward('TCS.NS',data,['trend'],'IN',horizon='1w')['folds'][0]
    changed=deepcopy(data)
    for b in changed[330:]:b.update(open=200.,high=200.,low=200.,close=200.)
    assert walk_forward('TCS.NS',changed,['trend'],'IN',horizon='1w')['folds'][0]==first


def test_missing_completed_prices_are_not_reported_as_future_pending():
    result=tracking.evaluate_prediction(prediction(),datetime(2025,1,3,6,tzinfo=timezone.utc),'IN',actuals()[:1],datetime(2025,1,9,tzinfo=timezone.utc))
    assert result['status']=='unavailable' and result['scored_sessions']==0
    assert result['missing_dates']==['2025-01-06','2025-01-07','2025-01-08']


def test_worker_only_refreshes_due_outcomes_and_never_generates_new_forecasts(monkeypatch):
    rid=None;called=[]
    try:
        with TestClient(app):
            rid=tracking.record_forecast(prediction(),actuals(),'IN','1w')
            with Session.begin() as db:
                saved=db.get(ForecastRecord,rid);saved.issued_at=datetime(2025,1,3,6,tzinfo=timezone.utc);saved.evaluation={}
            monkeypatch.setattr(tracking,'now',lambda:datetime(2025,1,9,tzinfo=timezone.utc))
            monkeypatch.setattr(tracking,'refresh_forecasts',lambda request:called.append(request.market))
            tracking.refresh_due_forecasts()
            assert called==['IN']
            with Session.begin() as db:db.get(ForecastRecord,rid).evaluation={'checked_at':'2025-01-09T00:00:00+00:00','points':[{'date':d} for d in ['2025-01-06','2025-01-07','2025-01-08']]}
            called.clear();tracking.refresh_due_forecasts();assert called==[]
    finally:
        if rid:
            with Session.begin() as db:db.execute(delete(ForecastRecord).where(ForecastRecord.id==rid))


def test_concurrent_identical_forecasts_share_one_immutable_record():
    ids=[]
    try:
        with TestClient(app):
            with ThreadPoolExecutor(max_workers=4) as pool:ids=list(pool.map(lambda _:tracking.record_forecast(prediction(),actuals(),'IN','3m'),range(4)))
            assert len(set(ids))==1
    finally:
        if ids:
            with Session.begin() as db:db.execute(delete(ForecastRecord).where(ForecastRecord.id.in_(ids)))


def test_intermediate_benchmark_gap_stays_null_without_losing_endpoint_return():
    data=bars(3);data[-1].update(high=200.,close=200.)
    r=buy_hold_curve([data[0],data[-1]],[b['date'] for b in data],1000,250,0,0,False)
    assert r['return_pct']==25
    assert r['curve'][1]['equity'] is None
    assert r['missing_dates']==[data[1]['date']]
    assert 'not filled' in r['coverage_note']


def test_paginated_history_and_due_refresh_keep_older_forecasts_accessible(monkeypatch):
    from uuid import uuid4
    ids=[]
    try:
        with TestClient(app) as client:
            with Session.begin() as db:
                old=ForecastRecord(fingerprint=uuid4().hex,issued_at=datetime(2025,1,3,6,tzinfo=timezone.utc),market='IN',symbol='TRACKTEST.NS',horizon='3m',prediction=prediction(),input_bars=actuals(),evaluation={})
                db.add(old);db.flush();ids.append(old.id);old_id=old.id
                future=prediction();future['candles']=[{**c,'date':'2025-01-15'} for c in future['candles']]
                for _ in range(35):
                    row=ForecastRecord(fingerprint=uuid4().hex,issued_at=datetime(2025,1,9,6,tzinfo=timezone.utc),market='IN',symbol='TRACKTEST.NS',horizon='1m',prediction=future,input_bars=actuals(),evaluation={'status':'pending','points':[]})
                    db.add(row);db.flush();ids.append(row.id)
            first=client.get('/api/forecasts?market=IN').json()
            assert first['total']==36 and len(first['items'])==30
            assert sum(s['forecasts'] for s in first['summary'])==36
            older=client.get('/api/forecasts?market=IN&offset=30').json()
            assert len(older['items'])==6 and old_id in {r['id'] for r in older['items']}
            assert client.get('/api/forecasts?market=IN&horizon=3m').json()['total']==1
            assert client.get('/api/forecasts?offset=-1').status_code==422
            monkeypatch.setattr(tracking,'now',lambda:datetime(2025,1,9,12,tzinfo=timezone.utc))
            monkeypatch.setattr(tracking,'history',lambda *a:{'bars':actuals()})
            assert client.post('/api/forecasts/evaluate',json={'market':'IN'}).json()['updated']==1
            assert client.get('/api/forecasts/'+old_id).json()['evaluation']['status']=='complete'
    finally:
        with Session.begin() as db:db.execute(delete(ForecastRecord).where(ForecastRecord.id.in_(ids)))


def test_worker_module_import_and_idle_queue_are_available():
    from app import worker
    assert callable(worker.refresh_due_forecasts)
    assert worker.timedelta(minutes=15).total_seconds()==900
    assert worker.process_one() is False
