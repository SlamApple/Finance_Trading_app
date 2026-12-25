"""Data provider interface and bar quality checks."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Protocol

from trading_platform.domain import Bar, DataSource, Instrument


class DataProvider(Protocol):
    name: str
    source: DataSource

    def universe(self) -> list[Instrument]: ...

    def get_bars(self, symbol: str, day: date) -> list[Bar]:
        """Intraday bars (5 minute) for one trading day, ordered by time."""
        ...


class DataQualityError(ValueError):
    pass


BAR_MINUTES = 5


def validate_bars(
    bars: list[Bar],
    *,
    max_gap_bars: int = 3,
    now: datetime | None = None,
    max_stale: timedelta | None = None,
    max_move: Decimal = Decimal("0.20"),
) -> None:
    """Raise DataQualityError for unusable data (unsorted, duplicates, bad prices, gaps, stale, outliers)."""
    prev: Bar | None = None
    for b in bars:
        if b.ts.tzinfo is None:
            raise DataQualityError("naive timestamp")
        if min(b.open, b.high, b.low, b.close) <= 0:
            raise DataQualityError(f"non-positive price at {b.ts}")
        if b.high < max(b.open, b.close, b.low) or b.low > min(b.open, b.close, b.high):
            raise DataQualityError(f"inconsistent OHLC at {b.ts}")
        if b.volume < 0:
            raise DataQualityError(f"negative volume at {b.ts}")
        if prev is not None:
            if b.ts <= prev.ts:
                raise DataQualityError(f"bars not strictly increasing at {b.ts}")
            gap = (b.ts - prev.ts) / timedelta(minutes=BAR_MINUTES)
            if gap > max_gap_bars:
                raise DataQualityError(f"gap of {gap:.0f} bars before {b.ts}")
            if abs(b.close / prev.close - 1) > max_move:
                raise DataQualityError(f"outlier move at {b.ts}")
        prev = b
    if now is not None and max_stale is not None and bars:
        if now - (bars[-1].ts + timedelta(minutes=BAR_MINUTES)) > max_stale:
            raise DataQualityError("stale data")
