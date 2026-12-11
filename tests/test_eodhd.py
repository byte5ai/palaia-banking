"""EODHD, against made-up responses in the documented shape (quote, daily,
weekly and intraday history, search; see tests/fixtures/README.md)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture, fixture_text

from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.adapters.eodhd import BASE, MIC_TO_CODE, Eodhd
from palaia_finance.models import HistoryRequest, InstrumentRef, QuoteRequest, SearchRequest

KEY = {"EODHD_API_KEY": "test-key"}


def _adapter():
    return Eodhd(dict(KEY), httpx.AsyncClient())


def test_mic_mapping_from_the_exchange_list():
    assert MIC_TO_CODE["XETR"] == "XETRA"
    assert MIC_TO_CODE["XFRA"] == "F"
    assert MIC_TO_CODE["XSTU"] == "STU"
    assert MIC_TO_CODE["XNYS"] == MIC_TO_CODE["XNAS"] == "US"
    assert MIC_TO_CODE["XLON"] == "LSE"


def test_quote_from_realtime():
    resolved = {"ticker": "AAPL.US", "code": "US", "symbol": "AAPL"}
    res = _adapter().quote_transform(
        {"resolved": resolved, "body": fixture("eodhd/realtime_aapl.json")},
        QuoteRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS")),
    )
    q = res.data
    assert (q.price.value, q.price.currency, q.price.unit) == (100.0, "USD", "USD")
    assert q.previous_close == 101.0 and q.volume == 1000000
    assert q.time == datetime.fromtimestamp(1796850000, UTC)
    assert q.delay_minutes == 15 and q.instrument.provider_symbol == "AAPL.US"
    assert q.extras["eodhd_change_pct"] == -0.9901


LONDON_BODY = {"code": "EXMP.LSE", "timestamp": 1796850000, "close": 600.0, "previousClose": 590.0}


@pytest.mark.parametrize(
    ("reported", "unit", "major"),
    [
        ("GBP", "GBX", 6.0),  # a pound listing EODHD reports as GBP is in pence
        ("GBX", "GBX", 6.0),
        ("USD", "USD", 600.0),  # a dollar line in London stays in dollars
        ("EUR", "EUR", 600.0),
    ],
)
def test_london_unit_follows_the_listing_currency(reported, unit, major):
    resolved = {
        "ticker": "EXMP.LSE",
        "code": "LSE",
        "symbol": "EXMP",
        "search_row": {"Currency": reported, "Code": "EXMP", "Exchange": "LSE"},
    }
    req = InstrumentRef(symbol="EXMP", exchange="XLON")
    q = (
        _adapter()
        .quote_transform({"resolved": resolved, "body": LONDON_BODY}, QuoteRequest(instrument=req))
        .data
    )
    currency = "GBP" if unit == "GBX" else unit
    assert (q.price.currency, q.price.unit) == (currency, unit)
    assert q.price.in_major() == pytest.approx(major)
    h = (
        _adapter()
        .history_transform(
            {"resolved": resolved, "body": fixture("eodhd/eod_aapl_d.json")},
            HistoryRequest(instrument=req),
        )
        .data
    )
    assert (h.currency, h.unit) == (currency, unit)
    row = dict(resolved["search_row"], Name="Example", Type="ETF")
    listing = _adapter().search_instrument_transform([row], SearchRequest(query="EXMP"))
    found = listing.data.instruments[0]
    assert (found.currency, found.extras["eodhd_price_unit"]) == (currency, unit)


def test_london_without_a_known_currency_is_not_covered():
    resolved = {"ticker": "EXMP.LSE", "code": "LSE", "symbol": "EXMP"}
    with pytest.raises(NotCovered, match="currency of the LSE listing unknown"):
        _adapter().quote_transform(
            {"resolved": resolved, "body": LONDON_BODY},
            QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON")),
        )


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize("ref", [{"symbol": "EXMP", "exchange": "XLON"}, {"symbol": "EXMP.LSE"}])
async def test_london_symbol_asks_the_search_for_its_currency(ref):
    search = respx.get(f"{BASE}/search/EXMP").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"Code": "EXMPX", "Exchange": "LSE", "Currency": "GBX"},
                {"Code": "EXMP", "Exchange": "LSE", "Currency": "USD", "Name": "Example ETF"},
            ],
        )
    )
    respx.get(f"{BASE}/real-time/EXMP.LSE").mock(return_value=httpx.Response(200, json=LONDON_BODY))
    res = await _adapter().run("quote", QuoteRequest(instrument=InstrumentRef(**ref)))
    assert (res.data.price.currency, res.data.price.unit, res.data.price.value) == (
        "USD",
        "USD",
        600.0,
    )
    assert search.calls[0].request.url.params["exchange"] == "LSE"


@pytest.mark.anyio
@respx.mock
async def test_london_symbol_the_search_does_not_know():
    respx.get(f"{BASE}/search/EXMP").mock(return_value=httpx.Response(200, json=[]))
    rt = respx.get(f"{BASE}/real-time/EXMP.LSE").mock(
        return_value=httpx.Response(200, json=LONDON_BODY)
    )
    with pytest.raises(NotCovered, match="currency of EXMP.LSE unknown"):
        await _adapter().run(
            "quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON"))
        )
    assert not rt.called


def test_daily_and_weekly_history():
    resolved = {"ticker": "AAPL.US", "code": "US", "symbol": "AAPL"}
    req = HistoryRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS"))
    res = _adapter().history_transform(
        {"resolved": resolved, "body": fixture("eodhd/eod_aapl_d.json")}, req
    )
    first = res.data.bars[0]
    assert first.time == datetime(2026, 11, 2, tzinfo=UTC)
    assert (first.close, first.adjusted_close) == (99.71, 99.6103)
    assert res.data.currency == "USD"
    week = _adapter().history_transform(
        {"resolved": resolved, "body": fixture("eodhd/eod_aapl_w.json")},
        HistoryRequest(instrument=req.instrument, interval="1w"),
    )
    assert week.data.interval == "1w" and len(week.data.bars) > 20


def test_intraday_history_uses_timestamps():
    resolved = {"ticker": "AAPL.US", "code": "US", "symbol": "AAPL"}
    req = HistoryRequest(instrument=InstrumentRef(symbol="AAPL"), interval="1h")
    res = _adapter().history_transform(
        {"resolved": resolved, "body": fixture("eodhd/intraday_aapl_1h.json")}, req
    )
    assert res.data.bars[0].time == datetime(2025, 12, 5, 14, 30, tzinfo=UTC)


def test_search_listings():
    res = _adapter().search_instrument_transform(
        fixture("eodhd/search_apple.json"), SearchRequest(query="apple")
    )
    us, ba = res.data.instruments
    # "US" stands for several MICs at EODHD, so the listing keeps no single MIC.
    assert (us.symbol, us.exchange, us.currency, us.isin, us.type) == (
        "AAPL",
        None,
        "USD",
        "US0378331005",
        "stock",
    )
    assert us.provider_symbol == "AAPL.US"
    assert us.extras["eodhd_primary_listing"] is True
    assert ba.exchange is None and ba.currency == "ARS"


@pytest.mark.anyio
@respx.mock
async def test_isin_resolves_to_primary_listing_then_quotes():
    search = respx.get(f"{BASE}/search/US0378331005").mock(
        return_value=httpx.Response(200, json=fixture("eodhd/search_apple.json"))
    )
    rt = respx.get(f"{BASE}/real-time/AAPL.US").mock(
        return_value=httpx.Response(200, json=fixture("eodhd/realtime_aapl.json"))
    )
    res = await _adapter().run("quote", QuoteRequest(instrument=InstrumentRef(isin="US0378331005")))
    assert res.data.instrument.isin == "US0378331005"
    assert res.data.instrument.name == "Apple Inc."
    assert search.calls[0].request.url.params["api_token"] == "test-key"
    assert rt.called and res.warnings == []


@pytest.mark.anyio
@respx.mock
async def test_isin_on_an_exchange_without_listing():
    respx.get(f"{BASE}/search/US0378331005").mock(
        return_value=httpx.Response(200, json=fixture("eodhd/search_apple.json"))
    )
    with pytest.raises(NotCovered, match="no listing of US0378331005 on XETR"):
        await _adapter().run(
            "quote", QuoteRequest(instrument=InstrumentRef(isin="US0378331005", exchange="XETR"))
        )


@pytest.mark.anyio
@respx.mock
async def test_symbol_without_exchange_assumes_us_and_says_so():
    respx.get(f"{BASE}/real-time/AAPL.US").mock(
        return_value=httpx.Response(200, json=fixture("eodhd/realtime_aapl.json"))
    )
    res = await _adapter().run("quote", QuoteRequest(instrument=InstrumentRef(symbol="AAPL")))
    assert res.warnings[0].code == "assumption"


@pytest.mark.anyio
@respx.mock
async def test_symbol_with_eodhd_suffix():
    route = respx.get(f"{BASE}/eod/SAP.XETRA").mock(
        return_value=httpx.Response(200, json=fixture("eodhd/eod_aapl_d.json"))
    )
    res = await _adapter().run(
        "history",
        HistoryRequest(instrument=InstrumentRef(symbol="SAP.XETRA"), start=date(2026, 11, 2)),
    )
    assert res.data.currency == "EUR" and res.warnings == []
    assert res.data.instrument.exchange == "XETR"
    assert route.calls[0].request.url.params["from"] == "2026-11-02"


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("status", "exc", "match"),
    [
        (401, AdapterError, "key was refused"),
        (402, QuotaExceeded, "daily API calls are used up"),
        (403, AdapterError, "plan does not include"),
        (404, NotCovered, "unknown ticker"),
        (429, QuotaExceeded, "Retry in 7 s"),
    ],
)
async def test_status_codes(status, exc, match):
    respx.get(f"{BASE}/real-time/SAP.XETRA").mock(
        return_value=httpx.Response(
            status, text=fixture_text("eodhd/forbidden.txt"), headers={"retry-after": "7"}
        )
    )
    with pytest.raises(exc, match=match):
        await _adapter().run(
            "quote", QuoteRequest(instrument=InstrumentRef(symbol="SAP", exchange="XETR"))
        )


def test_unknown_exchange_is_not_covered():
    import asyncio

    with pytest.raises(NotCovered, match="no exchange XXXX"):
        asyncio.run(_adapter()._resolve(InstrumentRef(symbol="X", exchange="XXXX")))
