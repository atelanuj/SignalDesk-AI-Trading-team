import numpy as np
import pandas as pd
import pytest
from types import SimpleNamespace
from unittest.mock import Mock

from app import patterns


def candles(count=120, slope=.3):
    close=100+np.arange(count)*slope+np.sin(np.arange(count))*1.2
    opened=close-np.where(np.arange(count)%3==0,-.5,.5)
    return pd.DataFrame({'open':opened,'high':np.maximum(opened,close)+1,'low':np.minimum(opened,close)-1,'close':close,'volume':1000},index=pd.date_range('2025-01-01',periods=count,freq='D'))


def test_trend_and_scenarios_are_reproducible_with_source_candles():
    f=patterns.analyze_frame(candles(),'1d',now='2025-05-01T00:00:00Z')
    assert f['trend']=='Uptrend' and f['status']=='available'
    assert f['support']<f['resistance']
    assert len(f['input_bars'])==120
    model=f['next_candle']
    assert model['sample_count']>=20
    assert model['status']=='available'
    assert abs(model['bullish_body_share_pct']+model['bearish_body_share_pct']+model['flat_body_share_pct']-100)<.001
    scenarios=model['conditional_next_close_scenarios']
    assert scenarios['lower']<=scenarios['middle']<=scenarios['upper']
    assert 'not a prediction interval' in model['limitations']


def test_latest_candle_is_not_used_as_a_known_future_observation():
    f=candles()
    model=patterns.next_candle_analogues(f)
    # Same-colour, above-SMA20 candles have only observed successors counted.
    avg=f.close.rolling(20).mean()
    state=(np.sign(f.close.iloc[-1]-f.open.iloc[-1]),f.close.iloc[-1]>avg.iloc[-1])
    expected=sum((np.sign(f.close.iloc[i]-f.open.iloc[i]),f.close.iloc[i]>avg.iloc[i])==state for i in range(19,len(f)-1))
    assert model['sample_count']==expected


def test_short_or_stale_history_does_not_produce_a_forecast():
    assert patterns.analyze_frame(candles(10),'1d')['status']=='insufficient_history'
    f=patterns.analyze_frame(candles(25),'1d',now='2025-01-26T00:00:00Z')
    assert f['next_candle']['status']=='insufficient_samples'
    f=patterns.analyze_frame(candles(),'1d',now='2026-11-15T00:00:00Z')
    assert f['status']=='stale' and f['next_candle']['status']=='stale'
    assert 'conditional_next_close_scenarios' not in f['next_candle']


@pytest.mark.parametrize('column,value',[('open',0),('volume',-1),('high',1),('low',100000),('close',float('inf'))])
def test_invalid_candles_are_rejected(column,value):
    f=candles();f.loc[f.index[-1],column]=value
    with pytest.raises(ValueError):patterns.analyze_frame(f,'1d')


def test_doji_engulfing_and_inside_shapes_have_explicit_rules():
    f=candles(25)
    f.iloc[-2]=[105,106,99,100,1000]
    f.iloc[-1]=[99,108,98,107,1000]
    assert any(p['name']=='Bullish engulfing' for p in patterns.candle_patterns(f))
    f.iloc[-1]=[102,105,100,102.1,1000]
    names=[p['name'] for p in patterns.candle_patterns(f)]
    assert 'Doji' in names and 'Inside bar' in names


def test_breakout_uses_prior_candles_and_no_false_double_top_in_smooth_trend():
    f=candles()
    f.iloc[-1]=[150,161,149,160,2000]
    detected,support,resistance=patterns.chart_patterns(f)
    assert any(p['name']=='20-candle upside breakout' for p in detected)
    assert resistance<160 and support<resistance
    assert not any(p['name']=='Double top' for p in detected)


def test_double_top_candidate_requires_a_neckline_break_for_confirmation():
    f=pd.DataFrame({'open':100.,'high':101.,'low':99.,'close':100.,'volume':1000.},index=pd.date_range('2025-01-01',periods=60))
    f.iloc[15]=[108,110,107,109,1000]
    f.iloc[45]=[109,111,108,110,1000]
    f.iloc[-1]=[107,109,106,108,1000]
    found,_,_=patterns.chart_patterns(f)
    top=next(p for p in found if p['name']=='Double top')
    assert top['state']=='candidate; neckline not broken' and top['level']==99
    f.iloc[-1]=[98,99,94,95,1000]
    found,_,_=patterns.chart_patterns(f)
    assert next(p for p in found if p['name']=='Double top')['state']=='neckline break observed'


def test_weekly_and_monthly_aggregation_exclude_incomplete_periods():
    f=candles(50)
    week=patterns.aggregate_daily(f,'W-SUN','2025-02-19')
    month=patterns.aggregate_daily(f,'M','2025-02-19')
    assert week.index[-1].date().isoformat()=='2025-02-16'
    assert month.index[-1].date().isoformat()=='2025-01-31'
    assert month.iloc[0].open==f.iloc[0].open
    assert month.iloc[0].close==f.loc['2025-01-31'].close
    assert month.iloc[0].volume==31000


def test_compact_evidence_preserves_recent_candles_and_hides_full_inputs():
    frame=patterns.analyze_frame(candles(),'1d',now='2025-05-01T00:00:00Z')
    data={'companies':[{'symbol':'TCS.NS','timeframes':[frame]}],'omitted_symbols':[]}
    compact=patterns.compact_patterns(data)
    assert 'input_bars' not in compact['companies'][0]['timeframes'][0]
    assert len(compact['companies'][0]['timeframes'][0]['recent_candles'])==3
    assert patterns.compact_patterns(compact)==compact
    assert 'conditional' in patterns.NOTE.lower()
    assert 'not calibrated' in patterns.pattern_markdown(data)


def test_collector_limits_symbols_and_preserves_all_timeframes_when_provider_fails(monkeypatch):
    patterns._collect_symbol.cache_clear()
    monkeypatch.setattr(patterns,'history',Mock(side_effect=RuntimeError('offline')))

    ticker=Mock();ticker.history.side_effect=RuntimeError('offline')
    monkeypatch.setattr(patterns,'yf',SimpleNamespace(Ticker=Mock(return_value=ticker)))
    data=patterns.collect_patterns(['A.NS','B.NS','C.NS','D.NS'],'IN')
    assert len(data['companies'])==3 and data['omitted_symbols']==['D.NS']
    for c in data['companies']:
        assert {f['timeframe'] for f in c['timeframes']}=={'5m','15m','1h','1d','1wk','1mo'}
        assert all(f['status']=='unavailable' for f in c['timeframes'])
    patterns._collect_symbol.cache_clear()


def test_intraday_collector_excludes_the_still_forming_candle(monkeypatch):
    patterns._collect_symbol.cache_clear()
    now=pd.Timestamp.now(tz='UTC')
    frame=candles(40)
    frame.index=pd.date_range(end=now.floor('5min'),periods=40,freq='5min')
    ticker=Mock()
    ticker.history.return_value=frame
    ticker.get_history_metadata.return_value={'currency':'INR'}
    monkeypatch.setattr(patterns,'history',Mock(side_effect=RuntimeError('no daily fixture')))
    monkeypatch.setattr(patterns,'yf',SimpleNamespace(Ticker=Mock(return_value=ticker)))
    data=patterns._collect_symbol('PARTIAL.NS','IN',1)
    five=next(f for f in data['timeframes'] if f['timeframe']=='5m')
    assert five['bar_count']==39
    assert pd.Timestamp(five['as_of'])+pd.Timedelta(minutes=5)<=now
    assert five['input_bars'][-1]['date']!=frame.index[-1].isoformat()
    patterns._collect_symbol.cache_clear()
