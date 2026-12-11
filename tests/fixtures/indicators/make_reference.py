"""Generates reference.json: made-up price series and the indicator values
worked out from the textbook definitions.

Deliberately naive and independent of palaia_finance (it must not import it):
every value is computed by the plainest loop from the definition, so the
tests compare the library against a second implementation, not against
itself. Conventions, as in the textbook definitions:

- SMA: mean of the last ``period`` closes; first value at index period - 1.
- EMA: alpha = 2 / (period + 1); seeded with the SMA of the first ``period``
  closes (so the first value is at index period - 1), then
  ``alpha * close + (1 - alpha) * previous``.
- RSI (Wilder): average gain and loss of the first ``period`` changes (first
  value at index ``period``), then ``(previous * (period - 1) + current) /
  period``; RSI = 100 - 100 / (1 + avg_gain / avg_loss).
- ATR (Wilder): true range = max(high - low, |high - previous close|,
  |low - previous close|), the first bar's is high - low; the first ATR (at
  index period - 1) is the mean of the first ``period`` true ranges, then
  Wilder's smoothing.
- Bollinger: middle = SMA; bands = middle +- k * standard deviation of the
  same window. Population standard deviation (divisor n), the convention
  Bollinger himself uses and the one the previous StockCharts-derived
  reference fixed.

The prices are invented (a seeded pseudo-random walk); no real market data.

Run:  python3 tests/fixtures/indicators/make_reference.py
"""

import json
import random
from pathlib import Path


def walk(seed, n, start, step):
    rng = random.Random(seed)  # noqa: S311 (made-up data, not security)
    price = start
    out = []
    for _ in range(n):
        price = max(1.0, price + rng.uniform(-step, step))
        out.append(round(price, 2))
    return out


def sma_at(values, end, period):
    window = values[end - period + 1 : end + 1]
    return sum(window) / period


def sma(values, period):
    return [None if i < period - 1 else sma_at(values, i, period) for i in range(len(values))]


def ema(values, period):
    alpha = 2 / (period + 1)
    out = [None] * len(values)
    out[period - 1] = sma_at(values, period - 1, period)
    for i in range(period, len(values)):
        out[i] = alpha * values[i] + (1 - alpha) * out[i - 1]
    return out


def rsi(closes, period):
    out = [None] * len(closes)
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    avg_gain = sum(c for c in changes[:period] if c > 0) / period
    avg_loss = sum(-c for c in changes[:period] if c < 0) / period
    for i in range(period, len(closes)):
        if i > period:
            c = changes[i - 1]
            avg_gain = (avg_gain * (period - 1) + (c if c > 0 else 0.0)) / period
            avg_loss = (avg_loss * (period - 1) + (-c if c < 0 else 0.0)) / period
        out[i] = 100 - 100 / (1 + avg_gain / avg_loss)
    return out


def atr(highs, lows, closes, period):
    true_ranges = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        true_ranges.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    out = [None] * len(closes)
    out[period - 1] = sum(true_ranges[:period]) / period
    for i in range(period, len(closes)):
        out[i] = (out[i - 1] * (period - 1) + true_ranges[i]) / period
    return out


def bollinger(closes, period, k):
    mid = sma(closes, period)
    upper = [None] * len(closes)
    lower = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        variance = sum((x - mid[i]) ** 2 for x in window) / period
        upper[i] = mid[i] + k * variance**0.5
        lower[i] = mid[i] - k * variance**0.5
    return mid, upper, lower


def main():
    rsi_close = walk(101, 33, 52.0, 1.1)
    ma_close = walk(102, 30, 31.0, 0.9)

    atr_close = walk(103, 30, 74.0, 1.4)
    rng = random.Random(104)  # noqa: S311 (made-up data, not security)
    atr_high = [round(c + rng.uniform(0.2, 1.6), 2) for c in atr_close]
    atr_low = [round(c - rng.uniform(0.2, 1.6), 2) for c in atr_close]

    bb_close = walk(105, 42, 120.0, 2.2)
    middle, upper, lower = bollinger(bb_close, 20, 2)

    reference = {
        "_source": (
            "Made-up prices (seeded pseudo-random walk); expected values from "
            "make_reference.py, a naive implementation of the textbook "
            "definitions. No real market data."
        ),
        "rsi14": {"close": rsi_close, "rsi": rsi(rsi_close, 14)},
        "ma10": {"close": ma_close, "sma": sma(ma_close, 10), "ema": ema(ma_close, 10)},
        "atr14": {
            "high": atr_high,
            "low": atr_low,
            "close": atr_close,
            "atr": atr(atr_high, atr_low, atr_close, 14),
        },
        "bb20_2": {"close": bb_close, "middle": middle, "upper": upper, "lower": lower},
    }
    target = Path(__file__).with_name("reference.json")
    target.write_text(json.dumps(reference, indent=1) + "\n")


if __name__ == "__main__":
    main()
