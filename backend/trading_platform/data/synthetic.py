"""Deterministic SYNTHETIC market data. NOT real prices; only for demos and tests.

Pure random walks have no exploitable edge, so strategies are expected to lose money
after costs on this data. That is intentional: it shows the platform does not invent
profits. A real data source is required for any meaningful evaluation.
"""

from __future__ import annotations

import hashlib
import math
import random
from datetime import date, datetime, timedelta
from decimal import Decimal

from trading_platform.data.base import BAR_MINUTES
from trading_platform.domain import Bar, DataSource, Instrument, LiquidityClass
from trading_platform.market_calendar import BERLIN, XetraCalendar

DEFAULT_UNIVERSE = [
    Instrument("SAP.DE", "DE0007164600", "SAP SE", LiquidityClass.HIGH),
    Instrument("SIE.DE", "DE0007236101", "Siemens AG", LiquidityClass.HIGH),
    Instrument("ALV.DE", "DE0008404005", "Allianz SE", LiquidityClass.HIGH),
    Instrument("DTE.DE", "DE0005557508", "Deutsche Telekom AG", LiquidityClass.HIGH),
    Instrument("BMW.DE", "DE0005190003", "BMW AG", LiquidityClass.HIGH),
    Instrument("MBG.DE", "DE0007100000", "Mercedes-Benz Group AG", LiquidityClass.HIGH),
    Instrument("BAS.DE", "DE000BASF111", "BASF SE", LiquidityClass.HIGH),
    Instrument("EXS1.DE", "DE0005933931", "iShares Core DAX UCITS ETF", LiquidityClass.MEDIUM),
]


def _seed(*parts: object) -> int:
    digest = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(digest[:8], "big")


class SyntheticProvider:
    name = "synthetic"
    source = DataSource.SYNTHETIC

    def __init__(
        self,
        seed: int = 1,
        calendar: XetraCalendar | None = None,
        instruments: list[Instrument] | None = None,
        bar_volatility: float = 0.0015,
    ) -> None:
        self.seed = seed
        self.calendar = calendar or XetraCalendar()
        self._instruments = instruments or list(DEFAULT_UNIVERSE)
        self.bar_volatility = bar_volatility

    def universe(self) -> list[Instrument]:
        return list(self._instruments)

    def get_bars(self, symbol: str, day: date) -> list[Bar]:
        session = self.calendar.session(day)
        if session is None:
            return []
        rnd = random.Random(_seed(self.seed, symbol, day.isoformat()))  # noqa: S311 - not crypto
        base = 20 + (_seed("base", symbol) % 18000) / 100  # 20 .. 200 EUR
        wave = 1 + 0.03 * math.sin(day.toordinal() / 9 + (_seed("phase", symbol) % 100))
        price = base * wave * (1 + rnd.gauss(0, 0.004))
        bars: list[Bar] = []
        ts: datetime = session[0]
        end = session[1]
        while ts < end:
            o = price
            path = [o]
            for _ in range(4):
                path.append(path[-1] * (1 + rnd.gauss(0, self.bar_volatility / 2)))
            c = path[-1]
            h = max(path) * (1 + abs(rnd.gauss(0, self.bar_volatility / 4)))
            low = min(path) * (1 - abs(rnd.gauss(0, self.bar_volatility / 4)))
            vol = int(rnd.lognormvariate(8.5, 0.5))
            bars.append(
                Bar(
                    ts=ts,
                    open=_p(o),
                    high=_p(max(h, o, c)),
                    low=_p(min(low, o, c)),
                    close=_p(c),
                    volume=vol,
                )
            )
            price = c
            ts = (ts.astimezone(BERLIN) + timedelta(minutes=BAR_MINUTES)).astimezone(BERLIN)
        return bars


def _p(x: float) -> Decimal:
    return Decimal(str(round(x, 2)))
