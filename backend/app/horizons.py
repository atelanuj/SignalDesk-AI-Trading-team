"""Fixed, inspectable swing/position profiles. Parameters are not optimized on returns."""
import re
import pandas as pd

SOURCES = [
    {'title': 'Time Series Momentum (Moskowitz, Ooi, Pedersen, 2012)', 'url': 'https://www.aqr.com/Insights/Research/Journal-Article/Time-Series-Momentum'},
    {'title': 'CME: Technical Analysis', 'url': 'https://www.cmegroup.com/education/courses/trading-and-analysis/technical-analysis'},
]
PROFILES = {
    'standard': {'id': 'standard', 'name': 'Daily signals', 'sessions': None, 'description': 'Original five selectable daily-bar rules; no fixed holding limit.'},
    '1w': {'id': '1w', 'name': '1 week', 'sessions': 5, 'fast': 10, 'slow': 50, 'lookback': 5, 'breakout': 10, 'description': 'Swing: SMA10/SMA50 trend, 5-session momentum and 10-session volume-confirmed breakout.'},
    '1m': {'id': '1m', 'name': '1 month', 'sessions': 21, 'fast': 20, 'slow': 100, 'lookback': 21, 'breakout': 20, 'description': 'Position: SMA20/SMA100 trend, 21-session momentum and 20-session volume-confirmed breakout.'},
    '3m': {'id': '3m', 'name': '3 months', 'sessions': 63, 'fast': 50, 'slow': 200, 'lookback': 63, 'breakout': 55, 'description': 'Position: SMA50/SMA200 trend, 63-session momentum and 55-session volume-confirmed breakout.'},
}
NOTE = ('Weeks/months mean approximately 5/21/63 exchange sessions, not calendar promises. '
        'These fixed profiles adapt trend/momentum concepts; the exact settings have not been established as optimal. '
        'Research on diversified futures does not establish an edge in individual Indian or US stocks. '
        'BUY needs at least two supporting rules and price above a rising slow average; SELL reviews a long exit. '
        'No parameter search, guaranteed returns or calibrated win probability.')


def profile(key):
    if key not in PROFILES:
        raise ValueError('Unsupported holding period. Choose standard, 1w, 1m or 3m.')
    return {**PROFILES[key], 'note': NOTE, 'sources': SOURCES}


def requested_horizon(message, fallback='standard'):
    # Only resolve one unambiguous explicit period; multi-period comparisons retain the selected profile.
    text = message.lower()
    patterns = {'1w': r'\b(?:1|one)\s*[- ]?weeks?\b|\bweekly\b',
                '1m': r'\b(?:1|one)\s*[- ]?months?\b',
                '3m': r'\b(?:3|three)\s*[- ]?months?\b|\bquarter(?:ly)?\b'}
    matches = [key for key, pattern in patterns.items() if re.search(pattern, text)]
    return matches[0] if len(matches) == 1 else fallback


def horizon_votes(bars, key):
    p = profile(key)
    if key == 'standard':
        raise ValueError('Daily signals use the original selectable strategies.')
    df = pd.DataFrame(bars)
    c, h, l, v = (df[x].astype(float) for x in ['close', 'high', 'low', 'volume'])
    fast = c.rolling(p['fast']).mean().iloc[-1]
    slow_series = c.rolling(p['slow']).mean()
    slow, prior_slow = slow_series.iloc[-1], slow_series.iloc[-6]
    close = c.iloc[-1]
    trend = 1 if close > fast > slow and slow > prior_slow else -1 if close < slow else 0
    momentum = (close / c.iloc[-p['lookback']-1] - 1) * 100
    mom = 1 if momentum > 0 and close > slow else -1 if momentum < 0 and close < slow else 0
    window = p['breakout']
    high, low = h.iloc[-window-1:-1].max(), l.iloc[-window-1:-1].min()
    mean_volume = v.iloc[-21:-1].mean()
    relative_volume = v.iloc[-1] / mean_volume if mean_volume > 0 else 0
    breakout = 1 if close > high and relative_volume >= 1.2 else -1 if close < low else 0
    rows = [
        ('horizon_trend', 'Trend filter', trend, f"Close {close:.2f}; SMA{p['fast']} {fast:.2f}; SMA{p['slow']} {slow:.2f}; prior slow average {prior_slow:.2f}."),
        ('horizon_momentum', 'Holding-period momentum', mom, f"{p['lookback']}-session price return {momentum:.2f}%; confirms only on the matching side of the slow average."),
        ('horizon_breakout', 'Range breakout', breakout, f"Prior {window}-session high {high:.2f}, low {low:.2f}; volume {relative_volume:.2f}x, upside confirmation requires >=1.2x."),
    ]
    votes = [{'id': k, 'name': name, 'score': score, 'signal': 'BUY' if score > 0 else 'SELL' if score < 0 else 'HOLD', 'reason': reason} for k,name,score,reason in rows]
    score = sum(r['score'] for r in votes)/3
    signal = 'BUY' if sum(r['score'] == 1 for r in votes) >= 2 and trend == 1 else 'SELL' if sum(r['score'] == -1 for r in votes) >= 2 else 'HOLD'
    return votes, score, signal, {'horizon_fast_sma': float(fast), 'horizon_slow_sma': float(slow), 'horizon_momentum_pct': float(momentum)}
