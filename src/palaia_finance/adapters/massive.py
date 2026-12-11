"""Massive (formerly Polygon.io): search, previous close and daily history
for US stocks and ETFs (key required; the owner's own plan).

API: https://api.massive.com, the key as ``Authorization: Bearer`` header
(so it never appears in a URL). Docs read 2026-12-11.

- ``/v3/reference/tickers`` (search, ``cusip``): ticker, name, type,
  primary exchange (MIC), currency, FIGIs. All Stocks plans.
- ``/v2/aggs/ticker/{ticker}/prev``: the previous trading day's bar. All
  Stocks plans; the snapshot endpoints are not in the free Stocks Basic
  plan, so the adapter does not use them.
- ``/v2/aggs/ticker/{ticker}/range/1/day/{from}/{to}``: daily bars,
  split-adjusted by default, as traded with ``adjusted=false``. The
  ``history`` tool keeps the split-adjusted default (a series without
  jumps at splits); a caller that pairs closes with the shares held at the
  time (the portfolio's past valuations) asks for ``as_traded``. Basic: two
  years back.

Errors: 401 unknown or missing key; 403 with status ``NOT_AUTHORIZED`` when
the plan does not include the data or the period (on Basic a trading day is
served from 8:15 PM New York time); 429 when the plan's calls per minute
(Basic: 5) are used up.

Times: a daily bar's ``t`` is the start of its window, which Massive has
put at midnight, at the 4 PM close or (from 2026-12-07) at 9 PM New York
time on the evening before. All three fall on the trading day's date in
UTC, so the UTC date of ``t`` is the bar's date.

Units: US listings trade in US dollars, no minor units.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, ClassVar
from urllib.parse import quote as urlquote

import httpx
from pydantic import ValidationError

from ..models import (
    Bar,
    History,
    HistoryRequest,
    Instrument,
    InstrumentRef,
    InstrumentType,
    Price,
    Quote,
    QuoteRequest,
    SearchRequest,
    SearchResult,
)
from ..units import check_currency
from .base import (
    Adapter,
    AdapterError,
    Coverage,
    Credential,
    NotCovered,
    QuotaExceeded,
    Result,
)

BASE = "https://api.massive.com"
CURRENCY = "USD"

#: Every Massive result: not to be stored. The Market Data Terms require
#: ending use and deleting stored copies within 30 days after the licence
#: ends, which the add-on cannot see; so the restrictive reading applies
#: (plan 3g): prices, valuation references, instrument data and the
#: symbols of watchlist instruments from Massive are never written to disk.
NOT_STORABLE: dict[str, Any] = {"storage_allowed": False}

#: Operating MICs of US equity venues (ISO 10383). Massive covers US markets
#: only; a request for any other exchange is not covered.
US_MICS = frozenset(
    {
        "XNYS",
        "XNAS",
        "XASE",
        "ARCX",
        "BATS",
        "BATY",
        "EDGA",
        "EDGX",
        "IEXG",
        "MEMX",
        "XCHI",
        "XCIS",
        "XBOS",
        "XPHL",
        "LTSE",
        "EPRL",
    }
)

#: Massive ticker type codes (its knowledge base, read 2026-12-11) → standard
#: types. Codes not listed here become "other"; the code stays in extras.
_TYPES: dict[str, InstrumentType] = {
    "CS": "stock",
    "PFD": "stock",
    "ADRC": "stock",
    "ADRP": "stock",
    "ETF": "etf",
    "ETV": "etf",
    "FUND": "fund",
    "BOND": "bond",
    "WARRANT": "warrant",
}

#: Search filters Massive can apply itself: one standard type, one code.
_TYPE_PARAM: dict[str, str] = {"etf": "ETF", "fund": "FUND", "bond": "BOND", "warrant": "WARRANT"}

#: A trading day reaches the free plan at 8:15 PM New York time. Counted
#: from UTC with the winter offset (5 h), so in summer one hour late, never
#: early.
_DAY_COMPLETE_AFTER = timedelta(hours=5 + 20, minutes=15)
DEFAULT_HISTORY_DAYS = 365
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def last_complete_day(now: datetime | None = None) -> date:
    """The latest trading date the free plan serves at ``now`` (UTC)."""
    now = now or datetime.now(UTC)
    return (now.astimezone(UTC) - _DAY_COMPLETE_AFTER).date()


def _bar_date(t: Any) -> date:
    """The trading date of a daily bar from its millisecond ``t``."""
    if isinstance(t, bool) or not isinstance(t, int | float):
        raise ValueError("no timestamp")
    return datetime.fromtimestamp(t / 1000, UTC).date()


def _as_isin(query: str) -> str | None:
    text = query.strip().upper()
    return text if _ISIN.match(text) else None


def _cusip_of(isin: str) -> str | None:
    """The CUSIP inside a US ISIN (ISO 6166: country code, CUSIP, check
    digit); None for ISINs of other countries."""
    return isin[2:11] if isin.startswith("US") else None


class Massive(Adapter):
    name: ClassVar[str] = "massive"
    title: ClassVar[str] = "Massive"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env="MASSIVE_API_KEY", label="Massive API key"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: Massive, under the owner's own Massive plan, for the owner's personal, "
        "non-commercial use only. Quotes are the previous trading day's close.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument", "quote", "history"),
        markets="US stocks and ETFs only (NYSE, Nasdaq and the other US exchanges).",
        instrument_types=("stock", "etf", "fund"),
        limits=(
            "Individual plans are for your own personal, non-commercial use only, with "
            "non-professional status; do not share the key or the data. Your AI provider "
            "must not train on your conversations. Free Stocks Basic plan: 5 calls a "
            "minute, end-of-day data from 8:15 PM New York time, two years of history (a "
            "quote or a daily history costs 1 call, an ISIN 1 more). Paid plans from 29 "
            "USD a month have no call limit."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/massive.md"
    #: Massive enforces its own per-minute limit (Basic: 5) with HTTP 429,
    #: which the adapter reports and never retries; paid plans have none, so
    #: the add-on sets no lower limit of its own.
    rate_limit: ClassVar[tuple[int, float] | None] = None
    #: Answers are kept in memory for a minute and never written to disk:
    #: every result says storage_allowed false (docs/providers/massive.md).
    cache_ttl: ClassVar[float | None] = 60.0

    # ------------------------------------------------------------- shared

    async def _api(self, path: str, params: dict[str, Any], what: str) -> Any:
        key = self.secret("MASSIVE_API_KEY") or ""
        cache_key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        response = await self.get(
            f"{BASE}{path}",
            params=params,
            headers={"Authorization": f"Bearer {key}"},
            cache_key=cache_key,
        )
        _raise_for_status(self.title, response, what)
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc
        if isinstance(body, dict) and body.get("status") == "NOT_AUTHORIZED":
            raise AdapterError(_not_in_plan(self.title, what))
        if isinstance(body, dict) and body.get("status") == "ERROR":
            raise AdapterError(f"{self.title}: the service reported an error for {what}.")
        return body

    async def _resolve(self, ref: InstrumentRef) -> dict[str, Any]:
        """Turn an InstrumentRef into a Massive ticker. An ISIN without a
        symbol costs one reference call."""
        if ref.exchange is not None and ref.exchange not in US_MICS:
            raise NotCovered(f"{self.title}: US markets only, not {ref.exchange}.")
        if ref.symbol:
            return {
                "ticker": ref.symbol.strip().upper(),
                "mic": ref.exchange,
                "isin": ref.isin,
                "assumed_us": ref.exchange is None,
            }
        assert ref.isin is not None
        cusip = _cusip_of(ref.isin)
        if cusip is None:
            raise NotCovered(f"{self.title}: US markets only, no listing of {ref.isin}.")
        body = await self._api(
            "/v3/reference/tickers",
            {"cusip": cusip, "market": "stocks", "active": "true", "limit": 10},
            f"ISIN {ref.isin}",
        )
        rows = [r for r in _results(body) if isinstance(r, dict) and r.get("ticker")]
        if ref.exchange:
            rows = [r for r in rows if r.get("primary_exchange") == ref.exchange]
        if not rows:
            where = f" on {ref.exchange}" if ref.exchange else ""
            raise NotCovered(f"{self.title}: no listing of {ref.isin}{where}.")
        row = rows[0]
        return {
            "ticker": str(row["ticker"]),
            "mic": ref.exchange or _mic(row.get("primary_exchange")),
            "isin": ref.isin,
            "row": row,
        }

    def _instrument(self, resolved: dict[str, Any]) -> Instrument:
        row = resolved.get("row") or {}
        return Instrument(
            symbol=resolved["ticker"],
            name=row.get("name"),
            isin=resolved.get("isin"),
            figi=row.get("composite_figi"),
            exchange=resolved.get("mic"),
            currency=CURRENCY,
            type=_TYPES.get(str(row.get("type", "")), "other") if row else "other",
            provider_symbol=resolved["ticker"],
        )

    def _assumed_us_warning(self, resolved: dict[str, Any]) -> list[Any]:
        if resolved.get("assumed_us"):
            return [
                self.warn(
                    "assumption",
                    f"No exchange given; used the US ticker {resolved['ticker']}. Massive "
                    "has US listings only.",
                )
            ]
        return []

    # ------------------------------------------------------ search_instrument

    def search_instrument_params(self, request: SearchRequest) -> dict[str, Any]:
        query = request.query.strip()
        params: dict[str, Any] = {
            "market": "stocks",
            "active": "true",
            "limit": min(100, max(request.limit * 3, 20)),
        }
        if request.type is not None:
            if request.type in _TYPE_PARAM:
                params["type"] = _TYPE_PARAM[request.type]
            elif request.type != "stock":
                raise NotCovered(f"{self.title}: no search for type {request.type}.")
        isin = _as_isin(query)
        if isin is not None:
            cusip = _cusip_of(isin)
            if cusip is None:
                raise NotCovered(f"{self.title}: US markets only, no listing of {isin}.")
            params["cusip"] = cusip
        else:
            params["search"] = query
        return {"params": params, "query": query}

    async def search_instrument_fetch(self, params: dict[str, Any]) -> Any:
        return await self._api("/v3/reference/tickers", params["params"], repr(params["query"]))

    def search_instrument_transform(self, raw: Any, request: SearchRequest) -> Result:
        if not isinstance(raw, dict):
            raise AdapterError(f"{self.title}: unexpected search answer.")
        isin = _as_isin(request.query)
        rows = _results(raw)
        if not rows:
            raise NotCovered(f"{self.title}: nothing found for {request.query!r}.")
        instruments: list[Instrument] = []
        dropped = 0
        for row in rows:
            try:
                code = str(row.get("type", ""))
                kind = _TYPES.get(code, "other")
                if request.type is not None and kind != request.type:
                    continue
                currency = check_currency(
                    str(row.get("currency_symbol") or row.get("currency_name") or CURRENCY)
                )
                instruments.append(
                    Instrument(
                        symbol=str(row["ticker"]),
                        name=row.get("name"),
                        isin=isin,
                        figi=row.get("composite_figi"),
                        exchange=_mic(row.get("primary_exchange")),
                        currency=currency,
                        type=kind,
                        provider_symbol=str(row["ticker"]),
                        extras={
                            "massive_type": code or None,
                            "massive_share_class_figi": row.get("share_class_figi"),
                            "massive_cik": row.get("cik"),
                        },
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = []
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} search result(s) left out."))
        if not instruments:
            raise NotCovered(f"{self.title}: no usable result for {request.query!r}.")
        return Result(
            data=SearchResult(instruments=instruments[: request.limit]),
            warnings=warnings,
            extras=dict(NOT_STORABLE),
        )

    # ------------------------------------------------------------------ quote

    def quote_params(self, request: QuoteRequest) -> InstrumentRef:
        return request.instrument

    async def quote_fetch(self, ref: InstrumentRef) -> dict[str, Any]:
        resolved = await self._resolve(ref)
        ticker = resolved["ticker"]
        body = await self._api(
            f"/v2/aggs/ticker/{urlquote(ticker, safe='')}/prev", {"adjusted": "true"}, ticker
        )
        return {"resolved": resolved, "body": body}

    def quote_transform(self, raw: dict[str, Any], request: QuoteRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        if not isinstance(body, dict):
            raise AdapterError(f"{self.title}: unexpected quote answer.")
        rows = _results(body)
        if not rows:
            raise NotCovered(f"{self.title}: unknown ticker or no close for {resolved['ticker']}.")
        bar = rows[0]
        try:
            close = _num(bar.get("c"))
            if close is None:
                raise ValueError("no close")
            day = _bar_date(bar.get("t"))
            quote = Quote(
                instrument=self._instrument(resolved),
                price=Price(value=close, currency=CURRENCY, unit=CURRENCY),
                time=datetime.combine(day, time(), UTC),
                kind="close",
                open=_num(bar.get("o")),
                high=_num(bar.get("h")),
                low=_num(bar.get("l")),
                volume=_num(bar.get("v")),
                extras={
                    "massive_trading_day": day.isoformat(),
                    "massive_vwap": _num(bar.get("vw")),
                    "massive_split_adjusted": body.get("adjusted") is not False,
                },
            )
        except (AttributeError, TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(
                f"{self.title}: the close for {resolved['ticker']} is malformed."
            ) from exc
        return Result(
            data=quote, warnings=self._assumed_us_warning(resolved), extras=dict(NOT_STORABLE)
        )

    # ---------------------------------------------------------------- history

    def history_params(self, request: HistoryRequest) -> dict[str, Any]:
        if request.interval != "1d":
            raise NotCovered(f"{self.title}: daily bars only, no {request.interval} bars.")
        end = request.end or last_complete_day()
        start = request.start or end - timedelta(days=DEFAULT_HISTORY_DAYS)
        basis = request.basis or "split_adjusted"
        return {"ref": request.instrument, "start": start, "end": end, "basis": basis}

    async def history_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        resolved = await self._resolve(params["ref"])
        ticker = resolved["ticker"]
        path = (
            f"/v2/aggs/ticker/{urlquote(ticker, safe='')}/range/1/day/"
            f"{params['start'].isoformat()}/{params['end'].isoformat()}"
        )
        adjusted = "true" if params["basis"] == "split_adjusted" else "false"
        body = await self._api(path, {"adjusted": adjusted, "sort": "asc", "limit": 50000}, ticker)
        return {"resolved": resolved, "body": body}

    def history_transform(self, raw: dict[str, Any], request: HistoryRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        if not isinstance(body, dict):
            raise AdapterError(f"{self.title}: unexpected history answer.")
        # The answer's own flag decides, not the request: a missing flag is
        # Massive's default, adjusted.
        basis = "as_traded" if body.get("adjusted") is False else "split_adjusted"
        bars: list[Bar] = []
        dropped = 0
        for row in _results(body):
            try:
                close = _num(row.get("c"))
                if close is None:
                    raise ValueError("no close")
                bars.append(
                    Bar(
                        time=datetime.combine(_bar_date(row.get("t")), time(), UTC),
                        open=_num(row.get("o")),
                        high=_num(row.get("h")),
                        low=_num(row.get("l")),
                        close=close,
                        volume=_num(row.get("v")),
                    )
                )
            except (AttributeError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = self._assumed_us_warning(resolved)
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed bar(s) left out."))
        if body.get("next_url"):
            warnings.append(
                self.warn(
                    "truncated",
                    "Massive returned only the first part of this period; ask for a shorter one.",
                )
            )
        if not bars:
            raise NotCovered(f"{self.title}: no bars for {resolved['ticker']} in this period.")
        return Result(
            data=History(
                instrument=self._instrument(resolved),
                interval=request.interval,
                currency=CURRENCY,
                unit=CURRENCY,
                basis=basis,
                bars=bars,
            ),
            warnings=warnings,
            extras=dict(NOT_STORABLE),
        )


def _results(body: Any) -> list[Any]:
    if not isinstance(body, dict):
        return []
    rows = body.get("results")
    return rows if isinstance(rows, list) else []


def _mic(value: Any) -> str | None:
    text = str(value or "")
    return text if len(text) == 4 and text.isalnum() and text.isupper() else None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _not_in_plan(title: str, what: str) -> str:
    return (
        f"{title}: the plan does not include this data or period ({what}). The free Stocks "
        "Basic plan serves a trading day from 8:15 PM New York time and two years back."
    )


def _raise_for_status(title: str, response: httpx.Response, what: str) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise AdapterError(f"{title}: the API key was refused; check it in the settings.")
    if status == 403:
        raise AdapterError(_not_in_plan(title, what))
    if status == 404:
        raise NotCovered(f"{title}: unknown ticker or no data for {what}.")
    if status == 429:
        raise QuotaExceeded(
            f"{title}: the plan's calls per minute are used up (free Stocks Basic plan: 5)."
        )
    raise AdapterError(f"{title}: HTTP {status}.")
