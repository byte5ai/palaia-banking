"""Alpha Vantage: search, end-of-day quotes and daily history for stocks,
ETFs and funds (key required; personal, non-commercial use).

API: ``https://www.alphavantage.co/query`` with ``function`` and ``apikey``
as query parameters (documentation read 2026-12-11).

- ``SYMBOL_SEARCH`` (1 call): keywords → ``bestMatches`` with symbol, name,
  type, region and currency.
- ``GLOBAL_QUOTE`` (1 call): the latest price of one ticker. Without the
  ``entitlement`` parameter it is updated at the end of each trading day,
  so the add-on reports it as a close.
- ``TIME_SERIES_DAILY`` (1 call): raw daily bars; the free key gets the
  latest 100 (``outputsize=compact``), the full series is premium.

Symbols: US listings have no suffix; other exchanges carry one, for example
``TSCO.LON`` or ``MBG.DEX`` (Xetra). There is no ISIN lookup.

Errors: Alpha Vantage answers HTTP 200 with a single field instead of data:
``Error Message`` (invalid call, unknown symbol, missing or invalid key),
``Information`` (daily quota used up, premium-only function, demo key) or
``Note`` (call frequency). The add-on maps them to its own messages and never
passes the service's text on.

Units: Alpha Vantage quotes London (``.LON``) pound listings in pence; its
search reports their currency as GBX (in one documentation example as GBP).
London also lists lines in other currencies (USD, EUR). Quote and history
carry no currency, so a LON symbol costs one ``SYMBOL_SEARCH`` call to learn
it: GBP or GBX means GBX, any other currency stays as reported.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any, ClassVar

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

BASE = "https://www.alphavantage.co/query"

#: The free key's daily series: the latest 100 trading days.
COMPACT_BARS = 100

#: Alpha Vantage symbol suffix → (MIC, trading currency), for the exchanges
#: the documentation's examples and search answers name (read 2026-12-11).
#: US listings have no suffix.
SUFFIXES: dict[str, tuple[str, str]] = {
    "LON": ("XLON", "GBP"),
    "DEX": ("XETR", "EUR"),
    "FRK": ("XFRA", "EUR"),
    "TRT": ("XTSE", "CAD"),
    "TRV": ("XTSX", "CAD"),
    "BSE": ("XBOM", "INR"),
    "SHH": ("XSHG", "CNY"),
    "SHZ": ("XSHE", "CNY"),
}

#: MICs of US listings, which Alpha Vantage names without a suffix.
US_MICS = ("XNAS", "XNYS", "ARCX", "BATS", "XASE")

MIC_TO_SUFFIX: dict[str, str] = {mic: suffix for suffix, (mic, _) in SUFFIXES.items()}

#: Exchanges whose home-currency listings Alpha Vantage delivers in a minor
#: unit; listings in other currencies there stay as reported.
MINOR_UNIT_SUFFIXES = {"LON": "GBX"}

_TYPES: dict[str, InstrumentType] = {
    "equity": "stock",
    "etf": "etf",
    "mutual fund": "fund",
}

#: Search types the add-on can ask for, as Alpha Vantage names them.
_SEARCH_TYPES = {"stock": "equity", "etf": "etf", "fund": "mutual fund"}


def _split(symbol: str) -> tuple[str, str | None]:
    """``TSCO.LON`` → ("TSCO", "LON"); ``IBM`` → ("IBM", None). An unknown
    suffix comes back as it is, upper-cased."""
    base, dot, suffix = symbol.rpartition(".")
    if dot and base and suffix:
        return base, suffix.upper()
    return symbol, None


def _symbol(resolved: dict[str, Any]) -> str:
    """The symbol Alpha Vantage expects: base plus suffix, US without one."""
    suffix = resolved["suffix"]
    return f"{resolved['base']}.{suffix}" if suffix else resolved["base"]


class AlphaVantage(Adapter):
    name: ClassVar[str] = "alphavantage"
    title: ClassVar[str] = "Alpha Vantage"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env="ALPHAVANTAGE_API_KEY", label="Alpha Vantage API key"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: Alpha Vantage, for the owner's personal, non-commercial use only. "
        "Quotes are end-of-day prices.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument", "quote", "history"),
        markets=(
            "US exchanges, London, Xetra, Frankfurt, Toronto, Toronto Venture, Bombay, "
            "Shanghai, Shenzhen; no ISIN lookup, daily bars only."
        ),
        instrument_types=("stock", "etf", "fund"),
        limits=(
            "Personal, non-commercial use only: not on behalf of a company, not for "
            "anyone else, and not if you work for or are affiliated with a financial "
            "adviser, bank, broker or money manager. Free key: 25 calls a day (a search, "
            "a quote or a daily history costs 1 call each, a London quote or history 1 more "
            "for its currency), enough for a few quotes but "
            "not for a portfolio of a few dozen positions; quotes are end-of-day and the "
            "daily history covers the latest 100 trading days. Premium plans lift the "
            "daily limit."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/alphavantage.md"
    #: The add-on's own choice: the free key allows only 25 calls a day, so a
    #: burst of more than five calls a minute is never needed.
    rate_limit: ClassVar[tuple[int, float] | None] = (5, 60.0)
    cache_ttl: ClassVar[float | None] = 300.0

    # ------------------------------------------------------------- shared

    async def _api(self, function: str, params: dict[str, Any], what: str) -> dict[str, Any]:
        """Call one function. Only answers with data are cached, since Alpha
        Vantage reports errors with HTTP 200 as well."""
        cache_key = function + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        if self.cache is not None:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        query = {"function": function, **params, "apikey": self.secret("ALPHAVANTAGE_API_KEY")}
        response = await self.get(BASE, params=query)
        if response.status_code != 200:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}.")
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc
        _raise_for_body(self.title, body, what)
        if self.cache is not None:
            self.cache.put(cache_key, body)
        return body

    def _resolve(self, ref: InstrumentRef) -> dict[str, Any]:
        """Turn an InstrumentRef into an Alpha Vantage symbol. No call."""
        if ref.symbol is None:
            raise NotCovered(f"{self.title}: no ISIN lookup; name the symbol.")
        base, suffix = _split(ref.symbol)
        if suffix is not None and suffix not in SUFFIXES:
            raise NotCovered(
                f"{self.title}: the exchange of {ref.symbol} (.{suffix}) and its currency "
                "are unknown to the add-on."
            )
        if ref.exchange is None:
            if suffix is not None:
                return {"base": base, "suffix": suffix, "mic": SUFFIXES[suffix][0]}
            return {"base": base, "suffix": None, "mic": None, "assumed_us": True}
        if ref.exchange in US_MICS:
            if suffix is not None:
                raise NotCovered(f"{self.title}: {ref.symbol} is not a US symbol.")
            return {"base": base, "suffix": None, "mic": ref.exchange}
        wanted = MIC_TO_SUFFIX.get(ref.exchange)
        if wanted is None:
            raise NotCovered(f"{self.title}: no exchange {ref.exchange} at Alpha Vantage.")
        if suffix is not None and suffix != wanted:
            raise NotCovered(f"{self.title}: {ref.symbol} is not a symbol on {ref.exchange}.")
        return {"base": base, "suffix": wanted, "mic": ref.exchange}

    async def _with_listing(self, resolved: dict[str, Any]) -> dict[str, Any]:
        """On an exchange with a minor-unit rule the unit depends on the
        listing's currency, which only the search reports: one search call."""
        if resolved["suffix"] not in MINOR_UNIT_SUFFIXES:
            return resolved
        symbol = _symbol(resolved)
        body = await self._api("SYMBOL_SEARCH", {"keywords": resolved["base"]}, symbol)
        rows = body.get("bestMatches") if isinstance(body, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if (
                isinstance(row, dict)
                and str(row.get("1. symbol", "")).strip().upper() == symbol.upper()
                and row.get("8. currency")
            ):
                return {**resolved, "reported_currency": str(row["8. currency"])}
        raise NotCovered(f"{self.title}: currency of {symbol} unknown.")

    def _unit(self, resolved: dict[str, Any]) -> tuple[str, str]:
        suffix = resolved["suffix"]
        if suffix is None:
            return "USD", "USD"
        if suffix in MINOR_UNIT_SUFFIXES:
            try:
                return minor_unit_venue(
                    resolved.get("reported_currency", ""), MINOR_UNIT_SUFFIXES[suffix]
                )
            except ValueError as exc:
                raise NotCovered(f"{self.title}: currency of {_symbol(resolved)} unknown.") from exc
        currency = SUFFIXES[suffix][1]
        return currency, currency

    def _instrument(self, resolved: dict[str, Any], currency: str) -> Instrument:
        return Instrument(
            symbol=resolved["base"],
            exchange=resolved["mic"],
            currency=currency,
            provider_symbol=_symbol(resolved),
        )

    def _assumed_us_warning(self, resolved: dict[str, Any]) -> list[Any]:
        if resolved.get("assumed_us"):
            return [
                self.warn(
                    "assumption",
                    f"No exchange given; used the US listing {_symbol(resolved)}. Name the "
                    "exchange (MIC) for another listing.",
                )
            ]
        return []

    # ------------------------------------------------------ search_instrument

    def search_instrument_params(self, request: SearchRequest) -> dict[str, Any]:
        if request.type is not None and request.type not in _SEARCH_TYPES:
            raise NotCovered(f"{self.title}: no search for type {request.type}.")
        return {"keywords": request.query.strip()}

    async def search_instrument_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._api("SYMBOL_SEARCH", params, repr(params["keywords"]))

    def search_instrument_transform(self, raw: dict[str, Any], request: SearchRequest) -> Result:
        rows = raw.get("bestMatches") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise AdapterError(f"{self.title}: unexpected search answer.")
        wanted = _SEARCH_TYPES.get(request.type) if request.type else None
        instruments: list[Instrument] = []
        dropped = 0
        for row in rows:
            try:
                av_type = str(row["3. type"]).strip().lower()
                if wanted is not None and av_type != wanted:
                    continue
                provider_symbol = str(row["1. symbol"]).strip()
                if not provider_symbol:
                    raise ValueError("no symbol")
                base, suffix = _split(provider_symbol)
                if suffix is not None and suffix not in SUFFIXES:
                    # Listed, but on an exchange the add-on cannot quote.
                    base, suffix = provider_symbol, None
                    mic = None
                else:
                    mic = SUFFIXES[suffix][0] if suffix else None
                if suffix in MINOR_UNIT_SUFFIXES:
                    currency, unit = minor_unit_venue(
                        str(row["8. currency"]), MINOR_UNIT_SUFFIXES[suffix]
                    )
                else:
                    currency, unit = resolve_unit(str(row["8. currency"]))
                score = row.get("9. matchScore")
                name = row.get("2. name")
                instruments.append(
                    Instrument(
                        symbol=base,
                        name=name if name and name != "null" else None,
                        exchange=mic,
                        currency=currency,
                        type=_TYPES.get(av_type, "other"),
                        provider_symbol=provider_symbol,
                        extras={
                            "alphavantage_region": row.get("4. region"),
                            "alphavantage_match_score": float(score) if score else None,
                            "alphavantage_price_unit": unit,
                        },
                    )
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = []
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} search result(s) left out."))
        if not instruments:
            raise NotCovered(f"{self.title}: nothing found for {request.query!r}.")
        return Result(
            data=SearchResult(instruments=instruments[: request.limit]), warnings=warnings
        )

    # ------------------------------------------------------------------ quote

    def quote_params(self, request: QuoteRequest) -> dict[str, Any]:
        return self._resolve(request.instrument)

    async def quote_fetch(self, resolved: dict[str, Any]) -> dict[str, Any]:
        resolved = await self._with_listing(resolved)
        body = await self._api("GLOBAL_QUOTE", {"symbol": _symbol(resolved)}, _symbol(resolved))
        return {"resolved": resolved, "body": body}

    def quote_transform(self, raw: dict[str, Any], request: QuoteRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        row = body.get("Global Quote") if isinstance(body, dict) else None
        if not isinstance(row, dict):
            raise AdapterError(f"{self.title}: unexpected quote answer.")
        price = _num(row.get("05. price"))
        if price is None:
            # An unknown symbol answers with an empty "Global Quote".
            raise NotCovered(f"{self.title}: no price for {_symbol(resolved)}.")
        currency, unit = self._unit(resolved)
        day = row.get("07. latest trading day")
        change_pct = row.get("10. change percent")
        try:
            quote = Quote(
                instrument=self._instrument(resolved, currency),
                price=Price(value=price, currency=currency, unit=unit),
                kind="close",
                previous_close=_num(row.get("08. previous close")),
                open=_num(row.get("02. open")),
                high=_num(row.get("03. high")),
                low=_num(row.get("04. low")),
                volume=_num(row.get("06. volume")),
                extras={
                    "alphavantage_latest_trading_day": (
                        date.fromisoformat(day).isoformat() if day else None
                    ),
                    "alphavantage_change": _num(row.get("09. change")),
                    "alphavantage_change_pct": (
                        _num(str(change_pct).rstrip("%")) if change_pct else None
                    ),
                },
            )
        except (TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(
                f"{self.title}: the quote for {_symbol(resolved)} is malformed."
            ) from exc
        return Result(data=quote, warnings=self._assumed_us_warning(resolved))

    # ---------------------------------------------------------------- history

    def history_params(self, request: HistoryRequest) -> dict[str, Any]:
        if request.interval != "1d":
            raise NotCovered(f"{self.title}: only daily bars, no {request.interval}.")
        return self._resolve(request.instrument)

    async def history_fetch(self, resolved: dict[str, Any]) -> dict[str, Any]:
        resolved = await self._with_listing(resolved)
        body = await self._api(
            "TIME_SERIES_DAILY",
            {"symbol": _symbol(resolved), "outputsize": "compact"},
            _symbol(resolved),
        )
        return {"resolved": resolved, "body": body}

    def history_transform(self, raw: dict[str, Any], request: HistoryRequest) -> Result:
        resolved, body = raw["resolved"], raw["body"]
        series = body.get("Time Series (Daily)") if isinstance(body, dict) else None
        if not isinstance(series, dict):
            raise AdapterError(f"{self.title}: unexpected history answer.")
        currency, unit = self._unit(resolved)
        bars: list[Bar] = []
        dropped = 0
        for day, row in series.items():
            try:
                when = date.fromisoformat(day)
                close = _num(row["4. close"])
                if close is None:
                    raise ValueError("no close")
                bar = Bar(
                    time=datetime.combine(when, time(), UTC),
                    open=_num(row.get("1. open")),
                    high=_num(row.get("2. high")),
                    low=_num(row.get("3. low")),
                    close=close,
                    volume=_num(row.get("5. volume")),
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                dropped += 1
                continue
            bars.append(bar)
        # Alpha Vantage lists the newest day first; the standard model runs
        # oldest first.
        bars.sort(key=lambda b: b.time)
        warnings = self._assumed_us_warning(resolved)
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed bar(s) left out."))
        if request.start is not None and bars:
            first = bars[0].time.date()
            if first > request.start:
                warnings.append(
                    self.warn(
                        "history_limit",
                        f"{self.title} returns only the latest {COMPACT_BARS} trading days "
                        f"with a free key; this history starts on {first.isoformat()}, not "
                        f"{request.start.isoformat()}.",
                    )
                )
        bars = [
            b
            for b in bars
            if (request.start is None or b.time.date() >= request.start)
            and (request.end is None or b.time.date() <= request.end)
        ]
        if not bars:
            raise NotCovered(f"{self.title}: no bars for {_symbol(resolved)} in this period.")
        return Result(
            data=History(
                instrument=self._instrument(resolved, currency),
                interval="1d",
                currency=currency,
                unit=unit,
                # TIME_SERIES_DAILY is raw, as traded (its documentation).
                basis="as_traded",
                bars=bars,
            ),
            warnings=warnings,
        )


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


#: Words in an ``Information`` or ``Note`` answer that mean a rate or quota
#: limit rather than a premium-only function.
_QUOTA_WORDS = ("rate limit", "per day", "per minute", "call frequency", "requests per")


def _raise_for_body(title: str, body: Any, what: str) -> None:
    """Map Alpha Vantage's HTTP-200 error answers. The service's own text is
    only inspected, never passed on."""
    if not isinstance(body, dict):
        raise AdapterError(f"{title}: unexpected answer.")
    if "Error Message" in body:
        text = str(body["Error Message"]).lower()
        if "apikey" in text or "api key" in text:
            raise AdapterError(f"{title}: the API key was refused; check it in the settings.")
        raise NotCovered(f"{title}: unknown symbol or no data for {what}.")
    for field in ("Note", "Information"):
        if field not in body:
            continue
        text = str(body[field]).lower()
        if field == "Note" or any(word in text for word in _QUOTA_WORDS):
            raise QuotaExceeded(
                f"{title}: the key's call limit is used up (free key: 25 calls a day)."
            )
        if "premium" in text:
            raise AdapterError(f"{title}: the key's plan does not include this data ({what}).")
        if "demo" in text:
            raise AdapterError(f"{title}: the demo key is refused; enter your own API key.")
        raise AdapterError(f"{title}: the service refused the request for {what}.")
