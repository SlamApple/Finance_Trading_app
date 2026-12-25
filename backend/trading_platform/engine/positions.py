"""In-memory position book with average-cost accounting (fees included in the cost basis)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from trading_platform.domain import ClosedTrade, Fill, Instrument
from trading_platform.money import ZERO


@dataclass
class OpenPosition:
    instrument: Instrument
    strategy: str
    quantity: int
    avg_price: Decimal
    cost_basis: Decimal  # price * quantity + buy fees
    opened_at: datetime
    stop: Decimal
    target: Decimal
    worst_case_loss: Decimal
    entry_fees: Decimal
    exit_fees: Decimal = ZERO
    realized: Decimal = ZERO
    sold_gross: Decimal = ZERO
    sold_qty: int = 0
    db_id: int | None = None
    exit_client_ids: list[str] = field(default_factory=list)
    flattening: bool = False

    @property
    def symbol(self) -> str:
        return self.instrument.symbol


class PositionBook:
    def __init__(self) -> None:
        self.open: dict[str, OpenPosition] = {}
        self.closed: list[ClosedTrade] = []

    def apply_buy(
        self,
        fill: Fill,
        instrument: Instrument,
        strategy: str,
        stop: Decimal,
        target: Decimal,
        worst_case_loss: Decimal,
    ) -> OpenPosition:
        if fill.symbol in self.open:
            raise ValueError(f"position in {fill.symbol} already open")
        pos = OpenPosition(
            instrument=instrument,
            strategy=strategy,
            quantity=fill.quantity,
            avg_price=fill.price,
            cost_basis=fill.gross + fill.fees,
            opened_at=fill.ts,
            stop=stop,
            target=target,
            worst_case_loss=worst_case_loss,
            entry_fees=fill.fees,
        )
        self.open[fill.symbol] = pos
        return pos

    def apply_sell(self, fill: Fill) -> tuple[Decimal, ClosedTrade | None]:
        """Returns (realized net P&L of this sell, ClosedTrade when the position is fully closed)."""
        pos = self.open.get(fill.symbol)
        if pos is None or fill.quantity > pos.quantity:
            raise ValueError(f"sell of {fill.quantity} {fill.symbol} exceeds the open position")
        cost_part = pos.cost_basis * fill.quantity / pos.quantity
        realized = fill.gross - fill.fees - cost_part
        pos.cost_basis -= cost_part
        pos.quantity -= fill.quantity
        pos.exit_fees += fill.fees
        pos.realized += realized
        pos.sold_gross += fill.gross
        pos.sold_qty += fill.quantity
        if pos.quantity > 0:
            return realized, None
        total_qty = pos.sold_qty
        trade = ClosedTrade(
            symbol=pos.symbol,
            strategy=pos.strategy,
            quantity=total_qty,
            entry_ts=pos.opened_at,
            exit_ts=fill.ts,
            entry_price=pos.avg_price,
            exit_price=pos.sold_gross / total_qty,
            fees=pos.entry_fees + pos.exit_fees,
            gross_pnl=pos.sold_gross - pos.avg_price * total_qty,
            net_pnl=pos.realized,
        )
        del self.open[fill.symbol]
        self.closed.append(trade)
        return realized, trade

    def unrealized(self, prices: dict[str, Decimal]) -> Decimal:
        total = ZERO
        for sym, pos in self.open.items():
            price = prices.get(sym, pos.avg_price)
            total += price * pos.quantity - pos.cost_basis
        return total

    def market_value(self, prices: dict[str, Decimal]) -> Decimal:
        return sum((prices.get(s, p.avg_price) * p.quantity for s, p in self.open.items()), ZERO)

    def quantities(self) -> dict[str, int]:
        return {s: p.quantity for s, p in self.open.items()}
