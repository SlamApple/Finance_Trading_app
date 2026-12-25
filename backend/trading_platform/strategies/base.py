"""Strategy interface. Strategies only ever see bars that are already complete (no look-ahead)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal

from trading_platform.data.base import BAR_MINUTES
from trading_platform.domain import Bar, Signal

MIN_RISK_FRACTION = Decimal("0.001")  # stop must be at least 0.1 % away
MAX_RISK_FRACTION = Decimal("0.05")  # and at most 5 % away
TICK = Decimal("0.01")


class Strategy(ABC):
    """Long-only intraday strategy (no leverage and no short selling in this version)."""

    name: str

    @abstractmethod
    def evaluate(self, symbol: str, bars: Sequence[Bar]) -> Signal | None:
        """Return a long signal based on `bars` (all completed), or None."""

    @abstractmethod
    def scaled(self, factor: Decimal) -> Strategy:
        """A copy with numeric parameters scaled (used for parameter sensitivity checks)."""


def build_signal(
    name: str,
    symbol: str,
    bars: Sequence[Bar],
    stop: Decimal,
    target: Decimal,
    rationale: str,
) -> Signal | None:
    """Validate geometry (stop < entry < target, sane risk distance) and build the signal."""
    last = bars[-1]
    entry = last.close
    stop = stop.quantize(TICK)
    target = target.quantize(TICK)
    if not (0 < stop < entry < target):
        return None
    risk_fraction = (entry - stop) / entry
    if not (MIN_RISK_FRACTION <= risk_fraction <= MAX_RISK_FRACTION):
        return None
    return Signal(
        symbol=symbol,
        strategy=name,
        ts=last.ts + timedelta(minutes=BAR_MINUTES),
        entry=entry,
        stop=stop,
        target=target,
        rationale=rationale,
    )
