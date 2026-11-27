from datetime import date, timedelta
import numpy as np
import pytest
from app.horizons import profile, requested_horizon
from app.schemas import ScanRequest, ChatRequest
from app.strategies import analyze
from app import backtest, kronos
from test_strategies import bars as price_bars
from test_backtest import bars


@pytest.mark.parametrize('horizon,sessions', [('1w',5),('1m',21),('3m',63)])
def test_profiles_use_three_fixed_rules_and_keep_original_rules(horizon,sessions):
    data=price_bars(np.linspace(100,200,270))
    result=analyze('TCS.NS',data,['rsi'],horizon=horizon)
    assert result['signal']=='BUY'
    assert result['holding_period']['sessions']==sessions
    assert len(result['strategies'])==3
    assert result['risk']['stop_reference']<result['price']<result['risk']['target_reference']
    assert analyze('TCS.NS',data,['rsi'])['signal']=='SELL'
    assert analyze('TCS.NS',price_bars(np.linspace(200,100,270)),['trend'],horizon=horizon)['signal']=='SELL'
    assert analyze('TCS.NS',price_bars(np.linspace(100,200,270),old=True),['trend'],horizon=horizon)['signal']=='HOLD'


def test_flat_no_breakout_and_malformed_period_do_not_invent_signals():
    assert analyze('TCS.NS',price_bars(np.full(260,100.)),['trend'],horizon='1m')['signal']=='HOLD'
    with pytest.raises(ValueError):profile('best')
    with pytest.raises(ValueError):ScanRequest(market='IN',symbols=['TCS.NS'],horizon='1y')
    assert ScanRequest(market='IN',symbols=['TCS.NS']).horizon=='standard'
    assert requested_horizon('hold for three months','1w')=='3m'
    assert requested_horizon('one-week swing','3m')=='1w'
    assert requested_horizon('compare 1 week, 1 month and 3 months','standard')=='standard'
    assert requested_horizon('explain the business','1m')=='1m'


@pytest.mark.parametrize('horizon,sessions',[('1w',5),('1m',21),('3m',63)])
def test_timed_exits_use_next_open_and_only_prior_prices(monkeypatch,horizon,sessions):
    seen=[]
    data=bars(220+sessions+3)
    def rule(symbol,prefix,strategies,**kw):
        assert kw['horizon']==horizon
        assert kw['as_of_date'].isoformat()==prefix[-1]['date']
        seen.append(len(prefix))
        return {'signal':'BUY' if len(prefix)==220 else 'HOLD','indicators':{'atr14':1}}
    monkeypatch.setattr(backtest,'analyze',rule)
    result=backtest.simulate('TCS.NS',data,['trend'],initial_cash=10000,fee_bps=0,slippage_bps=0,horizon=horizon)
    t=result['trades'][0]
    assert t['entry_date']==data[220]['date']
    assert t['exit_date']==data[220+sessions]['date']
    assert t['exit_reason']=='Holding-period limit at next open'
    assert t['quantity']==25  # 25% allocation cap is tighter than the 1% ATR risk cap.
    assert result['return_pct']==0
    assert 'Fewer than 10' in result['sample_warning']
    assert seen[0]==220 and seen[-1]==len(data)-1


def test_close_invalidation_cannot_fill_at_stop_before_overnight_gap(monkeypatch):
    data=bars(230);data[221].update(low=95.,close=95.)
    data[222].update(open=80.,low=80.)
    monkeypatch.setattr(backtest,'analyze',lambda *a,**kw:{'signal':'BUY' if len(a[1])==220 else 'HOLD','indicators':{'atr14':1}})
    r=backtest.simulate('TCS.NS',data,['trend'],fee_bps=0,slippage_bps=0,horizon='1m')
    assert r['trades'][0]['exit_fill']==80
    assert r['trades'][0]['exit_reason']=='Prior-close ATR invalidation at next open'
    assert r['max_drawdown_pct']>1  # Gaps can exceed the estimated entry risk budget.


def test_horizon_costs_reduce_returns_and_whole_shares_obey_cap(monkeypatch):
    monkeypatch.setattr(backtest,'analyze',lambda *a,**kw:{'signal':'BUY','indicators':{'atr14':1}})
    a=backtest.simulate('TCS.NS',bars(240),['trend'],initial_cash=1000,fee_bps=0,slippage_bps=0,whole_shares=True,horizon='1w')
    b=backtest.simulate('TCS.NS',bars(240),['trend'],initial_cash=1000,fee_bps=10,slippage_bps=10,whole_shares=True,horizon='1w')
    assert all(t['quantity']<=2 for t in a['trades'])
    assert b['return_pct']<a['return_pct']


def test_kronos_disabled_and_stale_never_calls_model(monkeypatch):
    monkeypatch.delenv('KRONOS_URL',raising=False)
    monkeypatch.setattr(kronos,'history',lambda *a:pytest.fail('Disabled inference must not fetch prices'))
    assert kronos.collect_kronos(['TCS.NS'],'IN','1w')['companies'][0]['status']=='disabled'
    monkeypatch.setenv('KRONOS_URL','http://local-model:8001')
    monkeypatch.setattr(kronos,'history',lambda *a:{'bars':bars(260)})
    monkeypatch.setattr(kronos,'_forecast',lambda *a:pytest.fail('Stale input must not call model'))
    assert kronos.collect_kronos(['TCS.NS'],'IN','1w')['companies'][0]['status']=='unavailable'


def test_kronos_client_bounds_symbols_and_rejects_invalid_model_output(monkeypatch):
    import json
    monkeypatch.setenv('KRONOS_URL','http://local-model:8001')
    kronos._forecast.cache_clear()
    class Response:
        def raise_for_status(self):pass
        def json(self):return {'status':'available','candles':[{'open':10,'high':1,'low':5,'close':10,'volume':100}]*5}
    monkeypatch.setattr(kronos.httpx.Client,'post',lambda *a,**kw:Response())
    assert kronos._forecast(json.dumps({'sessions':5}),0)['status']=='unavailable'
    kronos._forecast.cache_clear()
    monkeypatch.delenv('KRONOS_URL',raising=False)
    r=kronos.collect_kronos(['A.NS','B.NS','C.NS','D.NS'],'IN','3m')
    assert len(r['companies'])==3 and r['omitted_symbols']==['D.NS']


def test_horizon_api_persists_request_and_validates_before_work(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import Session,Scan
    from sqlalchemy import delete
    ids=[]
    try:
        with TestClient(app) as client:
            config=client.get('/api/config').json()
            assert {p['id'] for p in config['holding_periods']}=={'standard','1w','1m','3m'}
            assert client.post('/api/scans',json={'market':'IN','symbols':['TCS.NS'],'horizon':'invalid'}).status_code==422
            response=client.post('/api/scans',json={'market':'IN','symbols':['TCS.NS'],'horizon':'3m'})
            assert response.status_code==202
            data=response.json();ids.append(data['id'])
            assert data['request']['horizon']=='3m'
            assert client.get(f"/api/scans/{data['id']}").json()['request']['horizon']=='3m'
            assert client.get('/api/companies/TCS.NS/kronos?market=US&horizon=1w').status_code==422
            assert client.get('/api/companies/TCS.NS/kronos?market=IN&horizon=1y').status_code==422
    finally:
        with Session.begin() as db:db.execute(delete(Scan).where(Scan.id.in_(ids)))
