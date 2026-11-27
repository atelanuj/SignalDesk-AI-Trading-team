from decimal import Decimal
from uuid import uuid4
from copy import deepcopy
from fastapi.testclient import TestClient
from sqlalchemy import delete
import pytest
from app.main import app
from app.db import BacktestRun, Session
from test_backtest import bars


def test_lab_run_persists_and_replay_freezes_prices_and_export(monkeypatch):
    from app import lab
    from app import backtest
    data={'bars':bars(225),'currency':'INR','fetched_at':'2026-11-08T00:00:00+00:00'}
    monkeypatch.setattr(lab,'history',lambda symbol,refresh:deepcopy(data))
    monkeypatch.setattr(backtest,'analyze',lambda symbol,prefix,selected,**kw:{'signal':'BUY' if len(prefix)==220 else 'HOLD'})
    ids=[]
    try:
        with TestClient(app) as client:
            body={'market':'IN','symbols':['TCS.NS'],'strategies':['trend'],'initial_cash':1000,'fee_bps':0,'slippage_bps':0,'whole_shares':True}
            response=client.post('/api/lab/runs',json=body)
            assert response.status_code==201
            first=response.json();ids.append(first['id'])
            assert first['status']=='completed'
            assert first['result']['items'][0]['trades'][0]['quantity']==10
            assert client.get(f"/api/lab/runs/{first['id']}").json()==first
            def forbidden(*a):raise AssertionError('Replay must not call the provider')
            monkeypatch.setattr(lab,'history',forbidden)
            response=client.post('/api/lab/runs',json={**body,'fee_bps':10,'source_run_id':first['id']})
            assert response.status_code==201
            second=response.json();ids.append(second['id'])
            assert second['result']['snapshot_sha256']==first['result']['snapshot_sha256']
            assert second['result']['items'][0]['return_pct']<first['result']['items'][0]['return_pct']
            assert client.get(f"/api/lab/runs/{first['id']}").json()==first
            export=client.get(f"/api/lab/runs/{second['id']}/export")
            assert export.status_code==200 and export.json()['inputs']['TCS.NS']==data
            assert 'attachment' in export.headers['content-disposition']
            assert any(r['id']==second['id'] for r in client.get('/api/lab/runs?market=IN').json())
            assert not client.get('/api/lab/runs?market=US').json()
            assert client.post('/api/lab/runs',json={**body,'symbols':['INFY.NS'],'source_run_id':first['id']}).status_code==422
    finally:
        with Session.begin() as db:db.execute(delete(BacktestRun).where(BacktestRun.id.in_(ids)))


def test_lab_invalid_parameters_fail_before_download(monkeypatch):
    from app import lab
    monkeypatch.setattr(lab,'history',lambda *a:pytest.fail('Invalid input reached provider'))
    with TestClient(app) as client:
        for values in [{'initial_cash':0},{'fee_bps':101},{'slippage_bps':-1},{'market':'US'},{'symbols':['A.NS','B.NS','C.NS','D.NS']},{'start_date':'2026-02-01','end_date':'2026-01-01'}]:
            response=client.post('/api/lab/runs',json={'market':'IN','symbols':['TCS.NS'],**values})
            assert response.status_code==422
        assert client.get(f'/api/lab/runs/{uuid4()}').status_code==404


def test_lab_provider_failure_visible_and_saved(monkeypatch):
    from app import lab
    def fail(*args):raise RuntimeError('Provider failure')
    monkeypatch.setattr(lab,'history',fail)
    with TestClient(app) as client:
        r=client.post('/api/lab/runs',json={'market':'IN','symbols':['TCS.NS']}).json()
        try:
            assert r['status']=='failed' and r['result']['items'][0]['status']=='unavailable'
            assert 'return_pct' not in r['result']['items'][0]
        finally:
            with Session.begin() as db:db.execute(delete(BacktestRun).where(BacktestRun.id==r['id']))
