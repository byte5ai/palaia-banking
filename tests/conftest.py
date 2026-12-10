from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def fixture(path: str):
    """A recorded service response (JSON) from tests/fixtures."""
    return json.loads((FIXTURES / path).read_text())


def fixture_text(path: str) -> str:
    return (FIXTURES / path).read_text()
