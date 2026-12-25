"""Small Decimal-based indicator helpers (no float, no look-ahead: callers pass past bars only)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from trading_platform.domain import Bar


def sma(values: Sequence[Decimal]) -> Decimal:
    if not values:
        raise ValueError("empty sequence")
    return sum(values, Decimal(0)) / len(values)


def stdev(values: Sequence[Decimal]) -> Decimal:
    """Population standard deviation."""
    m = sma(values)
    var = sum(((v - m) ** 2 for v in values), Decimal(0)) / len(values)
    return var.sqrt()


def true_ranges(bars: Sequence[Bar]) -> list[Decimal]:
    out: list[Decimal] = []
    for i, b in enumerate(bars):
        if i == 0:
            out.append(b.high - b.low)
        else:
            pc = bars[i - 1].close
            out.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    return out


def atr(bars: Sequence[Bar], period: int = 14) -> Decimal:
    trs = true_ranges(bars)
    return sma(trs[-period:])


def avg_volume(bars: Sequence[Bar]) -> Decimal:
    return sma([Decimal(b.volume) for b in bars])
