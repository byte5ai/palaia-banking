"""MCP client for smoke/smoke-test.sh; runs with the image's own Python.

    python - <mcp url> <check> [<unknown service set in SERVICES>]

basic:  initialize, the nine read-only tools, coverage without services,
        and one live call (fx_convert through the ECB rates) that proves
        egress and TLS work in the image.
"""

import asyncio
import sys

from mcp import Client

TOOLS = {
    "coverage",
    "search_instrument",
    "quote",
    "history",
    "indicators",
    "fx_convert",
    "crypto_quote",
    "crypto_history",
    "crypto_portfolio",
}


def fail(message: str) -> None:
    print(f"FAIL: {message}", file=sys.stderr)
    sys.exit(1)


async def basic(target, unknown: str | None = None) -> None:
    async with Client(target) as client:
        tools = (await client.list_tools()).tools
        names = {t.name for t in tools}
        if names != TOOLS:
            fail(f"tools are {sorted(names)}")
        if not all(t.annotations and t.annotations.read_only_hint for t in tools):
            fail("a tool is not marked read-only")
        print(f"tools/list: {len(tools)} read-only tools")

        cov = (await client.call_tool("coverage", {})).structured_content
        services = sorted(
            (s for s in cov["data"]["services"] if s["active"]), key=lambda s: s["order"]
        )
        active = [s["service"] for s in services]
        if active != ["frankfurter", "openfigi", "kraken", "coinmarketcap"]:
            fail(f"default active services are {active}")
        print(f"coverage: active {active}")
        cmc = next(s for s in services if s["service"] == "coinmarketcap")
        if not cmc["ready"]:
            fail(f"coinmarketcap is not ready without a key: {cmc}")
        print("coverage: coinmarketcap ready without a key")
        if unknown:
            notes = [w["message"] for w in cov["warnings"] if w["code"] == "settings"]
            if not any(unknown in n for n in notes):
                fail(f"the unknown service {unknown} is not reported: {cov['warnings']}")
            print(f"coverage: reports the unknown service {unknown}")

        fx = (
            await client.call_tool(
                "fx_convert", {"from_currency": "EUR", "to_currency": "USD", "amount": 100}
            )
        ).structured_content
        if fx.get("error") or fx.get("provider") != "frankfurter":
            fail(f"fx_convert: {fx}")
        print(f"fx_convert: 100 EUR = {fx['data']['result']} USD ({fx['data']['rate_date']})")


if __name__ == "__main__":
    url, check, *rest = sys.argv[1:]
    asyncio.run({"basic": basic}[check](url, *rest))
