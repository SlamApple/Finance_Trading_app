"""Scripted price paths and engine builders shared by the engine/backtest/API tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from helpers import DAY_START

from trading_platform.brokers import SimulatedBroker
from trading_platform.costs import CostModel
from trading_platform.db import Store
from trading_platform.domain import Bar, DataSource, DepotType, Instrument, Mode
from trading_platform.engine import EngineConfig, TradingEngine
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.risk import PROFILES, RiskProfile
from trading_platform.scanner import Scanner
from trading_platform.strategies import default_strategies

d = Decimal
DAY = date(2026, 3, 3)  # a Tuesday
A = Instrument("AAA.DE", "DE000AAA0001", "Alpha AG")
B = Instrument("BBB.DE", "DE000BBB0002", "Beta AG")


class ScriptedProvider:
    name = "scripted"

    def __init__(
        self, bars: dict[str, list[Bar]], source: DataSource = DataSource.SYNTHETIC
    ) -> None:
        self.bars = bars
        self.source = source

    def universe(self) -> list[Instrument]:
        return [A, B]

    def get_bars(self, symbol: str, day: date) -> list[Bar]:
        return [b for b in self.bars.get(symbol, []) if b.ts.astimezone(BERLIN).date() == day]


def _bar(day: date, i: int, spec: tuple) -> Bar:
    start = datetime.combine(day, DAY_START.timetz().replace(tzinfo=None), BERLIN)
    o, h, low, c, v = spec
    return Bar(start + timedelta(minutes=5 * i), d(str(o)), d(str(h)), d(str(low)), d(str(c)), v)


def breakout_day(
    overrides: dict[int, tuple] | None = None,
    *,
    breakout_at: int = 7,
    day: date = DAY,
    n: int = 102,
    base_low=96,
) -> list[Bar]:
    """Opening range 96..100, breakout bar on volume at `breakout_at`, then flat unless overridden.

    Defaults give an opening-range-breakout signal: entry 100.8, stop 96, target 110.4.
    """
    overrides = overrides or {}
    specs: dict[int, tuple] = {}
    for i in range(6):
        specs[i] = (98, 100, base_low, 98, 10000)
    for i in range(6, breakout_at):
        specs[i] = (98, 98.2, 97.8, 98, 10000) if breakout_at > 7 else (98, 98.6, 97.9, 98.5, 10000)
    specs[breakout_at] = (
        98.5 if breakout_at == 7 else 98,
        101,
        98.4 if breakout_at == 7 else 97.9,
        100.8,
        40000,
    )
    specs.update(overrides)
    bars: list[Bar] = []
    last_close = d("100.8")
    for i in range(n):
        spec = specs.get(i)
        if spec is None:
            p = last_close
            spec = (p, p + d("0.1"), p - d("0.1"), p, 10000)
        bar = _bar(day, i, spec)
        bars.append(bar)
        last_close = bar.close
    return bars


def flat_day(price="100", day: date = DAY, n: int = 102) -> list[Bar]:
    p = d(price)
    return [_bar(day, i, (p, p + d("0.1"), p - d("0.1"), p, 10000)) for i in range(n)]


def build(
    instruments: list[Instrument],
    *,
    depot: DepotType = DepotType.PURE,
    profile: RiskProfile | None = None,
    capital: str = "2000",
    win_p: dict[str, Decimal] | None = None,
    calendar: XetraCalendar | None = None,
    broker: SimulatedBroker | None = None,
    store: Store | None = None,
    mode: Mode = Mode.TEST,
    source: DataSource = DataSource.SYNTHETIC,
) -> TradingEngine:
    cost = CostModel(depot)
    profile = profile or PROFILES["aggressive"]
    profile = profile.with_changes(allowed_strategies=("orb",))
    scanner = Scanner(default_strategies(), cost, win_p if win_p is not None else {"orb": d("0.7")})
    broker = broker or SimulatedBroker(cost, d(capital))
    return TradingEngine(
        broker=broker,
        scanner=scanner,
        store=store or Store(),
        calendar=calendar or XetraCalendar(),
        instruments=instruments,
        config=EngineConfig(
            mode=mode, depot=depot, profile=profile, data_source=source, session_id="T1"
        ),
    )
