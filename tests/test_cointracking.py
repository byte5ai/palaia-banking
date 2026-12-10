"""CoinTracking.

The error answers were recorded live on 2026-12-10. The success answers are
the examples from CoinTracking's API documentation as JSON; the balance example
carries numbers as strings and the gains example as numbers, so both forms are
covered (a real account's answer was not available).
"""

from __future__ import annotations

import hashlib
import hmac
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import AdapterError, QuotaExceeded
from palaia_finance.adapters.cointracking import URL, CoinTracking, _raise_errors
from palaia_finance.models import CryptoPortfolioRequest

ENV = {"COINTRACKING_API_KEY": "k123", "COINTRACKING_API_SECRET": "s456"}


def _adapter(env=ENV):
    return CoinTracking(env, httpx.AsyncClient())


def test_balances():
    res = _adapter().crypto_portfolio_transform(
        fixture("cointracking/getbalance_docs_example.json"), CryptoPortfolioRequest()
    )
    p = res.data
    assert (p.view, p.value_currency, p.total_value) == ("balances", "EUR", 120114.45)
    assert p.extras["cointracking_profit"] == 107132.08
    btc = p.holdings[0]
    assert (btc.coin, btc.amount, btc.value, btc.value_currency) == (
        "BTC",
        1.18522859,
        3625.69722281,
        "EUR",
    )
    assert btc.extras["cointracking_price"] == 3059.07
    assert btc.extras["cointracking_change_24h_pct"] == -0.61
    assert res.warnings == []


def test_gains():
    res = _adapter().crypto_portfolio_transform(
        fixture("cointracking/getgains_docs_example.json"), CryptoPortfolioRequest(view="gains")
    )
    p = res.data
    assert p.view == "gains"
    assert p.total_value == pytest.approx(5892.36 + 712849.45)
    assert p.extras["cointracking_total_unrealized"] == pytest.approx(1810.81 + 691867.78)
    eth = p.holdings[1]
    assert (eth.coin, eth.amount, eth.value) == ("ETH", 215.44959198, 712849.45)
    assert eth.extras["cointracking_cost"] == 20981.67
    assert eth.extras["cointracking_realized"] == 178638.97


def test_malformed_row_is_dropped_with_warning():
    raw = fixture("cointracking/getbalance_docs_example.json")
    raw["details"]["XXX"] = {"coin": "XXX", "amount": "n/a"}
    res = _adapter().crypto_portfolio_transform(raw, CryptoPortfolioRequest())
    assert [h.coin for h in res.data.holdings] == ["BTC", "ETC"]
    assert res.warnings[0].code == "row_dropped"


def test_errors_from_the_live_api():
    with pytest.raises(AdapterError, match="Sign is not correct.*add-on's settings"):
        _raise_errors("CoinTracking", fixture("cointracking/sign_incorrect.json"))
    with pytest.raises(AdapterError, match="API Key not set"):
        _raise_errors("CoinTracking", fixture("cointracking/no_key.json"))


def test_both_credentials_are_required():
    missing = [c.env for c in _adapter({"COINTRACKING_API_KEY": "k"}).missing_credentials()]
    assert missing == ["COINTRACKING_API_SECRET"]


@pytest.mark.anyio
@respx.mock
async def test_request_is_signed_over_the_exact_body_and_cached():
    route = respx.post(URL).mock(
        return_value=httpx.Response(200, json=fixture("cointracking/getgains_docs_example.json"))
    )
    a = _adapter()
    res = await a.run("crypto_portfolio", CryptoPortfolioRequest(view="gains"))
    assert res.data.holdings[0].coin == "BTC"
    sent = route.calls.last.request
    body = sent.content.decode()
    form = parse_qs(body)
    assert form["method"] == ["getGains"]
    assert int(form["nonce"][0]) > 0
    assert sent.headers["Key"] == "k123"
    expected = hmac.new(b"s456", body.encode(), hashlib.sha512).hexdigest()
    assert sent.headers["Sign"] == expected
    await a.run("crypto_portfolio", CryptoPortfolioRequest(view="gains"))
    assert route.call_count == 1  # second answer from the cache


def test_nonce_strictly_increases():
    a = _adapter()
    first, second = a._nonce(), a._nonce()
    assert second > first


@pytest.mark.anyio
@respx.mock
async def test_twenty_calls_per_hour_then_quota():
    respx.post(URL).mock(
        return_value=httpx.Response(200, json=fixture("cointracking/getbalance_docs_example.json"))
    )
    a = CoinTracking(ENV, httpx.AsyncClient(), cache=None)
    a.cache = None
    for _ in range(20):
        await a.run("crypto_portfolio", CryptoPortfolioRequest())
    with pytest.raises(QuotaExceeded, match="20 calls per"):
        await a.run("crypto_portfolio", CryptoPortfolioRequest())
