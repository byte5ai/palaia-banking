"""Routes a tool call through the active services, in the owner's order.

The first active service that serves the tool and has the instrument
answers. Every service that was skipped, and why, goes into the warnings.
No service outside the owner's active list is ever asked; if none of them
can answer, the envelope says so and names what is missing.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from .adapters.base import Adapter, AdapterError, NotCovered, QuotaExceeded
from .envelope import Envelope, Metadata, Warning_


class Router:
    def __init__(
        self,
        active: Sequence[Adapter],
        inactive: Sequence[type[Adapter]] = (),
        settings_warnings: Sequence[Warning_] = (),
    ) -> None:
        self.active = list(active)
        self.inactive = list(inactive)
        self.settings_warnings = list(settings_warnings)

    def candidates(self, tool: str) -> list[Adapter]:
        return [a for a in self.active if a.serves(tool)]

    async def run(self, tool: str, request: BaseModel, *, what: str) -> Envelope:
        """``what`` names the request for messages, e.g. "quote for SAP on XETR"."""
        warnings: list[Warning_] = list(self.settings_warnings)
        tried: list[str] = []
        candidates = self.candidates(tool)
        if not candidates:
            return Envelope(
                warnings=warnings,
                metadata=Metadata(tried=tried),
                error=self._nobody_serves(tool, what),
            )
        for adapter in candidates:
            missing = adapter.missing_credentials()
            if missing:
                labels = ", ".join(c.label for c in missing)
                warnings.append(
                    adapter.warn(
                        "credentials_missing",
                        f"{adapter.title}: {labels} missing; enter it in the add-on's settings.",
                    )
                )
                continue
            tried.append(adapter.name)
            try:
                result = await adapter.run(tool, request)
            except NotCovered as exc:
                warnings.append(adapter.warn("not_covered", str(exc)))
                continue
            except QuotaExceeded as exc:
                warnings.append(adapter.warn("quota", str(exc)))
                continue
            except AdapterError as exc:
                warnings.append(adapter.warn("service_error", str(exc)))
                continue
            return Envelope(
                data=result.data.model_dump(mode="json"),
                provider=adapter.name,
                warnings=warnings + result.warnings,
                metadata=Metadata(
                    delay_minutes=result.delay_minutes,
                    notices=list(adapter.notices),
                    tried=tried,
                    extras=result.extras,
                ),
            )
        return Envelope(
            warnings=warnings,
            metadata=Metadata(tried=tried),
            error=f"No active service could answer the {what}. The warnings say why for each one.",
        )

    def _nobody_serves(self, tool: str, what: str) -> str:
        could = [a.title for a in self.inactive if tool in a.coverage.tools]
        text = f"No active service serves the {what}."
        if could:
            text += (
                " Services that could, once activated in the add-on's settings: "
                + ", ".join(could)
                + "."
            )
        return text
