"""Risk manager: approves, resizes or rejects each trade and trips the daily circuit breaker."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from trading_platform.costs import CostModel
from trading_platform.money import ZERO, floor_int
from trading_platform.risk.profiles import RiskProfile
from trading_platform.scanner import Candidate


@dataclass
class RiskState:
    equity: Decimal
    cash: Decimal
    start_of_day_equity: Decimal
    realized_pnl_today: Decimal = ZERO  # net of fees
    unrealized_pnl: Decimal = ZERO
    open_risk: Decimal = ZERO  # sum of worst-case losses of open positions
    open_symbols: set[str] = field(default_factory=set)
    trades_today: int = 0
    halted: bool = False


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    quantity: int = 0
    notional: Decimal = ZERO
    worst_case_loss: Decimal = ZERO
    round_trip_cost: Decimal = ZERO
    reasons: tuple[str, ...] = ()


class RiskManager:
    def __init__(self, profile: RiskProfile, cost_model: CostModel) -> None:
        self.profile = profile
        self.cost = cost_model

    # --- daily limits -------------------------------------------------------------
    def daily_loss_budget(self, state: RiskState) -> Decimal:
        return state.start_of_day_equity * self.profile.max_daily_loss_pct

    def net_loss_today(self, state: RiskState) -> Decimal:
        return max(ZERO, -(state.realized_pnl_today + state.unrealized_pnl))

    def circuit_breaker_tripped(self, state: RiskState) -> bool:
        return self.net_loss_today(state) >= self.daily_loss_budget(state)

    # --- sizing -------------------------------------------------------------------
    def cash_needed(self, qty: int, c: Candidate) -> Decimal:
        entry = c.signal.entry
        notional = entry * qty
        slip = self.cost.slippage_per_side(notional, c.instrument.liquidity)
        return notional + slip + self.cost.order_cost(notional).total

    def _worst_case(self, qty: int, c: Candidate) -> Decimal:
        sig = c.signal
        notional = sig.entry * qty
        return qty * (sig.entry - sig.stop) + self.cost.round_trip_cost(
            notional, c.instrument.liquidity
        )

    def _max_qty(self, upper: int, ok) -> int:  # type: ignore[no-untyped-def]
        """Largest qty in [0, upper] with ok(qty) true; ok is monotone (true then false)."""
        lo, hi = 0, upper
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if ok(mid):
                lo = mid
            else:
                hi = mid - 1
        return lo

    def assess(self, c: Candidate, state: RiskState) -> RiskDecision:
        p = self.profile
        sig = c.signal
        reasons: list[str] = []
        if state.halted:
            reasons.append("trading halted (circuit breaker or kill switch)")
        if self.circuit_breaker_tripped(state):
            reasons.append("daily loss limit reached")
        if sig.strategy not in p.allowed_strategies:
            reasons.append(f"strategy {sig.strategy} not allowed by profile {p.name}")
        if state.trades_today >= p.max_trades_per_day:
            reasons.append("max trades per day reached")
        if len(state.open_symbols) >= p.max_open_positions:
            reasons.append("max open positions reached")
        if sig.symbol in state.open_symbols:
            reasons.append("position in this symbol already open")
        if reasons:
            return RiskDecision(False, reasons=tuple(reasons))

        remaining_daily = (
            self.daily_loss_budget(state) - self.net_loss_today(state) - state.open_risk
        )
        if remaining_daily <= 0:
            return RiskDecision(False, reasons=("daily loss budget fully committed",))
        risk_budget = min(state.equity * p.risk_per_trade_pct, remaining_daily)
        notional_cap = state.equity * p.max_position_pct
        upper = min(floor_int(notional_cap / sig.entry), floor_int(state.cash / sig.entry))
        qty = self._max_qty(
            upper,
            lambda q: (
                self.cash_needed(q, c) <= state.cash and self._worst_case(q, c) <= risk_budget
            ),
        )
        if qty < 1:
            return RiskDecision(
                False, reasons=("cannot size a position within risk budget, cash and caps",)
            )

        notional = sig.entry * qty
        cost = self.cost.round_trip_cost(notional, c.instrument.liquidity)
        per_share = c.win_probability * (sig.target - sig.entry) - (1 - c.win_probability) * (
            sig.entry - sig.stop
        )
        gross = per_share * qty
        if gross - cost <= 0:
            reasons.append("net expected edge after costs is not positive at final size")
        else:
            ratio = gross / cost
            if ratio < p.min_edge_to_cost:
                reasons.append(f"edge/cost {ratio:.2f} below profile minimum {p.min_edge_to_cost}")
        if cost / notional > p.max_cost_share:
            reasons.append(
                f"round-trip cost is {cost / notional:.2%} of the position, above {p.max_cost_share:.2%}"
            )
        if reasons:
            return RiskDecision(
                False, quantity=qty, notional=notional, round_trip_cost=cost, reasons=tuple(reasons)
            )
        return RiskDecision(
            True,
            quantity=qty,
            notional=notional,
            worst_case_loss=self._worst_case(qty, c),
            round_trip_cost=cost,
            reasons=("approved",),
        )
