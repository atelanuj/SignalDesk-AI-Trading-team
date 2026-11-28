"""Saved, reproducible price-rule experiments using immutable input snapshots."""
import hashlib
import json
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select
from .db import BacktestRun, Session
from .schemas import BacktestLabRequest
from .market import history
from .benchmarks import BENCHMARKS
from .validation import enrich_backtest
from .backtest import simulate, NOTE, compact_backtests, horizon_note

router = APIRouter(prefix='/api/lab', tags=['Backtest Lab'])
ENGINE_VERSION = 'signaldesk-lab-3-validation'


def view(run, detail=False):
    result = {'items':[], 'omitted_symbols':[], 'note':NOTE, **run.result}
    payload = {'id':run.id,'created_at':run.created_at.isoformat(),'market':run.market,'status':run.status,'request':run.request,'result':result if detail else compact_backtests(result)}
    return payload


@router.post('/runs', status_code=201)
def create_run(request: BacktestLabRequest):
    inputs = {}
    if request.source_run_id:
        with Session() as db:
            source = db.get(BacktestRun,str(request.source_run_id))
            if not source:
                raise HTTPException(404,'Source run not found.')
            if source.market != request.market or any(s not in source.inputs for s in request.symbols):
                raise HTTPException(422,'Frozen source must cover these symbols in the same market.')
            inputs = source.inputs
    with Session.begin() as db:
        run = BacktestRun(market=request.market,request=request.model_dump(mode='json'))
        db.add(run)
        db.flush()
        rid = run.id
    rows, snapshots = [], {}
    try:
        for symbol in request.symbols:
            try:
                data = inputs[symbol] if request.source_run_id else history(symbol,request.refresh)
                snapshots[symbol] = data
                result = simulate(symbol,data['bars'],request.strategies,request.initial_cash,request.fee_bps,request.slippage_bps,request.whole_shares,request.start_date,request.end_date,horizon=request.horizon)
                rows.append(result | {'currency':data['currency'],'fetched_at':data['fetched_at'],'source':'Yahoo Finance / yfinance · saved adjusted OHLCV snapshot'})
            except (ValueError,KeyError,ArithmeticError) as exc:
                message = str(exc) if isinstance(exc,ValueError) else 'Historical input or calculation unavailable.'
                rows.append({'symbol':symbol,'status':'unavailable','message':message})
            except Exception:
                rows.append({'symbol':symbol,'status':'unavailable','message':'Provider unavailable. No data or performance was substituted.'})
        benchmark_key='__market_benchmark__'
        benchmark_data=inputs.get(benchmark_key) if request.source_run_id else None
        if not request.source_run_id and any(row['status']=='completed' for row in rows):
            try:benchmark_data=history(BENCHMARKS[request.market]['symbol'],request.refresh)
            except Exception:benchmark_data=None
        if benchmark_data:snapshots[benchmark_key]=benchmark_data
        for i,row in enumerate(rows):
            if row['status']=='completed':
                rows[i]=enrich_backtest(row,snapshots[row['symbol']]['bars'],request.market,benchmark_data,request.walk_forward,request.strategies,request.horizon,request.start_date,request.end_date)
        fingerprint = hashlib.sha256(json.dumps(snapshots,sort_keys=True,allow_nan=False).encode()).hexdigest()
        result = {'items':rows,'omitted_symbols':[],'note':horizon_note(request.horizon),'engine_version':ENGINE_VERSION,'snapshot_sha256':fingerprint,'source_run_id':str(request.source_run_id) if request.source_run_id else None}
        successes = sum(r['status']=='completed' for r in rows)
        with Session.begin() as db:
            run = db.get(BacktestRun,rid)
            run.inputs,run.result = snapshots,result
            run.status = 'completed' if successes==len(rows) else 'partial' if successes else 'failed'
            db.flush()
            return view(run,True)
    except Exception:
        with Session.begin() as db:
            run = db.get(BacktestRun,rid)
            run.status = 'failed'
            run.result = {'items':[],'error':'Run could not be saved. Retry this experiment.'}
        raise HTTPException(503,'Backtest could not complete. The failed run is retained.')


@router.get('/runs')
def list_runs(market: str = Query('IN',pattern='^(IN|US)$')):
    with Session() as db:
        return [view(r) for r in db.scalars(select(BacktestRun).where(BacktestRun.market==market).order_by(BacktestRun.created_at.desc()).limit(30))]


@router.get('/runs/{run_id}')
def read_run(run_id: UUID):
    with Session() as db:
        run=db.get(BacktestRun,str(run_id))
        if not run:raise HTTPException(404,'Backtest run not found.')
        return view(run,True)


@router.get('/runs/{run_id}/export')
def export_run(run_id: UUID):
    with Session() as db:
        run=db.get(BacktestRun,str(run_id))
        if not run:raise HTTPException(404,'Backtest run not found.')
        return JSONResponse(view(run,True) | {'inputs':run.inputs},headers={'Content-Disposition':f'attachment; filename="signaldesk-backtest-{run_id}.json"'})
