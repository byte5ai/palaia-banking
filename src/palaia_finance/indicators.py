"""Technical indicators, computed from a fetched history (plan 9.4).

Own implementation of the standard formulas; nothing is taken from
TradingView/Pine or another product's code.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .models import IndicatorName, IndicatorPoint, Interval

#: Standard parameters per indicator; the caller may override each.
DEFAULTS: dict[str, dict[str, float]] = {
    "sma": {"period": 20},
    "ema": {"period": 20},
    "rsi": {"period": 14},
    "macd": {"fast": 12, "slow": 26, "signal": 9},
    "bollinger": {"period": 20, "stddev": 2},
    "atr": {"period": 14},
}


def resolve_params(indicator: IndicatorName, params: dict[str, float]) -> dict[str, float]:
    """Defaults merged with the caller's values; unknown or invalid
    parameters raise ValueError with a readable message."""
    raise NotImplementedError


def default_start(
    indicator: IndicatorName, params: dict[str, float], end: date, interval: Interval
) -> date:
    """A start date that yields enough bars for the indicator to warm up and
    still show a useful series."""
    raise NotImplementedError


def compute(
    indicator: IndicatorName, params: dict[str, float], bars: list[dict[str, Any]]
) -> list[IndicatorPoint]:
    """One point per bar (oldest first). Values are None while the indicator
    is still warming up. ``bars`` are standard-model Bar dicts."""
    raise NotImplementedError
