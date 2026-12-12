"""Bounded private stdin/stdout protocol. No shell, inherited secrets or raw stderr."""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
from pathlib import Path

RUNTIME = Path("/opt/palaia-bank")
MAX_PENDING = 2
TIMEOUT = 120
APPROVAL_TTL = 600


class BridgeError(Exception):
    pass


class Bridge:
    def __init__(self, process: asyncio.subprocess.Process):
        self.process = process
        self.expiry: asyncio.TimerHandle | None = None
        self.busy = False

    @classmethod
    async def start(cls, fields: dict[str, str]) -> Bridge:
        java = shutil.which("java")
        if not java or not (RUNTIME / "classes").is_dir():
            raise BridgeError("bridge_unavailable")
        # Explicit environment: BANK_PINS and all other service secrets stay in Python.
        env = {k: os.environ[k] for k in ("PATH", "LANG") if k in os.environ}
        process = await asyncio.create_subprocess_exec(
            java,
            "-Xmx128m",
            "-XX:ActiveProcessorCount=2",
            "-XX:+DisableAttachMechanism",
            "-XX:-UsePerfData",
            "-XX:ErrorFile=/dev/null",
            "-XX:-HeapDumpOnOutOfMemoryError",
            "-XX:-CreateCoredumpOnCrash",
            "-Xlog:disable",
            "-cp",
            f"{RUNTIME}/classes:{RUNTIME}/lib/*",
            "ai.palaia.finance.FinanceBridge",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
            limit=8 * 1024 * 1024,
        )
        bridge = cls(process)
        try:
            message = "".join(
                f"{k}={base64.b64encode(v.encode()).decode()}\n" for k, v in fields.items()
            )
            process.stdin.write((message + "\n").encode())
            await process.stdin.drain()
        except BaseException:
            await bridge.close()
            raise
        return bridge

    async def receive(self) -> dict:
        import json

        try:
            line = await asyncio.wait_for(self.process.stdout.readline(), TIMEOUT)
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("status") not in {
                "ok",
                "approval_needed",
                "registration_rejected",
                "authentication_failed",
                "approval_unsupported",
                "tan_method_missing",
                "tan_media_missing",
                "not_supported",
                "bank_error",
            }:
                raise ValueError()
            if event["status"] == "approval_needed":
                self.expiry = asyncio.get_running_loop().call_later(APPROVAL_TTL, self.expire)
            else:
                await self.close()
            return event
        except asyncio.CancelledError:
            await self.close()
            raise
        except Exception:
            await self.close()
            raise BridgeError("bridge_error") from None

    def expire(self) -> None:
        if self.process.returncode is None:
            self.process.kill()
        # Reap even when no more tool calls arrive.
        asyncio.create_task(self.process.wait())

    async def resume(self) -> dict:
        if self.busy or self.process.returncode is not None:
            raise BridgeError("approval_expired")
        self.busy = True
        if self.expiry:
            self.expiry.cancel()
        try:
            self.process.stdin.write(b"continue\n")
            await self.process.stdin.drain()
            return await self.receive()
        finally:
            self.busy = False

    async def close(self) -> None:
        if self.expiry:
            self.expiry.cancel()
        if self.process.returncode is None:
            self.process.kill()
        await self.process.wait()
