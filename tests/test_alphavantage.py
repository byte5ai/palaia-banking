"""Alpha Vantage, against made-up responses in the documented shape (search,
quote, daily history and the HTTP-200 error answers; see
tests/fixtures/README.md)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters import ALL_ADAPTERS
from palaia_finance.adapters.alphavantage import BASE, AlphaVantage
from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.models import HistoryRequest, InstrumentRef, QuoteRequest, SearchRequest

KEY = {"ALPHAVANTAGE_API_KEY": "test-key"}


def _adapter():
    return AlphaVantage(dict(KEY), httpx.AsyncClient())


def _resolved(adapter, symbol, exchange=None, reported=None):
    resolved = adapter._resolve(InstrumentRef(symbol=symbol, exchange=exchange))
    if reported is not None:
        resolved["reported_currency"] = reported
    return resolved


def _by_function(**bodies):
    """A respx side effect answering each Alpha Vantage function with its body."""

    def answer(request):
        return httpx.Response(200, json=bodies[request.url.params["function"]])

    return answer


def test_registered_and_needs_a_key():
    assert ALL_ADAPTERS["alphavantage"] is AlphaVantage
    assert [c.env for c in AlphaVantage({}, httpx.AsyncClient()).missing_credentials()] == [
        "ALPHAVANTAGE_API_KEY"
    ]


def test_search_maps_listings():
    res = _adapter().search_instrument_transform(
        fixture("alphavantage/search_example.json"), SearchRequest(query="example")
    )
    lon, us, etf, fund, elsewhere = res.data.instruments
    assert (lon.symbol, lon.exchange, lon.currency, lon.type) == ("EXMP", "XLON", "GBP", "stock")
    assert lon.provider_symbol == "EXMP.LON" and lon.name == "Example Retail PLC"
    # The search reports GBP for this London listing; the LON rule says pence.
    assert lon.extras["alphavantage_price_unit"] == "GBX"
    assert lon.extras["alphavantage_match_score"] == 0.9
    assert (us.symbol, us.exchange, us.currency) == ("EXMP", None, "USD")
    assert us.extras["alphavantage_price_unit"] == "USD"
    assert (etf.symbol, etf.exchange, etf.currency, etf.type) == ("EXMF", "XETR", "EUR", "etf")
    assert (fund.type, fund.name) == ("fund", None)
    # An exchange the add-on has no rule for keeps its full symbol and no MIC.
    assert (elsewhere.symbol, elsewhere.exchange, elsewhere.currency) == ("EXM.ZZZ", None, "EUR")
    # The row without a currency is left out and reported.
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_search_filters_by_type():
    res = _adapter().search_instrument_transform(
        fixture("alphavantage/search_example.json"), SearchRequest(query="example", type="etf")
    )
    assert [i.provider_symbol for i in res.data.instruments] == ["EXMF.DEX"]
    with pytest.raises(NotCovered, match="no search for type crypto"):
        _adapter().search_instrument_params(SearchRequest(query="x", type="crypto"))


def test_search_without_matches_is_not_covered():
    with pytest.raises(NotCovered, match="nothing found"):
        _adapter().search_instrument_transform({"bestMatches": []}, SearchRequest(query="zz"))


def test_quote_from_global_quote():
    adapter = _adapter()
    resolved = _resolved(adapter, "EXMF", "XETR")
    res = adapter.quote_transform(
        {"resolved": resolved, "body": fixture("alphavantage/quote_exmf_dex.json")},
        QuoteRequest(instrument=InstrumentRef(symbol="EXMF", exchange="XETR")),
    )
    q = res.data
    assert (q.price.value, q.price.currency, q.price.unit) == (100.0, "EUR", "EUR")
    assert (q.open, q.high, q.low, q.previous_close, q.volume) == (
        101.0,
        102.5,
        99.5,
        102.0,
        250000.0,
    )
    # Updated at the end of each trading day: a close, not a live price.
    assert q.kind == "close" and q.time is None and q.delay_minutes is None
    assert (q.instrument.symbol, q.instrument.exchange) == ("EXMF", "XETR")
    assert q.instrument.provider_symbol == "EXMF.DEX"
    assert q.extras["alphavantage_latest_trading_day"] == "2026-12-10"
    assert q.extras["alphavantage_change"] == -2.0
    assert q.extras["alphavantage_change_pct"] == pytest.approx(-1.9608)
    assert res.warnings == []


@pytest.mark.parametrize(
    ("reported", "unit", "major"),
    [
        ("GBP", "GBX", 4.552),  # a pound listing reported as GBP is in pence
        ("GBX", "GBX", 4.552),
        ("USD", "USD", 455.2),  # a dollar line in London stays in dollars
        ("EUR", "EUR", 455.2),
    ],
)
def test_london_unit_follows_the_listing_currency(reported, unit, major):
    adapter = _adapter()
    currency = "GBP" if unit == "GBX" else unit
    for exchange in ("XLON", None):
        symbol = "EXMP.LON" if exchange is None else "EXMP"
        resolved = _resolved(adapter, symbol, exchange, reported)
        q = adapter.quote_transform(
            {"resolved": resolved, "body": fixture("alphavantage/quote_exmp_lon.json")},
            QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON")),
        ).data
        assert (q.price.currency, q.price.unit) == (currency, unit)
        assert q.price.in_major() == pytest.approx(major)
        assert q.instrument.exchange == "XLON"
        h = adapter.history_transform(
            {"resolved": resolved, "body": fixture("alphavantage/daily_exmp_lon.json")},
            HistoryRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON")),
        ).data
        assert (h.currency, h.unit) == (currency, unit)
    row = {"1. symbol": "EXMP.LON", "3. type": "ETF", "8. currency": reported}
    found = adapter.search_instrument_transform(
        {"bestMatches": [row]}, SearchRequest(query="EXMP")
    ).data.instruments[0]
    assert (found.currency, found.extras["alphavantage_price_unit"]) == (currency, unit)


def test_london_without_a_known_currency_is_not_covered():
    adapter = _adapter()
    with pytest.raises(NotCovered, match="currency of EXMP.LON unknown"):
        adapter.quote_transform(
            {
                "resolved": _resolved(adapter, "EXMP", "XLON"),
                "body": fixture("alphavantage/quote_exmp_lon.json"),
            },
            QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON")),
        )


@pytest.mark.anyio
@respx.mock
async def test_london_quote_asks_the_search_for_its_currency():
    search = {
        "bestMatches": [
            {"1. symbol": "EXMP", "3. type": "Equity", "8. currency": "USD"},
            {"1. symbol": "EXMP.LON", "3. type": "ETF", "8. currency": "EUR"},
        ]
    }
    route = respx.get(BASE).mock(
        side_effect=_by_function(
            SYMBOL_SEARCH=search, GLOBAL_QUOTE=fixture("alphavantage/quote_exmp_lon.json")
        )
    )
    res = await _adapter().run(
        "quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON"))
    )
    assert (res.data.price.currency, res.data.price.unit, res.data.price.value) == (
        "EUR",
        "EUR",
        455.2,
    )
    assert [c.request.url.params["function"] for c in route.calls] == [
        "SYMBOL_SEARCH",
        "GLOBAL_QUOTE",
    ]


@pytest.mark.anyio
@respx.mock
async def test_london_symbol_the_search_does_not_know():
    route = respx.get(BASE).mock(
        side_effect=_by_function(
            SYMBOL_SEARCH={"bestMatches": []},
            GLOBAL_QUOTE=fixture("alphavantage/quote_exmp_lon.json"),
        )
    )
    with pytest.raises(NotCovered, match="currency of EXMP.LON unknown"):
        await _adapter().run(
            "quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON"))
        )
    assert route.call_count == 1


def test_empty_quote_is_not_covered():
    adapter = _adapter()
    with pytest.raises(NotCovered, match="no price for EXMP"):
        adapter.quote_transform(
            {
                "resolved": _resolved(adapter, "EXMP"),
                "body": fixture("alphavantage/quote_empty.json"),
            },
            QuoteRequest(instrument=InstrumentRef(symbol="EXMP")),
        )


def test_daily_history_oldest_first_in_pence():
    adapter = _adapter()
    resolved = _resolved(adapter, "EXMP", "XLON", "GBX")
    req = HistoryRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON"))
    res = adapter.history_transform(
        {"resolved": resolved, "body": fixture("alphavantage/daily_exmp_lon.json")}, req
    )
    h = res.data
    assert (h.currency, h.unit, h.interval) == ("GBP", "GBX", "1d")
    assert [b.time.date() for b in h.bars] == [
        date(2026, 12, 4),
        date(2026, 12, 8),
        date(2026, 12, 9),
        date(2026, 12, 10),
    ]
    first = h.bars[0]
    assert first.time == datetime(2026, 12, 4, tzinfo=UTC)
    assert (first.open, first.high, first.low, first.close, first.volume) == (
        430.0,
        442.0,
        429.0,
        441.0,
        700000.0,
    )
    assert first.adjusted_close is None  # TIME_SERIES_DAILY is unadjusted
    # 2026-12-07 has no close.
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_history_period_and_its_limit():
    adapter = _adapter()
    resolved = _resolved(adapter, "EXMP", "XLON", "GBX")
    body = fixture("alphavantage/daily_exmp_lon.json")
    inside = adapter.history_transform(
        {"resolved": resolved, "body": body},
        HistoryRequest(
            instrument=InstrumentRef(symbol="EXMP", exchange="XLON"),
            start=date(2026, 12, 8),
            end=date(2026, 12, 9),
        ),
    )
    assert [b.close for b in inside.data.bars] == [440.0, 450.0]
    assert "history_limit" not in [w.code for w in inside.warnings]
    before = adapter.history_transform(
        {"resolved": resolved, "body": body},
        HistoryRequest(
            instrument=InstrumentRef(symbol="EXMP", exchange="XLON"), start=date(2026, 1, 1)
        ),
    )
    limit = [w for w in before.warnings if w.code == "history_limit"]
    assert limit and "starts on 2026-12-04" in limit[0].message
    with pytest.raises(NotCovered, match="only daily bars"):
        adapter.history_params(
            HistoryRequest(instrument=InstrumentRef(symbol="EXMP"), interval="1w")
        )


@pytest.mark.parametrize(
    ("ref", "match"),
    [
        (InstrumentRef(isin="US0000000002"), "no ISIN lookup"),
        (InstrumentRef(symbol="EXMP", exchange="XPAR"), "no exchange XPAR"),
        (InstrumentRef(symbol="EXM.ZZZ"), r"\.ZZZ"),
        (InstrumentRef(symbol="EXMP.LON", exchange="XETR"), "not a symbol on XETR"),
        (InstrumentRef(symbol="EXMP.LON", exchange="XNYS"), "not a US symbol"),
    ],
)
def test_instruments_the_adapter_cannot_name(ref, match):
    with pytest.raises(NotCovered, match=match):
        _adapter()._resolve(ref)


def test_exchange_to_symbol():
    adapter = _adapter()
    assert _resolved(adapter, "EXMP", "XETR")["suffix"] == "DEX"
    assert _resolved(adapter, "EXMP", "XFRA")["suffix"] == "FRK"
    assert _resolved(adapter, "EXMP", "XNAS")["suffix"] is None
    assert _resolved(adapter, "exmp.dex")["mic"] == "XETR"


@pytest.mark.anyio
@respx.mock
async def test_quote_call_and_us_assumption():
    route = respx.get(BASE).mock(
        return_value=httpx.Response(200, json=fixture("alphavantage/quote_exmf_dex.json"))
    )
    res = await _adapter().run("quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMP")))
    params = route.calls[0].request.url.params
    assert (params["function"], params["symbol"], params["apikey"]) == (
        "GLOBAL_QUOTE",
        "EXMP",
        "test-key",
    )
    assert res.data.price.currency == "USD"
    assert [w.code for w in res.warnings] == ["assumption"]


@pytest.mark.anyio
@respx.mock
async def test_history_call_uses_the_free_output_size():
    route = respx.get(BASE).mock(
        side_effect=_by_function(
            SYMBOL_SEARCH=fixture("alphavantage/search_example.json"),
            TIME_SERIES_DAILY=fixture("alphavantage/daily_exmp_lon.json"),
        )
    )
    res = await _adapter().run(
        "history", HistoryRequest(instrument=InstrumentRef(symbol="EXMP", exchange="XLON"))
    )
    assert (res.data.currency, res.data.unit) == ("GBP", "GBX")
    params = route.calls[1].request.url.params
    assert (params["function"], params["symbol"], params["outputsize"]) == (
        "TIME_SERIES_DAILY",
        "EXMP.LON",
        "compact",
    )


@pytest.mark.anyio
@respx.mock
async def test_search_call():
    route = respx.get(BASE).mock(
        return_value=httpx.Response(200, json=fixture("alphavantage/search_example.json"))
    )
    await _adapter().run("search_instrument", SearchRequest(query=" example "))
    params = route.calls[0].request.url.params
    assert (params["function"], params["keywords"]) == ("SYMBOL_SEARCH", "example")


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("body", "exc", "match"),
    [
        ("error_symbol.json", NotCovered, "unknown symbol"),
        ("error_apikey.json", AdapterError, "key was refused"),
        ("information_daily_limit.json", QuotaExceeded, "25 calls a day"),
        ("note_frequency.json", QuotaExceeded, "call limit is used up"),
        ("information_premium.json", AdapterError, "plan does not include"),
        ("information_demo.json", AdapterError, "demo key"),
        ("information_other.json", AdapterError, "refused the request"),
    ],
)
async def test_error_answers_with_http_200(body, exc, match):
    respx.get(BASE).mock(return_value=httpx.Response(200, json=fixture(f"alphavantage/{body}")))
    with pytest.raises(exc, match=match) as info:
        await _adapter().run(
            "quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMF", exchange="XETR"))
        )
    assert type(info.value) is exc
    # The service's own text is never passed on.
    assert "Made-up" not in str(info.value)


@pytest.mark.anyio
@respx.mock
async def test_http_error_status():
    respx.get(BASE).mock(return_value=httpx.Response(503, text="unavailable"))
    with pytest.raises(AdapterError, match="HTTP 503"):
        await _adapter().run("quote", QuoteRequest(instrument=InstrumentRef(symbol="EXMP")))


@pytest.mark.anyio
@respx.mock
async def test_only_answers_with_data_are_cached():
    route = respx.get(BASE).mock(
        side_effect=[
            httpx.Response(200, json=fixture("alphavantage/information_daily_limit.json")),
            httpx.Response(200, json=fixture("alphavantage/quote_exmf_dex.json")),
        ]
    )
    adapter = _adapter()
    req = QuoteRequest(instrument=InstrumentRef(symbol="EXMF", exchange="XETR"))
    with pytest.raises(QuotaExceeded):
        await adapter.run("quote", req)
    first = await adapter.run("quote", req)
    again = await adapter.run("quote", req)
    assert route.call_count == 2
    assert first.data == again.data
