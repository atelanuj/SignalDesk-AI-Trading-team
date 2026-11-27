"""Latest regular-session prices, separate from adjusted screening history."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import math
import time

from .market import yf


@lru_cache(maxsize=512)
def _quote(symbol, currency, minute):
    # Cache successes and provider failures for one minute to bound refresh traffic.
    try:
        ticker = yf.Ticker(symbol)
        frame = ticker.history(period='5d', interval='1m', auto_adjust=False,
                               prepost=False, raise_errors=True, timeout=12)
        closes = frame['Close'].dropna().sort_index()
        if closes.empty:
            raise ValueError('No recent market price')
        value, stamp = float(closes.iloc[-1]), closes.index[-1]
        metadata = ticker.get_history_metadata()
        if metadata.get('currency') != currency:
            raise ValueError('Quote currency does not match the journal')
        if not math.isfinite(value) or value <= 0 or stamp.tzinfo is None:
            raise ValueError('Invalid market price or timestamp')
        as_of = stamp.to_pydatetime().astimezone(timezone.utc)
        if as_of > datetime.now(timezone.utc):
            raise ValueError('Future quote timestamp')
        return {'symbol': symbol, 'price': str(value), 'currency': currency,
                'as_of': as_of.isoformat(), 'status': 'available',
                'source': 'Yahoo Finance via yfinance · regular-session 1-minute close',
                'error': None}
    except Exception:
        return {'symbol': symbol, 'price': None, 'currency': currency,
                'as_of': None, 'status': 'unavailable',
                'source': 'Yahoo Finance via yfinance',
                'error': 'Latest market price unavailable. Try refreshing in a minute.'}


def latest_quotes(symbols, currency):
    minute = int(time.monotonic() // 60)
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda symbol: _quote(symbol, currency, minute), sorted(set(symbols))))


@lru_cache(maxsize=128)
def price_chart(symbol, currency, quarter_hour):
    ticker = yf.Ticker(symbol)
    frame = ticker.history(period='1y', interval='1d', auto_adjust=False,
                           prepost=False, raise_errors=True, timeout=12)
    if ticker.get_history_metadata().get('currency') != currency:
        raise ValueError('Chart currency does not match the journal')
    points = []
    for stamp, value in frame['Close'].dropna().sort_index().items():
        if math.isfinite(float(value)) and float(value) > 0:
            points.append({'date': stamp.date().isoformat(), 'close': float(value)})
    if not points:
        raise ValueError('No chart prices returned')
    return {'symbol': symbol, 'currency': currency, 'points': points,
            'source': 'Yahoo Finance via yfinance · unadjusted daily closes',
            'fetched_at': datetime.now(timezone.utc).isoformat()}
