"""Core domain types shared by all packages. All money is Decimal in EUR."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from trading_platform.money import eur


class Mode(StrEnum):
    TEST = "TEST"
    ACTIVE = "ACTIVE"


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(StrEnum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class OrderStatus(StrEnum):
    NEW = "NEW"
    ACCEPTED = "ACCEPTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class PositionStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class DepotType(StrEnum):
    PURE = "pure"
    CLASSIC = "classic"


class Venue(StrEnum):
    XETRA = "XETRA"
    GETTEX = "GETTEX"
    TRADEGATE = "TRADEGATE"
    LS_EXCHANGE = "LS_EXCHANGE"
    STUTTGART = "STUTTGART"
    REGIONAL = "REGIONAL"  # Berlin, Duesseldorf, Frankfurt, Hamburg, Hannover, Muenchen
    LIVETRADING = "LIVETRADING"


class LiquidityClass(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DataSource(StrEnum):
    SYNTHETIC = "synthetic"
    DELAYED = "delayed"
    REALTIME = "realtime"


_ORDER_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.NEW: {OrderStatus.ACCEPTED, OrderStatus.REJECTED, OrderStatus.CANCELLED},
    OrderStatus.ACCEPTED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCELLED,
        OrderStatus.REJECTED,
    },
    OrderStatus.PARTIALLY_FILLED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.CANCELLED,
    },
    OrderStatus.FILLED: set(),
    OrderStatus.CANCELLED: set(),
    OrderStatus.REJECTED: set(),
}


class InvalidTransition(ValueError):
    pass


def check_order_transition(old: OrderStatus, new: OrderStatus) -> None:
    if new not in _ORDER_TRANSITIONS[old]:
        raise InvalidTransition(f"order cannot go from {old} to {new}")


def check_position_transition(old: PositionStatus, new: PositionStatus) -> None:
    if not (old == PositionStatus.OPEN and new == PositionStatus.CLOSED):
        raise InvalidTransition(f"position cannot go from {old} to {new}")


@dataclass(frozen=True)
class Instrument:
    symbol: str
    isin: str
    name: str
    liquidity: LiquidityClass = LiquidityClass.HIGH


@dataclass(frozen=True)
class Bar:
    """One OHLCV bar. `ts` is the bar START time (timezone-aware)."""

    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


@dataclass(frozen=True)
class Signal:
    symbol: str
    strategy: str
    ts: datetime  # decision time (end of the last bar the strategy saw)
    entry: Decimal
    stop: Decimal
    target: Decimal
    rationale: str


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    symbol: str
    side: Side
    quantity: int
    order_type: OrderType = OrderType.MARKET
    limit_price: Decimal | None = None
    stop_price: Decimal | None = None
    oco_group: str | None = None
    liquidity: LiquidityClass = LiquidityClass.HIGH
    strategy: str = ""


@dataclass
class Order:
    request: OrderRequest
    order_id: str
    status: OrderStatus = OrderStatus.NEW
    filled_quantity: int = 0
    created_at: datetime | None = None
    reject_reason: str = ""

    def to(self, new: OrderStatus) -> None:
        check_order_transition(self.status, new)
        self.status = new


@dataclass(frozen=True)
class Fill:
    order_id: str
    client_order_id: str
    symbol: str
    side: Side
    quantity: int
    price: Decimal
    commission: Decimal
    exchange_fee: Decimal
    third_party_fee: Decimal
    ts: datetime

    @property
    def fees(self) -> Decimal:
        return self.commission + self.exchange_fee + self.third_party_fee

    @property
    def gross(self) -> Decimal:
        return eur(self.price * self.quantity)  # the amount the broker settles, in cents


@dataclass
class ClosedTrade:
    symbol: str
    strategy: str
    quantity: int
    entry_ts: datetime
    exit_ts: datetime
    entry_price: Decimal
    exit_price: Decimal
    fees: Decimal
    gross_pnl: Decimal
    net_pnl: Decimal
    extra: dict[str, str] = field(default_factory=dict)
