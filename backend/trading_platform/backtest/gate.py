"""Validation gate: the evidence required before ACTIVE (real money) may even be considered.

Passing the gate is necessary, never sufficient: it does not predict future profit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from trading_platform.backtest.metrics import Metrics
from trading_platform.domain import DataSource
from trading_platform.money import ZERO


@dataclass(frozen=True)
class GateThresholds:
    min_oos_trades: int = 30
    min_oos_expectancy: Decimal = ZERO  # net expectancy per trade must be strictly above this
    max_drawdown_pct: float = 10.0
    min_paper_days: int = 20


@dataclass(frozen=True)
class GateCheck:
    name: str
    passed: bool
    value: str
    required: str

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "passed": self.passed,
            "value": self.value,
            "required": self.required,
        }


@dataclass(frozen=True)
class GateResult:
    passed: bool
    checks: list[GateCheck]

    def to_dict(self) -> dict[str, object]:
        return {"passed": self.passed, "checks": [c.to_dict() for c in self.checks]}


def evaluate_gate(
    *,
    data_source: DataSource,
    out_of_sample: Metrics,
    sensitivity: Sequence[Metrics],
    paper_books: Sequence[dict[str, Any]],
    thresholds: GateThresholds | None = None,
) -> GateResult:
    """`paper_books` are daily books of TEST mode; synthetic days never count."""
    t = thresholds or GateThresholds()
    real_books = [b for b in paper_books if b["data_source"] != DataSource.SYNTHETIC.value]
    unreconciled = [b for b in real_books if not b["reconciled"]]
    checks = [
        GateCheck(
            "real market data",
            data_source != DataSource.SYNTHETIC,
            data_source.value,
            "not synthetic",
        ),
        GateCheck(
            "out-of-sample trades",
            out_of_sample.trades >= t.min_oos_trades,
            str(out_of_sample.trades),
            f">= {t.min_oos_trades}",
        ),
        GateCheck(
            "out-of-sample net expectancy per trade",
            out_of_sample.expectancy > t.min_oos_expectancy,
            f"{out_of_sample.expectancy:.2f} EUR",
            f"> {t.min_oos_expectancy} EUR",
        ),
        GateCheck(
            "max drawdown",
            out_of_sample.max_drawdown_pct <= t.max_drawdown_pct,
            f"{out_of_sample.max_drawdown_pct:.2f} %",
            f"<= {t.max_drawdown_pct} %",
        ),
        GateCheck(
            "parameter sensitivity (all scaled variants stay profitable)",
            bool(sensitivity) and all(m.net_pnl > 0 for m in sensitivity),
            ", ".join(f"{m.net_pnl:.2f}" for m in sensitivity) or "not run",
            "net P&L > 0 for every variant",
        ),
        GateCheck(
            "paper trading days with real data",
            len(real_books) >= t.min_paper_days,
            str(len(real_books)),
            f">= {t.min_paper_days}",
        ),
        GateCheck(
            "all paper days reconciled",
            not unreconciled and bool(real_books),
            f"{len(unreconciled)} unreconciled",
            "0 unreconciled",
        ),
    ]
    return GateResult(passed=all(c.passed for c in checks), checks=checks)
