"""Twelve Data, against made-up responses in the documented shape (search,
quote, daily history, error answers; see tests/fixtures/README.md)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.adapters.twelvedata import BASE, TwelveData
from palaia_finance.models import HistoryRequest, InstrumentRef, QuoteRequest, SearchRequest
from palaia_finance.router import Router

KEY = {"TWELVEDATA_API_KEY": "test-key"}
XETR = InstrumentRef(symbol="EXA", exchange="XETR")


def _adapter():
    return TwelveData(dict(KEY), httpx.AsyncClient())


def _error(code: int) -> dict:
    return {**fixture("twelvedata/error.json"), "code": code}


# --------------------------------------------------------------------- search


def test_search_maps_listings_units_and_types():
    res = _adapter().search_instrument_transform(
        fixture("twelvedata/symbol_search_exa.json"), SearchRequest(query="example")
    )
    xetr, lon, etf, adr = res.data.instruments
    assert (xetr.symbol, xetr.name, xetr.exchange, xetr.currency, xetr.type) == (
        "EXA",
        "Example AG",
        "XETR",
        "EUR",
        "stock",
    )
    # "GBp" is pence, "GBP" pounds; Twelve Data's notation is taken as given.
    assert (lon.exchange, lon.currency, lon.extras["twelvedata_price_unit"]) == (
        "XLON",
        "GBP",
        "GBX",
    )
    assert (etf.type, etf.currency, etf.extras["twelvedata_price_unit"]) == ("etf", "GBP", "GBP")
    assert (adr.type, adr.exchange, adr.currency) == ("stock", "XNYS", "USD")
    # The bond fund row has no currency: left out and reported.
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_search_filters_by_type():
    res = _adapter().search_instrument_transform(
        fixture("twelvedata/symbol_search_exa.json"), SearchRequest(query="example", type="etf")
    )
    assert [i.symbol for i in res.data.instruments] == ["EXAE"]


def test_search_asks_for_more_rows_when_filtering_by_type():
    adapter = _adapter()
    assert adapter.search_instrument_params(SearchRequest(query="x", limit=5)) == {
        "symbol": "x",
        "outputsize": 5,
    }
    filtered = adapter.search_instrument_params(SearchRequest(query="x", limit=5, type="etf"))
    assert filtered["outputsize"] == 20


def test_empty_search_is_not_covered():
    with pytest.raises(NotCovered, match="nothing found"):
        _adapter().search_instrument_transform(
            {"data": [], "status": "ok"}, SearchRequest(query="nothing")
        )


# ---------------------------------------------------------------------- quote


def test_quote_from_closed_market():
    res = _adapter().quote_transform(
        fixture("twelvedata/quote_exa_xetr.json"), QuoteRequest(instrument=XETR)
    )
    q = res.data
    assert (q.price.value, q.price.currency, q.price.unit) == (101.0, "EUR", "EUR")
    assert (q.previous_close, q.open, q.high, q.low, q.volume) == (
        100.0,
        100.0,
        102.5,
        99.5,
        250000.0,
    )
    # The last minute candle, not the opening of the daily bar.
    assert q.time == datetime(2026, 12, 10, 16, 30, tzinfo=UTC)
    assert q.kind == "close"
    assert (q.instrument.exchange, q.instrument.name) == ("XETR", "Example AG")
    assert q.extras["twelvedata_change_pct"] == 1.0
    assert res.warnings == []


def test_london_quote_in_pence():
    q = (
        _adapter()
        .quote_transform(
            fixture("twelvedata/quote_exa_xlon.json"),
            QuoteRequest(instrument=InstrumentRef(symbol="EXA", exchange="XLON")),
        )
        .data
    )
    assert (q.price.currency, q.price.unit, q.kind) == ("GBP", "GBX", "last")
    assert q.price.in_major() == pytest.approx(4.552)
    pounds = {**fixture("twelvedata/quote_exa_xlon.json"), "currency": "GBP"}
    q2 = (
        _adapter()
        .quote_transform(
            pounds, QuoteRequest(instrument=InstrumentRef(symbol="EXA", exchange="XLON"))
        )
        .data
    )
    assert (q2.price.currency, q2.price.unit) == ("GBP", "GBP")


def test_quote_for_another_exchange_is_refused():
    with pytest.raises(NotCovered, match="answered for XLON instead of XETR"):
        _adapter().quote_transform(
            fixture("twelvedata/quote_exa_xlon.json"), QuoteRequest(instrument=XETR)
        )


def test_quote_without_exchange_names_the_chosen_listing():
    res = _adapter().quote_transform(
        fixture("twelvedata/quote_exa_xetr.json"),
        QuoteRequest(instrument=InstrumentRef(symbol="EXA")),
    )
    assert res.warnings[0].code == "assumption"
    assert "XETR" in res.warnings[0].message


def test_quote_params_by_isin_and_mic():
    params = _adapter().quote_params(
        QuoteRequest(instrument=InstrumentRef(isin="DE000EXA0001", symbol="EXA", exchange="XETR"))
    )
    assert params == {"isin": "DE000EXA0001", "mic_code": "XETR", "interval": "1day"}


# -------------------------------------------------------------------- history


def test_daily_history():
    req = HistoryRequest(instrument=XETR, start=date(2026, 12, 7), end=date(2026, 12, 10))
    res = _adapter().history_transform(fixture("twelvedata/time_series_exa_xetr.json"), req)
    h = res.data
    # 12-09 has no close (dropped and reported); 12-11 lies after the end.
    assert [b.time.date() for b in h.bars] == [
        date(2026, 12, 7),
        date(2026, 12, 8),
        date(2026, 12, 10),
    ]
    assert h.bars[0].time == datetime(2026, 12, 7, tzinfo=UTC)
    assert (h.bars[-1].open, h.bars[-1].close, h.bars[-1].volume) == (100.0, 101.0, 250000.0)
    assert (h.currency, h.unit, h.interval) == ("EUR", "EUR", "1d")
    assert (h.instrument.exchange, h.instrument.type) == ("XETR", "stock")
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_history_params_include_the_end_day():
    params = _adapter().history_params(
        HistoryRequest(instrument=XETR, start=date(2026, 12, 7), end=date(2026, 12, 10))
    )
    assert params == {
        "symbol": "EXA",
        "mic_code": "XETR",
        "interval": "1day",
        "order": "asc",
        "adjust": "splits",
        "outputsize": 5000,
        "start_date": "2026-12-07",
        "end_date": "2026-12-11",
    }


def test_only_daily_history():
    with pytest.raises(NotCovered, match="daily bars only"):
        _adapter().history_params(HistoryRequest(instrument=XETR, interval="1w"))


# ------------------------------------------------------------ fetch and errors


@pytest.mark.anyio
@respx.mock
async def test_key_goes_in_the_header_not_the_url():
    route = respx.get(f"{BASE}/quote").mock(
        return_value=httpx.Response(200, json=fixture("twelvedata/quote_exa_xetr.json"))
    )
    await _adapter().run("quote", QuoteRequest(instrument=XETR))
    sent = route.calls[0].request
    assert sent.headers["authorization"] == "apikey test-key"
    assert "test-key" not in str(sent.url)
    assert sent.url.params["mic_code"] == "XETR"


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("code", "exc", "match"),
    [
        (400, AdapterError, "refused as invalid"),
        (401, AdapterError, "key was refused"),
        (403, AdapterError, "plan does not include"),
        (404, NotCovered, "no data for EXA on XETR"),
        (429, QuotaExceeded, "API credits are used up"),
        (500, AdapterError, "error 500"),
    ],
)
@pytest.mark.parametrize("http_status", [200, "same"])
async def test_error_answers(code, exc, match, http_status):
    status = code if http_status == "same" else 200
    respx.get(f"{BASE}/quote").mock(return_value=httpx.Response(status, json=_error(code)))
    with pytest.raises(exc, match=match) as raised:
        await _adapter().run("quote", QuoteRequest(instrument=XETR))
    assert "Made-up provider text" not in str(raised.value)


@pytest.mark.anyio
@respx.mock
async def test_http_429_without_json_is_quota():
    respx.get(f"{BASE}/quote").mock(return_value=httpx.Response(429, text="slow down"))
    with pytest.raises(QuotaExceeded):
        await _adapter().run("quote", QuoteRequest(instrument=XETR))


@pytest.mark.anyio
@respx.mock
async def test_error_answers_are_not_cached():
    route = respx.get(f"{BASE}/quote").mock(
        side_effect=[
            httpx.Response(200, json=_error(429)),
            httpx.Response(200, json=fixture("twelvedata/quote_exa_xetr.json")),
        ]
    )
    adapter = _adapter()
    with pytest.raises(QuotaExceeded):
        await adapter.run("quote", QuoteRequest(instrument=XETR))
    res = await adapter.run("quote", QuoteRequest(instrument=XETR))
    assert res.data.price.value == 101.0 and route.call_count == 2
    # A good answer is reused for a minute.
    await adapter.run("quote", QuoteRequest(instrument=XETR))
    assert route.call_count == 2


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("path", "tool", "request_", "body"),
    [
        (
            "symbol_search",
            "search_instrument",
            SearchRequest(query="example"),
            "symbol_search_exa.json",
        ),
        ("quote", "quote", QuoteRequest(instrument=XETR), "quote_exa_xetr.json"),
        ("time_series", "history", HistoryRequest(instrument=XETR), "time_series_exa_xetr.json"),
    ],
)
async def test_every_result_is_marked_not_storable(path, tool, request_, body):
    respx.get(f"{BASE}/{path}").mock(
        return_value=httpx.Response(200, json=fixture(f"twelvedata/{body}"))
    )
    envelope = await Router([_adapter()]).run(tool, request_, what="test")
    assert envelope.provider == "twelvedata"
    assert envelope.metadata.extras["storage_allowed"] is False
    assert "may not be stored" in envelope.metadata.notices[0]
