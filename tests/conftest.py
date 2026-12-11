from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def fixture(path: str):
    """A service response (JSON) from tests/fixtures."""
    return json.loads((FIXTURES / path).read_text())


def fixture_text(path: str) -> str:
    return (FIXTURES / path).read_text()


@pytest.fixture(autouse=True)
def _temporary_home(tmp_path, monkeypatch):
    """Tests never touch the real home or the add-on's /data."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PALAIA_FINANCE_DATA_DIR", str(tmp_path / "data"))
