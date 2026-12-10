"""The MCP surface: tool list and argument handling, in-process."""

from __future__ import annotations

import httpx
import pytest
from mcp import Client

from palaia_finance.app import build
from palaia_finance.server import create_server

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


def _server(env=None):
    return create_server(build(env or {"SERVICES": "none"}, httpx.AsyncClient(), {}))


@pytest.mark.anyio
async def test_lists_the_nine_read_only_tools():
    async with Client(_server()) as client:
        tools = (await client.list_tools()).tools
    assert {t.name for t in tools} == TOOLS
    assert all(t.annotations and t.annotations.read_only_hint for t in tools)


@pytest.mark.anyio
async def test_invalid_arguments_come_back_in_the_envelope():
    async with Client(_server()) as client:
        res = await client.call_tool("quote", {})
        out = res.structured_content
        assert out["data"] is None
        assert out["error"].startswith("Invalid arguments: Name the security")
        res = await client.call_tool("quote", {"isin": "NOT-AN-ISIN"})
        assert "isin" in res.structured_content["error"]


@pytest.mark.anyio
async def test_coverage_answers_without_services():
    async with Client(_server()) as client:
        res = await client.call_tool("coverage", {})
    out = res.structured_content
    assert out["provider"] == "palaia-finance"
    assert out["data"]["services"] == []
    assert out["warnings"][0]["code"] == "settings"


def test_request_urls_with_keys_never_reach_the_log(caplog):
    import logging

    from palaia_finance.server import quiet_request_logs

    quiet_request_logs()
    with caplog.at_level(logging.INFO):
        logging.getLogger("httpx").info("HTTP Request: GET https://eodhd.com/api/x?api_token=k")
    assert "api_token" not in caplog.text
