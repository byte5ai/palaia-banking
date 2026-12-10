"""Frankfurter, restricted to the ECB's euro reference rates.

API: https://api.frankfurter.dev/v2/rates (no key). ``providers=ecb`` keeps
the answer to the ECB's reference rates; without it Frankfurter blends rates
of many central banks. For a pair without the euro, Frankfurter calculates
the cross rate from the ECB's euro rates. A currency the ECB does not
publish comes back as an empty list.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

from pydantic import ValidationError

from ..models import FxConversion, FxRequest
from .base import Adapter, AdapterError, Coverage, NotCovered, Result

URL = "https://api.frankfurter.dev/v2/rates"


class Frankfurter(Adapter):
    name: ClassVar[str] = "frankfurter"
    title: ClassVar[str] = "Frankfurter (ECB reference rates)"
    notices: ClassVar[tuple[str, ...]] = (
        "Source: European Central Bank euro reference rates, via the Frankfurter API.",
        "Rates between two non-euro currencies are calculated from the ECB's euro rates.",
        "Reference rates are published once per working day; they are not trading rates.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("fx_convert",),
        markets="The currencies in the ECB's daily reference rates (about 30), history since 1999.",
        instrument_types=("currency",),
        limits="No key and no published quota; the add-on keeps answers for an hour.",
    )
    terms_doc: ClassVar[str] = "docs/providers/frankfurter.md"
    rate_limit: ClassVar[tuple[int, float] | None] = (60, 60.0)
    cache_ttl: ClassVar[float | None] = 3600.0

    def fx_convert_params(self, request: FxRequest) -> dict[str, str]:
        params = {
            "providers": "ecb",
            "base": request.from_currency,
            "quotes": request.to_currency,
        }
        if request.on_date is not None:
            params["date"] = request.on_date.isoformat()
        return params

    async def fx_convert_fetch(self, params: dict[str, str]) -> Any:
        if params["base"] == params["quotes"]:
            return []
        key = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        response = await self.get(URL, params=params, cache_key=key)
        if response.status_code == 422:
            raise NotCovered(f"{self.title}: {_message(response)}.")
        if response.status_code != 200:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc

    def fx_convert_transform(self, raw: Any, request: FxRequest) -> Result:
        if request.from_currency == request.to_currency:
            today = request.on_date or date.today()
            return Result(
                data=FxConversion(
                    amount=request.amount,
                    from_currency=request.from_currency,
                    to_currency=request.to_currency,
                    rate=1.0,
                    result=request.amount,
                    rate_date=today,
                )
            )
        if not isinstance(raw, list):
            raise AdapterError(f"{self.title}: unexpected answer.")
        rows = [
            r
            for r in raw
            if isinstance(r, dict)
            and r.get("base") == request.from_currency
            and r.get("quote") == request.to_currency
        ]
        if not rows:
            raise NotCovered(
                f"{self.title}: the ECB publishes no rate for "
                f"{request.from_currency}/{request.to_currency}."
            )
        row = rows[-1]
        try:
            rate = float(row["rate"])
            rate_date = date.fromisoformat(str(row["date"]))
            conversion = FxConversion(
                amount=request.amount,
                from_currency=request.from_currency,
                to_currency=request.to_currency,
                rate=rate,
                result=request.amount * rate,
                rate_date=rate_date,
            )
        except (KeyError, TypeError, ValueError, ValidationError) as exc:
            raise AdapterError(f"{self.title}: the rate row is malformed.") from exc
        warnings = []
        if request.on_date is not None and rate_date != request.on_date:
            warnings.append(
                self.warn(
                    "rate_date",
                    f"No ECB rate on {request.on_date.isoformat()} (weekend or holiday); "
                    f"used the rate of {rate_date.isoformat()}.",
                )
            )
        return Result(data=conversion, warnings=warnings, delay_minutes=None)


def _message(response: Any) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    if isinstance(body, dict) and isinstance(body.get("message"), str):
        return body["message"]
    return f"HTTP {response.status_code}"
