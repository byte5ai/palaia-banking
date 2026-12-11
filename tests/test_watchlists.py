"""Watchlists (plan 6.5): named lists, entries with note, target and stop
price, symbols per active service, prices with the crossing flags, and
nothing stored from a price, against a made-up market behind the real
router.

All instruments, symbols, prices and rates here are invented.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
import pytest
from mcp import Client
from test_portfolio import ALPHA, BETA, GAMMA, LONDON, TODAY, WARRANT, Market

from palaia_finance.adapters.base import Coverage, Result
from palaia_finance.app import build
from palaia_finance.portfolio.models import (
    EntryInput,
    InstrumentInput,
    SuppliedPriceInput,
    WatchlistInput,
)
from palaia_finance.portfolio.service import PortfolioService
from palaia_finance.portfolio.store import DB_NAME, MIGRATIONS, Store
from palaia_finance.portfolio.watchlists import WatchlistService
from palaia_finance.router import Router
from palaia_finance.server import create_server
from palaia_finance.settings import load


class Lookup(Market):
    """A second made-up service that only searches, with its own symbols."""

    name: ClassVar[str] = "fakelookup"
    title: ClassVar[str] = "Fake lookup"
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument",), markets="test", instrument_types=("stock",), limits="none"
    )
    terms_doc: ClassVar[str] = "docs/providers/fakelookup.md"

    def __init__(self, storable: bool = True) -> None:
        super().__init__()
        self.storable = storable

    async def run(self, tool: str, request: Any) -> Result:
        result = await super().run(tool, request)
        result.extras["storage_allowed"] = self.storable
        return result


ALPHA_XETR = {
    "symbol": "EXA",
    "isin": ALPHA,
    "name": "Example Alpha AG",
    "exchange": "XETR",
    "type": "stock",
    "currency": "EUR",
    "provider_symbol": "EXA.XETR",
}


def make(tmp_path, *extra: Market) -> tuple[WatchlistService, Market]:
    market = Market()
    settings = load({"PALAIA_FINANCE_DATA_DIR": str(tmp_path / "db")}, set())
    core = PortfolioService(settings, Router([market, *extra]), today=lambda: TODAY)
    return WatchlistService(core), market


async def new_list(service: WatchlistService, name: str = "Ideas") -> int:
    out = await service.create(WatchlistInput(name=name))
    assert out["error"] is None, out
    return out["data"]["changes"][0]["after"]["id"]


async def add(service: WatchlistService, wid: int, **kw: Any) -> dict[str, Any]:
    inst = kw.pop("instrument", None) or InstrumentInput(isin=kw.pop("isin", ALPHA))
    return await service.add(EntryInput(watchlist_id=wid, instrument=inst, **kw))


def entry_id(out: dict[str, Any]) -> int:
    return next(c["id"] for c in out["data"]["changes"] if c["entity"] == "watchlist_entry")


async def listed(service: WatchlistService, **kw: Any) -> list[dict[str, Any]]:
    out = await service.list(**kw)
    assert out["error"] is None, out
    return [e for w in out["data"]["watchlists"] for e in w["entries"]]


# ------------------------------------------------------------- storage


def test_a_database_of_the_portfolio_core_is_migrated_and_keeps_its_data(tmp_path):
    conn = sqlite3.connect(tmp_path / DB_NAME)
    conn.executescript(f"BEGIN;\n{MIGRATIONS[0]}\nPRAGMA user_version = 1;\nCOMMIT;")
    conn.execute(
        "INSERT INTO portfolios (name, base_currency, created_at, updated_at) "
        "VALUES ('Depot', 'EUR', 'x', 'x')"
    )
    conn.commit()
    conn.close()
    store = Store.open(tmp_path)
    assert store.version == len(MIGRATIONS) == 2
    assert [p["name"] for p in store.portfolios()] == ["Depot"]
    assert store.add_watchlist("Ideas")["id"] == 1


# ----------------------------------------------------------- watchlists


@pytest.mark.anyio
async def test_create_rename_and_delete_report_their_changes(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    again = await service.create(WatchlistInput(name="ideas"))
    assert "exists already" in again["error"]
    renamed = await service.rename(wid, " Later ")
    assert renamed["data"]["changes"] == [
        {
            "action": "edited",
            "entity": "watchlist",
            "id": wid,
            "before": {"id": wid, "name": "Ideas"},
            "after": {"id": wid, "name": "Later"},
        }
    ]
    assert (await service.rename(wid, "Later"))["data"]["changes"] == []
    eid = entry_id(await add(service, wid, instrument=InstrumentInput(coin="XMP")))
    refused = await service.delete(wid)
    assert "holds 1 entry" in refused["error"]
    assert service.store.entry(eid) is not None
    deleted = await service.delete(wid, delete_entries=True)
    change = deleted["data"]["changes"][0]
    assert change["action"] == "deleted" and change["before"] == {"id": wid, "name": "Later"}
    assert [e["id"] for e in change["deleted_entries"]] == [eid]
    assert service.store.entry(eid) is None
    # The instrument stays: the portfolio may hold it.
    assert service.store.find_instrument(coin="XMP") is not None


# --------------------------------------------------------------- entries


@pytest.mark.anyio
async def test_an_instrument_is_resolved_once_with_the_symbol_of_each_active_service(tmp_path):
    lookup = Lookup()
    service, market = make(tmp_path, lookup)
    market.search = [ALPHA_XETR]
    lookup.search = [
        {"symbol": "OTHER", "isin": BETA, "exchange": "XFRA"},
        {"symbol": "EXA1", "isin": ALPHA, "exchange": "XFRA", "provider_symbol": "EXA1:FRA"},
    ]
    first = await new_list(service)
    out = await add(service, first, note="watch the dividend")
    entities = [c["entity"] for c in out["data"]["changes"]]
    assert entities == ["instrument", "instrument_symbols", "watchlist_entry"]
    assert out["data"]["changes"][0]["symbols"] == [
        {
            "service": "fakemarket",
            "symbol": "EXA",
            "exchange": "XETR",
            "provider_symbol": "EXA.XETR",
        }
    ]
    entry = out["data"]["changes"][-1]["after"]
    assert entry["instrument"]["isin"] == ALPHA
    assert entry["note"] == "watch the dividend"
    assert entry["instrument"]["symbols"] == [
        {
            "service": "fakemarket",
            "symbol": "EXA",
            "exchange": "XETR",
            "provider_symbol": "EXA.XETR",
        },
        {
            "service": "fakelookup",
            "symbol": "EXA1",
            "exchange": "XFRA",
            "provider_symbol": "EXA1:FRA",
        },
    ]
    assert entry["instrument"]["symbols_missing"] == []

    second = await new_list(service, "Income")
    await add(service, second)
    assert market.calls.count("search_instrument") == 1
    assert lookup.calls.count("search_instrument") == 1
    assert len(service.store.instruments()) == 1

    # A security no service resolves: each service is asked once.
    await add(service, second, isin=GAMMA)
    assert market.calls.count("search_instrument") == 2
    assert lookup.calls.count("search_instrument") == 2

    # Only the symbols of services active now are listed.
    alone = WatchlistService(
        PortfolioService(service.core.settings, Router([market]), today=lambda: TODAY)
    )
    symbols = (await listed(alone))[0]["instrument"]["symbols"]
    assert [s["service"] for s in symbols] == ["fakemarket"]


@pytest.mark.anyio
async def test_a_missing_symbol_is_named_and_resolved_on_request(tmp_path):
    lookup = Lookup()
    service, market = make(tmp_path, lookup)
    market.search = [ALPHA_XETR]
    wid = await new_list(service)
    out = await add(service, wid)
    entry = out["data"]["changes"][-1]["after"]
    assert entry["instrument"]["symbols_missing"] == ["fakelookup"]
    assert any(
        w["code"] == "not_covered" and w["provider"] == "fakelookup" for w in out["warnings"]
    )
    lookup.search = [{"symbol": "EXA1", "isin": ALPHA, "exchange": "XFRA"}]
    edited = await service.edit_entry(entry["id"], resolve_symbols=True)
    assert edited["data"]["changes"] == [
        {
            "action": "added",
            "entity": "instrument_symbols",
            "instrument": {"id": 1, "label": f"Example Alpha AG ({ALPHA})"},
            "after": [
                {
                    "service": "fakelookup",
                    "symbol": "EXA1",
                    "exchange": "XFRA",
                    "provider_symbol": None,
                }
            ],
        }
    ]
    assert (await listed(service))[0]["instrument"]["symbols_missing"] == []


@pytest.mark.anyio
async def test_a_symbol_whose_service_forbids_storing_is_not_kept(tmp_path):
    lookup = Lookup(storable=False)
    service, market = make(tmp_path, lookup)
    market.search = [ALPHA_XETR]
    lookup.search = [{"symbol": "EXA1", "isin": ALPHA, "exchange": "XFRA"}]
    out = await add(service, await new_list(service))
    assert any(w["code"] == "not_stored" for w in out["warnings"])
    assert [s["service"] for s in service.store.symbols(1)] == ["fakemarket"]
    assert "EXA1" not in str(
        service.store.conn.execute("SELECT * FROM instrument_symbols").fetchall()
    )


@pytest.mark.anyio
async def test_an_instrument_already_on_the_list_is_not_added_twice(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    first = await add(service, wid, instrument=InstrumentInput(coin="XMP"), note="one")
    again = await add(service, wid, instrument=InstrumentInput(coin="XMP"), note="two")
    assert again["data"]["changes"] == []
    assert again["data"]["existing"]["id"] == entry_id(first)
    assert again["data"]["existing"]["note"] == "one"
    assert any(w["code"] == "duplicate" for w in again["warnings"])
    assert len(service.store.entries_of(wid)) == 1


@pytest.mark.anyio
async def test_levels_carry_their_currency_and_unit(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    with pytest.raises(ValueError, match="needs its currency"):
        EntryInput(watchlist_id=wid, instrument=InstrumentInput(isin=LONDON), target_price=2.0)
    out = await add(service, wid, isin=LONDON, target_price=260.0, currency="GBp")
    entry = out["data"]["changes"][-1]["after"]
    assert entry["target"] == {"price": 260.0, "currency": "GBP", "unit": "GBX"}
    assert entry["stop"] is None


@pytest.mark.anyio
async def test_edit_changes_only_what_is_given_and_reports_before_and_after(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    eid = entry_id(await add(service, wid, instrument=InstrumentInput(coin="XMP"), note="n"))

    no_currency = await service.edit_entry(eid, target_price=120.0)
    assert "needs its currency" in no_currency["error"]
    lone_currency = await service.edit_entry(eid, currency="USD")
    assert "neither" in lone_currency["error"]

    set_levels = await service.edit_entry(eid, target_price=120.0, stop_price=80.0, currency="USD")
    change = set_levels["data"]["changes"][0]
    assert change["before"]["target"] is None
    assert change["after"]["target"] == {"price": 120.0, "currency": "USD", "unit": "USD"}
    assert change["after"]["stop"] == {"price": 80.0, "currency": "USD", "unit": "USD"}
    assert change["after"]["note"] == "n"

    assert (await service.edit_entry(eid, note="n"))["data"]["changes"] == []
    both = await service.edit_entry(eid, stop_price=70.0, clear=["stop_price"])
    assert "both given and cleared" in both["error"]

    cleared = await service.edit_entry(eid, clear=["target_price", "stop_price", "note"])
    after = cleared["data"]["changes"][0]["after"]
    assert after["target"] is None and after["stop"] is None and after["note"] is None
    row = service.store.entry(eid)
    assert row["currency"] is None and row["unit"] is None


@pytest.mark.anyio
async def test_remove_deletes_by_id_only_and_reports_the_entry(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    eid = entry_id(await add(service, wid, instrument=InstrumentInput(coin="XMP")))
    out = await service.remove(eid)
    change = out["data"]["changes"][0]
    assert change["action"] == "deleted" and change["id"] == eid
    assert change["before"]["instrument"]["coin"] == "XMP"
    assert service.store.entries_of(wid) == []
    assert "No watchlist entry with ID" in (await service.remove(eid))["error"]


# ---------------------------------------------------------------- prices


@pytest.mark.anyio
async def test_without_prices_no_service_is_asked(tmp_path):
    service, market = make(tmp_path)
    await add(service, await new_list(service), instrument=InstrumentInput(coin="XMP"))
    market.calls.clear()
    entry = (await listed(service))[0]
    assert market.calls == []
    assert "price" not in entry and "flags" not in entry


@pytest.mark.anyio
async def test_target_is_reached_at_or_above_and_stop_at_or_below(tmp_path):
    service, market = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, isin=ALPHA, target_price=100.0, stop_price=90.0, currency="EUR")
    await add(service, wid, isin=BETA, target_price=130.0, stop_price=100.0, currency="EUR")
    market.quotes[ALPHA] = (110.0, "EUR", "EUR", 100.0)
    market.quotes[BETA] = (100.0, "EUR", "EUR", 100.0)
    alpha, beta = await listed(service, with_prices=True)
    assert alpha["price"]["value"] == 110.0 and alpha["price"]["source"] == "fakemarket"
    assert alpha["target"] == {
        "price": 100.0,
        "currency": "EUR",
        "unit": "EUR",
        "reached": True,
        "distance_pct": 10.0,
    }
    assert alpha["stop"]["reached"] is False and alpha["stop"]["distance_pct"] == 22.22
    assert alpha["flags"] == ["target_reached"]
    # Exactly on the level counts as reached.
    assert beta["target"]["reached"] is False
    assert beta["stop"]["reached"] is True and beta["stop"]["distance_pct"] == 0.0
    assert beta["flags"] == ["stop_reached"]
    assert beta["plausibility"]["status"] == "ok"

    market.quotes[ALPHA] = (100.0, "EUR", "EUR", 100.0)
    alpha = (await listed(service, with_prices=True))[0]
    assert alpha["target"]["reached"] is True


@pytest.mark.anyio
async def test_a_level_in_another_currency_or_unit_is_compared_converted(tmp_path):
    service, market = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, isin=BETA, target_price=60.0, currency="USD")
    await add(service, wid, isin=LONDON, target_price=2.4, stop_price=260.0, currency="GBP")
    await add(service, wid, isin=GAMMA, target_price=260.0, currency="GBX")
    market.fx[("USD", "EUR")] = 0.8
    market.fx[("GBP", "EUR")] = 1.2
    market.quotes[BETA] = (50.0, "EUR", "EUR", 50.0)
    market.quotes[LONDON] = (250.0, "GBP", "GBX", 250.0)
    market.quotes[GAMMA] = (3.0, "EUR", "EUR", 3.0)
    beta, london, gamma = await listed(service, with_prices=True)
    # 60 USD at 0.8 is 48 EUR; the price of 50 EUR is above it.
    assert beta["exchange_rate"] == {"from": "USD", "to": "EUR", "rate": 0.8}
    assert beta["target"]["reached"] is True and beta["target"]["distance_pct"] == 4.17
    # 250 pence are 2.50 GBP: above the target of 2.40 GBP. The stop of 260
    # given in GBP is far above the price.
    assert london["target"]["reached"] is True
    assert london["stop"]["reached"] is True
    assert "exchange_rate" not in london
    # 260 pence are 2.60 GBP, 3.12 EUR: the price of 3 EUR is below it.
    assert gamma["target"]["reached"] is False and gamma["target"]["distance_pct"] == -3.85


@pytest.mark.anyio
async def test_an_implausible_or_missing_price_reaches_nothing(tmp_path):
    service, market = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, isin=GAMMA, target_price=200.0, currency="EUR")
    await add(service, wid, instrument=InstrumentInput(coin="XNO"), stop_price=1.0, currency="EUR")
    await add(service, wid, isin=BETA, target_price=60.0, currency="CHF")
    market.quotes[GAMMA] = (300.0, "EUR", "EUR", 100.0)
    market.quotes[BETA] = (50.0, "EUR", "EUR", 50.0)
    gamma, coin, beta = await listed(service, with_prices=True)
    assert gamma["plausibility"]["status"] == "flagged"
    assert gamma["flags"] == ["implausible"]
    assert gamma["target"]["reached"] is None and gamma["target"]["distance_pct"] == 50.0
    assert coin["price"] is None and coin["flags"] == ["unpriced"]
    assert coin["stop"]["reached"] is None
    # No CHF rate: the level cannot be compared.
    assert beta["flags"] == ["no_exchange_rate"]
    assert beta["target"]["reached"] is None


@pytest.mark.anyio
async def test_a_supplied_price_counts_with_its_age(tmp_path):
    service, _ = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, isin=WARRANT, stop_price=6.0, currency="EUR")
    supplied = await service.core.supply_price(
        SuppliedPriceInput(
            instrument=InstrumentInput(isin=WARRANT),
            price=5.0,
            currency="EUR",
            source="bank holdings",
            time=datetime(2026, 12, 1, 17, 0, tzinfo=UTC),
        )
    )
    assert supplied["error"] is None
    entry = (await listed(service, with_prices=True))[0]
    assert entry["price"]["supplied"] is True and entry["price"]["stale"] is True
    assert entry["flags"] == ["stale", "not_checked", "stop_reached"]


@pytest.mark.anyio
async def test_a_coin_is_quoted_in_the_entry_currency_else_in_the_requested_one(tmp_path):
    service, market = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, instrument=InstrumentInput(coin="XMP"))
    await add(service, wid, instrument=InstrumentInput(coin="XMQ"), target_price=1, currency="CHF")
    market.crypto.update(XMP=2.0, XMQ=2.0)
    xmp, xmq = await listed(service, with_prices=True, currency="USD")
    assert xmp["price"]["currency"] == "USD" and xmp["flags"] == ["not_checked"]
    assert xmq["price"]["currency"] == "CHF" and "target_reached" in xmq["flags"]


@pytest.mark.anyio
async def test_a_watchlist_never_stores_a_price(tmp_path):
    service, market = make(tmp_path)
    wid = await new_list(service)
    await add(service, wid, isin=ALPHA, target_price=1.0, currency="EUR")
    await add(service, wid, instrument=InstrumentInput(coin="XMP"))
    market.quotes[ALPHA] = (123.456789, "EUR", "EUR", 120.0)
    market.crypto["XMP"] = 98.765432
    out = await service.list(with_prices=True)
    assert out["error"] is None
    market.crypto_storable = False
    out = await service.list(with_prices=True)
    assert out["metadata"]["extras"]["storage_allowed"] is False
    conn = sqlite3.connect(tmp_path / "db" / DB_NAME)
    assert conn.execute("SELECT COUNT(*) FROM valuation_prices").fetchone()[0] == 0
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        for row in conn.execute(f"SELECT * FROM {table}"):  # noqa: S608
            assert "123.456789" not in str(row) and "98.765432" not in str(row)


# ------------------------------------------------------------- MCP tools


def service_row_currency(tmp_path) -> str:
    conn = sqlite3.connect(tmp_path / "d" / DB_NAME)
    try:
        return conn.execute("SELECT currency FROM watchlist_entries").fetchone()[0]
    finally:
        conn.close()


@pytest.mark.anyio
async def test_the_tools_work_end_to_end_and_refuse_mixed_edits(tmp_path):
    env = {"SERVICES": "none", "PALAIA_FINANCE_DATA_DIR": str(tmp_path / "d")}
    server = create_server(build(env, httpx.AsyncClient(), {}))
    async with Client(server) as client:

        async def call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            return (await client.call_tool(tool, args)).structured_content

        wid = (await call("watchlist_create", {"name": "Ideas"}))["data"]["changes"][0]["after"]
        added = await call(
            "watchlist_add",
            {"watchlist_id": wid["id"], "coin": "xmp", "target_price": 2, "currency": "eur"},
        )
        eid = added["data"]["changes"][-1]["id"]
        mixed = await call("watchlist_edit", {"watchlist_id": wid["id"], "entry_id": eid})
        assert "Give watchlist_id to rename" in mixed["error"]
        stray = await call("watchlist_edit", {"watchlist_id": wid["id"], "note": "x"})
        assert "note belong to an entry" in stray["error"]
        bad_clear = await client.call_tool("watchlist_edit", {"entry_id": eid, "clear": ["unit"]})
        assert bad_clear.is_error
        assert service_row_currency(tmp_path) == "EUR"
        listed_ = await call("watchlist_list", {"with_prices": True})
        entry = listed_["data"]["watchlists"][0]["entries"][0]
        assert entry["instrument"]["coin"] == "XMP"
        assert entry["target"]["currency"] == "EUR"
        assert entry["flags"] == ["unpriced"]
        bad_currency = await call("watchlist_list", {"currency": "pence"})
        assert bad_currency["error"].startswith("Invalid arguments")
        removed = await call("watchlist_remove", {"entry_id": eid})
        assert removed["data"]["changes"][0]["action"] == "deleted"
    assert (tmp_path / "d" / DB_NAME).exists()
