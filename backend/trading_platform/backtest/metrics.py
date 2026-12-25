"""Performance metrics. Money stays Decimal; ratios are plain floats for display only."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal

from trading_platform.domain import ClosedTrade
from trading_platform.money import ZERO

TRADING_DAYS_PER_YEAR = 252


@dataclass(frozen=True)
class Metrics:
    trades: int
    net_pnl: Decimal
    gross_pnl: Decimal
    fees: Decimal
    win_rate: float
    expectancy: Decimal  # average net P&L per trade, after all costs
    profit_factor: float | None  # None when there are no losing trades
    max_drawdown_pct: float
    sharpe: float | None  # annualised, from daily net P&L; None with fewer than 2 days
    fees_to_gross: (
        float | None
    )  # share of the gross profit eaten by fees; None without gross profit
    days: int

    def to_dict(self) -> dict[str, object]:
        out: dict[str, object] = {}
        for k, v in asdict(self).items():
            out[k] = str(v) if isinstance(v, Decimal) else v
        return out


def max_drawdown_pct(equity: Sequence[Decimal]) -> float:
    peak = ZERO
    worst = 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            worst = max(worst, float((peak - e) / peak * 100))
    return round(worst, 4)


def compute_metrics(
    trades: Sequence[ClosedTrade],
    daily_net: Sequence[Decimal],
    equity_curve: Sequence[Decimal],
) -> Metrics:
    n = len(trades)
    net = sum((t.net_pnl for t in trades), ZERO)
    gross = sum((t.gross_pnl for t in trades), ZERO)
    fees = sum((t.fees for t in trades), ZERO)
    wins = [t.net_pnl for t in trades if t.net_pnl > 0]
    losses = [-t.net_pnl for t in trades if t.net_pnl < 0]
    loss_sum = sum(losses, ZERO)
    profit_factor = float(sum(wins, ZERO) / loss_sum) if loss_sum > 0 else None
    sharpe: float | None = None
    if len(daily_net) >= 2:
        xs = [float(x) for x in daily_net]
        mean = sum(xs) / len(xs)
        var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
        if var > 0:
            sharpe = round(mean / math.sqrt(var) * math.sqrt(TRADING_DAYS_PER_YEAR), 4)
    return Metrics(
        trades=n,
        net_pnl=net,
        gross_pnl=gross,
        fees=fees,
        win_rate=round(len(wins) / n, 4) if n else 0.0,
        expectancy=(net / n) if n else ZERO,
        profit_factor=round(profit_factor, 4) if profit_factor is not None else None,
        max_drawdown_pct=max_drawdown_pct(equity_curve),
        sharpe=sharpe,
        fees_to_gross=round(float(fees / gross), 4) if gross > 0 else None,
        days=len(daily_net),
    )
