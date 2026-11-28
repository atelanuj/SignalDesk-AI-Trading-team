"""Comparable starting allocations; cash stays idle and timing differences stay explicit."""
import math

BENCHMARKS={
    'IN':{'symbol':'NIFTYBEES.NS','name':'Nippon India ETF Nifty 50 BeES','source':'https://etf.nipponindiaim.com/FundsAndPerformance/Pages/Nippon-India-ETF-Nifty-BeES.aspx'},
    'US':{'symbol':'SPY','name':'SPDR S&P 500 ETF Trust','source':'https://www.ssga.com/us/en/individual/etfs/state-street-spdr-sp-500-etf-trust-spy'},
}
NOTE=('Matched benchmarks invest the same initial cash budget implied by the strategy sizing rules at the first test open; '
      'remaining cash earns zero. Fees, slippage, dates and whole-share policy match the strategy. '
      'Positions are then held to the final close: holding time, risk and subsequent exposure can still differ. '
      'ETF proxies have expenses and tracking error; adjusted provider prices include their historical distributions. '
      'Full-capital buy-and-hold is retained separately. The average-exposure-scaled comparison is an ex-post diagnostic, not an investable selection rule.')


def buy_hold_curve(bars,dates,initial_cash,budget,fee_bps,slippage_bps,whole_shares):
    by_date={b['date']:b for b in bars}
    if dates[0] not in by_date or dates[-1] not in by_date:raise ValueError('Benchmark is missing an exact start or end session; no forward filling was used.')
    selected=[by_date.get(d) for d in dates]
    missing=[d for d,b in zip(dates,selected) if b is None]
    for b in selected:
        if b is None:continue
        values=[float(b[k]) for k in ['open','high','low','close']]
        if not all(math.isfinite(v) and v>0 for v in values) or b['high']<max(b['open'],b['close'],b['low']) or b['low']>min(b['open'],b['close']):raise ValueError('Invalid benchmark OHLC.')
    fee,slip=fee_bps/10000,slippage_bps/10000
    fill=selected[0]['open']*(1+slip)
    quantity=budget/(fill*(1+fee))
    if whole_shares:quantity=math.floor(quantity)
    cash=initial_cash-quantity*fill*(1+fee)
    curve=[{'date':d,'equity':round(cash+quantity*b['close']*((1-slip)*(1-fee) if i==len(dates)-1 else 1),6) if b is not None else None} for i,(d,b) in enumerate(zip(dates,selected))]
    return {'status':'available','return_pct':round((curve[-1]['equity']/initial_cash-1)*100,4),'ending_value':round(curve[-1]['equity'],4),
            'initial_budget':round(budget,4),'initial_allocation_pct':round(budget/initial_cash*100,4),'quantity':quantity,'curve':curve,'missing_dates':missing,'coverage_note':f'{len(missing)} intermediate session(s) missing. Returns use the exact start and end prices; chart gaps are not filled.' if missing else 'Exact test-session coverage.'}


def add_benchmarks(result,bars,market,benchmark_data=None):
    if result.get('status')!='completed':return result
    result=dict(result)
    dates=[p['date'] for p in result['equity_curve']]
    cap=result['initial_cash'];fraction=result.get('benchmark_allocation_pct',100)/100
    args=(dates,cap,cap*fraction,result['fee_bps_per_side'],result['slippage_bps_per_side'],result['whole_shares'])
    stock=buy_hold_curve(bars,*args)
    meta=BENCHMARKS[market]
    market_result={'status':'unavailable','message':'Matching market ETF prices were unavailable in this saved input snapshot.',**meta}
    if benchmark_data:
        try:
            expected='INR' if market=='IN' else 'USD'
            if benchmark_data.get('currency')!=expected:raise ValueError('Benchmark currency does not match this market.')
            market_result={**buy_hold_curve(benchmark_data['bars'],*args),**meta,'fetched_at':benchmark_data.get('fetched_at')}
        except (ValueError,KeyError,TypeError) as exc:market_result={'status':'unavailable','message':str(exc),**meta}
    stock_curve=stock.pop('curve')
    market_curve=market_result.pop('curve',[])
    exposure=result.get('capital_exposure_pct',0)/100
    stock['ex_post_exposure_scaled_return_pct']=round(result['buy_hold_return_pct']*exposure,4)
    market_result['ex_post_exposure_scaled_return_pct']=None
    if benchmark_data and market_result['status']=='available':
        full=buy_hold_curve(benchmark_data['bars'],dates,cap,cap,result['fee_bps_per_side'],result['slippage_bps_per_side'],result['whole_shares'])
        market_result['full_capital_return_pct']=full['return_pct']
        market_result['ex_post_exposure_scaled_return_pct']=round(full['return_pct']*exposure,4)
    result['comparisons']={'stock_matched':stock,'stock_full_return_pct':result['buy_hold_return_pct'],'market_matched':market_result,'note':NOTE}
    result['equity_curve']=[{**point,'stock_matched':stock_curve[i]['equity'],**({'market_matched':market_curve[i]['equity']} if market_curve else {})} for i,point in enumerate(result['equity_curve'])]
    return result
