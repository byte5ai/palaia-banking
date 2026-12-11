"""The result envelope every tool answers in (plan 9.3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Warning_(BaseModel):
    """Something the caller should know about the result.

    Codes: ``row_dropped`` (a row failed validation and was left out),
    ``quota`` (the service's quota is nearly or fully used), ``not_covered``
    (a service does not have this instrument), ``credentials_missing``,
    ``service_error``, ``unit`` (a unit rule changed the reported currency),
    ``settings`` (a problem with the add-on's settings).
    """

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    provider: str | None = None


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    #: How far the data lags behind the venue, when the service says so.
    delay_minutes: int | None = None
    #: Notices the provider requires with every result (attribution, source,
    #: delay). Pass them on when showing the data.
    notices: list[str] = Field(default_factory=list)
    #: The services asked, in order.
    tried: list[str] = Field(default_factory=list)
    #: Extra fields of the answering service beyond the standard model.
    extras: dict[str, Any] = Field(default_factory=dict)


class Envelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data: Any = None
    #: The service that answered; empty when none could.
    provider: str | None = None
    warnings: list[Warning_] = Field(default_factory=list)
    metadata: Metadata = Field(default_factory=Metadata)
    #: Set when no service could answer: what is missing and what to do.
    error: str | None = None


async def guard(call: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
    """Turn invalid tool arguments into an envelope with a readable error."""
    try:
        return await call()
    except (ValidationError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            msgs = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'value'}: {e['msg']}" for e in exc.errors()
            )
        else:
            msgs = str(exc)
        return Envelope(error=f"Invalid arguments: {msgs}").model_dump(mode="json")
