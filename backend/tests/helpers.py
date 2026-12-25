"""Shared test helpers."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from trading_platform.domain import Bar
from trading_platform.market_calendar import BERLIN

DAY_START = datetime(2026, 3, 3, 9, 0, tzinfo=BERLIN)


def mk(i: int, o, h, low, c, v: int = 1000, start: datetime = DAY_START) -> Bar:
    return Bar(
        ts=start + timedelta(minutes=5 * i),
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(low)),
        close=Decimal(str(c)),
        volume=v,
    )


def flat_bars(
    n: int, price="100", spread="0.5", vol: int = 1000, start_index: int = 0
) -> list[Bar]:
    p = Decimal(price)
    s = Decimal(spread)
    return [mk(start_index + i, p, p + s, p - s, p, vol) for i in range(n)]
