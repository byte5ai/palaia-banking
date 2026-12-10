"""OpenFIGI: resolves ISIN, WKN, ticker and name to listings (FIGI, ticker,
exchange, security type).

API: https://api.openfigi.com/v3 (key optional). ``POST /v3/mapping`` for an
ISIN or WKN, ``POST /v3/search`` for free text. Limits per IP without a key:
mapping 25 requests a minute, search 5 a minute; with a key 250 and 20.
OpenFIGI returns neither ISIN nor currency, so a listing found by ISIN
carries the ISIN that was asked for, and the currency stays empty.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

import httpx

from ..models import Instrument, InstrumentType, SearchRequest, SearchResult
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

BASE = "https://api.openfigi.com"

#: OpenFIGI exchange codes and the ISO 10383 MIC they stand for. Each pair
#: was checked on 2026-12-10 by a mapping request with ``micCode`` that
#: returned exactly this code (XNGS, Nasdaq's segment MIC, answered UW; its
#: operating MIC is XNAS). Codes not listed here keep ``exchange`` empty;
#: the code itself is in ``extras``.
EXCH_TO_MIC: dict[str, str] = {
    "GY": "XETR",
    "GT": "XETR",
    "GF": "XFRA",
    "GS": "XSTU",
    "GM": "XMUN",
    "GD": "XDUS",
    "GH": "XHAM",
    "GI": "XHAN",
    "TH": "XGAT",
    "UN": "XNYS",
    "UW": "XNAS",
    "SE": "XSWX",
    "FP": "XPAR",
    "NA": "XAMS",
    "SQ": "XMAD",
    "AV": "XWBO",
}

_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_WKN = re.compile(r"^(?=.*[0-9])[A-Z0-9]{6}$")


def isin_valid(value: str) -> bool:
    """Format and check digit (ISO 6166, Luhn over the letters as numbers)."""
    if not _ISIN.match(value):
        return False
    digits = "".join(str(int(c, 36)) for c in value[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return (10 - total % 10) % 10 == int(value[-1])


def _type(row: dict[str, Any]) -> InstrumentType:
    st = (row.get("securityType") or "").upper()
    st2 = row.get("securityType2") or ""
    sector = row.get("marketSector") or ""
    if st == "ETP":
        return "etf"
    if st2 in ("Common Stock", "Preference", "Preferred Stock", "Depositary Receipt"):
        return "stock"
    if st2 in ("Mutual Fund", "Unit", "Unit Investment Trust"):
        return "fund"
    if st2 == "Warrant":
        return "warrant"
    if st2 == "Certificate":
        return "certificate"
    if st2 == "Index" or sector == "Index":
        return "index"
    if st2 == "CRYPTO":
        return "crypto"
    if sector in ("Corp", "Govt", "Muni", "Mtge") or st2 in ("Bond", "Bond/Note", "Note"):
        return "bond"
    if sector == "Comdty":
        return "commodity"
    if sector == "Curncy":
        return "currency"
    return "other"


class OpenFigi(Adapter):
    name: ClassVar[str] = "openfigi"
    title: ClassVar[str] = "OpenFIGI"
    credentials: ClassVar[tuple[Credential, ...]] = (
        Credential(env="OPENFIGI_API_KEY", label="OpenFIGI API key (optional)", required=False),
    )
    notices: ClassVar[tuple[str, ...]] = (
        "Identifiers and listing data from OpenFIGI (openfigi.com); metadata under the MIT "
        "licence.",
    )
    coverage: ClassVar[Coverage] = Coverage(
        tools=("search_instrument",),
        markets="Worldwide listings; identifiers only, no prices.",
        instrument_types=("stock", "etf", "fund", "bond", "warrant", "certificate", "index"),
        limits=(
            "Without a key: 5 searches and 25 ISIN/WKN lookups a minute; with a free key "
            "20 and 250."
        ),
    )
    terms_doc: ClassVar[str] = "docs/providers/openfigi.md"

    def __init__(self, env: dict[str, str], client: httpx.AsyncClient, **kwargs: Any) -> None:
        super().__init__(env, client, **kwargs)
        keyed = self.secret("OPENFIGI_API_KEY") is not None
        self.mapping_limiter = RateLimiter(250 if keyed else 25, 60.0)
        self.search_limiter = RateLimiter(20 if keyed else 5, 60.0)

    # --------------------------------------------------------------- step 1

    def search_instrument_params(self, request: SearchRequest) -> dict[str, Any]:
        query = request.query.strip()
        up = query.upper().replace(" ", "")
        if _ISIN.match(up):
            if not isin_valid(up):
                raise NotCovered(f"{self.title}: {up} is not a valid ISIN (check digit).")
            return {"endpoint": "mapping", "body": [{"idType": "ID_ISIN", "idValue": up}]}
        if _WKN.match(up):
            return {"endpoint": "mapping", "body": [{"idType": "ID_WERTPAPIER", "idValue": up}]}
        return {"endpoint": "search", "body": {"query": query}}

    # --------------------------------------------------------------- step 2

    async def search_instrument_fetch(self, params: dict[str, Any]) -> Any:
        endpoint = params["endpoint"]
        limiter = self.mapping_limiter if endpoint == "mapping" else self.search_limiter
        await limiter.wait(self.title)
        headers = {"Content-Type": "application/json"}
        key = self.secret("OPENFIGI_API_KEY")
        if key:
            headers["X-OPENFIGI-APIKEY"] = key
        response = await self.post(f"{BASE}/v3/{endpoint}", json=params["body"], headers=headers)
        if response.status_code == 429:
            raise _quota(self.title, response)
        if response.status_code == 401:
            raise AdapterError(f"{self.title}: the API key was refused; check it in the settings.")
        if response.status_code != 200:
            raise AdapterError(f"{self.title}: HTTP {response.status_code}.")
        try:
            body = response.json()
        except ValueError as exc:
            raise AdapterError(f"{self.title}: answer is not JSON.") from exc
        return {"endpoint": endpoint, "body": body, "asked": params["body"]}

    # --------------------------------------------------------------- step 3

    def search_instrument_transform(self, raw: dict[str, Any], request: SearchRequest) -> Result:
        body = raw["body"]
        isin = None
        if raw["endpoint"] == "mapping":
            if not isinstance(body, list) or not body or not isinstance(body[0], dict):
                raise AdapterError(f"{self.title}: unexpected answer.")
            job = body[0]
            if "warning" in job:
                raise NotCovered(f"{self.title}: no listing found for {request.query!r}.")
            if "error" in job:
                raise AdapterError(f"{self.title}: {job['error']}")
            rows = job.get("data") or []
            asked = raw["asked"][0]
            if asked["idType"] == "ID_ISIN":
                isin = asked["idValue"]
        else:
            if not isinstance(body, dict):
                raise AdapterError(f"{self.title}: unexpected answer.")
            rows = body.get("data") or []
            if not rows:
                raise NotCovered(f"{self.title}: no listing found for {request.query!r}.")
        instruments: list[Instrument] = []
        warnings = []
        dropped = 0
        for row in rows:
            if not isinstance(row, dict) or not row.get("ticker") or not row.get("figi"):
                dropped += 1
                continue
            exch = row.get("exchCode")
            instruments.append(
                Instrument(
                    symbol=row["ticker"],
                    name=row.get("name"),
                    isin=isin,
                    figi=row["figi"],
                    exchange=EXCH_TO_MIC.get(exch or ""),
                    type=_type(row),
                    provider_symbol=row["ticker"],
                    extras={
                        "openfigi_exch_code": exch,
                        "composite_figi": row.get("compositeFIGI"),
                        "share_class_figi": row.get("shareClassFIGI"),
                        "security_type": row.get("securityType"),
                    },
                )
            )
        if dropped:
            warnings.append(
                self.warn("row_dropped", f"{dropped} listing(s) without ticker or FIGI left out.")
            )
        if request.type is not None:
            instruments = [i for i in instruments if i.type == request.type]
            if not instruments:
                raise NotCovered(
                    f"{self.title}: no listing of type {request.type} for {request.query!r}."
                )
        instruments = _rank(instruments)
        total = len(instruments)
        if total > request.limit:
            warnings.append(
                self.warn(
                    "truncated",
                    f"{total} listings found; showing {request.limit}, those on exchanges with "
                    "a known MIC first. Raise limit or name an exchange to see others.",
                )
            )
        return Result(
            data=SearchResult(instruments=instruments[: request.limit]),
            warnings=warnings,
            extras={"listings_found": total},
        )


def _rank(instruments: list[Instrument]) -> list[Instrument]:
    """Listings on a known exchange first (in the order of EXCH_TO_MIC), then
    country composites, then the rest; the order within each group stays."""
    order = {code: i for i, code in enumerate(EXCH_TO_MIC)}

    def key(item: tuple[int, Instrument]) -> tuple[int, int, int]:
        idx, inst = item
        code = inst.extras.get("openfigi_exch_code") or ""
        if code in order:
            return (0, order[code], idx)
        if inst.figi and inst.figi == inst.extras.get("composite_figi"):
            return (1, 0, idx)
        return (2, 0, idx)

    return [inst for _, inst in sorted(enumerate(instruments), key=key)]


def _quota(title: str, response: httpx.Response) -> AdapterError:
    wait = response.headers.get("retry-after")
    hint = f" Retry in {wait} s." if wait else ""
    return QuotaExceeded(f"{title}: rate limit reached.{hint}")
