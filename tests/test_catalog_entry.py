"""script/check-catalog-entry against catalog-entry.json and broken copies of it."""

from __future__ import annotations

import copy
import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
check = runpy.run_path(str(ROOT / "script" / "check-catalog-entry"), run_name="check")
ENTRY = json.loads((ROOT / "catalog-entry.json").read_text(encoding="utf-8"))


def test_the_entry_matches_the_add_on():
    assert check["problems_of"](ENTRY) == []


def _broken(change):
    entry = copy.deepcopy(ENTRY)
    change(entry)
    return " | ".join(check["problems_of"](entry))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda e: e["container"].update(port=8941), "container is"),
        (lambda e: e["source"].update(value="ghcr.io/byte5ai/palaia-finance:latest"), "image"),
        (lambda e: e.update(permissions=[]), "permissions"),
        (lambda e: e["config_schema"]["properties"].pop("eodhd_api_key"), "reads EODHD_API_KEY"),
        (
            lambda e: e["config_schema"]["properties"]["coinmarketcap_api_key"].update(
                type="string"
            ),
            "must be of type 'secret'",
        ),
        (
            lambda e: e["config_schema"]["properties"].update(extra={"type": "string"}),
            "never reads EXTRA",
        ),
        (
            lambda e: e["config_schema"]["properties"]["services"].update(default="kraken"),
            "services defaults to",
        ),
    ],
)
def test_each_disagreement_is_found(change, expected):
    assert expected in _broken(change)
