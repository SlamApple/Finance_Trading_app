"""A scripted demo day: one opening-range breakout that reaches its target.

This is NOT market data. It exists to show how a signal becomes a trade (entry, exit, fees)
and it is always run on a throw-away database, never on the real books.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from trading_platform.domain import Bar, DataSource, Instrument
from trading_platform.market_calendar import BERLIN

DEMO_INSTRUMENT = Instrument("DEMO.DE", "DE000DEMO001", "Demo AG (scripted)")

# (open, high, low, close, volume) per 5-minute bar from 09:00
_RANGE = ("98", "100", "96", "98", 10000)
_QUIET = ("98", "98.6", "97.9", "98.5", 10000)
_BREAKOUT = ("98.5", "101", "98.4", "100.8", 40000)
_RALLY = {
    9: ("100.9", "104", "100.9", "103.9", 10000),
    10: ("103.9", "108", "103.8", "107.9", 10000),
    11: ("107.9", "111.2", "107.8", "111", 10000),
}


def _bar(start: datetime, i: int, spec: tuple[str, str, str, str, int]) -> Bar:
    o, h, low, c, v = spec
    return Bar(
        start + timedelta(minutes=5 * i), Decimal(o), Decimal(h), Decimal(low), Decimal(c), v
    )


class DemoProvider:
    name = "demo"
    source = DataSource.SYNTHETIC

    def universe(self) -> list[Instrument]:
        return [DEMO_INSTRUMENT]

    def get_bars(self, symbol: str, day: date) -> list[Bar]:
        if symbol != DEMO_INSTRUMENT.symbol:
            return []
        start = datetime.combine(day, time(9, 0), BERLIN)
        bars: list[Bar] = []
        last = Decimal("111")
        for i in range(102):
            if i < 6:
                spec = _RANGE
            elif i == 6:
                spec = _QUIET
            elif i == 7:
                spec = _BREAKOUT
            elif i in _RALLY:
                spec = _RALLY[i]
            else:
                spec = (
                    str(last),
                    str(last + Decimal("0.1")),
                    str(last - Decimal("0.1")),
                    str(last),
                    10000,
                )
            bar = _bar(start, i, spec)
            bars.append(bar)
            last = bar.close
        return bars
