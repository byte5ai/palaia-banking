"""Twelve Data: search, quotes and daily history for stocks, ETFs and funds
(key required; the owner's own plan).

API: ``https://api.twelvedata.com`` with the key in the header
``Authorization: apikey <key>`` (the documented recommended method), so the
key never appears in a URL. Each call below costs 1 API credit.

- ``/symbol_search``: ticker, name or ISIN → listings with symbol, MIC,
  currency and instrument type. ISIN values themselves are only returned
  with Twelve Data's ISIN add-on, so results carry none.
- ``/quote``: latest bar (``interval=1day``) with previous close.
- ``/time_series``: daily bars (``interval=1day``), split-adjusted
  (``adjust=splits``, Twelve Data's default), oldest first.

Instruments are addressed by ``symbol`` or ``isin`` plus ``mic_code``:
Twelve Data uses ISO 10383 MICs directly (XETR, XFRA, XSTU, XLON, BCXE for
Cboe Europe, …), so no exchange table is needed.

Errors come as JSON ``{"code": …, "message": …, "status": "error"}``, with
the code as HTTP status or inside an HTTP 200 answer: 400 invalid
parameters, 401 key refused, 403 not in the plan, 404 not found, 429 API
credits used up (per minute; Basic also 800 a day). The provider's message
is not passed on.

Units: Twelve Data marks minor units in its currency field ("GBp" for
London listings quoted in pence, "ZAc" for Johannesburg cents, seen in its
symbol search on 2026-12-11); other listings carry their ISO code, also on
London (for example EUR). Its notation is taken as given.

Terms (docs/providers/twelvedata.md): storing or caching is forbidden
"beyond permitted timeframes specified in the Documentation", which names
none; under plan rule 3g the add-on keeps answers only as a short in-memory
cache, and every result says so in ``metadata.extras.storage_allowed``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, ClassVar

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
from ..units import resolve_unit
from .base import (
    Adapter,
    AdapterError,
    Coverage,
    Credential,
    NotCovered,
    QuotaExceeded,
    Result,
)

BASE = "https://api.twelvedata.com"
KEY = "TWELVEDATA_API_KEY"
#: Most bars one time_series call returns (documented maximum).
MAX_BARS = 5000
#: Cache only, never stored (plan rule 3g).
STORAGE = {"storage_allowed": False}

#: Twelve Data's instrument types (quote and time_series documentation) →
#: standard type. Anything else is "other".
_TYPES: dict[str, InstrumentType] = {
    "common stock": "stock",
    "preferred stock": "stock",
    "american depositary receipt": "stock",
    "global depositary receipt": "stock",
    "depositary receipt": "stock",
    "reit": "stock",
    "etf": "etf",
    "mutual fund": "fund",
    "closed-end fund": "fund",
    "bond fund": "fund",
    "bond": "bond",
    "warrant": "warrant",
    "index": "index",
    "digital currency": "crypto",
    "physical currency": "currency",
}


def _type(value: Any) -> InstrumentType:
    return _TYPES.get(str(value or "").strip().lower(), "other")


class TwelveData(Adapter):
    name: ClassVar[str] = "twelvedata"
    title: ClassVar[str] = "Twelve Data"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env=KEY, label="Twelve Data API key"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: Twelve Data, under the owner's own Twelve Data plan, for internal use "
        "only; not to be passed on. Results may not be stored beyond a short cache.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument", "quote", "history"),
        markets=(
            "Exchanges by MIC, depending on the plan: the free Basic plan has US stocks and "
            "ETFs only; from Grow, Xetra, Frankfurt, Stuttgart, London, Euronext and others at "
            "end of day; current European prices through the Cboe Europe data add-on. Daily "
            "history only."
        ),
        instrument_types=("stock", "etf", "fund", "bond", "warrant"),
        limits=(
            "Personal, non-commercial use; do not share the key. Free Basic plan: 8 API "
            "credits a minute and 800 a day (a search, quote or daily history costs 1), and "
            "Twelve Data's pricing page licenses it only for testing, evaluation and "
            "development. Paid plans from 29 USD a month; Twelve Data's pricing page allows "
            "programmatic processing only from the Ultra plan. The add-on keeps to 8 calls a "
            "minute and stores nothing beyond a one-minute cache."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/twelvedata.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (8, 60.0)
    cache_ttl: ClassVar[float | None] = 60.0

    # ------------------------------------------------------------- shared

    async def _api(self, path: str, params: dict[str, Any], what: str) -> Any:
        """GET one endpoint. Only answers without an error are cached, so a
        refused call is never repeated from the cache."""
        cache_key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        if self.cache is not None:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        headers = {"Authorization": f"apikey {self.secret(KEY) or ''}"}
        response = await self.get(f"{BASE}/{path}", params=params, headers=headers)
        body = _body(self.title, response)
        _raise_for_error(self.title, response.status_code, body, what)
        if self.cache is not None:
            self.cache.put(cache_key, body)
        return body

    def _instrument_params(self, ref: InstrumentRef) -> dict[str, Any]:
        if ref.isin:
            params: dict[str, Any] = {"isin": ref.isin}
        elif ref.symbol:
            params = {"symbol": ref.symbol}
        else:
            raise NotCovered(f"{self.title}: name the security by ISIN or symbol.")
        if ref.exchange:
            params["mic_code"] = ref.exchange
        return params

    def _unit(self, reported: Any, where: str) -> tuple[str, str]:
        try:
            return resolve_unit(str(reported or ""))
        except ValueError as exc:
            raise NotCovered(f"{self.title}: no usable currency for {where}.") from exc

    def _check_listing(self, ref: InstrumentRef, mic: Any, where: str) -> list[Any]:
        """Twelve Data must answer for the exchange asked for; without one,
        say which listing it chose."""
        if ref.exchange:
            if mic and mic != ref.exchange:
                raise NotCovered(
                    f"{self.title}: answered for {mic} instead of {ref.exchange} ({where})."
                )
            return []
        venue = mic or "an unnamed exchange"
        return [
            self.warn(
                "assumption",
                f"No exchange given; Twelve Data chose the listing on {venue} for {where}. "
                "Name the exchange (MIC) for another listing.",
            )
        ]

    # ------------------------------------------------------ search_instrument

    def search_instrument_params(self, request: SearchRequest) -> dict[str, Any]:
        # symbol_search has no type filter; asking for more rows leaves enough
        # after filtering by type here.
        size = request.limit if request.type is None else min(120, request.limit * 4)
        return {"symbol": request.query.strip(), "outputsize": size}

    async def search_instrument_fetch(self, params: dict[str, Any]) -> Any:
        return await self._api("symbol_search", params, repr(params["symbol"]))

    def search_instrument_transform(self, raw: Any, request: SearchRequest) -> Result:
        rows = raw.get("data") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise AdapterError(f"{self.title}: unexpected search answer.")
        if not rows:
            raise NotCovered(f"{self.title}: nothing found for {request.query!r}.")
        instruments: list[Instrument] = []
        dropped = 0
        for row in rows:
            try:
                kind = _type(row.get("instrument_type"))
                if request.type is not None and kind != request.type:
                    continue
                currency, unit = resolve_unit(str(row["currency"]))
                instruments.append(
                    Instrument(
                        symbol=str(row["symbol"]),
                        name=row.get("instrument_name"),
                        exchange=row.get("mic_code") or None,
                        currency=currency,
                        type=kind,
                        provider_symbol=str(row["symbol"]),
                        extras={
                            "twelvedata_exchange": row.get("exchange"),
                            "twelvedata_country": row.get("country"),
                            "twelvedata_instrument_type": row.get("instrument_type"),
                            "twelvedata_price_unit": unit,
                        },
                    )
                )
            except (AttributeError, KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = []
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} search result(s) left out."))
        if not instruments:
            raise NotCovered(f"{self.title}: no usable result for {request.query!r}.")
        return Result(
            data=SearchResult(instruments=instruments[: request.limit]),
            warnings=warnings,
            extras=dict(STORAGE),
        )

    # ------------------------------------------------------------------ quote

    def quote_params(self, request: QuoteRequest) -> dict[str, Any]:
        return {**self._instrument_params(request.instrument), "interval": "1day"}

    async def quote_fetch(self, params: dict[str, Any]) -> Any:
        return await self._api("quote", params, _what(params))

    def quote_transform(self, raw: Any, request: QuoteRequest) -> Result:
        ref = request.instrument
        if not isinstance(raw, dict):
            raise AdapterError(f"{self.title}: unexpected quote answer.")
        where = ref.label()
        close = _num(raw.get("close"))
        if close is None:
            raise NotCovered(f"{self.title}: no current price for {where}.")
        currency, unit = self._unit(raw.get("currency"), where)
        warnings = self._check_listing(ref, raw.get("mic_code"), where)
        stamp = raw.get("last_quote_at") or raw.get("timestamp")
        market_open = raw.get("is_market_open")
        try:
            quote = Quote(
                instrument=Instrument(
                    symbol=str(raw.get("symbol") or ref.symbol or ref.isin),
                    name=raw.get("name"),
                    isin=ref.isin,
                    exchange=raw.get("mic_code") or ref.exchange,
                    currency=currency,
                    provider_symbol=raw.get("symbol"),
                ),
                price=Price(value=close, currency=currency, unit=unit),
                time=datetime.fromtimestamp(int(stamp), UTC) if stamp is not None else None,
                kind="close" if market_open is False else "last",
                previous_close=_num(raw.get("previous_close")),
                open=_num(raw.get("open")),
                high=_num(raw.get("high")),
                low=_num(raw.get("low")),
                volume=_num(raw.get("volume")),
                extras={
                    "twelvedata_exchange": raw.get("exchange"),
                    "twelvedata_change": _num(raw.get("change")),
                    "twelvedata_change_pct": _num(raw.get("percent_change")),
                    "twelvedata_market_open": market_open,
                },
            )
        except (TypeError, ValueError, OverflowError, ValidationError) as exc:
            raise AdapterError(f"{self.title}: the quote for {where} is malformed.") from exc
        return Result(data=quote, warnings=warnings, extras=dict(STORAGE))

    # ---------------------------------------------------------------- history

    def history_params(self, request: HistoryRequest) -> dict[str, Any]:
        if request.interval != "1d":
            raise NotCovered(f"{self.title}: the add-on fetches daily bars only.")
        params = {
            **self._instrument_params(request.instrument),
            "interval": "1day",
            "order": "asc",
            "adjust": "splits",
            "outputsize": MAX_BARS,
        }
        if request.start:
            params["start_date"] = request.start.isoformat()
        if request.end:
            # Asked one day further and cut below, so the end day is included
            # whichever way Twelve Data treats end_date.
            params["end_date"] = (request.end + timedelta(days=1)).isoformat()
        return params

    async def history_fetch(self, params: dict[str, Any]) -> Any:
        return await self._api("time_series", params, _what(params))

    def history_transform(self, raw: Any, request: HistoryRequest) -> Result:
        ref = request.instrument
        where = ref.label()
        meta = raw.get("meta") if isinstance(raw, dict) else None
        values = raw.get("values") if isinstance(raw, dict) else None
        if not isinstance(meta, dict) or not isinstance(values, list):
            raise AdapterError(f"{self.title}: unexpected history answer.")
        currency, unit = self._unit(meta.get("currency"), where)
        warnings = self._check_listing(ref, meta.get("mic_code"), where)
        bars: list[Bar] = []
        dropped = 0
        for row in values:
            try:
                day = date.fromisoformat(str(row["datetime"])[:10])
                if (request.start and day < request.start) or (request.end and day > request.end):
                    continue
                close = _num(row.get("close"))
                if close is None:
                    raise ValueError("no close")
                bars.append(
                    Bar(
                        time=datetime.combine(day, time(), UTC),
                        open=_num(row.get("open")),
                        high=_num(row.get("high")),
                        low=_num(row.get("low")),
                        close=close,
                        volume=_num(row.get("volume")),
                    )
                )
            except (AttributeError, KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
        bars.sort(key=lambda b: b.time)
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed bar(s) left out."))
        if not bars:
            raise NotCovered(f"{self.title}: no bars for {where} in this period.")
        symbol = str(meta.get("symbol") or ref.symbol or ref.isin)
        return Result(
            data=History(
                instrument=Instrument(
                    symbol=symbol,
                    isin=ref.isin,
                    exchange=meta.get("mic_code") or ref.exchange,
                    currency=currency,
                    type=_type(meta.get("type")),
                    provider_symbol=meta.get("symbol"),
                    extras={"twelvedata_exchange": meta.get("exchange")},
                ),
                interval="1d",
                currency=currency,
                unit=unit,
                bars=bars,
                extras={"twelvedata_adjusted_for": "splits"},
            ),
            warnings=warnings,
            extras=dict(STORAGE),
        )


def _what(params: dict[str, Any]) -> str:
    name = params.get("isin") or params.get("symbol") or "?"
    mic = params.get("mic_code")
    return f"{name} on {mic}" if mic else str(name)


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _body(title: str, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        if response.status_code == 429:
            raise QuotaExceeded(f"{title}: API credits used up; try again in a minute.") from None
        raise AdapterError(f"{title}: HTTP {response.status_code}, answer is not JSON.") from None


def _raise_for_error(title: str, status: int, body: Any, what: str) -> None:
    """Map an error answer to the add-on's errors. The provider's own message
    is not passed on; only its code decides."""
    is_error = isinstance(body, dict) and body.get("status") == "error"
    if status == 200 and not is_error:
        return
    code = body.get("code") if is_error else None
    if not isinstance(code, int) or isinstance(code, bool):
        code = status
    if code == 401:
        raise AdapterError(f"{title}: the API key was refused; check it in the settings.")
    if code == 403:
        raise AdapterError(f"{title}: the plan does not include this data ({what}).")
    if code == 404:
        raise NotCovered(f"{title}: no data for {what}.")
    if code == 429:
        raise QuotaExceeded(
            f"{title}: the plan's API credits are used up (per minute; on the free Basic "
            "plan also 800 a day, reset at midnight UTC)."
        )
    if code == 400:
        raise AdapterError(f"{title}: the request for {what} was refused as invalid.")
    raise AdapterError(f"{title}: error {code} for {what}.")
