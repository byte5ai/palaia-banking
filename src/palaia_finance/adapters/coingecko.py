"""CoinGecko crypto prices and daily price history, with a free Demo key or keyless.

API (docs.coingecko.com, Demo reference): ``https://api.coingecko.com/api/v3``
for both modes. With the owner's Demo key it goes in the header
``x-cg-demo-api-key``; without one the same URLs answer keyless from a pool
shared per IP address (about 5 calls a minute). CoinGecko works with its own
coin ids (``bitcoin``), so a symbol is first looked up through ``/search``,
whose coins come sorted by market cap; the adapter takes the best-ranked coin
with exactly that symbol and says so when there was a choice. Prices come from
``/simple/price``, history from ``/coins/{id}/market_chart`` with
``interval=daily``: one close price per day at 00:00 UTC plus the volume, no
open, high or low (the OHLC endpoint gives only 4-day candles beyond 30 days).
Demo and keyless history reach back 365 days.

Terms (docs/providers/coingecko.md): "Powered by Coingecko" goes with every
result; CoinGecko does not encourage caching or storing its data, so no result
may be stored (``metadata.extras.storage_allowed`` is always false). The
keyless API is meant for quick testing, not for scheduled polling, which every
keyless result says in ``metadata.extras.scheduled_polling_allowed``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, ClassVar

from pydantic import ValidationError

from ..models import (
    Bar,
    CryptoHistory,
    CryptoHistoryRequest,
    CryptoQuote,
    CryptoQuoteRequest,
)
from .base import (
    Adapter,
    AdapterError,
    Coverage,
    Credential,
    NotCovered,
    QuotaExceeded,
    RateLimiter,
    Result,
    TTLCache,
)

BASE = "https://api.coingecko.com/api/v3"
SEARCH = f"{BASE}/search"
PRICE = f"{BASE}/simple/price"
CHART = BASE + "/coins/{id}/market_chart"
KEY = "COINGECKO_API_KEY"
HEADER = "x-cg-demo-api-key"
#: Keyless: CoinGecko names "~5 calls/min" per IP address. Demo key: 100 calls
#: a minute and 10,000 a month.
KEYLESS_RATE = (5, 60.0)
KEYED_RATE = (100, 60.0)
#: Demo and keyless history reach back this many days.
MAX_DAYS = 365
#: How long a symbol's coin id is reused in memory; CoinGecko refreshes its
#: search every 10 minutes and asks that a cache be refreshed within 24 hours.
ID_TTL = 3600.0

#: CoinGecko error codes (docs "Errors & Rate Limits") that mean the key is
#: missing or of the wrong kind.
KEY_ERRORS = {10002, 10010, 10011}
PLAN_RESTRICTED = 10005
INVALID_PARAMETER = 10014


class CoinGecko(Adapter):
    name: ClassVar[str] = "coingecko"
    title: ClassVar[str] = "CoinGecko"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env=KEY, label="CoinGecko Demo API key (optional)", required=False),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Powered by Coingecko",
        'Market data: CoinGecko. Show the line "Powered by Coingecko" with the data, legibly '
        "and no smaller than font size 10. The data may not be stored; without a key "
        "(keyless API) it is for occasional requests, not for scheduled polling.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("crypto_quote", "crypto_history"),
        markets=(
            "Latest prices and daily close prices of coins and tokens listed on CoinGecko, "
            "in fiat or crypto."
        ),
        instrument_types=("crypto",),
        limits=(
            "Without a key CoinGecko's keyless API is meant for testing: about 5 calls a minute "
            "per IP address, shared with everything else on the host, and not for scheduled "
            "polling. A free Demo key allows 10,000 calls a month and 100 a minute. A coin's "
            "first request costs one extra call to look up its CoinGecko id. History: daily "
            "close prices and volume only (no open, high, low), the last 365 days. Prices "
            "refresh every 60 seconds. Nothing may be stored."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/coingecko.md"
    rate_limit: ClassVar[tuple[int, float] | None] = KEYED_RATE
    #: CoinGecko refreshes Demo and keyless prices every 60 seconds; a reuse
    #: within that time stays far inside the terms' 24-hour refresh.
    cache_ttl: ClassVar[float | None] = 60.0

    def __init__(self, env: dict[str, str], client: Any, **kwargs: Any) -> None:
        keyless = not (env.get(KEY) or "").strip()
        if keyless:
            kwargs.setdefault("limiter", RateLimiter(*KEYLESS_RATE))
        super().__init__(env, client, **kwargs)
        self.keyless = keyless
        self._ids = TTLCache(ID_TTL)

    # ------------------------------------------------------------- shared

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        key = self.secret(KEY)
        if key is not None:
            headers[HEADER] = key
        return headers

    async def _call(self, url: str, params: dict[str, Any], *, cache_key: str | None = None) -> Any:
        response = await self.get(url, params=params, headers=self._headers(), cache_key=cache_key)
        try:
            body = response.json()
        except ValueError:
            body = None
        _raise_status(self.title, response.status_code, body, self.keyless)
        if body is None:
            raise AdapterError(f"{self.title}: answer is not JSON.")
        return body

    async def _resolve(self, symbol: str) -> dict[str, Any]:
        """The coin for a symbol: ``{"match": <search entry>, "others": n}``."""
        hit = self._ids.get(symbol)
        if hit is not None:
            return hit
        body = await self._call(SEARCH, {"query": symbol})
        resolved = choose_coin(self.title, body, symbol)
        self._ids.put(symbol, resolved)
        return resolved

    def _extras(self) -> dict[str, Any]:
        return {
            "coingecko_keyless": self.keyless,
            "storage_allowed": False,
            "scheduled_polling_allowed": not self.keyless,
        }

    def _ambiguity(self, resolved: dict[str, Any], symbol: str) -> list[Any]:
        others = resolved.get("others", 0)
        if not others:
            return []
        coin = resolved["match"]
        return [
            self.warn(
                "assumption",
                f"{others} other coin(s) on CoinGecko also use the symbol {symbol}; this is "
                f"{coin.get('name')} (CoinGecko id {coin['id']}, market cap rank "
                f"{coin.get('market_cap_rank')}), the best-ranked one.",
            )
        ]

    # -------------------------------------------------------- crypto_quote

    def crypto_quote_params(self, request: CryptoQuoteRequest) -> dict[str, str]:
        return {"symbol": request.coin.upper(), "vs": request.vs_currency.lower()}

    async def crypto_quote_fetch(self, params: dict[str, str]) -> dict[str, Any]:
        resolved = await self._resolve(params["symbol"])
        coin_id = resolved["match"]["id"]
        body = await self._call(
            PRICE,
            {
                "ids": coin_id,
                "vs_currencies": params["vs"],
                "include_market_cap": "true",
                "include_24hr_vol": "true",
                "include_24hr_change": "true",
                "include_last_updated_at": "true",
            },
            cache_key=f"price:{coin_id}:{params['vs']}",
        )
        return {**resolved, "price": body}

    def crypto_quote_transform(self, raw: dict[str, Any], request: CryptoQuoteRequest) -> Result:
        symbol = request.coin.upper()
        vs = request.vs_currency.lower()
        coin = raw.get("match") or {}
        prices = raw.get("price")
        if not isinstance(prices, dict) or not isinstance(coin, dict) or "id" not in coin:
            raise AdapterError(f"{self.title}: unexpected answer.")
        entry = prices.get(coin["id"])
        if not isinstance(entry, dict) or _float(entry.get(vs)) is None:
            raise NotCovered(f"{self.title}: no price for {symbol} in {vs.upper()}.")
        try:
            data = CryptoQuote(
                coin=symbol,
                vs_currency=vs.upper(),
                price=float(entry[vs]),
                time=_unix(entry.get("last_updated_at")),
                change_24h_pct=_float(entry.get(f"{vs}_24h_change")),
                volume_24h=_float(entry.get(f"{vs}_24h_vol")),
                market_cap=_float(entry.get(f"{vs}_market_cap")),
                provider_symbol=str(coin["id"]),
                extras={
                    "coingecko_name": coin.get("name"),
                    "coingecko_market_cap_rank": coin.get("market_cap_rank"),
                },
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(f"{self.title}: the quote for {symbol} is malformed.") from exc
        return Result(
            data=data,
            warnings=self._ambiguity(raw, symbol),
            delay_minutes=0,
            extras=self._extras(),
        )

    # ------------------------------------------------------ crypto_history

    def crypto_history_params(self, request: CryptoHistoryRequest) -> dict[str, Any]:
        if request.interval != "1d":
            raise NotCovered(f"{self.title}: only daily bars (1d); asked for {request.interval}.")
        today = _today()
        days = MAX_DAYS
        if request.start is not None:
            days = min(MAX_DAYS, max(1, (today - request.start).days + 1))
        return {
            "symbol": request.coin.upper(),
            "vs": request.vs_currency.lower(),
            "days": days,
        }

    async def crypto_history_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        resolved = await self._resolve(params["symbol"])
        coin_id = resolved["match"]["id"]
        body = await self._call(
            CHART.format(id=coin_id),
            {"vs_currency": params["vs"], "days": params["days"], "interval": "daily"},
        )
        return {**resolved, "chart": body}

    def crypto_history_transform(
        self, raw: dict[str, Any], request: CryptoHistoryRequest
    ) -> Result:
        symbol = request.coin.upper()
        coin = raw.get("match") or {}
        chart = raw.get("chart")
        if not isinstance(chart, dict) or not isinstance(chart.get("prices"), list):
            raise AdapterError(f"{self.title}: unexpected history answer.")
        volumes: dict[Any, float | None] = {}
        for row in chart.get("total_volumes") or []:
            if isinstance(row, list) and len(row) >= 2:
                volumes[row[0]] = _float(row[1])
        bars: list[Bar] = []
        dropped = 0
        for row in chart["prices"]:
            try:
                close = _float(row[1])
                if close is None:
                    raise ValueError("no price")
                bars.append(
                    Bar(
                        time=datetime.fromtimestamp(int(row[0]) / 1000, UTC),
                        close=close,
                        volume=volumes.get(row[0]),
                    )
                )
            except (IndexError, TypeError, ValueError, ValidationError, OverflowError, OSError):
                dropped += 1
        warnings = self._ambiguity(raw, symbol)
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed price(s) left out."))
        if request.start is not None:
            earliest = _today() - timedelta(days=MAX_DAYS - 1)
            if request.start < earliest:
                warnings.append(
                    self.warn(
                        "history_limit",
                        f"CoinGecko returns only the last {MAX_DAYS} days without a paid plan; "
                        f"this history starts on {earliest.isoformat()}, not "
                        f"{request.start.isoformat()}.",
                    )
                )
            bars = [b for b in bars if b.time.date() >= request.start]
        if request.end is not None:
            bars = [b for b in bars if b.time.date() <= request.end]
        return Result(
            data=CryptoHistory(
                coin=symbol,
                vs_currency=request.vs_currency.upper(),
                interval=request.interval,
                bars=bars,
                provider_symbol=str(coin.get("id")) if coin.get("id") else None,
                extras={"coingecko_close_only": True},
            ),
            warnings=warnings,
            delay_minutes=0,
            extras=self._extras(),
        )


def choose_coin(title: str, body: Any, symbol: str) -> dict[str, Any]:
    """The best-ranked coin in a ``/search`` answer whose symbol is exactly
    ``symbol``. CoinGecko sorts by market cap; coins without a rank go last."""
    coins = body.get("coins") if isinstance(body, dict) else None
    if not isinstance(coins, list):
        raise AdapterError(f"{title}: unexpected search answer.")
    matches = [
        c
        for c in coins
        if isinstance(c, dict)
        and isinstance(c.get("id"), str)
        and c["id"]
        and str(c.get("symbol", "")).upper() == symbol
    ]
    if not matches:
        raise NotCovered(f"{title}: no coin with the symbol {symbol}.")
    matches.sort(key=_rank_key)
    return {"match": matches[0], "others": len(matches) - 1}


def _today() -> date:
    return datetime.now(UTC).date()


def _rank_key(coin: dict[str, Any]) -> tuple[int, int]:
    rank = coin.get("market_cap_rank")
    if isinstance(rank, int) and not isinstance(rank, bool):
        return (0, rank)
    return (1, 0)


def _float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _unix(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _error_code(body: Any) -> int | None:
    if not isinstance(body, dict):
        return None
    status = body.get("status")
    code = status.get("error_code") if isinstance(status, dict) else body.get("error_code")
    if isinstance(code, bool):
        return None
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def _raise_status(title: str, status: int, body: Any, keyless: bool) -> None:
    """Map CoinGecko's HTTP status and documented error codes to the add-on's
    errors. The service's own message text is never passed on."""
    code = _error_code(body)
    if status == 200 and code is None:
        return
    if status == 429 or code == 429:
        hint = " A free Demo key raises the limit." if keyless else ""
        raise QuotaExceeded(f"{title}: rate limit reached; try again in a minute.{hint}")
    if code in KEY_ERRORS or status == 401:
        raise AdapterError(
            f"{title}: the API key was refused; enter a Demo key (not a Pro key) in the "
            "settings, or leave the field empty."
        )
    if code == PLAN_RESTRICTED:
        raise AdapterError(f"{title}: this call is not included in the plan.")
    if status == 404:
        raise NotCovered(f"{title}: no data for this coin.")
    if code == INVALID_PARAMETER or status == 400:
        raise NotCovered(f"{title}: the request's parameters were refused (HTTP {status}).")
    raise AdapterError(f"{title}: HTTP {status}.")
