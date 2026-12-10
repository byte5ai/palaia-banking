"""CoinTracking: the owner's own crypto portfolio (key and secret, PRO plan or higher).

API: ``POST https://cointracking.info/api/v1/`` with a form body that carries
``method`` and an increasing ``nonce``; the headers carry ``Key`` and
``Sign``, the hex HMAC-SHA512 of the exact body with the API secret. Errors
come back with HTTP 200 and ``success: 0``.

CoinTracking allows 20 calls per hour on PRO and EXPERT (60 on UNLIMITED) and
blocks the account above that, so the adapter keeps to 20 per hour and caches
each answer for ten minutes.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, ClassVar
from urllib.parse import urlencode

from ..models import CryptoHolding, CryptoPortfolio, CryptoPortfolioRequest
from .base import Adapter, AdapterError, Coverage, Credential, Result

URL = "https://cointracking.info/api/v1/"
KEY_ENV = "COINTRACKING_API_KEY"
SECRET_ENV = "COINTRACKING_API_SECRET"  # noqa: S105 (env var name, not a secret)
METHODS = {"balances": "getBalance", "gains": "getGains"}


class CoinTracking(Adapter):
    name: ClassVar[str] = "cointracking"
    title: ClassVar[str] = "CoinTracking"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env=KEY_ENV, label="CoinTracking API key"),
        Credential(env=SECRET_ENV, label="CoinTracking API secret"),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Portfolio data: the owner's own CoinTracking account, read with the owner's API key; "
        "values and gains are CoinTracking's own calculation.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("crypto_portfolio",),
        markets="The owner's own CoinTracking account: current balances and gains per coin.",
        instrument_types=("crypto",),
        limits=(
            "Needs a CoinTracking PRO plan or higher and an API key with secret. CoinTracking "
            "allows 20 calls per hour (UNLIMITED: 60) and blocks the account above that; the "
            "add-on keeps to 20 per hour and reuses an answer for ten minutes."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/cointracking.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (20, 3600.0)
    cache_ttl: ClassVar[float | None] = 600.0

    _last_nonce: int = 0

    def _nonce(self) -> int:
        # Milliseconds, as in CoinTracking's own C# example; strictly increasing
        # even for two calls in the same millisecond.
        self._last_nonce = max(int(time.time() * 1000), self._last_nonce + 1)
        return self._last_nonce

    def sign(self, body: str, secret: str) -> str:
        return hmac.new(secret.encode(), body.encode(), hashlib.sha512).hexdigest()

    # ---------------------------------------------------- crypto_portfolio

    def crypto_portfolio_params(self, request: CryptoPortfolioRequest) -> dict[str, str]:
        return {"method": METHODS[request.view]}

    async def crypto_portfolio_fetch(self, params: dict[str, str]) -> dict[str, Any]:
        key, secret = self.secret(KEY_ENV), self.secret(SECRET_ENV)
        if key is None or secret is None:  # the router checks this first
            raise AdapterError(f"{self.title}: API key or secret missing.")
        cache_key = f"portfolio:{params['method']}"
        if self.cache is not None:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        body = urlencode({**params, "nonce": self._nonce()})
        response = await self.post(
            URL,
            content=body,
            headers={
                "Key": key,
                "Sign": self.sign(body, secret),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        if response.status_code != 200:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}.")
        try:
            raw = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc
        _raise_errors(self.title, raw)
        if self.cache is not None:
            self.cache.put(cache_key, raw)
        return raw

    def crypto_portfolio_transform(
        self, raw: dict[str, Any], request: CryptoPortfolioRequest
    ) -> Result:
        if request.view == "balances":
            return self._balances(raw)
        return self._gains(raw)

    def _balances(self, raw: dict[str, Any]) -> Result:
        currency = _currency(raw.get("account_currency"))
        details = raw.get("details")
        if not isinstance(details, dict):
            raise AdapterError(f"{self.title}: unexpected balance answer.")
        holdings, dropped = [], 0
        for key, row in details.items():
            amount = _float(row.get("amount")) if isinstance(row, dict) else None
            if amount is None:
                dropped += 1
                continue
            holdings.append(
                CryptoHolding(
                    coin=str(row.get("coin") or key).upper(),
                    amount=amount,
                    value=_float(row.get("value_fiat")),
                    value_currency=currency,
                    extras=_extras(
                        row,
                        price_fiat="cointracking_price",
                        value_btc="cointracking_value_btc",
                        price_btc="cointracking_price_btc",
                        change1h="cointracking_change_1h_pct",
                        change24h="cointracking_change_24h_pct",
                        change7d="cointracking_change_7d_pct",
                        change30d="cointracking_change_30d_pct",
                    ),
                )
            )
        summary = raw.get("summary") if isinstance(raw.get("summary"), dict) else {}
        portfolio = CryptoPortfolio(
            view="balances",
            holdings=holdings,
            total_value=_float(summary.get("value_fiat")),
            value_currency=currency,
            extras=_extras(
                summary,
                value_btc="cointracking_total_value_btc",
                profit_fiat="cointracking_profit",
                profit_btc="cointracking_profit_btc",
            ),
        )
        return Result(data=portfolio, warnings=self._dropped(dropped), delay_minutes=0)

    def _gains(self, raw: dict[str, Any]) -> Result:
        currency = _currency(raw.get("display_currency"))
        gains = raw.get("gains")
        if not isinstance(gains, dict):
            raise AdapterError(f"{self.title}: unexpected gains answer.")
        holdings, dropped = [], 0
        for key, row in gains.items():
            amount = _float(row.get("amount")) if isinstance(row, dict) else None
            if amount is None:
                dropped += 1
                continue
            holdings.append(
                CryptoHolding(
                    coin=str(row.get("coin") or key).upper(),
                    amount=amount,
                    value=_float(row.get("current_value")),
                    value_currency=currency,
                    extras=_extras(
                        row,
                        current_price="cointracking_price",
                        cost_per_unit="cointracking_cost_per_unit",
                        cost="cointracking_cost",
                        unrealized="cointracking_unrealized",
                        realized="cointracking_realized",
                        change_percent="cointracking_change_pct",
                    ),
                )
            )
        values = [h.value for h in holdings]
        total = sum(v for v in values if v is not None) if holdings else None
        portfolio = CryptoPortfolio(
            view="gains",
            holdings=holdings,
            total_value=total,
            value_currency=currency,
            extras={
                "cointracking_total_unrealized": _sum(holdings, "cointracking_unrealized"),
                "cointracking_total_realized": _sum(holdings, "cointracking_realized"),
            },
        )
        warnings = self._dropped(dropped)
        if None in values:
            warnings.append(
                self.warn("row_dropped", "Some coins have no current value; the total omits them.")
            )
        return Result(data=portfolio, warnings=warnings, delay_minutes=0)

    def _dropped(self, n: int) -> list:
        return [self.warn("row_dropped", f"{n} malformed row(s) left out.")] if n else []


def _float(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _currency(value: Any) -> str | None:
    return str(value).upper() if isinstance(value, str) and value else None


def _extras(row: dict[str, Any], **names: str) -> dict[str, float | None]:
    return {target: _float(row.get(source)) for source, target in names.items()}


def _sum(holdings: list[CryptoHolding], key: str) -> float | None:
    values = [h.extras.get(key) for h in holdings]
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _raise_errors(title: str, raw: Any) -> None:
    if not isinstance(raw, dict):
        raise AdapterError(f"{title}: unexpected answer.")
    if raw.get("success") in (1, "1", True):
        return
    code = str(raw.get("error") or "")
    message = str(raw.get("error_msg") or code or "unknown error").removeprefix("ERROR: ")
    if code in ("SIGN_INCORRECT", "KEY_MISSING"):
        raise AdapterError(
            f"{title}: {message} Check the API key and secret in the add-on's settings."
        )
    raise AdapterError(f"{title}: {message}")
