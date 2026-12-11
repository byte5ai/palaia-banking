"""Massive, against made-up responses in the documented shape (previous
close, daily bars, reference tickers, errors; see tests/fixtures/README.md)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import pytest
import respx
from conftest import fixture

from palaia_finance.adapters.base import AdapterError, NotCovered, QuotaExceeded
from palaia_finance.adapters.massive import BASE, Massive, last_complete_day
from palaia_finance.models import HistoryRequest, InstrumentRef, QuoteRequest, SearchRequest

KEY = {"MASSIVE_API_KEY": "test-key"}
PREV = f"{BASE}/v2/aggs/ticker/AAPL/prev"
TICKERS = f"{BASE}/v3/reference/tickers"


def _adapter():
    return Massive(dict(KEY), httpx.AsyncClient())


def _quote(ref: InstrumentRef):
    return QuoteRequest(instrument=ref)


# ------------------------------------------------------------------ quote


def test_quote_is_the_previous_close():
    resolved = {"ticker": "AAPL", "mic": "XNAS"}
    res = _adapter().quote_transform(
        {"resolved": resolved, "body": fixture("massive/prev_aapl.json")},
        _quote(InstrumentRef(symbol="AAPL", exchange="XNAS")),
    )
    q = res.data
    assert (q.price.value, q.price.currency, q.price.unit) == (100.0, "USD", "USD")
    assert q.kind == "close"
    assert (q.open, q.high, q.low, q.volume) == (100.5, 101.5, 99.5, 1000000)
    # t is 9 PM New York time on the evening before; the bar is the 10th.
    assert q.time == datetime(2026, 12, 10, tzinfo=UTC)
    assert q.extras["massive_trading_day"] == "2026-12-10"
    assert q.extras["massive_vwap"] == 100.25
    assert q.instrument.exchange == "XNAS" and q.instrument.provider_symbol == "AAPL"
    assert res.warnings == []


def test_quote_without_close_is_malformed():
    body = fixture("massive/prev_aapl.json")
    del body["results"][0]["c"]
    with pytest.raises(AdapterError, match="malformed"):
        _adapter().quote_transform(
            {"resolved": {"ticker": "AAPL"}, "body": body}, _quote(InstrumentRef(symbol="AAPL"))
        )


def test_quote_of_unknown_ticker_is_not_covered():
    with pytest.raises(NotCovered, match="no close for ZZZZ"):
        _adapter().quote_transform(
            {"resolved": {"ticker": "ZZZZ"}, "body": fixture("massive/prev_empty.json")},
            _quote(InstrumentRef(symbol="ZZZZ")),
        )


@pytest.mark.anyio
@respx.mock
async def test_quote_sends_the_key_as_header_not_in_the_url():
    route = respx.get(PREV).mock(
        return_value=httpx.Response(200, json=fixture("massive/prev_aapl.json"))
    )
    res = await _adapter().run("quote", _quote(InstrumentRef(symbol="aapl")))
    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer test-key"
    assert "test-key" not in str(request.url)
    assert request.url.params["adjusted"] == "true"
    # No exchange: the US ticker is assumed, and the answer says so.
    assert res.warnings[0].code == "assumption"
    assert res.data.instrument.exchange is None


@pytest.mark.anyio
@respx.mock
async def test_us_isin_resolves_through_its_cusip():
    lookup = respx.get(TICKERS).mock(
        return_value=httpx.Response(200, json=fixture("massive/tickers_apple.json"))
    )
    respx.get(PREV).mock(return_value=httpx.Response(200, json=fixture("massive/prev_aapl.json")))
    res = await _adapter().run("quote", _quote(InstrumentRef(isin="US0378331005")))
    assert lookup.calls[0].request.url.params["cusip"] == "037833100"
    inst = res.data.instrument
    assert (inst.symbol, inst.isin, inst.exchange, inst.type) == (
        "AAPL",
        "US0378331005",
        "XNAS",
        "stock",
    )
    assert inst.name == "Apple Inc." and inst.figi == "BBG000B9XRY4"
    assert res.warnings == []


@pytest.mark.anyio
@respx.mock
async def test_isin_with_an_exchange_picks_the_listing_there():
    respx.get(TICKERS).mock(
        return_value=httpx.Response(200, json=fixture("massive/tickers_apple.json"))
    )
    etf = respx.get(f"{BASE}/v2/aggs/ticker/APLX/prev").mock(
        return_value=httpx.Response(200, json=fixture("massive/prev_aapl.json"))
    )
    res = await _adapter().run("quote", _quote(InstrumentRef(isin="US0378331005", exchange="ARCX")))
    assert etf.called and res.data.instrument.symbol == "APLX"


@pytest.mark.anyio
async def test_non_us_markets_are_not_covered_without_a_call():
    with respx.mock(assert_all_called=False) as mock:
        any_call = mock.route().mock(return_value=httpx.Response(500))
        with pytest.raises(NotCovered, match="US markets only, not XETR"):
            await _adapter().run("quote", _quote(InstrumentRef(symbol="SAP", exchange="XETR")))
        with pytest.raises(NotCovered, match="US markets only, no listing of DE0007164600"):
            await _adapter().run("quote", _quote(InstrumentRef(isin="DE0007164600")))
        assert not any_call.called


# ---------------------------------------------------------------- history


def test_daily_bars_take_the_utc_date_of_t():
    resolved = {"ticker": "AAPL", "mic": "XNAS"}
    req = HistoryRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS"))
    res = _adapter().history_transform(
        {"resolved": resolved, "body": fixture("massive/range_aapl_1d.json")}, req
    )
    times = [b.time for b in res.data.bars]
    # Midnight, 4 PM and 9 PM-the-evening-before conventions all map to the
    # trading day; the bar without a close is dropped and reported.
    assert times == [
        datetime(2026, 11, 30, tzinfo=UTC),
        datetime(2026, 12, 1, tzinfo=UTC),
        datetime(2026, 12, 8, tzinfo=UTC),
    ]
    last = res.data.bars[-1]
    assert (last.open, last.high, last.low, last.close, last.volume) == (
        99.5,
        100.5,
        99.0,
        100.0,
        1000000,
    )
    # Massive adjusts for splits only, so no dividend-adjusted close is claimed.
    assert last.adjusted_close is None
    assert res.data.basis == "split_adjusted"
    assert (res.data.currency, res.data.unit) == ("USD", "USD")
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_a_paged_answer_is_reported_as_truncated():
    body = fixture("massive/range_aapl_1d.json")
    body["next_url"] = f"{BASE}/v2/aggs/ticker/AAPL/range/1/day/x/y?cursor=abc"
    res = _adapter().history_transform(
        {"resolved": {"ticker": "AAPL"}, "body": body},
        HistoryRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS")),
    )
    assert "truncated" in [w.code for w in res.warnings]


@pytest.mark.parametrize("interval", ["1m", "5m", "1h", "1w", "1mo"])
def test_only_daily_bars(interval):
    with pytest.raises(NotCovered, match="daily bars only"):
        _adapter().history_params(
            HistoryRequest(instrument=InstrumentRef(symbol="AAPL"), interval=interval)
        )


@pytest.mark.anyio
@respx.mock
async def test_history_asks_for_the_given_range():
    route = respx.get(f"{BASE}/v2/aggs/ticker/AAPL/range/1/day/2026-11-30/2026-12-08").mock(
        return_value=httpx.Response(200, json=fixture("massive/range_aapl_1d.json"))
    )
    await _adapter().run(
        "history",
        HistoryRequest(
            instrument=InstrumentRef(symbol="AAPL", exchange="XNYS"),
            start=date(2026, 11, 30),
            end=date(2026, 12, 8),
        ),
    )
    params = route.calls[0].request.url.params
    assert (params["adjusted"], params["sort"]) == ("true", "asc")


@pytest.mark.anyio
@respx.mock
async def test_history_as_traded_asks_for_unadjusted_bars_and_says_so():
    body = fixture("massive/range_aapl_1d.json")
    body["adjusted"] = False
    route = respx.get(f"{BASE}/v2/aggs/ticker/AAPL/range/1/day/2026-11-30/2026-12-08").mock(
        return_value=httpx.Response(200, json=body)
    )
    res = await _adapter().run(
        "history",
        HistoryRequest(
            instrument=InstrumentRef(symbol="AAPL", exchange="XNYS"),
            start=date(2026, 11, 30),
            end=date(2026, 12, 8),
            basis="as_traded",
        ),
    )
    assert route.calls[0].request.url.params["adjusted"] == "false"
    assert res.data.basis == "as_traded"


def test_history_basis_follows_the_answer_not_the_request():
    # An answer that says it is adjusted is labelled so, whatever was asked.
    body = fixture("massive/range_aapl_1d.json")
    body["adjusted"] = True
    res = _adapter().history_transform(
        {"resolved": {"ticker": "AAPL"}, "body": body},
        HistoryRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS"), basis="as_traded"),
    )
    assert res.data.basis == "split_adjusted"


def test_no_massive_result_may_be_stored():
    resolved = {"ticker": "AAPL", "mic": "XNAS"}
    a = _adapter()
    quote = a.quote_transform(
        {"resolved": resolved, "body": fixture("massive/prev_aapl.json")},
        _quote(InstrumentRef(symbol="AAPL", exchange="XNAS")),
    )
    history = a.history_transform(
        {"resolved": resolved, "body": fixture("massive/range_aapl_1d.json")},
        HistoryRequest(instrument=InstrumentRef(symbol="AAPL", exchange="XNAS")),
    )
    search = a.search_instrument_transform(
        fixture("massive/tickers_apple.json"), SearchRequest(query="apple")
    )
    for res in (quote, history, search):
        assert res.extras["storage_allowed"] is False


def test_default_range_ends_on_the_last_day_the_free_plan_serves():
    # A day is served from 8:15 PM New York time (01:15 UTC next day in winter).
    assert last_complete_day(datetime(2026, 12, 11, 1, 14, tzinfo=UTC)) == date(2026, 12, 9)
    assert last_complete_day(datetime(2026, 12, 11, 1, 15, tzinfo=UTC)) == date(2026, 12, 10)
    params = _adapter().history_params(HistoryRequest(instrument=InstrumentRef(symbol="AAPL")))
    assert params["end"] == last_complete_day()
    assert (params["end"] - params["start"]).days == 365


# ----------------------------------------------------------------- search


def test_search_maps_types_exchanges_and_currency():
    res = _adapter().search_instrument_transform(
        fixture("massive/tickers_apple.json"), SearchRequest(query="apple")
    )
    stock, etf, warrant = res.data.instruments
    assert (stock.symbol, stock.exchange, stock.currency, stock.type, stock.isin) == (
        "AAPL",
        "XNAS",
        "USD",
        "stock",
        None,
    )
    assert stock.extras["massive_type"] == "CS"
    assert stock.extras["massive_share_class_figi"] == "BBG001S5N8V8"
    assert (etf.type, etf.exchange) == ("etf", "ARCX")
    assert warrant.type == "warrant"
    # The row without a ticker is left out and reported.
    assert [w.code for w in res.warnings] == ["row_dropped"]


def test_search_by_type_keeps_only_that_type():
    res = _adapter().search_instrument_transform(
        fixture("massive/tickers_apple.json"), SearchRequest(query="apple", type="stock")
    )
    assert [i.symbol for i in res.data.instruments] == ["AAPL"]


def test_search_params():
    adapter = _adapter()
    by_name = adapter.search_instrument_params(SearchRequest(query=" apple ", type="etf"))
    assert by_name["params"]["search"] == "apple" and by_name["params"]["type"] == "ETF"
    assert by_name["params"]["market"] == "stocks"
    stock = adapter.search_instrument_params(SearchRequest(query="apple", type="stock"))
    assert "type" not in stock["params"]
    by_isin = adapter.search_instrument_params(SearchRequest(query="us0378331005"))
    assert by_isin["params"]["cusip"] == "037833100" and "search" not in by_isin["params"]
    with pytest.raises(NotCovered, match="no search for type crypto"):
        adapter.search_instrument_params(SearchRequest(query="btc", type="crypto"))
    with pytest.raises(NotCovered, match="US markets only"):
        adapter.search_instrument_params(SearchRequest(query="DE0007164600"))


def test_search_by_isin_carries_the_isin():
    res = _adapter().search_instrument_transform(
        fixture("massive/tickers_apple.json"), SearchRequest(query="US0378331005")
    )
    assert res.data.instruments[0].isin == "US0378331005"


# ----------------------------------------------------------------- errors


@pytest.mark.anyio
@respx.mock
@pytest.mark.parametrize(
    ("status", "body", "exc", "match"),
    [
        (401, "unknown_key.json", AdapterError, "key was refused"),
        (403, "not_authorized.json", AdapterError, "plan does not include this data or period"),
        (404, "prev_empty.json", NotCovered, "unknown ticker"),
        (429, "rate_limited.json", QuotaExceeded, "calls per minute are used up"),
        (502, "rate_limited.json", AdapterError, "HTTP 502"),
    ],
)
async def test_status_codes_without_provider_text(status, body, exc, match):
    respx.get(PREV).mock(return_value=httpx.Response(status, json=fixture(f"massive/{body}")))
    with pytest.raises(exc, match=match) as info:
        await _adapter().run("quote", _quote(InstrumentRef(symbol="AAPL", exchange="XNAS")))
    assert "PROVIDER-TEXT" not in str(info.value)


@pytest.mark.anyio
@respx.mock
async def test_not_authorized_in_a_200_answer_is_a_plan_error():
    respx.get(PREV).mock(
        return_value=httpx.Response(200, json=fixture("massive/not_authorized.json"))
    )
    with pytest.raises(AdapterError, match="plan does not include") as info:
        await _adapter().run("quote", _quote(InstrumentRef(symbol="AAPL", exchange="XNAS")))
    assert not isinstance(info.value, NotCovered | QuotaExceeded)
    assert "PROVIDER-TEXT" not in str(info.value)


def test_missing_key_is_reported():
    assert [c.env for c in Massive({}, httpx.AsyncClient()).missing_credentials()] == [
        "MASSIVE_API_KEY"
    ]


# ------------------------------------------------- the portfolio on Massive
#
# The real Massive adapter behind the real router and portfolio, against
# made-up answers. EXMP is an invented ticker: 10 shares bought in January,
# split 1:2 on 2026-06-01. Massive's split-adjusted close for a day before
# the split is half the as-traded one.

TODAY = date(2026, 12, 9)
EXMP_NAME = "Example Massive Corp"
EXMP_FIGI = "BBG00EXMPL01"
EXMP_CLOSE = 123.45


def _ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)


def _massive_market() -> None:
    """Routes for search, previous close and daily bars of EXMP and EXMW."""
    rows = [
        {
            "ticker": t,
            "name": EXMP_NAME,
            "market": "stocks",
            "primary_exchange": "XNAS",
            "type": "CS",
            "active": True,
            "currency_name": "usd",
            "composite_figi": EXMP_FIGI,
        }
        for t in ("EXMP", "EXMW")
    ]
    respx.get(TICKERS).mock(
        return_value=httpx.Response(200, json={"results": rows, "status": "OK"})
    )
    for t in ("EXMP", "EXMW"):
        respx.get(f"{BASE}/v2/aggs/ticker/{t}/prev").mock(
            return_value=httpx.Response(
                200,
                json={
                    "adjusted": True,
                    "results": [{"c": EXMP_CLOSE, "t": _ms(date(2026, 12, 8))}],
                    "status": "OK",
                },
            )
        )

    def bars(request: httpx.Request) -> httpx.Response:
        adjusted = request.url.params.get("adjusted", "true") != "false"
        before_split = 50.0 if adjusted else 100.0
        return httpx.Response(
            200,
            json={
                "adjusted": adjusted,
                "results": [
                    {"c": before_split, "t": _ms(date(2026, 2, 27))},
                    {"c": 55.0, "t": _ms(date(2026, 6, 30))},
                ],
                "status": "OK",
            },
        )

    respx.get(url__startswith=f"{BASE}/v2/aggs/ticker/EXMP/range/1/day/").mock(side_effect=bars)


def _service(tmp_path):
    from palaia_finance.portfolio.service import PortfolioService
    from palaia_finance.router import Router
    from palaia_finance.settings import load

    settings = load({"PALAIA_FINANCE_DATA_DIR": str(tmp_path / "db")}, set())
    return PortfolioService(settings, Router([_adapter()]), today=lambda: TODAY)


async def _depot_with_a_split(service) -> int:
    from palaia_finance.portfolio.models import InstrumentInput, PortfolioInput, TransactionInput

    out = await service.create_portfolio(PortfolioInput(name="US", base_currency="USD"))
    pid = out["data"]["changes"][0]["after"]["id"]
    exmp = InstrumentInput(symbol="EXMP", exchange="XNAS")
    out = await service.add_transaction(
        TransactionInput(
            portfolio_id=pid,
            instrument=exmp,
            type="buy",
            date=date(2026, 1, 5),
            quantity=10,
            price=90.0,
            currency="USD",
        )
    )
    assert out["error"] is None, out
    out = await service.corporate_action(pid, exmp, date(2026, 6, 1), 1, 2, note="split 1:2")
    assert out["error"] is None, out
    return pid


@pytest.mark.anyio
@respx.mock
async def test_past_valuations_pair_as_traded_closes_with_the_shares_held_then(tmp_path):
    _massive_market()
    service = _service(tmp_path)
    pid = await _depot_with_a_split(service)
    out = await service.holdings_history(pid, None, [date(2026, 3, 2), date(2026, 7, 1)])
    assert out["error"] is None, out
    before, after = out["data"]["valuations"]
    # 10 shares at the as-traded 100 USD, not at the split-adjusted 50.
    assert (before["value"], before["complete"]) == (1000.0, True)
    assert before["positions"][0]["quantity"] == 10
    # After the split: 20 shares at 55 USD.
    assert (after["value"], after["complete"]) == (1100.0, True)


@pytest.mark.anyio
@respx.mock
async def test_nothing_from_massive_is_written_to_the_database(tmp_path):
    import sqlite3

    from palaia_finance.portfolio.models import EntryInput, InstrumentInput, WatchlistInput
    from palaia_finance.portfolio.store import DB_NAME
    from palaia_finance.portfolio.watchlists import WatchlistService

    _massive_market()
    service = _service(tmp_path)
    pid = await _depot_with_a_split(service)
    # A valuation priced by Massive (its close would be the last valuation price).
    listed = await service.portfolio_list(pid)
    assert listed["error"] is None, listed
    (pos,) = listed["data"]["portfolios"][0]["positions"]
    assert pos["price"]["value"] == EXMP_CLOSE and pos["price"]["source"] == "massive"
    assert listed["metadata"]["extras"]["storage_allowed"] is False
    # A watchlist entry for an instrument only Massive knows.
    watch = WatchlistService(service)
    out = await watch.create(WatchlistInput(name="Ideas"))
    wid = out["data"]["changes"][0]["after"]["id"]
    out = await watch.add(
        EntryInput(watchlist_id=wid, instrument=InstrumentInput(symbol="EXMW", exchange="XNAS"))
    )
    assert out["error"] is None, out
    assert "not_stored" in [w["code"] for w in out["warnings"]]

    conn = sqlite3.connect(tmp_path / "db" / DB_NAME)
    try:
        assert conn.execute("SELECT COUNT(*) FROM valuation_prices").fetchone() == (0,)
        assert conn.execute("SELECT COUNT(*) FROM instrument_symbols").fetchone() == (0,)
        rows = conn.execute(
            "SELECT symbol, exchange, name, figi, currency, resolved_by FROM instruments "
            "ORDER BY id"
        ).fetchall()
        dump = "\n".join(conn.iterdump())
    finally:
        conn.close()
    # Stored as the owner named them, nothing of Massive's.
    assert rows == [
        ("EXMP", "XNAS", None, None, None, "caller"),
        ("EXMW", "XNAS", None, None, None, "caller"),
    ]
    for trace in (EXMP_NAME, EXMP_FIGI, repr(EXMP_CLOSE), "massive"):
        assert trace not in dump
