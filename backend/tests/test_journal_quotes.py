from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from app import journal_quotes as quotes


@pytest.fixture(autouse=True)
def clear_quote_cache():
    quotes._quote.cache_clear()
    quotes.price_chart.cache_clear()
    yield
    quotes._quote.cache_clear()
    quotes.price_chart.cache_clear()


def provider(monkeypatch, values=(100, 110), currency='INR'):
    ticker = Mock()
    ticker.history.return_value = pd.DataFrame(
        {'Close': values}, index=pd.date_range('2026-01-02 09:15', periods=len(values), freq='min', tz='Asia/Kolkata'))
    ticker.get_history_metadata.return_value = {'currency': currency}
    monkeypatch.setattr(quotes, 'yf', SimpleNamespace(Ticker=Mock(return_value=ticker)))
    return ticker


def test_latest_regular_session_quote_is_timestamped_unadjusted_and_deduplicated(monkeypatch):
    ticker = provider(monkeypatch)
    result = quotes.latest_quotes(['TEST.NS', 'TEST.NS'], 'INR')
    assert len(result) == 1
    assert result[0]['price'] == '110.0'
    assert result[0]['as_of'] == '2026-01-02T03:46:00+00:00'
    assert result[0]['status'] == 'available'
    ticker.history.assert_called_once_with(period='5d', interval='1m', auto_adjust=False,
                                          prepost=False, raise_errors=True, timeout=12)


@pytest.mark.parametrize('values,currency', [([], 'INR'), ([float('nan')], 'INR'),
                                           ([float('inf')], 'INR'), ([0], 'INR'), ([-10], 'INR'), ([110], 'USD')])
def test_invalid_or_missing_quotes_are_unavailable(monkeypatch, values, currency):
    provider(monkeypatch, values, currency)
    quote = quotes._quote('TEST.NS', 'INR', 1)
    assert quote['price'] is None and quote['as_of'] is None
    assert quote['status'] == 'unavailable'


def test_provider_failure_is_cached_and_does_not_fabricate_price(monkeypatch):
    ticker = provider(monkeypatch)
    ticker.history.side_effect = RuntimeError('Rate limited')
    first = quotes._quote('TEST.NS', 'INR', 1)
    assert quotes._quote('TEST.NS', 'INR', 1) == first
    assert first['status'] == 'unavailable' and first['price'] is None
    assert ticker.history.call_count == 1
    quotes._quote('TEST.NS', 'INR', 2)
    assert ticker.history.call_count == 2


@pytest.mark.parametrize('market,currency', [('IN', 'INR'), ('US', 'USD')])
def test_quote_route_selects_market_and_releases_database_before_fetch(monkeypatch, market, currency):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import journal

    session = Mock()
    session.scalars.return_value.all.return_value = ['TEST.NS'] if market == 'IN' else ['AAPL']
    context = Mock(__enter__=Mock(return_value=session), __exit__=Mock(return_value=False))
    monkeypatch.setattr(journal, 'Session', Mock(return_value=context))

    def fetch(symbols, expected_currency):
        context.__exit__.assert_called_once()
        assert expected_currency == currency
        assert symbols == (['TEST.NS'] if market == 'IN' else ['AAPL'])
        statement = str(session.scalars.call_args.args[0].compile(compile_kwargs={'literal_binds': True}))
        assert f"paper_trades.market = '{market}'" in statement
        return []

    monkeypatch.setattr(journal, 'latest_quotes', fetch)
    app = FastAPI()
    app.include_router(journal.router)
    with TestClient(app) as client:
        assert client.get(f'/api/journal/quotes?market={market}').json() == {'quotes': []}
        assert client.get('/api/journal/quotes?market=INVALID').status_code == 422


def test_chart_preserves_unadjusted_prices_dates_and_caches(monkeypatch):
    ticker = provider(monkeypatch)
    result = quotes.price_chart('TEST.NS', 'INR', 1)
    assert result['points'][-1] == {'date': '2026-01-02', 'close': 110.0}
    assert 'unadjusted' in result['source']
    assert quotes.price_chart('TEST.NS', 'INR', 1) == result
    ticker.history.assert_called_once_with(period='1y', interval='1d', auto_adjust=False,
                                          prepost=False, raise_errors=True, timeout=12)


@pytest.mark.parametrize('values,currency', [([], 'INR'), ([0, -1], 'INR'), ([110], 'USD')])
def test_chart_rejects_missing_prices_and_wrong_currency(monkeypatch, values, currency):
    provider(monkeypatch, values, currency)
    with pytest.raises(ValueError):
        quotes.price_chart('TEST.NS', 'INR', 1)
