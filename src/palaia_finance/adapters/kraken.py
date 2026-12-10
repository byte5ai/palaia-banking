"""Kraken public market data (no key).

API: https://api.kraken.com/0/public, with ``assetVersion=1`` so pairs come
back in display form (``BTC/EUR``). Only pairs traded on Kraken exist. OHLC
returns at most the 720 most recent committed entries plus the current,
not yet closed one; older history cannot be fetched.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any, ClassVar

from pydantic import ValidationError

from ..models import (
    Bar,
    CryptoHistory,
    CryptoHistoryRequest,
    CryptoQuote,
    CryptoQuoteRequest,
)
from .base import Adapter, AdapterError, Coverage, NotCovered, QuotaExceeded, Result

BASE = "https://api.kraken.com/0/public"

#: Standard-model interval → Kraken's OHLC interval in minutes.
INTERVALS = {"1m": 1, "5m": 5, "1h": 60, "1d": 1440, "1w": 10080}
MAX_ENTRIES = 720


class Kraken(Adapter):
    name: ClassVar[str] = "kraken"
    title: ClassVar[str] = "Kraken"
    notices: ClassVar[tuple[str, ...]] = (
        "Market data: Kraken public market data, for personal use; non-personal commercial "
        "use needs Kraken's permission.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("crypto_quote", "crypto_history"),
        markets="Crypto pairs traded on Kraken, e.g. BTC, ETH against EUR, USD, GBP, CHF.",
        instrument_types=("crypto",),
        limits=(
            "No key. History: only the most recent 720 bars per interval (for daily bars "
            "about two years); no monthly bars."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/kraken.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (1, 1.0)

    # ------------------------------------------------------------- shared

    def _pair(self, coin: str, vs: str) -> str:
        return f"{coin.upper()}{vs.upper()}"

    async def _public(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        response = await self.get(f"{BASE}/{path}", params={**params, "assetVersion": 1})
        if response.status_code != 200:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}.")
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc
        _raise_errors(self.title, body, params.get("pair", ""))
        return body

    def _result(self, raw: dict[str, Any], display: str) -> Any:
        result = raw.get("result")
        if not isinstance(result, dict) or display not in result:
            raise NotCovered(f"{self.title}: no pair {display}.")
        return result[display]

    # -------------------------------------------------------- crypto_quote

    def crypto_quote_params(self, request: CryptoQuoteRequest) -> dict[str, str]:
        return {"pair": self._pair(request.coin, request.vs_currency)}

    async def crypto_quote_fetch(self, params: dict[str, str]) -> dict[str, Any]:
        return await self._public("Ticker", params)

    def crypto_quote_transform(self, raw: dict[str, Any], request: CryptoQuoteRequest) -> Result:
        display = f"{request.coin.upper()}/{request.vs_currency.upper()}"
        t = self._result(raw, display)
        try:
            last = float(t["c"][0])
            open_today = float(t["o"])
            quote = CryptoQuote(
                coin=request.coin.upper(),
                vs_currency=request.vs_currency.upper(),
                price=last,
                volume_24h=float(t["v"][1]),
                provider_symbol=display,
                extras={
                    "kraken_bid": float(t["b"][0]),
                    "kraken_ask": float(t["a"][0]),
                    "kraken_high_24h": float(t["h"][1]),
                    "kraken_low_24h": float(t["l"][1]),
                    "kraken_vwap_24h": float(t["p"][1]),
                    "kraken_open_today_utc": open_today,
                    "kraken_change_since_utc_midnight_pct": (
                        (last / open_today - 1) * 100 if open_today else None
                    ),
                },
            )
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(f"{self.title}: the ticker for {display} is malformed.") from exc
        return Result(data=quote, delay_minutes=0)

    # ------------------------------------------------------ crypto_history

    def crypto_history_params(self, request: CryptoHistoryRequest) -> dict[str, Any]:
        minutes = INTERVALS.get(request.interval)
        if minutes is None:
            raise NotCovered(f"{self.title}: no {request.interval} bars; use 1w or shorter.")
        params: dict[str, Any] = {
            "pair": self._pair(request.coin, request.vs_currency),
            "interval": minutes,
        }
        if request.start is not None:
            params["since"] = int(datetime.combine(request.start, time(), UTC).timestamp())
        return params

    async def crypto_history_fetch(self, params: dict[str, Any]) -> dict[str, Any]:
        return await self._public("OHLC", params)

    def crypto_history_transform(
        self, raw: dict[str, Any], request: CryptoHistoryRequest
    ) -> Result:
        display = f"{request.coin.upper()}/{request.vs_currency.upper()}"
        rows = self._result(raw, display)
        if not isinstance(rows, list):
            raise AdapterError(f"{self.title}: unexpected OHLC answer.")
        bars: list[Bar] = []
        dropped = 0
        for row in rows:
            try:
                bars.append(
                    Bar(
                        time=datetime.fromtimestamp(int(row[0]), UTC),
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[6]),
                    )
                )
            except (IndexError, TypeError, ValueError, ValidationError):
                dropped += 1
        warnings = []
        if dropped:
            warnings.append(self.warn("row_dropped", f"{dropped} malformed bar(s) left out."))
        if request.start is not None and bars:
            first = bars[0].time.date()
            if first > request.start:
                warnings.append(
                    self.warn(
                        "history_limit",
                        f"Kraken returns only the most recent {MAX_ENTRIES} bars; this history "
                        f"starts on {first.isoformat()}, not {request.start.isoformat()}.",
                    )
                )
        if request.end is not None:
            bars = [b for b in bars if b.time.date() <= request.end]
        last_open = bool(bars) and (request.end is None or request.end >= date.today())
        return Result(
            data=CryptoHistory(
                coin=request.coin.upper(),
                vs_currency=request.vs_currency.upper(),
                interval=request.interval,
                bars=bars,
                provider_symbol=display,
            ),
            warnings=warnings,
            delay_minutes=0,
            extras={"kraken_last_bar_still_open": last_open},
        )


def _raise_errors(title: str, body: Any, pair: str) -> None:
    if not isinstance(body, dict):
        raise AdapterError(f"{title}: unexpected answer.")
    errors = body.get("error") or []
    if not errors:
        return
    text = "; ".join(str(e) for e in errors)
    if any("Unknown asset pair" in str(e) for e in errors):
        raise NotCovered(f"{title}: Kraken does not trade {pair}.")
    if any("Too many requests" in str(e) or "Rate limit" in str(e) for e in errors):
        raise QuotaExceeded(f"{title}: {text}")
    raise AdapterError(f"{title}: {text}")
