"""CoinMarketCap latest crypto quotes, with the owner's key or keyless.

API: ``GET https://pro-api.coinmarketcap.com/v3/cryptocurrency/quotes/latest``
with the key in ``X-CMC_PRO_API_KEY`` (the free Basic plan includes it), or
without a key under ``/public-api`` (same answers, one rate pool per IP
address). The v2 endpoint is deprecated. A symbol
request returns every coin that uses the symbol (``BTC`` returns Bitcoin and a
dozen others), so the adapter picks the active coin with the best CoinMarketCap
rank and says so when there was a choice.

Terms (docs/providers/coinmarketcap.md): with a key the personal API terms
apply, which allow keeping the data as a cache; keyless the website's Terms of
Use apply, which allow no storage beyond answering the request. Every result
says which in ``metadata.extras.storage_allowed``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar

from pydantic import ValidationError

from ..models import CryptoQuote, CryptoQuoteRequest
from .base import (
    Adapter,
    AdapterError,
    Coverage,
    Credential,
    NotCovered,
    QuotaExceeded,
    RateLimiter,
    Result,
)

BASE = "https://pro-api.coinmarketcap.com"
PUBLIC = f"{BASE}/public-api"
PATH = "/v3/cryptocurrency/quotes/latest"
QUOTES = f"{BASE}{PATH}"
PUBLIC_QUOTES = f"{PUBLIC}{PATH}"
KEY = "COINMARKETCAP_API_KEY"
#: The add-on's own limit for the keyless pool; CoinMarketCap publishes none
#: and its Terms of Use forbid excessive requests.
KEYLESS_RATE = (20, 60.0)
KEYED_RATE = (50, 60.0)


class CoinMarketCap(Adapter):
    name: ClassVar[str] = "coinmarketcap"
    title: ClassVar[str] = "CoinMarketCap"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env=KEY, label="CoinMarketCap API key (optional)", required=False),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: CoinMarketCap, for the owner's personal, non-commercial use; the data "
        "may not be passed on to others. Without a key (public API) it may not be stored.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("crypto_quote",),
        markets="Latest prices of coins and tokens listed on CoinMarketCap, in fiat or crypto.",
        instrument_types=("crypto",),
        limits=(
            "Works without a key through CoinMarketCap's public API (the add-on keeps to 20 "
            "calls a minute there; prices may not be stored). With a key: the free Basic plan "
            "allows 15,000 call credits a month and 50 calls a minute. Prices refresh every "
            "60 seconds."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/coinmarketcap.md"
    rate_limit: ClassVar[tuple[int, float] | None] = KEYED_RATE
    cache_ttl: ClassVar[float | None] = 60.0

    def __init__(self, env: dict[str, str], client: Any, **kwargs: Any) -> None:
        keyless = not (env.get(KEY) or "").strip()
        if keyless:
            kwargs.setdefault("limiter", RateLimiter(*KEYLESS_RATE))
        super().__init__(env, client, **kwargs)
        self.keyless = keyless

    # -------------------------------------------------------- crypto_quote

    def crypto_quote_params(self, request: CryptoQuoteRequest) -> dict[str, str]:
        return {"symbol": request.coin.upper(), "convert": request.vs_currency.upper()}

    async def crypto_quote_fetch(self, params: dict[str, str]) -> dict[str, Any]:
        # A short in-memory reuse (60 s) counts as answering the request, which
        # the keyless terms allow; nothing is written anywhere.
        headers = {"Accept": "application/json"}
        key = self.secret(KEY)
        if key is not None:
            headers["X-CMC_PRO_API_KEY"] = key
        response = await self.get(
            QUOTES if key else PUBLIC_QUOTES,
            params=params,
            headers=headers,
            cache_key=f"quote:{params['symbol']}:{params['convert']}",
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}, not JSON.") from exc
        _raise_status(self.title, response.status_code, body, params)
        return body

    def crypto_quote_transform(self, raw: dict[str, Any], request: CryptoQuoteRequest) -> Result:
        symbol = request.coin.upper()
        vs = request.vs_currency.upper()
        coins = raw.get("data")
        if not isinstance(coins, list):
            raise AdapterError(f"{self.title}: unexpected answer.")
        candidates = [c for c in coins if _price(c, vs) is not None]
        if not candidates:
            raise NotCovered(f"{self.title}: no coin with the symbol {symbol} has a price.")
        candidates.sort(key=_rank_key)
        coin = candidates[0]
        quote = _quote_entry(coin, vs)
        try:
            data = CryptoQuote(
                coin=symbol,
                vs_currency=vs,
                price=float(quote["price"]),
                time=_time(quote.get("last_updated") or coin.get("last_updated")),
                change_24h_pct=_float(quote.get("percent_change_24h")),
                volume_24h=_float(quote.get("volume_24h")),
                market_cap=_float(quote.get("market_cap")),
                provider_symbol=str(coin["id"]),
                extras={
                    "coinmarketcap_name": coin.get("name"),
                    "coinmarketcap_slug": coin.get("slug"),
                    "coinmarketcap_rank": coin.get("cmc_rank"),
                    "coinmarketcap_change_1h_pct": _float(quote.get("percent_change_1h")),
                    "coinmarketcap_change_7d_pct": _float(quote.get("percent_change_7d")),
                    "coinmarketcap_fully_diluted_market_cap": _float(
                        quote.get("fully_diluted_market_cap")
                    ),
                },
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(f"{self.title}: the quote for {symbol} is malformed.") from exc
        warnings = []
        others = len(candidates) - 1
        if others:
            warnings.append(
                self.warn(
                    "assumption",
                    f"{others} other coin(s) on CoinMarketCap also use the symbol {symbol}; "
                    f"this is {coin.get('name')} (CoinMarketCap id {coin['id']}, rank "
                    f"{coin.get('cmc_rank')}), the best-ranked active one.",
                )
            )
        return Result(
            data=data,
            warnings=warnings,
            delay_minutes=0,
            extras={"coinmarketcap_keyless": self.keyless, "storage_allowed": not self.keyless},
        )


def _quote_entry(coin: dict[str, Any], vs: str) -> dict[str, Any]:
    quotes = coin.get("quote")
    if isinstance(quotes, list):  # v3: a list of quotes, one per convert currency
        for q in quotes:
            if isinstance(q, dict) and str(q.get("symbol", "")).upper() == vs:
                return q
    return {}


def _price(coin: Any, vs: str) -> float | None:
    if not isinstance(coin, dict) or coin.get("is_active") != 1 or "id" not in coin:
        return None
    return _float(_quote_entry(coin, vs).get("price"))


def _rank_key(coin: dict[str, Any]) -> tuple[int, int]:
    rank = coin.get("cmc_rank")
    return (0, rank) if isinstance(rank, int) else (1, 0)


def _float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _raise_status(title: str, status: int, body: Any, params: dict[str, str]) -> None:
    info = body.get("status") if isinstance(body, dict) else None
    info = info if isinstance(info, dict) else {}
    code = str(info.get("error_code", "0") or "0")
    message = str(info.get("error_message") or "").strip()
    if status == 200 and code == "0":
        return
    detail = f" ({message})" if message else ""
    if status == 400 and "convert" in message:
        raise NotCovered(f"{title}: no prices in {params.get('convert')}{detail}.")
    if status == 401:
        raise AdapterError(f"{title}: the API key was refused{detail}; check it in the settings.")
    if status == 402:
        raise AdapterError(f"{title}: the key's plan needs activation or payment{detail}.")
    if status == 403:
        raise AdapterError(f"{title}: the key's plan does not include this call{detail}.")
    if status == 429:
        raise QuotaExceeded(f"{title}: limit reached{detail}; try again in a minute.")
    raise AdapterError(f"{title}: HTTP {status}{detail}.")
