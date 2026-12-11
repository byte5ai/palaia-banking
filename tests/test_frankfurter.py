"""Frankfurter (ECB reference rates), against recorded responses."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import NotCovered
from palaia_finance.adapters.frankfurter import URL, Frankfurter
from palaia_finance.models import FxRequest


def _adapter():
    return Frankfurter({}, httpx.AsyncClient())


def test_params_ask_only_the_ecb():
    req = FxRequest(amount=2, from_currency="eur", to_currency="usd", on_date=date(2026, 11, 27))
    assert _adapter().fx_convert_params(req) == {
        "providers": "ecb",
        "base": "EUR",
        "quotes": "USD",
        "date": "2026-11-27",
    }


def test_only_the_requested_pair_counts():
    raw = [
        {"date": "2026-12-09", "base": "EUR", "quote": "GBP", "rate": 0.83},
        {"date": "2026-12-09", "base": "EUR", "quote": "USD", "rate": 1.088},
        {"date": "2026-12-09", "base": "USD", "quote": "EUR", "rate": 0.919},
    ]
    req = FxRequest(amount=100, from_currency="EUR", to_currency="USD")
    res = _adapter().fx_convert_transform(raw, req)
    assert res.data.rate == 1.088 and res.data.result == pytest.approx(108.8)


def test_transform_cross_rate_on_a_date():
    req = FxRequest(from_currency="USD", to_currency="GBP", on_date=date(2026, 11, 27))
    res = _adapter().fx_convert_transform(fixture("frankfurter/date_usd_gbp.json"), req)
    assert res.data.rate == 0.76211 and res.warnings == []


def test_weekend_date_falls_back_with_a_warning():
    req = FxRequest(from_currency="EUR", to_currency="USD", on_date=date(2026, 12, 6))
    res = _adapter().fx_convert_transform(fixture("frankfurter/weekend.json"), req)
    assert res.data.rate_date == date(2026, 12, 4)
    assert res.warnings[0].code == "rate_date"
    assert "2026-12-04" in res.warnings[0].message


def test_currency_the_ecb_does_not_publish():
    req = FxRequest(from_currency="EUR", to_currency="AED")
    with pytest.raises(NotCovered, match="no rate for EUR/AED"):
        _adapter().fx_convert_transform(fixture("frankfurter/not_ecb.json"), req)


@pytest.mark.anyio
@respx.mock
async def test_fetch_unknown_currency_is_not_covered():
    respx.get(URL).mock(
        return_value=httpx.Response(422, json=fixture("frankfurter/unknown_quote.json"))
    )
    req = FxRequest(from_currency="EUR", to_currency="XYZ")
    with pytest.raises(NotCovered, match="invalid currency: XYZ"):
        await _adapter().run("fx_convert", req)


@pytest.mark.anyio
@respx.mock
async def test_run_end_to_end_and_cache():
    route = respx.get(URL).mock(
        return_value=httpx.Response(200, json=fixture("frankfurter/latest_eur_usd.json"))
    )
    adapter = _adapter()
    req = FxRequest(amount=10, from_currency="EUR", to_currency="USD")
    first = await adapter.run("fx_convert", req)
    second = await adapter.run("fx_convert", req)
    assert first.data.result == pytest.approx(10.88) and second.data == first.data
    assert first.data.rate_date == date(2026, 12, 9) and first.warnings == []
    assert route.call_count == 1
    assert route.calls[0].request.url.params["providers"] == "ecb"


@pytest.mark.anyio
async def test_same_currency_needs_no_call():
    res = await _adapter().run(
        "fx_convert", FxRequest(amount=5, from_currency="EUR", to_currency="EUR")
    )
    assert res.data.rate == 1.0 and res.data.result == 5
