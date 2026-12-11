"""CoinTracking.

The two error bodies are the API's short, documented error answers. The
success answers are made up in the documented shape (see
tests/fixtures/README.md); the balance answer carries numbers as strings and
the gains answer as numbers, so both forms are covered.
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
        fixture("cointracking/getbalance.json"), CryptoPortfolioRequest()
    )
    p = res.data
    assert (p.view, p.value_currency, p.total_value) == ("balances", "EUR", 60600.0)
    assert p.extras["cointracking_profit"] == 15000.0
    btc = p.holdings[0]
    assert (btc.coin, btc.amount, btc.value, btc.value_currency) == (
        "BTC",
        1.5,
        60000.0,
        "EUR",
    )
    assert btc.extras["cointracking_price"] == 40000.0
    assert btc.extras["cointracking_change_24h_pct"] == -1.5
    assert res.warnings == []


def test_gains():
    res = _adapter().crypto_portfolio_transform(
        fixture("cointracking/getgains.json"), CryptoPortfolioRequest(view="gains")
    )
    p = res.data
    assert p.view == "gains"
    assert p.total_value == pytest.approx(60000.0 + 20000.0)
    assert p.extras["cointracking_total_unrealized"] == pytest.approx(15000.0 + 5000.0)
    eth = p.holdings[1]
    assert (eth.coin, eth.amount, eth.value) == ("ETH", 10.0, 20000.0)
    assert eth.extras["cointracking_cost"] == 15000.0
    assert eth.extras["cointracking_realized"] == 2500.0


def test_malformed_row_is_dropped_with_warning():
    raw = fixture("cointracking/getbalance.json")
    raw["details"]["XXX"] = {"coin": "XXX", "amount": "n/a"}
    res = _adapter().crypto_portfolio_transform(raw, CryptoPortfolioRequest())
    assert [h.coin for h in res.data.holdings] == ["BTC", "ETC"]
    assert res.warnings[0].code == "row_dropped"


def test_error_answers():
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
        return_value=httpx.Response(200, json=fixture("cointracking/getgains.json"))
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
        return_value=httpx.Response(200, json=fixture("cointracking/getbalance.json"))
    )
    a = CoinTracking(ENV, httpx.AsyncClient(), cache=None)
    a.cache = None
    for _ in range(20):
        await a.run("crypto_portfolio", CryptoPortfolioRequest())
    with pytest.raises(QuotaExceeded, match="20 calls per"):
        await a.run("crypto_portfolio", CryptoPortfolioRequest())
