"""Reproducible chart heuristics and historical next-candle analogues, not forecasts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import time

import numpy as np
import pandas as pd

from .market import history, yf

FRAMES = [('5m', 'Intraday · minutes'), ('15m', 'Intraday · hours'), ('1h', 'Short term · sessions'),
          ('1d', 'Swing · weeks'), ('1wk', 'Position · months'), ('1mo', 'Long term · quarters')]
NOTE = ('Pattern names are transparent heuristics, not validated trading signals. Historical analogue shares '
        'are sample frequencies, not calibrated probabilities. Next candle open/high/low/close and direction '
        'cannot be known in advance. Scenarios are conditional; no guarantee, execution or change to technical votes.')


def rounded(value):
    return round(float(value), 4)


def clean_frame(frame):
    columns = ['open', 'high', 'low', 'close', 'volume']
    frame = frame.copy()
    frame.columns = [str(c).lower() for c in frame.columns]
    if frame.empty or not all(c in frame for c in columns):
        raise ValueError('No OHLCV candles returned')
    frame = frame[columns].astype(float).sort_index()
    if frame.index.has_duplicates:
        raise ValueError('Duplicate candle timestamps')
    if not np.isfinite(frame.to_numpy()).all():
        raise ValueError('Non-finite candle values')
    if ((frame[['open', 'high', 'low', 'close']] <= 0).any(axis=1) |
        (frame.volume < 0) | (frame.low > frame[['open', 'close']].min(axis=1)) |
        (frame.high < frame[['open', 'close']].max(axis=1))).any():
        raise ValueError('Invalid OHLC candle geometry')
    return frame


def aggregate_daily(frame, frequency, today):
    """Exclude the current calendar week/month and partial first buckets."""
    periods = frame.index.to_period(frequency)
    current = pd.Timestamp(today).to_period(frequency)
    result = frame.groupby(periods).agg({'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'})
    result = result[result.index < current]
    if len(result) and frame.index[0].date() > result.index[0].start_time.date():
        result = result.iloc[1:]
    result.index = result.index.to_timestamp(how='end').normalize()
    return result


def candle_patterns(frame):
    row = frame.iloc[-1]
    o, h, l, c = row[['open', 'high', 'low', 'close']]
    span, body = h-l, abs(c-o)
    found = []
    if span > 0:
        upper, lower = h-max(o,c), min(o,c)-l
        if body/span <= .1:
            found.append({'name': 'Doji', 'bias': 'indecision', 'rule': 'Body <= 10% of full candle range'})
        elif lower >= 2*body and upper <= body and body/span <= .35:
            found.append({'name': 'Hammer-shaped candle', 'bias': 'possible bullish reversal', 'rule': 'Lower wick >= 2x body; upper wick <= body; requires prior downtrend and confirmation'})
        elif upper >= 2*body and lower <= body and body/span <= .35:
            found.append({'name': 'Shooting-star-shaped candle', 'bias': 'possible bearish reversal', 'rule': 'Upper wick >= 2x body; lower wick <= body; requires prior uptrend and confirmation'})
    prev = frame.iloc[-2]
    if c > o and prev.close < prev.open and o <= prev.close and c >= prev.open:
        found.append({'name': 'Bullish engulfing', 'bias': 'bullish', 'rule': 'Latest bullish body covers previous bearish body; confirmation still required'})
    if c < o and prev.close > prev.open and o >= prev.close and c <= prev.open:
        found.append({'name': 'Bearish engulfing', 'bias': 'bearish', 'rule': 'Latest bearish body covers previous bullish body; confirmation still required'})
    if h < prev.high and l > prev.low:
        found.append({'name': 'Inside bar', 'bias': 'compression', 'rule': 'High below previous high and low above previous low'})
    return found


def chart_patterns(frame):
    recent = frame.iloc[-60:]
    prev = frame.iloc[-21:-1]
    support, resistance = float(prev.low.min()), float(prev.high.max())
    found = []
    last = frame.iloc[-1]
    if last.close > resistance:
        found.append({'name': '20-candle upside breakout', 'state': 'price break observed', 'level': rounded(resistance)})
    if last.close < support:
        found.append({'name': '20-candle downside breakout', 'state': 'price break observed', 'level': rounded(support)})
    highs, lows = recent.high.to_numpy(), recent.low.to_numpy()
    # Pivots need two already-observed candles on each side; the final two cannot be pivots.
    peaks = [i for i in range(2, len(recent)-2) if highs[i] > max(highs[i-2:i]) and highs[i] >= max(highs[i+1:i+3])]
    troughs = [i for i in range(2, len(recent)-2) if lows[i] < min(lows[i-2:i]) and lows[i] <= min(lows[i+1:i+3])]
    for pivots, values, kind in [(peaks, highs, 'Double top'), (troughs, lows, 'Double bottom')]:
        if len(pivots) >= 2:
            a,b = pivots[-2:]
            if b-a >= 5 and abs(values[a]/values[b]-1) <= .02:
                # A move through the two extremes invalidates the old reversal candidate.
                if (kind == 'Double top' and last.close > max(values[a], values[b])) or (kind == 'Double bottom' and last.close < min(values[a], values[b])):
                    continue
                neckline = float(min(lows[a:b+1]) if kind=='Double top' else max(highs[a:b+1]))
                depth = (min(values[a],values[b])-neckline)/neckline if kind=='Double top' else (neckline-max(values[a],values[b]))/neckline
                if depth >= .03:
                    confirmed = last.close < neckline if kind=='Double top' else last.close > neckline
                    found.append({'name': kind, 'state': 'neckline break observed' if confirmed else 'candidate; neckline not broken', 'level': rounded(neckline)})
    if len(peaks)>=3 and len(troughs)>=3:
        p,t = peaks[-3:],troughs[-3:]
        upper_fit = np.polyfit(p,highs[p],1)
        lower_fit = np.polyfit(t,lows[t],1)
        hs, ls = upper_fit[0]/last.close, lower_fit[0]/last.close
        upper_now, lower_now = np.polyval(upper_fit,len(recent)-1), np.polyval(lower_fit,len(recent)-1)
        if hs < -.0005 and ls > .0005 and lower_now <= last.close <= upper_now:
            found.append({'name': 'Converging swing highs/lows', 'state': 'triangle candidate; no directional confirmation'})
    return found, support, resistance


def next_candle_analogues(frame):
    close, opened = frame.close.to_numpy(), frame.open.to_numpy()
    average = frame.close.rolling(20).mean().to_numpy()
    state = (int(np.sign(close[-1]-opened[-1])), bool(close[-1]>average[-1]))
    matches = [i for i in range(19,len(frame)-1) if (int(np.sign(close[i]-opened[i])),bool(close[i]>average[i]))==state]
    if len(matches)<20:
        return {'status':'insufficient_samples','sample_count':len(matches),'minimum_samples':20,
                'outlook':'Unknown: fewer than 20 comparable historical candles'}
    following=np.array([i+1 for i in matches])
    returns=(close[following]/close[following-1]-1)*100
    up=float(np.mean(close[following]>opened[following])*100)
    down=float(np.mean(close[following]<opened[following])*100)
    quantiles=np.percentile(returns,[10,50,90])
    return {'status':'available','sample_count':len(matches),
            'method':'Past candles with the same body direction and same side of their trailing SMA20; subsequent completed candles only',
            'bullish_body_share_pct':rounded(up),'bearish_body_share_pct':rounded(down),
            'flat_body_share_pct':rounded(100-up-down),
            'outlook':'Bullish body tendency' if up>=60 else 'Bearish body tendency' if down>=60 else 'Mixed / no clear next-body tendency',
            'next_close_return_percentiles_pct':dict(zip(['p10','median','p90'],map(rounded,quantiles))),
            'conditional_next_close_scenarios':dict(zip(['lower','middle','upper'],[rounded(close[-1]*(1+q/100)) for q in quantiles])),
            'limitations':'In-sample historical analogues; not walk-forward validated or calibrated. Scenario bounds are not a prediction interval; gaps and outliers can exceed them. Next open/high/low are unknown.'}


def analyze_frame(frame, timeframe, now=None):
    frame=clean_frame(frame).tail(600)
    if len(frame)<20:
        return {'timeframe':timeframe,'status':'insufficient_history','bar_count':len(frame),'message':'At least 20 completed candles are required.'}
    stamp=pd.Timestamp(now or datetime.now(timezone.utc))
    latest=frame.index[-1]
    today=stamp.tz_convert('UTC').date() if stamp.tzinfo else stamp.date()
    age=(today-latest.date()).days
    stale=age > (62 if timeframe=='1mo' else 14 if timeframe=='1wk' else 7)
    fast,slow=frame.close.tail(5).mean(),frame.close.tail(20).mean()
    slope=float(np.polyfit(np.arange(20),frame.close.tail(20),1)[0]/slow*100)
    trend='Uptrend' if frame.close.iloc[-1]>fast>slow and slope>0 else 'Downtrend' if frame.close.iloc[-1]<fast<slow and slope<0 else 'Sideways / mixed'
    patterns,support,resistance=chart_patterns(frame)
    analogue=next_candle_analogues(frame) if not stale else {'status':'stale','sample_count':0,'outlook':'Unknown: stale candle evidence'}
    return {'timeframe':timeframe,'status':'stale' if stale else 'available','as_of':latest.isoformat(),
            'period_start':frame.index[0].isoformat(),'bar_count':len(frame),'last_close':rounded(frame.close.iloc[-1]),
            'trend':trend,'sma5':rounded(fast),'sma20':rounded(slow),'slope_pct_per_candle':rounded(slope),
            'candlestick_patterns':candle_patterns(frame),'chart_patterns':patterns,
            'support':rounded(support),'resistance':rounded(resistance),
            'bullish_confirmation':f'Next completed close above prior 20-candle resistance {rounded(resistance)}; review volume and risk',
            'bearish_confirmation':f'Next completed close below prior 20-candle support {rounded(support)}; review volume and risk',
            'next_candle':analogue,
            'input_bars':[{'date':i.isoformat(),**{k:float(v) for k,v in row.items()}} for i,row in frame.iterrows()]}


@lru_cache(maxsize=64)
def _collect_symbol(symbol,market,bucket):
    currency='INR' if market=='IN' else 'USD'
    results={}
    try:
        data=history(symbol)
        if data['currency']!=currency:
            raise ValueError('Currency mismatch')
        daily=pd.DataFrame(data['bars'])
        daily.index=pd.to_datetime(daily.pop('date'))
        daily=clean_frame(daily)
        today=pd.Timestamp.now(tz='Asia/Kolkata' if market=='IN' else 'America/New_York').date()
        daily=daily[daily.index.date<today]
        results['1d']=analyze_frame(daily,'1d')
        for tf,freq in [('1wk','W-SUN'),('1mo','M')]:
            results[tf]=analyze_frame(aggregate_daily(daily,freq,today),tf)
    except Exception:
        for tf in ['1d','1wk','1mo']:
            results[tf]={'timeframe':tf,'status':'unavailable','message':'Daily OHLCV history unavailable or invalid.'}
    # A longer independent monthly history gives long-horizon analogues a usable sample.
    try:
        monthly_ticker=yf.Ticker(symbol)
        monthly=monthly_ticker.history(period='10y',interval='1mo',auto_adjust=True,prepost=False,raise_errors=True,timeout=10)
        if monthly_ticker.get_history_metadata().get('currency')!=currency or monthly.index.tz is None:
            raise ValueError('Monthly currency or timezone unavailable')
        local_today=pd.Timestamp.now(tz=monthly.index.tz)
        monthly=monthly[(monthly.index.year*12+monthly.index.month)<local_today.year*12+local_today.month]
        monthly.index=monthly.index.tz_localize(None).to_period('M').to_timestamp(how='end').normalize()
        results['1mo']=analyze_frame(monthly,'1mo')
    except Exception:
        pass  # Retain the dated daily-aggregate result, which may have insufficient samples.
    for tf,interval,period,minutes in [('5m','5m','5d',5),('15m','15m','1mo',15),('1h','60m','1mo',60)]:
        try:
            ticker=yf.Ticker(symbol)
            raw=ticker.history(period=period,interval=interval,auto_adjust=True,prepost=False,raise_errors=True,timeout=10)
            if ticker.get_history_metadata().get('currency')!=currency or raw.index.tz is None:
                raise ValueError('Currency or timestamp unavailable')
            raw=raw[raw.index+pd.Timedelta(minutes=minutes)<=pd.Timestamp.now(tz='UTC')]
            results[tf]=analyze_frame(raw,tf)
        except Exception:
            results[tf]={'timeframe':tf,'status':'unavailable','message':'Completed intraday candles unavailable or invalid; provider coverage can be limited.'}
    return {'symbol':symbol,'currency':currency,'source':f'https://finance.yahoo.com/quote/{symbol}/chart/',
            'fetched_at':datetime.now(timezone.utc).isoformat(),
            'timeframes':[results[tf]|{'horizon':label} for tf,label in FRAMES],
            'adjustment':'Split/dividend-adjusted OHLCV; current daily, weekly and monthly periods excluded; intraday candles excluded until their interval elapses.'}


def collect_patterns(symbols,market):
    symbols=list(dict.fromkeys(symbols))
    with ThreadPoolExecutor(max_workers=3) as pool:
        companies=list(pool.map(lambda s:_collect_symbol(s,market,int(time.monotonic()//300)),symbols[:3]))
    return {'companies':companies,'omitted_symbols':symbols[3:],'note':NOTE,'max_companies':3}


def compact_patterns(data):
    return {**data,'companies':[{**c,'timeframes':[{k:v for k,v in f.items() if k!='input_bars'}|{'recent_candles':f.get('input_bars',f.get('recent_candles',[]))[-3:]} for f in c['timeframes']]} for c in data['companies']]}


def pattern_markdown(data):
    lines=['\n\n**Candlesticks, chart patterns & next-candle scenarios**',
           '| Stock / timeframe | Candle date | Trend | Patterns observed | Next candle outlook |',
           '| --- | --- | --- | --- | --- |']
    for company in data['companies']:
        lines.append(f"| [{company['symbol']} price source]({company.get('source', 'https://finance.yahoo.com/')}) | checked {company.get('fetched_at', 'unavailable')} | | | |")
        for f in company['timeframes']:
            names=', '.join(p['name'] for p in f.get('candlestick_patterns',[])+f.get('chart_patterns',[])) or 'No supported pattern detected'
            if f['status'] not in ('available','stale'):
                names=f.get('message','Unavailable')
            outlook=f.get('next_candle',{}).get('outlook','Unavailable')
            lines.append(f"| {company['symbol']} · {f['timeframe']} | {f.get('as_of','—')} | {f.get('trend','Unavailable')} | {names} | {outlook} |")
    if data['omitted_symbols']:
        lines.append('\nPattern checks omitted (three-stock limit): '+', '.join(data['omitted_symbols'])+'.')
    lines.append('\n'+NOTE)
    return '\n'.join(lines)
