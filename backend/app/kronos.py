"""Bounded client for the optional local Kronos service. Never changes rule signals."""
from datetime import date, datetime, timezone
from functools import lru_cache
import hashlib
import json
import math
import os
import time
import httpx
from .market import history
from .horizons import profile
from .forecast_tracking import record_forecast

NOTE = ('Experimental Kronos-mini OHLCV scenario, not a named-pattern classifier, a validated return forecast, '
        'a confidence interval or trading advice. No NSE/US fine-tuning or local out-of-sample accuracy has been established. '
        'Forecasts do not alter deterministic signals, backtests or paper trades. Observed candle patterns remain separate.')


@lru_cache(maxsize=128)
def _forecast(payload, bucket):
    url = os.getenv('KRONOS_URL', '').rstrip('/')
    if not url:
        return {'status': 'disabled', 'message': 'Local Kronos service is not configured.'}
    try:
        with httpx.Client(timeout=httpx.Timeout(45, connect=2)) as client:
            response = client.post(url + '/forecast', content=payload, headers={'Content-Type':'application/json'})
            response.raise_for_status()
            data = response.json()
        rows = data.get('candles', [])
        expected = json.loads(payload)['sessions']
        if data.get('status') != 'available' or len(rows) != expected:
            raise ValueError('Incomplete forecast')
        for row in rows:
            o,h,l,c,v = [float(row[k]) for k in ['open','high','low','close','volume']]
            if not all(math.isfinite(n) for n in [o,h,l,c,v]) or min(o,l,c)<=0 or v<0 or h<max(o,c,l) or l>min(o,c):
                raise ValueError('Invalid forecast geometry')
        return data
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OverflowError):
        return {'status':'unavailable', 'message':'Kronos unavailable, busy, timed out or returned invalid candles. No forecast was substituted.'}


def collect_kronos(symbols, market, horizon='standard'):
    holding = profile(horizon)
    companies = []
    for symbol in list(dict.fromkeys(symbols))[:3]:
        row = {'symbol':symbol, 'currency':'INR' if market=='IN' else 'USD', 'holding_period':holding}
        if not os.getenv('KRONOS_URL'):
            row.update(status='disabled', message='Local Kronos service is not configured.')
        else:
            try:
                data = history(symbol)
                bars = data['bars'][-128:]
                if len(bars)<60 or (datetime.now(timezone.utc).date()-date.fromisoformat(bars[-1]['date'])).days>7:
                    row.update(status='unavailable',message='At least 60 recent completed daily candles are required; stale inputs cannot support a forecast.')
                else:
                    payload = json.dumps({'bars':bars,'symbol':symbol,'market':market,'sessions':holding['sessions'] or 5},sort_keys=True,allow_nan=False)
                    result = _forecast(payload, int(time.time()//900))
                    if result.get('status') != 'available':
                        _forecast.cache_clear()  # Do not retain a startup failure after the service becomes ready.
                    row.update(result)
                    row['input_sha256'] = hashlib.sha256(payload.encode()).hexdigest()
                    row['observed_close'] = bars[-1]['close']
                    row['as_of'] = bars[-1]['date']
                    row['fetched_at'] = datetime.now(timezone.utc).isoformat()
                    if row.get('status') == 'available':
                        try:row['tracking_id'] = record_forecast(row, bars, market, horizon)
                        except Exception:row['tracking_warning'] = 'This forecast could not be saved for future accuracy tracking.'
            except (ValueError, KeyError, TypeError, IndexError):
                row.update(status='unavailable',message='Completed daily price input unavailable or invalid.')
            except Exception:
                row.update(status='unavailable',message='Price provider unavailable. No model result was invented.')
        companies.append(row)
    return {'companies':companies,'omitted_symbols':list(dict.fromkeys(symbols))[3:],'note':NOTE,'source':'https://github.com/shiyu-coder/Kronos'}


def kronos_markdown(data):
    if not data.get('companies'):
        return ''
    lines=['\n\n**Kronos · experimental daily-candle scenario**']
    for row in data['companies']:
        if row.get('status') == 'available':
            last=row['candles'][-1]
            lines.append(f"- {row['symbol']}: {len(row['candles'])} model-generated session candles after {row['as_of']}; final sampled close {last['close']:.2f} {row['currency']}. Not a target or expected return. See saved role reports for the generated path and provenance.")
        else:
            lines.append(f"- {row['symbol']}: {row.get('status','unavailable')} — {row.get('message','No model output.')}")
    lines.append(data.get('note',NOTE))
    return '\n'.join(lines)
