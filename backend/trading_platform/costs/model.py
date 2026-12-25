"""comdirect order cost calculator, round trip and break-even."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from trading_platform.costs.schedule import FeeSchedule
from trading_platform.domain import DepotType, LiquidityClass, Venue
from trading_platform.money import ZERO, eur


@dataclass(frozen=True)
class OrderCost:
    commission: Decimal
    exchange_fee: Decimal
    third_party_fee: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.commission + self.exchange_fee + self.third_party_fee


class CostModel:
    """Exact fee calculation for one depot type.

    Pure Depot orders go through gettex only; Classic defaults to Xetra.
    """

    def __init__(
        self,
        depot: DepotType,
        schedule: FeeSchedule | None = None,
        venue: Venue | None = None,
    ) -> None:
        self.depot = depot
        self.schedule = schedule or FeeSchedule.load()
        if depot == DepotType.PURE:
            if venue not in (None, Venue.GETTEX):
                raise ValueError("Pure Depot can only trade via gettex")
            venue = Venue.GETTEX
        else:
            venue = venue or Venue.XETRA
        self.venue = venue

    def order_cost(self, volume: Decimal, third_party: Decimal = ZERO) -> OrderCost:
        """Fees for ONE order (one side) of the given EUR volume."""
        if volume <= 0:
            raise ValueError("order volume must be positive")
        if third_party < 0:
            raise ValueError("third-party cost must not be negative")
        s = self.schedule
        if self.depot == DepotType.PURE:
            commission = s.pure_flat
        else:
            raw = s.classic_base + volume * s.classic_pct
            commission = min(max(eur(raw), s.classic_min), s.classic_max)
        ex = s.exchange_fees[self.venue]
        exchange = ZERO if ex.pct == 0 else max(eur(volume * ex.pct), ex.minimum)
        return OrderCost(commission=commission, exchange_fee=exchange, third_party_fee=third_party)

    def round_trip_fees(self, entry_volume: Decimal, exit_volume: Decimal | None = None) -> Decimal:
        exit_volume = entry_volume if exit_volume is None else exit_volume
        return self.order_cost(entry_volume).total + self.order_cost(exit_volume).total

    def slippage_per_side(self, volume: Decimal, liquidity: LiquidityClass) -> Decimal:
        """Assumed spread + slippage cost for one side (an assumption, not a comdirect fee)."""
        return volume * self.schedule.slippage_bps[liquidity] / Decimal(10000)

    def round_trip_cost(
        self,
        entry_volume: Decimal,
        liquidity: LiquidityClass = LiquidityClass.HIGH,
        exit_volume: Decimal | None = None,
    ) -> Decimal:
        """Fees plus assumed slippage for buying and selling again."""
        exit_volume = entry_volume if exit_volume is None else exit_volume
        slip = self.slippage_per_side(entry_volume, liquidity) + self.slippage_per_side(
            exit_volume, liquidity
        )
        return self.round_trip_fees(entry_volume, exit_volume) + slip

    def breakeven_move_pct(
        self, volume: Decimal, liquidity: LiquidityClass = LiquidityClass.HIGH
    ) -> Decimal:
        """Price move (in percent) needed to cover all costs, at constant volume."""
        return self.round_trip_cost(volume, liquidity) / volume * Decimal(100)


def compare_depots(
    volume: Decimal,
    liquidity: LiquidityClass = LiquidityClass.HIGH,
    schedule: FeeSchedule | None = None,
) -> dict[str, object]:
    schedule = schedule or FeeSchedule.load()
    out: dict[str, object] = {}
    costs: dict[str, Decimal] = {}
    for depot in DepotType:
        model = CostModel(depot, schedule)
        costs[depot.value] = model.round_trip_cost(volume, liquidity)
        out[depot.value] = {
            "venue": model.venue.value,
            "fees_round_trip": model.round_trip_fees(volume),
            "total_round_trip_with_slippage": costs[depot.value],
            "breakeven_move_pct": model.breakeven_move_pct(volume, liquidity),
        }
    out["cheaper"] = min(costs, key=lambda k: costs[k])
    return out
