"""Local CPU inference; no public port, no trade execution, fixed model provenance."""
from contextlib import asynccontextmanager
from datetime import timedelta
from threading import Lock
from typing import Literal
import hashlib
import math
import pandas as pd
import pandas_market_calendars as calendars
import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from model import Kronos, KronosTokenizer, KronosPredictor

MODEL='NeoQuasar/Kronos-mini'
MODEL_REVISION='f4e68697d9d5aed55cef5c96aabc3376bcad9f81'
TOKENIZER='NeoQuasar/Kronos-Tokenizer-2k'
TOKENIZER_REVISION='26966d0035065a0cae0ebad7af8ece35bc1fb51c'
UPSTREAM='67b630e67f6a18c9e9be918d9b4337c960db1e9a'
predictor=None
lock=Lock()


@asynccontextmanager
async def lifespan(app):
    global predictor
    torch.set_num_threads(2)
    tokenizer=KronosTokenizer.from_pretrained(TOKENIZER, revision=TOKENIZER_REVISION)
    model=Kronos.from_pretrained(MODEL, revision=MODEL_REVISION)
    tokenizer.eval(); model.eval()
    predictor=KronosPredictor(model,tokenizer,device='cpu',max_context=2048)
    yield


app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None)


class Candle(BaseModel):
    date:str = Field(min_length=10,max_length=10)
    open:float = Field(gt=0,allow_inf_nan=False)
    high:float = Field(gt=0,allow_inf_nan=False)
    low:float = Field(gt=0,allow_inf_nan=False)
    close:float = Field(gt=0,allow_inf_nan=False)
    volume:float = Field(ge=0,allow_inf_nan=False)


class Request(BaseModel):
    bars:list[Candle] = Field(min_length=60,max_length=256)
    symbol:str = Field(min_length=1,max_length=24)
    market:Literal['IN','US']
    sessions:Literal[5,21,63]


@app.get('/health')
def health():
    return {'status':'ok' if predictor else 'loading','model':MODEL,'model_revision':MODEL_REVISION}


@app.post('/forecast')
def forecast(request:Request):
    if not lock.acquire(blocking=False):
        raise HTTPException(429,'One inference at a time; retry later.')
    try:
        if predictor is None:
            raise HTTPException(503,'Model is loading.')
        frame=pd.DataFrame([b.model_dump() for b in request.bars])
        stamps=pd.to_datetime(frame.pop('date'),format='%Y-%m-%d',errors='raise')
        if stamps.duplicated().any() or not stamps.is_monotonic_increasing:
            raise HTTPException(422,'Candles require unique increasing dates.')
        if (frame.high<frame[['open','close','low']].max(axis=1)).any() or (frame.low>frame[['open','close']].min(axis=1)).any():
            raise HTTPException(422,'Invalid observed OHLC geometry.')
        calendar_name='BSE' if request.symbol.endswith('.BO') else 'NSE' if request.market=='IN' else 'NYSE'
        calendar=calendars.get_calendar(calendar_name)
        start=stamps.iloc[-1]+timedelta(days=1)
        schedule=calendar.schedule(start_date=start,end_date=start+timedelta(days=180))
        future=pd.Series(pd.to_datetime(schedule.index[:request.sessions]).tz_localize(None))
        if len(future)!=request.sessions:
            raise HTTPException(503,'Exchange calendar does not cover the requested horizon.')
        torch.manual_seed(7)
        with torch.inference_mode():
            result=predictor.predict(df=frame,x_timestamp=stamps,y_timestamp=future,pred_len=request.sessions,T=1.,top_p=.9,sample_count=3,verbose=False)
        candles=[]
        for i,(_,row) in enumerate(result.iterrows()):
            o,h,l,c,v=[float(row[k]) for k in ['open','high','low','close','volume']]
            if not all(math.isfinite(vv) for vv in [o,h,l,c,v]) or min(o,l,c)<=0 or v<0 or h<max(o,c,l) or l>min(o,c):
                raise HTTPException(503,'Model emitted invalid OHLCV; forecast withheld.')
            candles.append({'step':i+1,'date':future.iloc[i].date().isoformat(),'open':round(o,4),'high':round(h,4),'low':round(l,4),'close':round(c,4),'volume':round(v,4)})
        return {'status':'available','model':MODEL,'model_revision':MODEL_REVISION,'tokenizer':TOKENIZER,'tokenizer_revision':TOKENIZER_REVISION,'upstream_revision':UPSTREAM,'context_bars':len(frame),'seed':7,'sample_count':3,'sampling_note':'One path averaged internally over three seeded stochastic samples; not a prediction interval or calibrated probability. Different seeds can give different paths.','calendar':calendar_name,'calendar_note':'Packaged exchange schedule; unscheduled closures and future calendar revisions may differ.','candles':candles}
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(422,'Invalid dates, calendar coverage or model input.')
    finally:
        lock.release()
