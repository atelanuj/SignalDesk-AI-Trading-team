"""Fixed-rule historical simulation; no tuning, future bars or journal writes."""
from datetime import date
import math
import statistics
from .market import history
from .strategies import analyze, STRATEGIES
from .horizons import profile

NOTE = ('Historical price-rule simulation only, not a prediction. Adjusted OHLC includes provider corporate-action revisions. '
        'No historical company/news/sentiment reconstruction, parameter optimization or independent prospective validation. '
        'Long only, all available simulation cash per entry subject to the selected share-size setting; HOLD retains a position, SELL exits. '
        'Signal after completed close executes at next session open. Final position liquidated at last close. '
        'No new entries on the final session. No stop/target orders, taxes, circuit limits, liquidity limits or broker-specific charges simulated. '
        'Fees and slippage are generic configurable assumptions, not an Indian statutory cost schedule. No leverage or short positions.')


def simulate(symbol, bars, strategies, initial_cash=100000, fee_bps=10, slippage_bps=10, whole_shares=False, start_date=None, end_date=None, horizon='standard'):
    holding = profile(horizon)
    horizon_mode = horizon != 'standard'
    if len(bars) < 222:
        raise ValueError('At least 222 completed bars are needed: 220 warm-up bars and two test sessions.')
    if not strategies or not set(strategies) <= set(STRATEGIES) or not 0 <= fee_bps <= 100 or not 0 <= slippage_bps <= 100 or not math.isfinite(initial_cash) or initial_cash <= 0:
        raise ValueError('Invalid simulation assumptions.')
    dates = [date.fromisoformat(b['date']) for b in bars]
    if dates != sorted(set(dates)):
        raise ValueError('Bars must have unique increasing dates.')
    start = date.fromisoformat(str(start_date)) if start_date else dates[220]
    end = date.fromisoformat(str(end_date)) if end_date else dates[-1]
    if start < dates[220]:
        raise ValueError(f'Start requires 220 earlier warm-up bars; earliest eligible date is {dates[220]}.')
    indices = [i for i in range(220, len(bars)) if start <= dates[i] <= end]
    if len(indices) < 2:
        raise ValueError('Select at least two available test sessions after the 220-bar warm-up.')
    for b in bars:
        if not all(math.isfinite(float(b[k])) for k in ('open','high','low','close','volume')) or min(b['open'],b['low'],b['close']) <= 0 or b['volume'] < 0 or b['high'] < max(b['open'],b['close'],b['low']) or b['low'] > min(b['open'],b['close']):
            raise ValueError('Invalid historical OHLCV.')
    fee, slip = fee_bps/10000, slippage_bps/10000
    cash, shares, peak, drawdown = float(initial_cash), 0., float(initial_cash), 0.
    trades, curve = [], []
    total_fees, total_slippage, exposure_sessions = 0., 0., 0
    entry = None
    capital_exposure_sum = 0.
    benchmark_allocation_pct = 100. if not horizon_mode else 0.
    def exit_position(raw, stamp, reason):
        nonlocal cash, shares, entry, total_fees, total_slippage
        fill = raw * (1-slip)
        proceeds = shares*fill*(1-fee)
        total_fees += shares*fill*fee
        total_slippage += shares*(raw-fill)
        trades.append({'entry_date':entry['date'], 'exit_date':stamp, 'entry_fill':round(entry['fill'],4), 'exit_fill':round(fill,4), 'quantity':shares, 'fees':round(entry['fee']+shares*fill*fee,4), 'net_pnl':round(proceeds-entry['cost'],2), 'profitable':proceeds>entry['cost'], 'return_pct':round((proceeds/entry['cost']-1)*100,4), 'exit_reason':reason})
        cash += proceeds
        shares, entry = 0., None
    first, last = indices[0], indices[-1]
    benchmark_fill = bars[first]['open']*(1+slip)
    benchmark_shares = initial_cash/(benchmark_fill*(1+fee))
    if whole_shares:
        benchmark_shares = math.floor(benchmark_shares)
    benchmark_cash = initial_cash-benchmark_shares*benchmark_fill*(1+fee)
    for i in indices:
        # Only the prefix ending yesterday is visible when selecting today's order.
        analysis = analyze(symbol, bars[:i], strategies, as_of_date=dates[i-1], horizon=horizon)
        signal = analysis['signal']
        if i == first and horizon_mode:
            distance=2*float(analysis.get('indicators',{}).get('atr14') or 0)
            raw_fill=bars[i]['open']*(1+slip)
            benchmark_allocation_pct=min(25., .01/(distance+2*raw_fill*(fee+slip))*raw_fill*(1+fee)*100) if 0<distance<raw_fill else 0.
        exit_reason = None
        if shares and horizon_mode:
            if bars[i-1]['close'] <= entry['stop']:
                exit_reason = 'Prior-close ATR invalidation at next open'
            elif i-entry['index'] >= holding['sessions']:
                exit_reason = 'Holding-period limit at next open'
        if shares and (signal == 'SELL' or exit_reason):
            exit_position(bars[i]['open'], bars[i]['date'], exit_reason or 'SELL at next open')
            exited_today = True
        else:
            exited_today = False
        b = bars[i]
        if signal == 'BUY' and not shares and i != last and not exited_today:
            fill = b['open']*(1+slip)
            shares = cash/(fill*(1+fee))
            atr_distance = 2*float(analysis.get('indicators', {}).get('atr14') or 0)
            if horizon_mode:
                # Risk budget is a sizing estimate, not protection against gaps.
                cost_buffer = 2*fill*(fee+slip)
                shares = min(cash*.25/(fill*(1+fee)), cash*.01/(atr_distance+cost_buffer)) if 0 < atr_distance < fill else 0.
            if whole_shares:
                shares = math.floor(shares)
            if shares:
                cost = shares*fill*(1+fee)
                entry = {'date':b['date'], 'fill':fill, 'cost':cost, 'fee':shares*fill*fee, 'index':i, 'stop':fill-atr_distance if horizon_mode else None}
                total_fees += shares*fill*fee
                total_slippage += shares*(fill-b['open'])
                cash = max(0., cash-cost)
        if shares:
            exposure_sessions += 1
        if i == last and shares:
            exit_position(b['close'], b['date'], 'End of test at final close')
        equity = cash + shares*b['close']
        capital_exposure_sum += shares*b['close']/equity if equity>0 else 0
        peak = max(peak,equity)
        drawdown = min(drawdown,equity/peak-1)
        benchmark_value = benchmark_cash+benchmark_shares*b['close']*((1-slip)*(1-fee) if i == last else 1)
        curve.append({'date':b['date'], 'equity':round(equity,4), 'benchmark':round(benchmark_value,4), 'drawdown_pct':round((equity/peak-1)*100,6)})
    benchmark = curve[-1]['benchmark']
    metrics = performance_metrics(curve, initial_cash, trades)
    return {'symbol':symbol, 'status':'completed', 'start_date':bars[first]['date'], 'end_date':bars[last]['date'],
            'warmup_bars':220, 'test_sessions':len(curve), 'strategies':strategies,
            'initial_cash':initial_cash, 'ending_cash':round(cash,2), 'return_pct':round((cash/initial_cash-1)*100,4),
            'buy_hold_return_pct':round((benchmark/initial_cash-1)*100,4), 'max_drawdown_pct':round(-drawdown*100,4),
            'closed_trades':len(trades), 'win_rate_pct':round(sum(t['profitable'] for t in trades)/len(trades)*100,2) if trades else None,
            'fee_bps_per_side':fee_bps,'slippage_bps_per_side':slippage_bps,
            'cost_per_side_pct':(fee+slip)*100, 'approx_round_trip_cost_pct':2*(fee+slip)*100,
            'whole_shares':whole_shares, 'total_fees':round(total_fees,4), 'total_slippage':round(total_slippage,4), 'exposure_pct':round(exposure_sessions/len(curve)*100,2),
            'benchmark_allocation_pct':round(benchmark_allocation_pct,8),'capital_exposure_pct':round(capital_exposure_sum/len(curve)*100,4),
            'holding_period':holding, 'position_size_note':'Maximum 25% of available cash per entry and 1% estimated 2 ATR entry risk including estimated costs. Gaps can exceed the risk budget. Buy-and-hold benchmark uses all initial cash, so exposures differ.' if horizon_mode else 'All available cash per entry.',
            'sample_warning':'Fewer than 10 closed trades; insufficient evidence for a reliable performance conclusion.' if len(trades)<10 else 'Historical results; inspect the separate chronological validation when available. No parameter tuning or independent prospective validation.',
            **metrics, 'trades':trades, 'trades_omitted':0, 'equity_curve':curve, 'note':horizon_note(horizon)}


def performance_metrics(curve, initial_cash, trades):
    previous = initial_cash
    returns, monthly = [], {}
    for point in curve:
        returns.append(point['equity']/previous-1)
        key = point['date'][:7]
        monthly[key] = (monthly.get(key, 1.) * point['equity']/previous)
        previous = point['equity']
    stdev = statistics.stdev(returns) if len(returns) > 1 else 0
    days = (date.fromisoformat(curve[-1]['date'])-date.fromisoformat(curve[0]['date'])).days
    cagr = ((curve[-1]['equity']/initial_cash)**(365.25/days)-1)*100 if days >= 30 else None
    gains = sum(max(t['net_pnl'], 0) for t in trades)
    losses = -sum(min(t['net_pnl'], 0) for t in trades)
    return {'annualized_return_pct':round(cagr,4) if cagr is not None else None,
            'annualized_volatility_pct':round(stdev*math.sqrt(252)*100,4),
            'sharpe_ratio':round(statistics.mean(returns)/stdev*math.sqrt(252),4) if stdev > 1e-12 else None,
            'profit_factor':round(gains/losses,4) if losses else None,
            'monthly_returns':[{'month':m, 'return_pct':round((r-1)*100,4)} for m,r in monthly.items()],
            'metrics_note':'Volatility and Sharpe use 252 sessions/year, zero risk-free rate, daily marked equity including initial entry costs. Annualized return uses calendar days and is omitted below 30 days. Monthly cells at the test boundaries are partial periods. Missing ratios remain null.'}


def horizon_note(horizon):
    if horizon == 'standard':
        return NOTE
    return (NOTE.replace('all available simulation cash per entry', 'at most 25% of cash per entry and 1% estimated entry risk')
            .replace('HOLD retains a position, SELL exits.', f"SELL exits; HOLD retains only until the {profile(horizon)['sessions']}-session limit or prior-close 2 ATR invalidation.")
            + ' ATR invalidation exits at next open, not at the reference price; gaps can cause larger losses. The 4 ATR screen target is an illustrative scenario and is not an exit order. Full-capital benchmark invests all initial cash; matched-allocation comparisons are reported separately. Holding times and later exposures can differ.')


def collect_backtests(symbols, strategies, horizon='standard'):
    from .benchmarks import BENCHMARKS
    from .validation import enrich_backtest
    snapshots={}
    result = []
    for symbol in list(dict.fromkeys(symbols))[:3]:
        try:
            data = history(symbol)
            snapshots[symbol]=data
            result.append(simulate(symbol, data['bars'], strategies, horizon=horizon) | {'currency':data['currency'], 'fetched_at':data['fetched_at'], 'source':'Yahoo Finance / yfinance: adjusted completed daily OHLCV'})
        except Exception:
            result.append({'symbol':symbol,'status':'unavailable','message':'Historical simulation unavailable: insufficient or invalid prices, or provider failure. No performance was invented.'})
    benchmark_data={}
    for market in set('IN' if r['symbol'].endswith(('.NS','.BO')) else 'US' for r in result if r['status']=='completed'):
        try:benchmark_data[market]=history(BENCHMARKS[market]['symbol'])
        except Exception:benchmark_data[market]=None
    for i,row in enumerate(result):
        if row['status']=='completed':
            market='IN' if row['symbol'].endswith(('.NS','.BO')) else 'US'
            result[i]=enrich_backtest(row,snapshots[row['symbol']]['bars'],market,benchmark_data.get(market),strategies=strategies,horizon=horizon)
    return {'items':result,'omitted_symbols':list(symbols)[3:],'note':horizon_note(horizon), 'holding_period':profile(horizon)}


def compact_backtests(data):
    return {**data, 'items':[{k:v for k,v in row.items() if k not in ('equity_curve','trades')} for row in data['items']]}


def backtest_markdown(data):
    lines = ['\n\n**Historical backtest · computed, not predicted**', '| Stock / period | Rules after costs | Stock buy & hold (full capital) | Largest fall | Trades |', '| --- | --- | --- | --- | --- |']
    for r in data['items']:
        if r['status'] == 'completed':
            lines.append(f"| {r['symbol']} · {r['start_date']} to {r['end_date']} | {r['return_pct']:.2f}% | {r['buy_hold_return_pct']:.2f}% | {r['max_drawdown_pct']:.2f}% | {r['closed_trades']} |")
        else:
            lines.append(f"| {r['symbol']} | Unavailable | — | — | — |")
    lines.append('\n' + data.get('note', NOTE))
    for row in data['items']:
        if row.get('sample_warning'):
            lines.append(f"{row['symbol']}: {row['sample_warning']} {row.get('position_size_note', '')}")
    for row in data['items']:
        comp=row.get('comparisons')
        if comp:
            market=comp['market_matched']
            lines.append(f"{row['symbol']} matched starting allocation ({comp['stock_matched']['initial_allocation_pct']:.2f}%): stock buy-and-hold {comp['stock_matched']['return_pct']:.2f}%; market ETF {market.get('symbol')} {str(market.get('return_pct'))+'%' if market['status']=='available' else 'unavailable'}. Holding time and later exposure still differ.")
        validation=row.get('walk_forward')
        if validation:
            lines.append(f"Chronological fixed-rule validation: {validation['status']}; {validation['summary']['fold_count']} complete windows and {validation['summary']['closed_trades']} closed trades. No fitted model or parameter selection; not independent live validation.")
    return '\n'.join(lines)
