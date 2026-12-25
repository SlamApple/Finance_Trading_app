"""Risk profiles (percentages of current capital, so they scale with the editable capital)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import cast

D = Decimal

# Absolute limits that NO profile (not even a custom one) may exceed.
HARD_CAPS = {
    "max_position_pct": D("1"),  # never more than the available capital (no leverage)
    "risk_per_trade_pct": D("0.03"),
    "max_daily_loss_pct": D("0.05"),
    "max_open_positions": 5,
    "max_trades_per_day": 20,
    "min_edge_to_cost_floor": D("1.2"),  # profiles may not accept thinner edge than this
    "max_cost_share_ceiling": D("0.015"),  # round-trip cost may never exceed 1.5 % of a position
}


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class RiskProfile:
    name: str
    max_position_pct: Decimal
    risk_per_trade_pct: Decimal
    max_daily_loss_pct: Decimal
    max_open_positions: int
    max_trades_per_day: int
    min_edge_to_cost: Decimal
    max_cost_share: Decimal
    allowed_strategies: tuple[str, ...] = ("orb", "mean_reversion", "momentum")

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        c = HARD_CAPS
        if not self.name.strip():
            raise ProfileError("name required")
        if not (0 < self.max_position_pct <= c["max_position_pct"]):  # type: ignore[operator]
            raise ProfileError("max_position_pct must be in (0, 1]")
        if not (0 < self.risk_per_trade_pct <= c["risk_per_trade_pct"]):  # type: ignore[operator]
            raise ProfileError("risk_per_trade_pct exceeds hard cap of 3 %")
        if not (0 < self.max_daily_loss_pct <= c["max_daily_loss_pct"]):  # type: ignore[operator]
            raise ProfileError("max_daily_loss_pct exceeds hard cap of 5 %")
        if self.risk_per_trade_pct > self.max_daily_loss_pct:
            raise ProfileError("risk per trade cannot exceed the daily loss limit")
        if not (1 <= self.max_open_positions <= c["max_open_positions"]):  # type: ignore[operator]
            raise ProfileError("max_open_positions out of range (1..5)")
        if not (1 <= self.max_trades_per_day <= c["max_trades_per_day"]):  # type: ignore[operator]
            raise ProfileError("max_trades_per_day out of range (1..20)")
        if self.min_edge_to_cost < c["min_edge_to_cost_floor"]:  # type: ignore[operator]
            raise ProfileError("min_edge_to_cost below hard floor of 1.2")
        if not (0 < self.max_cost_share <= c["max_cost_share_ceiling"]):  # type: ignore[operator]
            raise ProfileError("max_cost_share exceeds hard ceiling of 1.5 %")
        if not self.allowed_strategies:
            raise ProfileError("at least one strategy must be allowed")

    def with_changes(self, **changes: object) -> RiskProfile:
        return replace(self, **changes)  # type: ignore[arg-type]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "max_position_pct": str(self.max_position_pct),
            "risk_per_trade_pct": str(self.risk_per_trade_pct),
            "max_daily_loss_pct": str(self.max_daily_loss_pct),
            "max_open_positions": self.max_open_positions,
            "max_trades_per_day": self.max_trades_per_day,
            "min_edge_to_cost": str(self.min_edge_to_cost),
            "max_cost_share": str(self.max_cost_share),
            "allowed_strategies": list(self.allowed_strategies),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> RiskProfile:
        try:
            return cls(
                name=str(raw["name"]),
                max_position_pct=D(str(raw["max_position_pct"])),
                risk_per_trade_pct=D(str(raw["risk_per_trade_pct"])),
                max_daily_loss_pct=D(str(raw["max_daily_loss_pct"])),
                max_open_positions=int(raw["max_open_positions"]),  # type: ignore[call-overload]
                max_trades_per_day=int(raw["max_trades_per_day"]),  # type: ignore[call-overload]
                min_edge_to_cost=D(str(raw["min_edge_to_cost"])),
                max_cost_share=D(str(raw["max_cost_share"])),
                allowed_strategies=tuple(cast("Iterable[str]", raw.get("allowed_strategies", ()))),
            )
        except (KeyError, ArithmeticError, TypeError) as exc:
            raise ProfileError("invalid profile data") from exc


PROFILES: dict[str, RiskProfile] = {
    "conservative": RiskProfile(
        "conservative", D("0.50"), D("0.0075"), D("0.015"), 1, 3, D("3.0"), D("0.01")
    ),
    "balanced": RiskProfile(
        "balanced", D("0.75"), D("0.0125"), D("0.025"), 2, 5, D("2.0"), D("0.0125")
    ),
    "aggressive": RiskProfile(
        "aggressive", D("1.00"), D("0.02"), D("0.04"), 3, 8, D("1.5"), D("0.015")
    ),
}
