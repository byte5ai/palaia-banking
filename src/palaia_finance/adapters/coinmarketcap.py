"""CoinMarketCap latest crypto quotes (key; Basic plan is free).

API: ``GET https://pro-api.coinmarketcap.com/v3/cryptocurrency/quotes/latest``
with the key in ``X-CMC_PRO_API_KEY``. The v2 endpoint is deprecated. A symbol
request returns every coin that uses the symbol (``BTC`` returns Bitcoin and a
dozen others), so the adapter picks the active coin with the best CoinMarketCap
rank and says so when there was a choice.

CoinMarketCap also offers a keyless public API with the same answers; its
terms are not checked yet, so the add-on uses the keyed API only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, ClassVar

from pydantic import ValidationError

from ..models import CryptoQuote, CryptoQuoteRequest
from .base import Adapter, AdapterError, Coverage, Credential, NotCovered, QuotaExceeded, Result

BASE = "https://pro-api.coinmarketcap.com"
QUOTES = f"{BASE}/v3/cryptocurrency/quotes/latest"
KEY = "COINMARKETCAP_API_KEY"


class CoinMarketCap(Adapter):
    name: ClassVar[str] = "coinmarketcap"
    title: ClassVar[str] = "CoinMarketCap"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env=KEY, label="CoinMarketCap API key"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: CoinMarketCap, under the API terms of the owner's own key; the data "
        "may not be passed on to others, and the key may not be shared.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("crypto_quote",),
        markets="Latest prices of coins and tokens listed on CoinMarketCap, in fiat or crypto.",
        instrument_types=("crypto",),
        limits=(
            "Needs a CoinMarketCap API key. The free Basic plan allows 15,000 call credits per "
            "month and 50 requests per minute; prices refresh every 60 seconds."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/coinmarketcap.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (50, 60.0)
    cache_ttl: ClassVar[float | None] = 60.0

    # -------------------------------------------------------- crypto_quote

    def crypto_quote_params(self, request: CryptoQuoteRequest) -> dict[str, str]:
        return {"symbol": request.coin.upper(), "convert": request.vs_currency.upper()}

    async def crypto_quote_fetch(self, params: dict[str, str]) -> dict[str, Any]:
        key = self.secret(KEY)
        if key is None:  # the router checks this first; kept for direct use
            raise AdapterError(f"{self.title}: API key missing.")
        response = await self.get(
            QUOTES,
            params=params,
            headers={"X-CMC_PRO_API_KEY": key, "Accept": "application/json"},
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
        return Result(data=data, warnings=warnings, delay_minutes=0)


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
        raise QuotaExceeded(f"{title}: limit reached{detail}.")
    raise AdapterError(f"{title}: HTTP {status}{detail}.")
