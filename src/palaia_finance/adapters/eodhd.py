"""EODHD: search, delayed quotes and history for stocks, ETFs, funds and
indices on about 70 exchanges (key required; the owner's own plan).

API: https://eodhd.com/api, ``api_token`` as query parameter, ``fmt=json``.

- ``/search/{query}`` (1 call): ticker, name or ISIN → listings with
  exchange code, currency, ISIN, primary-listing flag. Not with the demo key.
- ``/real-time/{TICKER.EXCHANGE}`` (1 call): delayed snapshot, 15–20 min.
- ``/eod/{TICKER.EXCHANGE}`` (1 call): daily, weekly, monthly bars.
- ``/intraday/{TICKER.EXCHANGE}`` (5 calls): 1m, 5m, 1h bars.

Errors: 401 invalid key, 402 daily calls used up, 403 not in the plan, 404
unknown ticker (charged anyway), 429 minute limit with Retry-After.

Units: EODHD quotes London (LSE) pound listings in pence; its
documentation says so, and the search reports their currency as GBX. London
also lists lines in other currencies (USD, EUR), which the search reports as
such and which are priced in that currency. On LSE the search's currency
decides: GBP or GBX means GBX, any other currency stays as reported. A London
symbol without a search answer costs one search call to learn it. Other
exchanges use the search's currency, else the exchange currency below.
"""

from __future__ import annotations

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
from ..units import minor_unit_venue, resolve_unit
from .base import (
    Adapter,
    AdapterError,
    Coverage,
    Credential,
    NotCovered,
    QuotaExceeded,
    Result,
)

BASE = "https://eodhd.com/api"
DELAY_MINUTES = 15

#: EODHD exchange code → (operating MICs, trading currency), from EODHD's
#: exchanges list (read 2026-12-10). Only exchanges with a MIC are listed.
EXCHANGES: dict[str, tuple[tuple[str, ...], str]] = {
    "US": (("XNAS", "XNYS", "OTCM", "XCBO"), "USD"),
    "LSE": (("XLON",), "GBP"),
    "NEO": (("NEOE",), "CAD"),
    "V": (("XTSX",), "CAD"),
    "TO": (("XTSE",), "CAD"),
    "F": (("XFRA",), "EUR"),
    "STU": (("XSTU",), "EUR"),
    "MU": (("XMUN",), "EUR"),
    "HA": (("XHAN",), "EUR"),
    "DU": (("XDUS",), "EUR"),
    "HM": (("XHAM",), "EUR"),
    "XETRA": (("XETR",), "EUR"),
    "LU": (("XLUX",), "EUR"),
    "VI": (("XWBO",), "EUR"),
    "PA": (("XPAR",), "EUR"),
    "BR": (("XBRU",), "EUR"),
    "SW": (("XSWX",), "CHF"),
    "MC": (("BMEX",), "EUR"),
    "LS": (("XLIS",), "EUR"),
    "AS": (("XAMS",), "EUR"),
    "CO": (("XCSE",), "DKK"),
    "ST": (("XSTO",), "SEK"),
    "OL": (("XOSL",), "NOK"),
    "HE": (("XHEL",), "EUR"),
    "IR": (("XDUB",), "EUR"),
    "PR": (("XPRA",), "CZK"),
    "BUD": (("XBUD",), "HUF"),
    "WAR": (("XWAR",), "PLN"),
    "AT": (("ASEX",), "EUR"),
    "AU": (("XASX",), "AUD"),
    "KO": (("XKRX",), "KRW"),
    "TW": (("XTAI",), "TWD"),
    "SHG": (("XSHG",), "CNY"),
    "SHE": (("XSHE",), "CNY"),
    "JSE": (("XJSE",), "ZAR"),
    "SA": (("BVMF",), "BRL"),
    "MX": (("XMEX",), "MXN"),
}

MIC_TO_CODE: dict[str, str] = {mic: code for code, (mics, _) in EXCHANGES.items() for mic in mics}

#: Exchanges whose home-currency listings EODHD delivers in a minor unit, by
#: documented rule; listings in other currencies there stay as reported.
MINOR_UNIT_EXCHANGES = {"LSE": "GBX"}

INTRADAY = {"1m": "1m", "5m": "5m", "1h": "1h"}
EOD_PERIOD = {"1d": "d", "1w": "w", "1mo": "m"}

_TYPES: dict[str, InstrumentType] = {
    "common stock": "stock",
    "preferred stock": "stock",
    "etf": "etf",
    "etc": "etf",
    "fund": "fund",
    "mutual fund": "fund",
    "index": "index",
    "bond": "bond",
    "currency": "currency",
}


def _primary_mic(code: str) -> str | None:
    entry = EXCHANGES.get(code)
    return entry[0][0] if entry and len(entry[0]) == 1 else None


class Eodhd(Adapter):
    name: ClassVar[str] = "eodhd"
    title: ClassVar[str] = "EODHD"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env="EODHD_API_KEY", label="EODHD API key"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: EODHD, under the owner's own EODHD plan. Delayed quotes lag 15-20 minutes.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument", "quote", "history"),
        markets=(
            "About 70 exchanges, including Xetra, Frankfurt, Stuttgart, Munich, London, "
            "US, Euronext, SIX; no derivatives."
        ),
        instrument_types=("stock", "etf", "fund", "index", "bond"),
        limits=(
            "Personal plans are for your own use only, not for business purposes; do not "
            "share the key. Free plan: 20 calls a day and one year of history (a quote or "
            "a daily history costs 1 call, intraday bars 5, a London symbol 1 more for "
            "its currency). Paid plans from 100,000 calls "
            "a day."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/eodhd.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (300, 60.0)
    cache_ttl: ClassVar[float | None] = 60.0

    # ------------------------------------------------------------- shared

    async def _api(self, path: str, params: dict[str, Any], what: str) -> Any:
        key = self.secret("EODHD_API_KEY") or ""
        query = {**params, "api_token": key, "fmt": "json"}
        cache_key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        response = await self.get(f"{BASE}/{path}", params=query, cache_key=cache_key)
        _raise_for_status(self.title, response, what)
        try:
            return response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc

    async def _resolve(self, ref: InstrumentRef) -> dict[str, Any]:
        """Turn an InstrumentRef into an EODHD ticker plus what is known
        about it. An ISIN costs one search call."""
        if ref.exchange is not None:
            code = MIC_TO_CODE.get(ref.exchange)
            if code is None:
                raise NotCovered(f"{self.title}: no exchange {ref.exchange} at EODHD.")
        else:
            code = None
        if ref.symbol and code:
            return await self._with_listing(
                {
                    "ticker": f"{ref.symbol}.{code}",
                    "code": code,
                    "symbol": ref.symbol,
                    "mic": ref.exchange,
                }
            )
        if ref.symbol and not ref.isin:
            symbol, _, suffix = ref.symbol.partition(".")
            if suffix and suffix.upper() in EXCHANGES:
                return await self._with_listing(
                    {
                        "ticker": f"{symbol}.{suffix.upper()}",
                        "code": suffix.upper(),
                        "symbol": symbol,
                    }
                )
            return {
                "ticker": f"{ref.symbol}.US",
                "code": "US",
                "symbol": ref.symbol,
                "assumed_us": True,
            }
        assert ref.isin is not None
        rows = await self._api(f"search/{urlquote(ref.isin)}", {"limit": 50}, f"ISIN {ref.isin}")
        listings = [r for r in rows if isinstance(r, dict) and r.get("ISIN") == ref.isin]
        if code:
            listings = [r for r in listings if r.get("Exchange") == code]
        if not listings:
            where = f" on {ref.exchange}" if ref.exchange else ""
            raise NotCovered(f"{self.title}: no listing of {ref.isin}{where}.")
        chosen = next((r for r in listings if r.get("isPrimary")), listings[0])
        return {
            "ticker": f"{chosen['Code']}.{chosen['Exchange']}",
            "code": chosen["Exchange"],
            "symbol": chosen["Code"],
            "search_row": chosen,
            "isin": ref.isin,
            "mic": ref.exchange,
        }

    async def _with_listing(self, resolved: dict[str, Any]) -> dict[str, Any]:
        """On an exchange with a minor-unit rule the unit depends on the
        listing's currency, which only the search reports: one search call."""
        code, symbol = resolved["code"], resolved["symbol"]
        if code not in MINOR_UNIT_EXCHANGES:
            return resolved
        rows = await self._api(
            f"search/{urlquote(symbol)}", {"exchange": code, "limit": 50}, resolved["ticker"]
        )
        for row in rows if isinstance(rows, list) else []:
            if (
                isinstance(row, dict)
                and str(row.get("Code", "")).upper() == symbol.upper()
                and row.get("Exchange") == code
            ):
                return {**resolved, "search_row": row}
        raise NotCovered(
            f"{self.title}: currency of {resolved['ticker']} unknown; name the ISIN instead."
        )

    def _unit(self, code: str, search_row: dict[str, Any] | None) -> tuple[str, str]:
        reported = str(search_row.get("Currency") or "") if search_row else ""
        if code in MINOR_UNIT_EXCHANGES:
            try:
                return minor_unit_venue(reported, MINOR_UNIT_EXCHANGES[code])
            except ValueError as exc:
                raise NotCovered(f"{self.title}: currency of the {code} listing unknown.") from exc
        if reported:
            try:
                return resolve_unit(reported)
            except ValueError:
                pass
        entry = EXCHANGES.get(code)
        if entry is None:
            raise NotCovered(f"{self.title}: currency of exchange {code} unknown.")
        return entry[1], entry[1]

    def _instrument(self, resolved: dict[str, Any], currency: str) -> Instrument:
        row = resolved.get("search_row") or {}
        return Instrument(
            symbol=resolved["symbol"],
            name=row.get("Name"),
            isin=resolved.get("isin") or row.get("ISIN"),
            exchange=resolved.get("mic") or _primary_mic(resolved["code"]),
            currency=currency,
            type=_TYPES.get(str(row.get("Type", "")).lower(), "other"),
            provider_symbol=resolved["ticker"],
        )

    def _assumed_us_warning(self, resolved: dict[str, Any]) -> list[Any]:
        if resolved.get("assumed_us"):
            return [
                self.warn(
                    "assumption",
                    f"No exchange given; used the US listing {resolved['ticker']}. Name the "
                    "exchange (MIC) or the ISIN for another listing.",
                )
            ]
        return []

    # ------------------------------------------------------ search_instrument

    def search_instrument_params(self, request: SearchRequest) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": min(50, max(request.limit * 3, 15))}
        type_param = {"stock": "stock", "etf": "etf", "fund": "fund", "index": "index"}
        if request.type is not None:
            if request.type not in type_param:
                raise NotCovered(f"{self.title}: no search for type {request.type}.")
            params["type"] = type_param[request.type]
        return {"query": request.query.strip(), "params": params}

    async def search_instrument_fetch(self, params: dict[str, Any]) -> Any:
        return await self._api(
            f"search/{urlquote(params['query'])}", params["params"], repr(params["query"])
        )

    def search_instrument_transform(self, raw: Any, request: SearchRequest) -> Result:
        if not isinstance(raw, list):
            raise AdapterError(f"{self.title}: unexpected search answer.")
        if not raw:
            raise NotCovered(f"{self.title}: nothing found for {request.query!r}.")
        instruments: list[Instrument] = []
        dropped = 0
        for row in raw:
            try:
                code = str(row["Exchange"])
                currency, unit = self._unit(code, row)
                instruments.append(
                    Instrument(
                        symbol=str(row["Code"]),
                        name=row.get("Name"),
                        isin=row.get("ISIN") or None,
                        exchange=_primary_mic(code),
                        currency=currency,
                        type=_TYPES.get(str(row.get("Type", "")).lower(), "other"),
                        provider_symbol=f"{row['Code']}.{code}",
                        extras={
                            "eodhd_exchange": code,
                            "eodhd_primary_listing": bool(row.get("isPrimary")),
                            "eodhd_previous_close": row.get("previousClose"),
                            "eodhd_previous_close_date": row.get("previousCloseDate"),
                            "eodhd_price_unit": unit,
                        },
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError, NotCovered):
                dropped += 1
        warnings = []
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} search result(s) left out."))
        if not instruments:
            raise NotCovered(f"{self.title}: no usable result for {request.query!r}.")
        return Result(
            data=SearchResult(instruments=instruments[: request.limit]), warnings=warnings
        )

    # ------------------------------------------------------------------ quote

    def quote_params(self, request: QuoteRequest) -> InstrumentRef:
        return request.instrument

    async def quote_fetch(self, ref: InstrumentRef) -> dict[str, Any]:
        resolved = await self._resolve(ref)
        body = await self._api(f"real-time/{resolved['ticker']}", {}, resolved["ticker"])
        return {"resolved": resolved, "body": body}

    def quote_transform(self, raw: dict[str, Any], request: QuoteRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        if not isinstance(body, dict):
            raise AdapterError(f"{self.title}: unexpected quote answer.")
        currency, unit = self._unit(resolved["code"], resolved.get("search_row"))
        close = _num(body.get("close"))
        if close is None:
            raise NotCovered(f"{self.title}: no current price for {resolved['ticker']}.")
        ts = body.get("timestamp")
        try:
            quote = Quote(
                instrument=self._instrument(resolved, currency),
                price=Price(value=close, currency=currency, unit=unit),
                time=datetime.fromtimestamp(int(ts), UTC) if isinstance(ts, int) else None,
                kind="last",
                previous_close=_num(body.get("previousClose")),
                open=_num(body.get("open")),
                high=_num(body.get("high")),
                low=_num(body.get("low")),
                volume=_num(body.get("volume")),
                delay_minutes=DELAY_MINUTES,
                extras={
                    "eodhd_change": _num(body.get("change")),
                    "eodhd_change_pct": _num(body.get("change_p")),
                },
            )
        except (TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(
                f"{self.title}: the quote for {resolved['ticker']} is malformed."
            ) from exc
        return Result(
            data=quote, warnings=self._assumed_us_warning(resolved), delay_minutes=DELAY_MINUTES
        )

    # ---------------------------------------------------------------- history

    def history_params(self, request: HistoryRequest) -> HistoryRequest:
        if request.interval not in EOD_PERIOD and request.interval not in INTRADAY:
            raise NotCovered(f"{self.title}: no {request.interval} bars.")
        return request

    async def history_fetch(self, request: HistoryRequest) -> dict[str, Any]:
        resolved = await self._resolve(request.instrument)
        ticker = resolved["ticker"]
        if request.interval in EOD_PERIOD:
            params: dict[str, Any] = {"period": EOD_PERIOD[request.interval], "order": "a"}
            if request.start:
                params["from"] = request.start.isoformat()
            if request.end:
                params["to"] = request.end.isoformat()
            body = await self._api(f"eod/{ticker}", params, ticker)
        else:
            end = request.end or date.today()
            start = request.start or end - timedelta(days=5)
            params = {
                "interval": INTRADAY[request.interval],
                "from": int(datetime.combine(start, time(), UTC).timestamp()),
                "to": int(datetime.combine(end + timedelta(days=1), time(), UTC).timestamp()),
            }
            body = await self._api(f"intraday/{ticker}", params, ticker)
        return {"resolved": resolved, "body": body}

    def history_transform(self, raw: dict[str, Any], request: HistoryRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        if not isinstance(body, list):
            raise AdapterError(f"{self.title}: unexpected history answer.")
        currency, unit = self._unit(resolved["code"], resolved.get("search_row"))
        intraday = request.interval in INTRADAY
        bars: list[Bar] = []
        dropped = 0
        for row in body:
            try:
                if intraday:
                    when = datetime.fromtimestamp(int(row["timestamp"]), UTC)
                else:
                    when = datetime.combine(date.fromisoformat(row["date"]), time(), UTC)
                close = _num(row.get("close"))
                if close is None:
                    raise ValueError("no close")
                bars.append(
                    Bar(
                        time=when,
                        open=_num(row.get("open")),
                        high=_num(row.get("high")),
                        low=_num(row.get("low")),
                        close=close,
                        adjusted_close=_num(row.get("adjusted_close")),
                        volume=_num(row.get("volume")),
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = self._assumed_us_warning(resolved)
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed bar(s) left out."))
        if not bars:
            raise NotCovered(f"{self.title}: no bars for {resolved['ticker']} in this period.")
        return Result(
            data=History(
                instrument=self._instrument(resolved, currency),
                interval=request.interval,
                currency=currency,
                unit=unit,
                # /eod and /intraday OHLC are raw, as traded; only
                # adjusted_close is adjusted (EODHD's documentation).
                basis="as_traded",
                bars=bars,
            ),
            warnings=warnings,
        )


def _num(value: Any) -> float | None:
    if value is None or value == "NA":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _raise_for_status(title: str, response: httpx.Response, what: str) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise AdapterError(f"{title}: the API key was refused; check it in the settings.")
    if status == 402:
        raise QuotaExceeded(
            f"{title}: the plan's daily API calls are used up; they reset at midnight GMT."
        )
    if status == 403:
        raise AdapterError(f"{title}: the plan does not include this data ({what}).")
    if status == 404:
        raise NotCovered(f"{title}: unknown ticker or no data for {what}.")
    if status == 429:
        wait = response.headers.get("retry-after")
        hint = f" Retry in {wait} s." if wait else ""
        raise QuotaExceeded(f"{title}: per-minute limit reached.{hint}")
    raise AdapterError(f"{title}: HTTP {status}.")
