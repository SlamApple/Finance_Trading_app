"""Backtest runner: replays days through the SAME engine as TEST/ACTIVE with a simulated broker."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from trading_platform.backtest.gate import GateResult, GateThresholds, evaluate_gate
from trading_platform.backtest.metrics import Metrics, compute_metrics
from trading_platform.brokers import SimulatedBroker
from trading_platform.costs import CostModel
from trading_platform.data.base import DataProvider
from trading_platform.db import Store
from trading_platform.domain import ClosedTrade, DepotType, Mode
from trading_platform.engine import EngineConfig, TradingEngine
from trading_platform.market_calendar import XetraCalendar
from trading_platform.risk import RiskProfile
from trading_platform.scanner import Scanner
from trading_platform.strategies import Strategy, default_strategies

SENSITIVITY_FACTORS = (Decimal("0.8"), Decimal("1.2"))
MIN_SPLIT_DAYS = 4


@dataclass
class BacktestResult:
    start: date
    end: date
    data_source: str
    metrics: Metrics
    equity_curve: list[tuple[date, Decimal]]
    trades: list[ClosedTrade] = field(default_factory=list)
    unreconciled_days: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "data_source": self.data_source,
            "metrics": self.metrics.to_dict(),
            "unreconciled_days": self.unreconciled_days,
            "equity_curve": [
                {"day": d.isoformat(), "equity": str(e)} for d, e in self.equity_curve
            ],
        }


def run_backtest(
    provider: DataProvider,
    days: Sequence[date],
    *,
    depot: DepotType,
    profile: RiskProfile,
    capital: Decimal,
    win_probability: Mapping[str, Decimal] | None = None,
    strategies: Sequence[Strategy] | None = None,
    calendar: XetraCalendar | None = None,
) -> BacktestResult:
    """Run the given days in order; equity carries over from day to day (compounding)."""
    if not days:
        raise ValueError("no days to backtest")
    cal = calendar or XetraCalendar()
    cost = CostModel(depot)
    broker = SimulatedBroker(cost, capital)
    engine = TradingEngine(
        broker=broker,
        scanner=Scanner(strategies or default_strategies(), cost, win_probability),
        store=Store(),  # throwaway in-memory books: a backtest never touches the real ones
        calendar=cal,
        instruments=provider.universe(),
        config=EngineConfig(
            mode=Mode.TEST,
            depot=depot,
            profile=profile,
            data_source=provider.source,
            session_id="backtest",
        ),
    )
    trades: list[ClosedTrade] = []
    daily_net: list[Decimal] = []
    curve: list[tuple[date, Decimal]] = []
    unreconciled = 0
    for day in days:
        res = engine.run_day(day, provider)
        if res.skipped:
            continue
        trades.extend(res.trades)
        daily_net.append(Decimal(res.book["net_pnl"]))
        curve.append((day, Decimal(res.book["closing_equity"])))
        if not res.reconciled:
            unreconciled += 1
    return BacktestResult(
        start=days[0],
        end=days[-1],
        data_source=provider.source.value,
        metrics=compute_metrics(trades, daily_net, [capital] + [e for _, e in curve]),
        equity_curve=curve,
        trades=trades,
        unreconciled_days=unreconciled,
    )


def split_days(days: Sequence[date], oos_fraction: float = 0.3) -> tuple[list[date], list[date]]:
    """Chronological in-sample / out-of-sample split (the later part is out-of-sample)."""
    if not 0 < oos_fraction < 1:
        raise ValueError("oos_fraction must be between 0 and 1")
    if len(days) < 2 * MIN_SPLIT_DAYS:
        raise ValueError(
            f"need at least {2 * MIN_SPLIT_DAYS} trading days for an in/out-of-sample split"
        )
    cut = max(
        MIN_SPLIT_DAYS, min(len(days) - MIN_SPLIT_DAYS, round(len(days) * (1 - oos_fraction)))
    )
    return list(days[:cut]), list(days[cut:])


@dataclass
class ValidationReport:
    in_sample: BacktestResult
    out_of_sample: BacktestResult
    sensitivity: list[BacktestResult]
    gate: GateResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "in_sample": self.in_sample.to_dict(),
            "out_of_sample": self.out_of_sample.to_dict(),
            "sensitivity": [
                {"factor": str(f), **r.to_dict()}
                for f, r in zip(SENSITIVITY_FACTORS, self.sensitivity, strict=True)
            ],
            "gate": self.gate.to_dict(),
        }


def validate(
    provider: DataProvider,
    days: Sequence[date],
    *,
    depot: DepotType,
    profile: RiskProfile,
    capital: Decimal,
    win_probability: Mapping[str, Decimal] | None = None,
    paper_books: Sequence[dict[str, Any]] = (),
    thresholds: GateThresholds | None = None,
    oos_fraction: float = 0.3,
) -> ValidationReport:
    """In-sample, out-of-sample and parameter-sensitivity runs, then the gate verdict.

    Strategy parameters are never tuned on the out-of-sample part; the sensitivity variants
    only perturb them (x0.8 / x1.2) to check that results are not a knife-edge accident.
    """
    ins, oos = split_days(days, oos_fraction)
    common: dict[str, Any] = {
        "depot": depot,
        "profile": profile,
        "capital": capital,
        "win_probability": win_probability,
    }
    in_sample = run_backtest(provider, ins, **common)
    out_of_sample = run_backtest(provider, oos, **common)
    variants = [
        run_backtest(
            provider, oos, strategies=[s.scaled(f) for s in default_strategies()], **common
        )
        for f in SENSITIVITY_FACTORS
    ]
    gate = evaluate_gate(
        data_source=provider.source,
        out_of_sample=out_of_sample.metrics,
        sensitivity=[v.metrics for v in variants],
        paper_books=paper_books,
        thresholds=thresholds,
    )
    return ValidationReport(in_sample, out_of_sample, variants, gate)
