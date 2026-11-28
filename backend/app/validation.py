"""Chronological validation of a frozen rule configuration, without fitting or tuning."""
from .backtest import simulate
from .benchmarks import add_benchmarks
from .horizons import profile

NOTE=('Expanding earlier-history prefixes, a holding-period gap and non-overlapping 63-session tests. '
      'The chosen rule configuration is fixed before every fold; no return ranking, training, fine-tuning or parameter search occurs. '
      'Indicator state may use all completed bars before each order, including the gap. '
      'Each fold starts with fresh simulation cash and liquidates at its final close. '
      'This is a historical chronological robustness check, not untouched live proof or validation of Kronos pretrained weights. '
      'Multiple experiments and repeated use of these windows can still overfit historical data.')


def walk_forward(symbol,bars,strategies,market,benchmark_data=None,initial_cash=100000,fee_bps=10,slippage_bps=10,whole_shares=False,horizon='standard',start_date=None,end_date=None):
    gap=profile(horizon)['sessions'] or 5
    train_sessions,test_sessions=252,63
    rows=[]
    first=max(train_sessions+gap, next((i for i,b in enumerate(bars) if not start_date or b['date']>=str(start_date)),len(bars)))
    last=max((i for i,b in enumerate(bars) if not end_date or b['date']<=str(end_date)),default=-1)
    for test_start in range(first,last+1,test_sessions):
        test_end=test_start+test_sessions-1
        if test_end>last or len(rows)>=3:break
        training_end=test_start-gap-1
        # No bar after this fold's test end can reach the simulation.
        result=simulate(symbol,bars[:test_end+1],strategies,initial_cash,fee_bps,slippage_bps,whole_shares,bars[test_start]['date'],bars[test_end]['date'],horizon=horizon)
        result=add_benchmarks(result,bars[:test_end+1],market,benchmark_data)
        compared=result['comparisons']
        rows.append({'fold':len(rows)+1,'train_start':bars[0]['date'],'train_end':bars[training_end]['date'],'training_sessions':training_end+1,
                     'gap_sessions':gap,'test_start':result['start_date'],'test_end':result['end_date'],'test_sessions':test_sessions,
                     'return_pct':result['return_pct'],'max_drawdown_pct':result['max_drawdown_pct'],'closed_trades':result['closed_trades'],
                     'stock_matched_return_pct':compared['stock_matched']['return_pct'],'market_matched_return_pct':compared['market_matched'].get('return_pct'),
                     'capital_exposure_pct':result['capital_exposure_pct']})
    return {'status':'available' if len(rows)>=2 else 'insufficient_history','folds':rows,'minimum_training_sessions':train_sessions,'test_sessions':test_sessions,'gap_sessions':gap,
            'summary':{'fold_count':len(rows),'positive_folds':sum(r['return_pct']>0 for r in rows),'closed_trades':sum(r['closed_trades'] for r in rows),
                       'mean_fold_return_pct':round(sum(r['return_pct'] for r in rows)/len(rows),4) if rows else None,
                       'worst_fold_return_pct':min((r['return_pct'] for r in rows),default=None),
                       'folds_beating_stock_matched':sum(r['return_pct']>r['stock_matched_return_pct'] for r in rows)},
            'message':None if len(rows)>=2 else 'At least two complete test windows are needed. Short ranges remain insufficient; no validation score was invented.', 'note':NOTE}


def enrich_backtest(result,bars,market,benchmark_data=None,include_validation=True,strategies=None,horizon='standard',start_date=None,end_date=None):
    result=add_benchmarks(result,bars,market,benchmark_data)
    if include_validation and result.get('status')=='completed':
        result['walk_forward']=walk_forward(result['symbol'],bars,strategies or result['strategies'],market,benchmark_data,result['initial_cash'],result['fee_bps_per_side'],result['slippage_bps_per_side'],result['whole_shares'],horizon,start_date,end_date)
    return result
