"""Immutable issued forecasts and strictly forward, date-matched realized evaluation."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, date
import hashlib
import json
import math
from uuid import UUID
from zoneinfo import ZoneInfo
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Literal
from sqlalchemy import select,text,func,cast,DateTime
from sqlalchemy.dialects.postgresql import insert
from .db import ForecastRecord, Session, now, uid, engine
from .market import history

router=APIRouter(prefix='/api/forecasts',tags=['Forecast tracking'])
NOTE=('Only scheduled dates strictly after the market-local issuance date are scored. '
      'Forecasts are never rewritten. Actual adjusted prices are rebased to the saved observed close using the current as-of-date anchor, '
      'so provider split/dividend revisions are not mistaken for model error. Missing dates are not filled. '
      'Direction means cumulative close change from the saved observed close, including a separate flat category. '
      'The baseline predicts that the close stays unchanged. Overlapping forecasts and sessions are dependent observations; '
      'sample accuracy is not a calibrated confidence score or evidence of profit.')


def record_forecast(row,bars,market,horizon):
    if row.get('status')!='available':return None
    identity={k:row.get(k) for k in ['symbol','input_sha256','model','model_revision','tokenizer_revision','upstream_revision','seed','sample_count']}
    fingerprint=hashlib.sha256(json.dumps({**identity,'market':market,'horizon':horizon},sort_keys=True).encode()).hexdigest()
    prediction={k:v for k,v in row.items() if k not in ('tracking_id','tracking_warning')}
    issued_at=now()
    initial_evaluation=evaluate_prediction(prediction,issued_at,market,bars,issued_at)
    with Session.begin() as db:
        stmt=insert(ForecastRecord).values(id=uid(),fingerprint=fingerprint,issued_at=issued_at,market=market,symbol=row['symbol'],horizon=horizon,prediction=prediction,input_bars=bars,evaluation=initial_evaluation)
        saved=db.scalar(stmt.on_conflict_do_nothing(index_elements=['fingerprint']).returning(ForecastRecord.id))
        return saved or db.scalar(select(ForecastRecord.id).where(ForecastRecord.fingerprint==fingerprint))


def evaluate_prediction(prediction,issued_at,market,bars,checked_at=None):
    checked_at=checked_at or now()
    if issued_at.tzinfo is None:issued_at=issued_at.replace(tzinfo=timezone.utc)
    zone=ZoneInfo('Asia/Kolkata' if market=='IN' else 'America/New_York')
    issued_day=issued_at.astimezone(zone).date().isoformat()
    today=checked_at.astimezone(zone).date().isoformat()
    candles=prediction.get('candles',[])
    eligible=[c for c in candles if c['date']>issued_day]
    # Never score the exchange's current day, even if a caller supplies an incomplete candle.
    by_date={b['date']:b for b in bars if b['date']<today}
    anchor=by_date.get(prediction['as_of'])
    base=float(prediction['observed_close'])
    common={'checked_at':checked_at.isoformat(),'eligible_sessions':len(eligible),'excluded_sessions':len(candles)-len(eligible),'scored_sessions':0,'points':[],'note':NOTE}
    if not eligible:return {**common,'status':'not_eligible','message':'Every generated date is on or before issuance; no forward accuracy can be scored.'}
    if not anchor or not math.isfinite(float(anchor['close'])) or anchor['close']<=0:
        return {**common,'status':'unavailable','message':'Observed-date adjustment anchor is missing; accuracy was not estimated.'}
    factor=base/float(anchor['close'])
    points=[]
    sign=lambda value:1 if value>1e-8 else -1 if value<-1e-8 else 0
    for c in eligible:
        actual=by_date.get(c['date'])
        if not actual:continue
        values={k:float(actual[k])*factor for k in ['open','high','low','close']}
        if not all(math.isfinite(v) and v>0 for v in values.values()):continue
        predicted=float(c['close']);realized=values['close']
        points.append({'date':c['date'],'step':c['step'],'predicted_close':predicted,'actual_close':round(realized,6),
                       'actual_open':round(values['open'],6),'actual_high':round(values['high'],6),'actual_low':round(values['low'],6),
                       'absolute_error':abs(predicted-realized),'absolute_pct_error':abs(predicted-realized)/realized*100,
                       'baseline_absolute_error':abs(base-realized),'direction_correct':sign(predicted-base)==sign(realized-base)})
    missing=[c['date'] for c in eligible if c['date']<today and c['date'] not in by_date]
    if not points:return {**common,'status':'unavailable' if missing else 'pending','missing_dates':missing,'message':'Completed-session prices are missing; no accuracy was invented.' if missing else 'No eligible future session has completed with available prices yet.'}
    count=len(points)
    return {**common,'status':'complete' if count==len(eligible) else 'partial','scored_sessions':count,'points':points,'missing_dates':missing,
            'mae':round(sum(p['absolute_error'] for p in points)/count,6),'mape_pct':round(sum(p['absolute_pct_error'] for p in points)/count,4),
            'baseline_mae':round(sum(p['baseline_absolute_error'] for p in points)/count,6),
            'direction_accuracy_pct':round(sum(p['direction_correct'] for p in points)/count*100,2),'adjustment_factor':factor}


def view(record):
    return {'id':record.id,'issued_at':record.issued_at.isoformat(),'market':record.market,'symbol':record.symbol,'horizon':record.horizon,'prediction':record.prediction,'evaluation':record.evaluation or {'status':'pending','scored_sessions':0,'points':[]}}


def summaries(records):
    result=[]
    for horizon in ['standard','1w','1m','3m']:
        group=[r for r in records if r.horizon==horizon]
        points=[p for r in group for p in (r.evaluation or {}).get('points',[])]
        n=len(points)
        result.append({'horizon':horizon,'forecasts':len(group),'scored_forecasts':sum(bool((r.evaluation or {}).get('points')) for r in group),
                       'scored_sessions':n,'mape_pct':round(sum(p['absolute_pct_error'] for p in points)/n,4) if n else None,
                       'direction_accuracy_pct':round(sum(p['direction_correct'] for p in points)/n*100,2) if n else None,
                       'beats_flat_baseline':sum(p['absolute_error'] for p in points)<sum(p['baseline_absolute_error'] for p in points) if n else None})
    return result


@router.get('')
def list_forecasts(market:str=Query('IN',pattern='^(IN|US)$'),offset:int=Query(0,ge=0),limit:int=Query(30,ge=1,le=100),horizon:str|None=Query(None,pattern='^(standard|1w|1m|3m)$')):
    with Session() as db:
        conditions=[ForecastRecord.market==market]
        if horizon:conditions.append(ForecastRecord.horizon==horizon)
        total=db.scalar(select(func.count()).select_from(ForecastRecord).where(*conditions))
        records=list(db.scalars(select(ForecastRecord).where(*conditions).order_by(ForecastRecord.issued_at.desc(),ForecastRecord.id).offset(offset).limit(limit)))
        all_metrics=list(db.execute(select(ForecastRecord.horizon,ForecastRecord.evaluation).where(ForecastRecord.market==market)))
        return {'items':[view(r) for r in records],'summary':summaries(all_metrics),'total':total,'offset':offset,'limit':limit,'note':NOTE,
                'coverage':f'Summaries cover all saved forecasts in this market. Showing {len(records)} records from offset {offset}, out of {total} matching forecasts.'}


def pending_records(db,market):
    status=ForecastRecord.evaluation['status'].astext
    attempted=func.coalesce(cast(ForecastRecord.evaluation['last_attempt_at'].astext,DateTime(timezone=True)),cast(ForecastRecord.evaluation['checked_at'].astext,DateTime(timezone=True)),ForecastRecord.issued_at)
    return list(db.scalars(select(ForecastRecord).where(ForecastRecord.market==market,func.coalesce(status,'pending').notin_(['complete','not_eligible'])).order_by(attempted,ForecastRecord.issued_at).limit(300)))


def has_due_sessions(record,current):
    zone=ZoneInfo('Asia/Kolkata' if record.market=='IN' else 'America/New_York')
    issued=record.issued_at.astimezone(zone).date().isoformat()
    today=current.astimezone(zone).date().isoformat()
    scored={p['date'] for p in (record.evaluation or {}).get('points',[])}
    return any(issued<c['date']<today and c['date'] not in scored for c in record.prediction['candles'])


class RefreshRequest(BaseModel):
    market:Literal['IN','US']='IN'


@router.post('/evaluate')
def refresh_forecasts(request:RefreshRequest):
    with Session() as db:
        candidates=pending_records(db,request.market)
    checked_at=now()
    records=[];symbols=[];skipped=[]
    for record in candidates:
        if not has_due_sessions(record,checked_at):continue
        if record.symbol not in symbols:
            if len(symbols)>=6:skipped.append(record.symbol);continue
            symbols.append(record.symbol)
        records.append(record)
        if len(records)>=30:break
    def fetch(symbol):
        try:return symbol,history(symbol,True)
        except Exception:return symbol,None
    with ThreadPoolExecutor(max_workers=3) as pool:data=dict(pool.map(fetch,symbols))
    updated=0
    for record in records:
        if record.symbol not in data:continue
        prices=data[record.symbol]
        if prices is None:
            # Keep prior measurements and rotate failed providers behind other due records.
            with Session.begin() as db:
                saved=db.get(ForecastRecord,record.id)
                if saved:saved.evaluation={**(saved.evaluation or {}),'last_attempt_at':checked_at.isoformat()}
            continue
        evaluation=evaluate_prediction(record.prediction,record.issued_at,record.market,prices['bars'])
        with Session.begin() as db:
            current=db.get(ForecastRecord,record.id)
            if current:
                if evaluation['status']=='unavailable' and (current.evaluation or {}).get('points'):
                    current.evaluation={**current.evaluation,'last_attempt_at':now().isoformat(),'refresh_warning':evaluation['message']}
                else:current.evaluation=evaluation
                updated+=1
    return {'updated':updated,'symbols_checked':symbols,'unavailable_symbols':[s for s in symbols if data[s] is None],
            'skipped_symbols':list(dict.fromkeys(skipped))}


@router.get('/{record_id}')
def get_forecast(record_id:UUID):
    with Session() as db:
        record=db.get(ForecastRecord,str(record_id))
        if not record:raise HTTPException(404,'Saved forecast not found.')
        return view(record)


def refresh_due_forecasts():
    """Worker-owned hourly check; never generates replacement forecasts."""
    with engine.connect() as connection:
        if not connection.scalar(text("SELECT pg_try_advisory_lock(hashtext('signaldesk_forecast_evaluation'))")):return
        try:
            current=now();markets=set()
            with Session() as db:
                records=pending_records(db,'IN')+pending_records(db,'US')
            for record in records:
                evaluated=record.evaluation or {}
                checked=evaluated.get('last_attempt_at') or evaluated.get('checked_at')
                if checked and (current-datetime.fromisoformat(checked)).total_seconds()<3600:continue
                if has_due_sessions(record,current):markets.add(record.market)
            for market in markets:refresh_forecasts(RefreshRequest(market=market))
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(hashtext('signaldesk_forecast_evaluation'))"))
