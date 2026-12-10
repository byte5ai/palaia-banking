"""The add-on's settings.

palaia hands each field of the add-on's settings form to the container as an
environment variable named after the field, upper-cased; secret fields
arrive the same way. ``SERVICES`` lists the active services in the order
they are asked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: Services active when the owner leaves the field as it is: the ones that
#: need no account and whose terms allow personal automated use.
DEFAULT_SERVICES = ("frankfurter", "openfigi", "kraken", "coinmarketcap")


@dataclass(frozen=True, slots=True)
class Settings:
    services: tuple[str, ...]
    unknown_services: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)


def parse_services(raw: str | None, known: set[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Split the ``SERVICES`` value (commas, spaces or new lines) into known
    services in the given order without duplicates, and unknown names."""
    if raw is None or not raw.strip():
        return DEFAULT_SERVICES, ()
    services: list[str] = []
    unknown: list[str] = []
    for token in re.split(r"[\s,;]+", raw.strip().lower()):
        if not token:
            continue
        if token in known:
            if token not in services:
                services.append(token)
        elif token not in unknown:
            unknown.append(token)
    return tuple(services), tuple(unknown)


def load(env: dict[str, str], known: set[str]) -> Settings:
    services, unknown = parse_services(env.get("SERVICES"), known)
    return Settings(services=services, unknown_services=unknown, env=dict(env))
