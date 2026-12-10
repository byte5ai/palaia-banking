"""Kraken public data, against recorded responses (2026-12-10)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import AdapterError, NotCovered
from palaia_finance.adapters.kraken import BASE, Kraken
from palaia_finance.models import CryptoHistoryRequest, CryptoQuoteRequest


def _adapter():
    return Kraken({}, httpx.AsyncClient())


def test_quote_maps_last_trade_and_24h_volume():
    res = _adapter().crypto_quote_transform(
        fixture("kraken/ticker_btceur.json"), CryptoQuoteRequest(coin="btc", vs_currency="eur")
    )
    q = res.data
    assert (q.coin, q.vs_currency, q.provider_symbol) == ("BTC", "EUR", "BTC/EUR")
    assert q.price == 44369.7
    assert q.volume_24h == pytest.approx(1557.15640333)
    assert q.change_24h_pct is None  # Kraken has no 24 h reference price
    assert q.extras["kraken_open_today_utc"] == 46303.5
    assert q.extras["kraken_change_since_utc_midnight_pct"] == pytest.approx(
        (44369.7 / 46303.5 - 1) * 100
    )


def test_unknown_pair_is_not_covered():
    with pytest.raises(NotCovered, match="does not trade FOOBAR"):
        from palaia_finance.adapters.kraken import _raise_errors

        _raise_errors("Kraken", fixture("kraken/ticker_unknown.json"), "FOOBAR")


def test_history_daily_bars():
    req = CryptoHistoryRequest(coin="BTC", vs_currency="EUR")
    res = _adapter().crypto_history_transform(fixture("kraken/ohlc_btceur_1d.json"), req)
    bars = res.data.bars
    assert len(bars) == 721
    first = bars[0]
    assert first.time == datetime(2024, 12, 20, tzinfo=UTC)
    assert (first.open, first.high, first.low, first.close) == (94041.4, 94534.9, 88593.7, 93844.0)
    assert first.volume == pytest.approx(1657.75899874)
    assert res.extras["kraken_last_bar_still_open"] is True
    assert res.warnings == []


def test_history_older_than_720_bars_warns():
    req = CryptoHistoryRequest(coin="BTC", vs_currency="EUR", start=date(2020, 1, 1))
    res = _adapter().crypto_history_transform(fixture("kraken/ohlc_btceur_1d.json"), req)
    assert res.warnings[0].code == "history_limit"
    assert "starts on 2024-12-20" in res.warnings[0].message


def test_history_end_filters_bars():
    req = CryptoHistoryRequest(coin="BTC", vs_currency="EUR", end=date(2024, 12, 31))
    res = _adapter().crypto_history_transform(fixture("kraken/ohlc_btceur_1d.json"), req)
    assert res.data.bars[-1].time.date() == date(2024, 12, 31)
    assert res.extras["kraken_last_bar_still_open"] is False


def test_history_params():
    a = _adapter()
    p = a.crypto_history_params(
        CryptoHistoryRequest(coin="eth", vs_currency="usd", start=date(2026, 1, 1), interval="1h")
    )
    assert p == {"pair": "ETHUSD", "interval": 60, "since": 1767225600}
    with pytest.raises(NotCovered, match="no 1mo bars"):
        a.crypto_history_params(CryptoHistoryRequest(coin="BTC", interval="1mo"))


def test_malformed_bar_is_dropped_with_warning():
    raw = {"error": [], "result": {"BTC/EUR": [[1, "1", "2", "0.5", "1.5", "1", "3", 1], ["x"]]}}
    res = _adapter().crypto_history_transform(raw, CryptoHistoryRequest(coin="BTC"))
    assert len(res.data.bars) == 1 and res.warnings[0].code == "row_dropped"


@pytest.mark.anyio
@respx.mock
async def test_fetch_uses_display_names():
    route = respx.get(f"{BASE}/Ticker").mock(
        return_value=httpx.Response(200, json=fixture("kraken/ticker_btceur.json"))
    )
    res = await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC", vs_currency="EUR"))
    assert res.data.price == 44369.7
    params = route.calls[0].request.url.params
    assert params["pair"] == "BTCEUR" and params["assetVersion"] == "1"


@pytest.mark.anyio
@respx.mock
async def test_other_error_is_a_service_error():
    respx.get(f"{BASE}/Ticker").mock(
        return_value=httpx.Response(200, json={"error": ["EService:Unavailable"]})
    )
    with pytest.raises(AdapterError, match="EService:Unavailable"):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
