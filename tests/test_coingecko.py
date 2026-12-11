"""CoinGecko, against made-up responses in the documented Demo API shape.

The fixtures hold invented values (see tests/fixtures/README.md); the error
bodies carry the documented error codes with made-up text.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters import ALL_ADAPTERS, coingecko
from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.adapters.coingecko import CHART, PRICE, SEARCH, CoinGecko, choose_coin
from palaia_finance.app import build
from palaia_finance.models import CryptoHistoryRequest, CryptoQuoteRequest
from palaia_finance.settings import DEFAULT_SERVICES

ENV = {"COINGECKO_API_KEY": "test-demo-key"}
BITCOIN_CHART = CHART.format(id="bitcoin")
PROVIDER_TEXT = "made-up provider text"


def _adapter(env=ENV):
    return CoinGecko(env, httpx.AsyncClient())


def _resolved():
    return choose_coin("CoinGecko", fixture("coingecko/search_btc.json"), "BTC")


@pytest.fixture
def today(monkeypatch):
    def set_today(day: date) -> None:
        monkeypatch.setattr(coingecko, "_today", lambda: day)

    set_today(date(2026, 1, 20))
    return set_today


# ------------------------------------------------------------ registration


def test_registered_and_opt_in():
    assert ALL_ADAPTERS["coingecko"] is CoinGecko
    # The keyless API is not for scheduled polling: never active by default.
    assert "coingecko" not in DEFAULT_SERVICES


def test_attribution_is_a_notice_of_every_result():
    assert "Powered by Coingecko" in CoinGecko.notices
    assert CoinGecko.cache_ttl is not None and CoinGecko.cache_ttl <= 24 * 3600


def test_key_is_optional_and_limits_per_mode():
    assert _adapter({}).missing_credentials() == []
    assert _adapter({}).limiter.calls == 5
    assert _adapter().limiter.calls == 100


# ---------------------------------------------------------- id resolution


def test_symbol_picks_best_ranked_coin_with_exactly_that_symbol():
    resolved = _resolved()
    assert resolved["match"]["id"] == "bitcoin"
    # WBTC does not count; the fork (rank 900) and the unranked "btc" do.
    assert resolved["others"] == 2


def test_unranked_coins_come_last():
    body = fixture("coingecko/search_btc.json")
    body["coins"] = [c for c in body["coins"] if c["id"] != "bitcoin"]
    body["coins"].reverse()  # the unranked one first
    assert choose_coin("CoinGecko", body, "BTC")["match"]["id"] == "example-btc-fork"


def test_unknown_symbol_is_not_covered():
    with pytest.raises(NotCovered, match="no coin with the symbol NOPE"):
        choose_coin("CoinGecko", fixture("coingecko/search_btc.json"), "NOPE")


# ------------------------------------------------------------ crypto_quote


def test_quote_maps_fields_and_marks_not_storable():
    raw = {**_resolved(), "price": fixture("coingecko/simple_price_bitcoin_eur.json")}
    res = _adapter().crypto_quote_transform(raw, CryptoQuoteRequest(coin="btc", vs_currency="eur"))
    q = res.data
    assert (q.coin, q.vs_currency, q.provider_symbol) == ("BTC", "EUR", "bitcoin")
    assert q.price == pytest.approx(40000.0)
    assert q.change_24h_pct == pytest.approx(-2.5)
    assert q.volume_24h == pytest.approx(30000000000.0)
    assert q.market_cap == pytest.approx(800000000000.0)
    assert q.time == datetime(2026, 1, 15, 10, 0, 1, tzinfo=UTC)
    assert q.extras == {"coingecko_name": "Bitcoin", "coingecko_market_cap_rank": 1}
    [w] = res.warnings
    assert w.code == "assumption"
    assert w.message.startswith("2 other coin(s)")
    assert "Bitcoin (CoinGecko id bitcoin, market cap rank 1)" in w.message
    assert res.extras == {
        "coingecko_keyless": False,
        "storage_allowed": False,
        "scheduled_polling_allowed": True,
    }


def test_quote_without_price_in_that_currency_is_not_covered():
    raw = {**_resolved(), "price": {"bitcoin": {}}}
    with pytest.raises(NotCovered, match="no price for BTC in XXQ"):
        _adapter().crypto_quote_transform(raw, CryptoQuoteRequest(coin="BTC", vs_currency="XXQ"))


@pytest.mark.anyio
@respx.mock
async def test_fetch_with_demo_key_sends_header_and_ids():
    search = respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/search_btc.json"))
    )
    price = respx.get(PRICE).mock(
        side_effect=[
            httpx.Response(200, json=fixture("coingecko/simple_price_bitcoin_eur.json")),
            httpx.Response(200, json={"bitcoin": {"usd": 43000.0}}),
        ]
    )
    a = _adapter()
    res = await a.run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert res.data.price == pytest.approx(40000.0)
    assert search.calls.last.request.url.params["query"] == "BTC"
    sent = price.calls.last.request
    assert sent.headers["x-cg-demo-api-key"] == "test-demo-key"
    assert sent.url.params["ids"] == "bitcoin"
    assert sent.url.params["vs_currencies"] == "eur"
    for flag in (
        "include_market_cap",
        "include_24hr_vol",
        "include_24hr_change",
        "include_last_updated_at",
    ):
        assert sent.url.params[flag] == "true"
    # The coin id is reused: a second quote in another currency needs no search.
    usd = await a.run("crypto_quote", CryptoQuoteRequest(coin="BTC", vs_currency="usd"))
    assert usd.data.price == pytest.approx(43000.0)
    assert price.calls.last.request.url.params["vs_currencies"] == "usd"
    assert search.call_count == 1
    assert price.call_count == 2


@pytest.mark.anyio
@respx.mock
async def test_keyless_sends_no_key_and_forbids_polling():
    respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/search_btc.json"))
    )
    price = respx.get(PRICE).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/simple_price_bitcoin_eur.json"))
    )
    res = await _adapter({}).run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert "x-cg-demo-api-key" not in price.calls.last.request.headers
    assert res.extras == {
        "coingecko_keyless": True,
        "storage_allowed": False,
        "scheduled_polling_allowed": False,
    }


@pytest.mark.anyio
@respx.mock
async def test_router_passes_the_attribution_on():
    respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/search_btc.json"))
    )
    respx.get(PRICE).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/simple_price_bitcoin_eur.json"))
    )
    async with httpx.AsyncClient() as client:
        app = build({"SERVICES": "coingecko"}, client)
        out = await app.crypto_quote(CryptoQuoteRequest(coin="BTC"))
    assert out["provider"] == "coingecko"
    assert "Powered by Coingecko" in out["metadata"]["notices"]
    assert out["metadata"]["extras"]["storage_allowed"] is False


# ---------------------------------------------------------- crypto_history


def test_history_params_daily_only_and_capped_at_365_days(today):
    a = _adapter()
    req = CryptoHistoryRequest(coin="btc", vs_currency="EUR", start=date(2026, 1, 10))
    assert a.crypto_history_params(req) == {"symbol": "BTC", "vs": "eur", "days": 11}
    old = CryptoHistoryRequest(coin="BTC", start=date(2020, 1, 1))
    assert a.crypto_history_params(old)["days"] == 365
    assert a.crypto_history_params(CryptoHistoryRequest(coin="BTC"))["days"] == 365
    with pytest.raises(NotCovered, match="only daily bars"):
        a.crypto_history_params(CryptoHistoryRequest(coin="BTC", interval="1h"))


def test_history_daily_close_bars_with_volume(today):
    raw = {**_resolved(), "chart": fixture("coingecko/market_chart_bitcoin_eur_daily.json")}
    req = CryptoHistoryRequest(coin="BTC", vs_currency="EUR")
    res = _adapter().crypto_history_transform(raw, req)
    bars = res.data.bars
    assert [b.time.date() for b in bars] == [
        date(2026, 1, 10),
        date(2026, 1, 11),
        date(2026, 1, 13),
        date(2026, 1, 14),
        date(2026, 1, 15),
    ]
    first = bars[0]
    assert first.time == datetime(2026, 1, 10, tzinfo=UTC)
    assert first.close == pytest.approx(40000.0)
    assert first.volume == pytest.approx(20000000000.0)
    assert (first.open, first.high, first.low) == (None, None, None)
    assert res.data.provider_symbol == "bitcoin"
    assert {w.code for w in res.warnings} == {"assumption", "row_dropped"}
    dropped = next(w for w in res.warnings if w.code == "row_dropped")
    assert dropped.message.startswith("1 malformed")
    assert res.extras["storage_allowed"] is False


def test_history_filters_to_start_and_end(today):
    raw = {**_resolved(), "chart": fixture("coingecko/market_chart_bitcoin_eur_daily.json")}
    req = CryptoHistoryRequest(coin="BTC", start=date(2026, 1, 11), end=date(2026, 1, 14))
    res = _adapter().crypto_history_transform(raw, req)
    assert [b.time.day for b in res.data.bars] == [11, 13, 14]
    assert "history_limit" not in {w.code for w in res.warnings}


def test_history_older_than_365_days_warns(today):
    today(date(2027, 1, 20))
    raw = {**_resolved(), "chart": fixture("coingecko/market_chart_bitcoin_eur_daily.json")}
    req = CryptoHistoryRequest(coin="BTC", start=date(2026, 1, 1))
    res = _adapter().crypto_history_transform(raw, req)
    [w] = [w for w in res.warnings if w.code == "history_limit"]
    assert "starts on 2026-01-21, not 2026-01-01" in w.message


@pytest.mark.anyio
@respx.mock
async def test_history_fetch_asks_for_daily_interval(today):
    respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/search_btc.json"))
    )
    chart = respx.get(BITCOIN_CHART).mock(
        return_value=httpx.Response(
            200, json=fixture("coingecko/market_chart_bitcoin_eur_daily.json")
        )
    )
    req = CryptoHistoryRequest(coin="BTC", start=date(2026, 1, 10))
    res = await _adapter().run("crypto_history", req)
    assert len(res.data.bars) == 5
    params = chart.calls.last.request.url.params
    assert (params["vs_currency"], params["days"], params["interval"]) == ("eur", "11", "daily")
    assert chart.calls.last.request.headers["x-cg-demo-api-key"] == "test-demo-key"


# ------------------------------------------------------------------ errors


@pytest.mark.anyio
@respx.mock
async def test_rate_limit_is_quota_without_provider_text():
    respx.get(SEARCH).mock(
        return_value=httpx.Response(429, json=fixture("coingecko/rate_limited.json"))
    )
    with pytest.raises(QuotaExceeded, match="Demo key raises the limit") as exc:
        await _adapter({}).run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert PROVIDER_TEXT not in str(exc.value)


@pytest.mark.anyio
@respx.mock
async def test_rate_limit_without_json_body_is_quota():
    respx.get(SEARCH).mock(return_value=httpx.Response(429, text="<html>busy</html>"))
    with pytest.raises(QuotaExceeded):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("status", "body", "error", "match"),
    [
        (401, "coingecko/wrong_key.json", AdapterError, "API key was refused"),
        (403, "coingecko/plan_restricted.json", AdapterError, "not included in the plan"),
        (404, None, NotCovered, "no data for this coin"),
        (500, None, AdapterError, "HTTP 500"),
    ],
)
async def test_error_answers_are_mapped_without_provider_text(status, body, error, match):
    respx.get(SEARCH).mock(
        return_value=httpx.Response(200, json=fixture("coingecko/search_btc.json"))
    )
    respx.get(PRICE).mock(
        return_value=httpx.Response(status, json=fixture(body) if body else {"error": "x"})
    )
    with pytest.raises(error, match=match) as exc:
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert PROVIDER_TEXT not in str(exc.value)
    if error is AdapterError:
        assert not isinstance(exc.value, NotCovered | QuotaExceeded)
