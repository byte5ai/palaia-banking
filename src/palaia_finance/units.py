"""Currency units (plan section 7).

Some venues quote in a minor unit: London in pence (GBX), Johannesburg in
South African cents (ZAC), Tel Aviv in agorot (ILA). Services report this
inconsistently: some say "GBX" or "GBp", some say "GBP" and still deliver
pence. Each adapter decides the unit by its own tested rule and hands a
:class:`~palaia_finance.models.Price` with ``currency`` (the major ISO code)
and ``unit`` (the major code or the minor unit) to the standard model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MinorUnit:
    code: str
    currency: str
    factor: int


MINOR_UNITS: dict[str, MinorUnit] = {
    "GBX": MinorUnit("GBX", "GBP", 100),
    "ZAC": MinorUnit("ZAC", "ZAR", 100),
    "ILA": MinorUnit("ILA", "ILS", 100),
}

#: Spellings services use for minor units, mapped to the code above.
_MINOR_ALIASES = {
    "GBX": "GBX",
    "GBP_PENCE": "GBX",
    "GBPENCE": "GBX",
    "ZAC": "ZAC",
    "ZAX": "ZAC",
    "ILA": "ILA",
    "ILX": "ILA",
}

_ISO = re.compile(r"^[A-Z]{3}$")


def check_currency(code: str) -> str:
    """Return ``code`` upper-cased if it is a major currency code."""
    up = code.strip().upper()
    if not _ISO.match(up) or up in MINOR_UNITS:
        raise ValueError(f"{code!r} is not an ISO 4217 major currency code")
    return up


def resolve_unit(reported: str) -> tuple[str, str]:
    """Split a service's currency notation into ``(currency, unit)``.

    "GBp" and "GBX" both mean pence; "GBP" means pounds. The case-sensitive
    "GBp" spelling is checked before upper-casing, because upper-cased it
    would read as pounds.
    """
    raw = reported.strip()
    if raw == "GBp":
        return "GBP", "GBX"
    if raw == "ZAc":
        return "ZAR", "ZAC"
    if raw == "ILa":
        return "ILS", "ILA"
    up = raw.upper()
    alias = _MINOR_ALIASES.get(up)
    if alias:
        minor = MINOR_UNITS[alias]
        return minor.currency, minor.code
    return check_currency(up), check_currency(up)


def to_minor(currency: str) -> str:
    """The minor-unit code for a major currency that has one in this table."""
    for minor in MINOR_UNITS.values():
        if minor.currency == currency:
            return minor.code
    raise ValueError(f"no minor unit known for {currency}")


def minor_unit_venue(reported: str, minor: str) -> tuple[str, str]:
    """``(currency, unit)`` of a listing on a venue whose service delivers the
    venue's home currency in its minor unit (London: pence).

    Only a listing the service reports in that home currency, major or minor
    ("GBP", "GBX", "GBp"), is in the minor unit. A listing in another
    currency (a USD or EUR line in London) stays as reported.
    """
    currency, unit = resolve_unit(reported)
    home = MINOR_UNITS[minor]
    if currency == home.currency:
        return currency, home.code
    return currency, unit
