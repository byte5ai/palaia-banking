"""What every adapter is (plan 9.2).

An adapter maps one service onto the standard models. Each tool it serves
runs in three steps, three methods named after the tool:

1. ``<tool>_params(request)``: validate the request and translate it into the
   service's parameters. Raises :class:`NotCovered` when the service cannot
   have this instrument at all (wrong market, wrong asset class).
2. ``<tool>_fetch(params)``: fetch the raw data. Only this step talks to the
   service; it goes through :meth:`Adapter.get`, which enforces the rate
   limit and the cache rule.
3. ``<tool>_transform(raw, request)``: validate the raw answer row by row and
   build the standard model. A row that fails is dropped and reported as a
   warning, never taken over silently.

Tests drive step 3 with fixture responses in the documented shape and step 2 against a mocked
transport, so no test calls a live service.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel

from ..envelope import Warning_

#: Tools an adapter can serve. ``coverage`` and ``indicators`` are computed
#: by the add-on itself and are not served by adapters.
TOOLS = (
    "search_instrument",
    "quote",
    "history",
    "fx_convert",
    "crypto_quote",
    "crypto_history",
    "crypto_portfolio",
)


class AdapterError(Exception):
    """The service answered with an error or could not be reached. The
    message names the service and is safe to show."""


class NotCovered(AdapterError):
    """The service does not have this instrument, market or asset class."""


class QuotaExceeded(AdapterError):
    """The service's quota or the add-on's rate limit for it is used up."""


@dataclass(frozen=True, slots=True)
class Credential:
    #: Environment variable the add-on's settings arrive in.
    env: str
    #: What the owner enters, as named in the settings form.
    label: str
    required: bool = True


@dataclass(frozen=True, slots=True)
class Coverage:
    """What an adapter serves, for the ``coverage`` tool."""

    tools: tuple[str, ...]
    markets: str
    instrument_types: tuple[str, ...]
    #: Plan limits the owner should know (plan 3d).
    limits: str


@dataclass(slots=True)
class Result:
    """What step 3 returns: the standard model plus warnings and extras."""

    data: BaseModel
    warnings: list[Warning_] = field(default_factory=list)
    delay_minutes: int | None = None
    extras: dict[str, Any] = field(default_factory=dict)


class RateLimiter:
    """At most ``calls`` requests per ``period`` seconds (sliding window).

    ``wait`` waits up to ``max_wait`` seconds for a free slot and raises
    :class:`QuotaExceeded` if none comes, so a tool never hangs for an hour
    on CoinTracking's 20 calls per hour.
    """

    def __init__(self, calls: int, period: float, *, max_wait: float = 15.0) -> None:
        self.calls = calls
        self.period = period
        self.max_wait = max_wait
        self._stamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    def remaining(self, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        while self._stamps and now - self._stamps[0] >= self.period:
            self._stamps.popleft()
        return self.calls - len(self._stamps)

    async def wait(self, service: str) -> None:
        async with self._lock:
            now = time.monotonic()
            if self.remaining(now) > 0:
                self._stamps.append(now)
                return
            delay = self.period - (now - self._stamps[0])
            if delay > self.max_wait:
                raise QuotaExceeded(
                    f"{service}: the add-on's limit of {self.calls} calls per "
                    f"{_period_text(self.period)} is used up; next call possible in "
                    f"{int(delay) + 1} s."
                )
            await asyncio.sleep(delay)
            self._stamps.popleft()
            self._stamps.append(time.monotonic())


def _period_text(seconds: float) -> str:
    if seconds >= 3600:
        return f"{seconds / 3600:g} h"
    if seconds >= 60:
        return f"{seconds / 60:g} min"
    return f"{seconds:g} s"


class TTLCache:
    """A small in-memory cache, only for services whose terms allow caching.
    Nothing is written to disk: the add-on builds no price history."""

    def __init__(self, ttl: float, max_entries: int = 512) -> None:
        self.ttl = ttl
        self.max_entries = max_entries
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any | None:
        hit = self._items.get(key)
        if hit is None:
            return None
        stamp, value = hit
        if time.monotonic() - stamp > self.ttl:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    def put(self, key: str, value: Any) -> None:
        self._items[key] = (time.monotonic(), value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)


class Adapter:
    """Base class. Subclasses set the class attributes and implement the
    three methods for each tool they serve."""

    #: Service id as used in the ``services`` setting, lower case.
    name: ClassVar[str]
    #: Name shown to people.
    title: ClassVar[str]
    credentials: ClassVar[tuple[Credential, ...]] = ()
    #: Notices required with every result (plan 3c).
    notices: ClassVar[tuple[str, ...]] = ()
    coverage: ClassVar[Coverage]
    #: Link to the add-on's page on this service's terms check (plan 3b).
    terms_doc: ClassVar[str]
    #: The add-on's own limit for this service: (calls, period in seconds).
    rate_limit: ClassVar[tuple[int, float] | None] = None
    #: Seconds a response may be kept in memory; None where the terms do not
    #: allow caching.
    cache_ttl: ClassVar[float | None] = None

    def __init__(
        self,
        env: dict[str, str],
        client: httpx.AsyncClient,
        *,
        limiter: RateLimiter | None = None,
        cache: TTLCache | None = None,
    ) -> None:
        self.env = env
        self.client = client
        if limiter is None and self.rate_limit is not None:
            limiter = RateLimiter(*self.rate_limit)
        if cache is None and self.cache_ttl is not None:
            cache = TTLCache(self.cache_ttl)
        self.limiter = limiter
        self.cache = cache

    # -------------------------------------------------------------- credentials

    def secret(self, env_name: str) -> str | None:
        value = self.env.get(env_name, "").strip()
        return value or None

    def missing_credentials(self) -> list[Credential]:
        return [c for c in self.credentials if c.required and not self.secret(c.env)]

    def serves(self, tool: str) -> bool:
        return tool in self.coverage.tools

    # ---------------------------------------------------------------- the steps

    async def run(self, tool: str, request: BaseModel) -> Result:
        params = getattr(self, f"{tool}_params")(request)
        raw = await getattr(self, f"{tool}_fetch")(params)
        return getattr(self, f"{tool}_transform")(raw, request)

    # ---------------------------------------------------------------- fetching

    async def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        cache_key: str | None = None,
    ) -> httpx.Response:
        """GET through the rate limiter and, where allowed, the cache."""
        if cache_key and self.cache is not None:
            hit = self.cache.get(cache_key)
            if hit is not None:
                return hit
        if self.limiter is not None:
            await self.limiter.wait(self.title)
        try:
            response = await self.client.get(url, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise AdapterError(f"{self.title}: not reachable ({type(exc).__name__}).") from exc
        if cache_key and self.cache is not None and response.status_code == 200:
            self.cache.put(cache_key, response)
        return response

    async def post(
        self,
        url: str,
        *,
        data: dict[str, Any] | None = None,
        json: Any = None,
        content: str | bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """POST through the rate limiter. ``content`` sends a body as given,
        for services that sign the exact bytes."""
        if self.limiter is not None:
            await self.limiter.wait(self.title)
        try:
            return await self.client.post(
                url, data=data, json=json, content=content, headers=headers
            )
        except httpx.HTTPError as exc:
            raise AdapterError(f"{self.title}: not reachable ({type(exc).__name__}).") from exc

    def warn(self, code: str, message: str) -> Warning_:
        return Warning_(code=code, message=message, provider=self.name)
