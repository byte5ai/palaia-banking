"""The MCP tools of the Portfolio group (plan 9.4)."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import ValidationError

from ..envelope import guard
from ..models import InstrumentType
from .models import (
    BookingType,
    InstrumentInput,
    PortfolioInput,
    SuppliedPriceInput,
    TransactionInput,
)
from .service import PortfolioService

#: Reads the stored portfolio and asks the active services for prices.
READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
#: Adds or changes data; reports every change.
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
#: Deletes data, by ID only.
DELETE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)

#: Tools this group registers, read and write.
READ_TOOLS = (
    "portfolio_list",
    "portfolio_closed",
    "portfolio_holdings_history",
    "portfolio_transactions",
)
WRITE_TOOLS = (
    "portfolio_create",
    "portfolio_edit",
    "portfolio_delete",
    "portfolio_add_transaction",
    "portfolio_add_transactions",
    "portfolio_edit_transaction",
    "portfolio_delete_transaction",
    "portfolio_corporate_action",
    "portfolio_confirm_price",
    "portfolio_link_cointracking",
    "price_supply",
)

TransactionType = Literal[
    "buy", "sell", "delivery_in", "delivery_out", "dividend", "split", "corporate_action"
]


def _up(value: str | None) -> str | None:
    return value.strip().upper() if value and value.strip() else None


def instrument_input(
    instrument_id: int | None = None,
    isin: str | None = None,
    wkn: str | None = None,
    symbol: str | None = None,
    exchange: str | None = None,
    coin: str | None = None,
    type: InstrumentType | None = None,
) -> InstrumentInput | None:
    """None when nothing names an instrument."""
    if not any((instrument_id, isin, wkn, symbol, coin)):
        if exchange:
            raise ValueError("An exchange alone names no instrument; add a symbol.")
        return None
    return InstrumentInput(
        instrument_id=instrument_id,
        isin=_up(isin),
        wkn=_up(wkn),
        symbol=symbol.strip() if symbol and symbol.strip() else None,
        exchange=_up(exchange),
        coin=_up(coin),
        type=type,
    )


#: Items per batch booking; a larger import is split over several calls.
MAX_BATCH = 500

_INSTRUMENT_KEYS = ("instrument_id", "isin", "wkn", "symbol", "exchange", "coin")
_BOOKING_KEYS = (
    "type",
    "date",
    "quantity",
    "price",
    "currency",
    "fees",
    "taxes",
    "note",
    "external_ref",
    "provisional",
    "replaces",
)


def batch_item(portfolio_id: int, item: Any) -> TransactionInput | str:
    """One item of a batch booking as a validated input, or the reason it
    is invalid (it then fails alone)."""
    if not isinstance(item, dict):
        return "The item is not an object."
    unknown = (
        set(item)
        - set(_INSTRUMENT_KEYS)
        - set(_BOOKING_KEYS)
        - {
            "instrument_type",
            "portfolio_id",
        }
    )
    if unknown:
        return "Unknown field(s): " + ", ".join(sorted(unknown)) + "."
    if item.get("portfolio_id") not in (None, portfolio_id):
        return f"The item names portfolio {item['portfolio_id']}, the call {portfolio_id}."
    try:
        inst = _required(
            instrument_input(
                **{k: item.get(k) for k in _INSTRUMENT_KEYS}, type=item.get("instrument_type")
            )
        )
        fields = {k: item[k] for k in _BOOKING_KEYS if item.get(k) is not None}
        if isinstance(fields.get("external_ref"), str):
            fields["external_ref"] = fields["external_ref"].strip() or None
        return TransactionInput(portfolio_id=portfolio_id, instrument=inst, **fields)
    except ValidationError as exc:
        return "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in exc.errors()
        )
    except (ValueError, TypeError) as exc:
        return str(exc)


def _required(inp: InstrumentInput | None) -> InstrumentInput:
    if inp is None:
        raise ValueError("Name the instrument by instrument_id, isin, wkn, symbol or coin.")
    return inp


def register_portfolio_tools(server: MCPServer, service: PortfolioService) -> None:
    # ------------------------------------------------------------ portfolios

    @server.tool(annotations=WRITE)
    async def portfolio_create(
        name: str, broker: str | None = None, base_currency: str = "EUR"
    ) -> dict[str, Any]:
        """Create a portfolio of transactions: a name, the bank or broker
        (free text) and the base currency all values are converted into."""
        return await guard(
            lambda: service.create_portfolio(
                PortfolioInput(name=name, broker=broker, base_currency=base_currency)
            )
        )

    @server.tool(annotations=WRITE)
    async def portfolio_edit(
        portfolio_id: int,
        name: str | None = None,
        broker: str | None = None,
        base_currency: str | None = None,
    ) -> dict[str, Any]:
        """Rename a portfolio or change its bank/broker or base currency."""
        return await guard(
            lambda: service.edit_portfolio(portfolio_id, name, broker, base_currency)
        )

    @server.tool(annotations=DELETE)
    async def portfolio_delete(
        portfolio_id: int, delete_transactions: bool = False
    ) -> dict[str, Any]:
        """Delete a portfolio by its ID. A portfolio with transactions is only
        deleted with delete_transactions true, and its transactions with it.
        Deleting the linked CoinTracking portfolio unlinks CoinTracking."""
        return await guard(lambda: service.delete_portfolio(portfolio_id, delete_transactions))

    @server.tool(annotations=WRITE)
    async def portfolio_link_cointracking(
        name: str = "CoinTracking", base_currency: str = "EUR"
    ) -> dict[str, Any]:
        """Link the owner's CoinTracking account as a read-only portfolio whose
        positions come from CoinTracking's balances. Keep each coin either
        there or in a portfolio of transactions: a coin in both is flagged as
        possibly counted twice."""
        return await guard(lambda: service.link_cointracking(name, base_currency))

    # ----------------------------------------------------------------- reads

    @server.tool(annotations=READ)
    async def portfolio_list(
        portfolio_id: int | None = None, total_currency: str | None = None
    ) -> dict[str, Any]:
        """Portfolios with their open positions (quantity, open FIFO lots,
        cost, current price with source and time, value in the base
        currency, gain, share, flags) and totals. Totals that leave out or
        cannot fully count a position say so in totals.incomplete, naming it.
        Without portfolio_id: all portfolios and an overall total."""
        return await guard(lambda: service.portfolio_list(portfolio_id, _up(total_currency)))

    @server.tool(annotations=READ)
    async def portfolio_closed(
        portfolio_id: int | None = None,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
    ) -> dict[str, Any]:
        """Closed positions per closed FIFO lot, partly closed ones included:
        holding period, quantity, cost, proceeds, fees and realised result
        in the base currency."""
        return await guard(
            lambda: service.closed(
                portfolio_id, instrument_input(instrument_id, isin, wkn, symbol, exchange, coin)
            )
        )

    @server.tool(annotations=READ)
    async def portfolio_holdings_history(
        portfolio_id: int,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
        valuation_dates: list[dt.date] | None = None,
    ) -> dict[str, Any]:
        """Which instrument was held when, in which quantity and at which
        cost, from the transactions. cost is in the portfolio's base
        currency, each lot converted at the ECB rate of the day it was
        opened, as in portfolio_list; cost_booked_in gives it per booking
        currency, and cost_missing says why cost is empty (unknown_cost,
        no_exchange_rate). An instrument's history includes the
        instruments it came from by a corporate action. With
        valuation_dates (at most 12), the holdings on those days are valued
        with closing prices fetched now from the services, not stored."""
        return await guard(
            lambda: service.holdings_history(
                portfolio_id,
                instrument_input(instrument_id, isin, wkn, symbol, exchange, coin),
                valuation_dates,
            )
        )

    @server.tool(annotations=READ)
    async def portfolio_transactions(
        portfolio_id: int | None = None,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
        type: TransactionType | None = None,
        provisional: bool | None = None,
        start: dt.date | None = None,
        end: dt.date | None = None,
    ) -> dict[str, Any]:
        """Transactions, filtered by portfolio, instrument (including the
        instruments it came from), type, date range, or provisional (true:
        only provisional ones, false: only confirmed ones)."""
        return await guard(
            lambda: service.transactions(
                portfolio_id,
                instrument_input(instrument_id, isin, wkn, symbol, exchange, coin),
                type,
                provisional,
                start,
                end,
            )
        )

    # ---------------------------------------------------------- bookings

    @server.tool(annotations=WRITE)
    async def portfolio_add_transaction(
        portfolio_id: int,
        type: BookingType,
        date: dt.date,
        quantity: float,
        price: float | None = None,
        currency: str | None = None,
        fees: float = 0.0,
        taxes: float = 0.0,
        note: str | None = None,
        external_ref: str | None = None,
        provisional: bool = False,
        replaces: int | None = None,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
        instrument_type: InstrumentType | None = None,
    ) -> dict[str, Any]:
        """Book a buy, sell, delivery in or out, or dividend. Name the
        instrument by ISIN, WKN, symbol and exchange (MIC), coin, or a stored
        instrument_id; a new one is resolved once and stored. price is per
        unit in currency (GBX for pence); fees and taxes are totals in the
        major currency (pounds, also when the price is in GBX). A delivery
        in without price has an unknown cost. external_ref (e.g. a confirmation ID) is unique per
        portfolio: a second booking with it books nothing and returns the
        existing one. A booking with external_ref replaces a provisional
        transaction: the one named in replaces, or else the only provisional
        one with the same instrument, type and quantity within the configured
        days."""
        return await guard(
            lambda: service.add_transaction(
                TransactionInput(
                    portfolio_id=portfolio_id,
                    instrument=_required(
                        instrument_input(
                            instrument_id, isin, wkn, symbol, exchange, coin, instrument_type
                        )
                    ),
                    type=type,
                    date=date,
                    quantity=quantity,
                    price=price,
                    currency=currency,
                    fees=fees,
                    taxes=taxes,
                    note=note,
                    external_ref=external_ref.strip() if external_ref else None,
                    provisional=provisional,
                    replaces=replaces,
                )
            )
        )

    @server.tool(annotations=WRITE)
    async def portfolio_add_transactions(
        portfolio_id: int, transactions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Book many transactions in one call (for example everything read
        from a bank's export), in the given order, each with the same checks
        and replacement rules as portfolio_add_transaction. Each item has
        that tool's fields: type, date, quantity, price, currency, fees,
        taxes, note, external_ref, provisional, replaces, and the instrument
        as instrument_id, isin, wkn, symbol, exchange, coin or
        instrument_type; portfolio_id is taken from here. data.results has
        one entry per item, in order: status booked, replaced_provisional,
        duplicate (refused, with the existing transaction) or failed (with
        the error); a failed item does not stop the others. Run it again with
        the same external references and nothing is booked twice."""

        async def run() -> dict[str, Any]:
            if not transactions:
                raise ValueError("transactions is empty.")
            if len(transactions) > MAX_BATCH:
                raise ValueError(f"At most {MAX_BATCH} transactions per call.")
            return await service.add_transactions(
                portfolio_id, [batch_item(portfolio_id, item) for item in transactions]
            )

        return await guard(run)

    @server.tool(annotations=WRITE)
    async def portfolio_edit_transaction(
        transaction_id: int,
        type: BookingType | None = None,
        date: dt.date | None = None,
        quantity: float | None = None,
        price: float | None = None,
        currency: str | None = None,
        fees: float | None = None,
        taxes: float | None = None,
        note: str | None = None,
        external_ref: str | None = None,
        provisional: bool | None = None,
        ratio_from: float | None = None,
        ratio_to: float | None = None,
    ) -> dict[str, Any]:
        """Change a transaction by its ID; only the fields given change (an
        empty note or external_ref clears it). Adding the cost of a delivery
        in later is an edit of its price and currency. Reports the
        transaction before and after."""
        return await guard(
            lambda: service.edit_transaction(
                transaction_id,
                {
                    "type": type,
                    "date": date,
                    "quantity": quantity,
                    "price": price,
                    "currency": currency,
                    "fees": fees,
                    "taxes": taxes,
                    "note": note,
                    "external_ref": external_ref,
                    "provisional": provisional,
                    "ratio_from": ratio_from,
                    "ratio_to": ratio_to,
                },
            )
        )

    @server.tool(annotations=DELETE)
    async def portfolio_delete_transaction(transaction_id: int) -> dict[str, Any]:
        """Delete a transaction by its ID (never by search). Refused when later
        sells would then exceed the holdings."""
        return await guard(lambda: service.delete_transaction(transaction_id))

    @server.tool(annotations=WRITE)
    async def portfolio_corporate_action(
        portfolio_id: int,
        date: dt.date,
        ratio_from: float,
        ratio_to: float,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
        new_instrument_id: int | None = None,
        new_isin: str | None = None,
        new_wkn: str | None = None,
        new_symbol: str | None = None,
        new_exchange: str | None = None,
        note: str | None = None,
        external_ref: str | None = None,
    ) -> dict[str, Any]:
        """Record a split or reverse split (no new instrument), or a corporate
        action with a change of instrument (reverse split with a new ISIN,
        renaming, exchange). ratio_from old units become ratio_to new units,
        e.g. 10 → 1. Open FIFO lots move with converted quantity and
        unchanged total cost; the instruments stay linked, and the reference
        value of the plausibility check is reset."""

        async def run() -> dict[str, Any]:
            old = _required(instrument_input(instrument_id, isin, wkn, symbol, exchange, coin))
            new = instrument_input(new_instrument_id, new_isin, new_wkn, new_symbol, new_exchange)
            return await service.corporate_action(
                portfolio_id,
                old,
                date,
                ratio_from,
                ratio_to,
                new,
                note,
                external_ref.strip() if external_ref else None,
            )

        return await guard(run)

    @server.tool(annotations=WRITE)
    async def portfolio_confirm_price(
        reason: str,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
        portfolio_id: int | None = None,
    ) -> dict[str, Any]:
        """Confirm a price jump flagged by the plausibility check as real,
        with the reason. The position counts in totals again; the
        confirmation holds only for the current reference value, so a later
        jump is checked again."""
        return await guard(
            lambda: service.confirm_price(
                _required(instrument_input(instrument_id, isin, wkn, symbol, exchange, coin)),
                reason,
                portfolio_id,
            )
        )

    @server.tool(annotations=WRITE)
    async def price_supply(
        price: float,
        currency: str,
        source: str,
        time: dt.datetime,
        instrument_id: int | None = None,
        isin: str | None = None,
        wkn: str | None = None,
        symbol: str | None = None,
        exchange: str | None = None,
        coin: str | None = None,
    ) -> dict[str, Any]:
        """Supply a price for an instrument no active service prices, e.g.
        from the bank's depot holdings: price, currency (GBX for pence),
        source (free text) and the time of the price. It counts only while
        no active service has a price, and is flagged stale after the
        configured number of trading days. Never fetch it by scraping a web
        page."""
        return await guard(
            lambda: service.supply_price(
                SuppliedPriceInput(
                    instrument=_required(
                        instrument_input(instrument_id, isin, wkn, symbol, exchange, coin)
                    ),
                    price=price,
                    currency=currency,
                    source=source,
                    time=time,
                )
            )
        )
