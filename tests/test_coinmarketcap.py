"""CoinMarketCap, against responses recorded on 2026-12-10.

The quote answers come from the keyless public API, which CoinMarketCap
documents as returning the same shape as the keyed API; the bad-key answer
comes from the keyed API. The 429 body follows the documented error table.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.adapters.coinmarketcap import PUBLIC_QUOTES, QUOTES, CoinMarketCap
from palaia_finance.models import CryptoQuoteRequest

ENV = {"COINMARKETCAP_API_KEY": "test-key"}


def _adapter(env=ENV):
    return CoinMarketCap(env, httpx.AsyncClient())


def test_symbol_picks_best_ranked_active_coin_and_says_so():
    req = CryptoQuoteRequest(coin="btc", vs_currency="eur")
    res = _adapter().crypto_quote_transform(fixture("coinmarketcap/v3_quotes_btc_eur.json"), req)
    q = res.data
    assert (q.coin, q.vs_currency, q.provider_symbol) == ("BTC", "EUR", "1")
    assert q.price == pytest.approx(44407.86304501568)
    assert q.change_24h_pct == pytest.approx(-2.740492055599)
    assert q.volume_24h == pytest.approx(35667153695.93923)
    assert q.market_cap == pytest.approx(893482873875.987)
    assert q.time == datetime(2026, 12, 10, 12, 57, 1, tzinfo=UTC)
    assert q.extras["coinmarketcap_name"] == "Bitcoin"
    assert q.extras["coinmarketcap_rank"] == 1
    # 14 coins use BTC; 9 are active with a price, so 8 others were passed over.
    [w] = res.warnings
    assert w.code == "assumption"
    assert w.message.startswith("8 other coin(s)")
    assert "Bitcoin (CoinMarketCap id 1, rank 1)" in w.message


def test_inactive_coins_without_price_are_never_chosen():
    raw = fixture("coinmarketcap/v3_quotes_btc_eur.json")
    raw["data"] = [c for c in raw["data"] if c["id"] in (30938, 31469)]  # inactive, price null
    with pytest.raises(NotCovered, match="no coin with the symbol BTC has a price"):
        _adapter().crypto_quote_transform(raw, CryptoQuoteRequest(coin="BTC"))


def test_single_match_has_no_warning():
    raw = fixture("coinmarketcap/v3_quotes_btc_eur.json")
    raw["data"] = [c for c in raw["data"] if c["id"] == 1]
    res = _adapter().crypto_quote_transform(raw, CryptoQuoteRequest(coin="BTC"))
    assert res.warnings == []


def test_params_and_key_is_optional():
    a = _adapter({})
    assert a.missing_credentials() == []
    assert a.crypto_quote_params(CryptoQuoteRequest(coin="eth", vs_currency="chf")) == {
        "symbol": "ETH",
        "convert": "CHF",
    }


def test_limits_per_mode():
    assert _adapter({}).limiter.calls == 20
    assert _adapter().limiter.calls == 50


@pytest.mark.anyio
@respx.mock
async def test_fetch_sends_key_header():
    route = respx.get(QUOTES).mock(
        return_value=httpx.Response(200, json=fixture("coinmarketcap/v3_quotes_btc_eur.json"))
    )
    res = await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert res.data.provider_symbol == "1"
    sent = route.calls.last.request
    assert sent.headers["X-CMC_PRO_API_KEY"] == "test-key"
    assert sent.url.params["symbol"] == "BTC"
    assert sent.url.params["convert"] == "EUR"
    assert res.extras == {"coinmarketcap_keyless": False, "storage_allowed": True}


@pytest.mark.anyio
@respx.mock
async def test_without_key_uses_the_public_api_and_forbids_storage():
    keyed = respx.get(QUOTES).mock(return_value=httpx.Response(500))
    route = respx.get(PUBLIC_QUOTES).mock(
        return_value=httpx.Response(200, json=fixture("coinmarketcap/v3_quotes_btc_eur.json"))
    )
    res = await _adapter({}).run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
    assert res.data.provider_symbol == "1"
    assert "X-CMC_PRO_API_KEY" not in route.calls.last.request.headers
    assert not keyed.called
    assert res.extras == {"coinmarketcap_keyless": True, "storage_allowed": False}


@pytest.mark.anyio
@respx.mock
async def test_unknown_symbol_is_not_covered():
    respx.get(QUOTES).mock(
        return_value=httpx.Response(200, json=fixture("coinmarketcap/unknown_symbol.json"))
    )
    with pytest.raises(NotCovered, match="NOPECOINXX"):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="NOPECOINXX"))


@pytest.mark.anyio
@respx.mock
async def test_unknown_convert_currency_is_not_covered():
    respx.get(QUOTES).mock(
        return_value=httpx.Response(400, json=fixture("coinmarketcap/bad_convert.json"))
    )
    with pytest.raises(NotCovered, match="no prices in XXQ"):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC", vs_currency="XXQ"))


@pytest.mark.anyio
@respx.mock
async def test_refused_key_names_the_settings():
    respx.get(QUOTES).mock(
        return_value=httpx.Response(401, json=fixture("coinmarketcap/bad_key.json"))
    )
    with pytest.raises(AdapterError, match="API key was refused.*This API Key is invalid"):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))


@pytest.mark.anyio
@respx.mock
async def test_rate_limit_is_quota():
    body = {
        "status": {
            "error_code": 1008,
            "error_message": "You've exceeded your API Key's HTTP request rate limit.",
            "credit_count": 0,
        }
    }
    respx.get(QUOTES).mock(return_value=httpx.Response(429, json=body))
    with pytest.raises(QuotaExceeded, match="rate limit"):
        await _adapter().run("crypto_quote", CryptoQuoteRequest(coin="BTC"))
