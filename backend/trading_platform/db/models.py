"""SQLAlchemy models. All money is EUR (fixed constant, no currency column)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from trading_platform.db.types import DecimalType, UTCDateTime


class Base(DeclarativeBase):
    pass


class AppendOnlyError(RuntimeError):
    pass


class DayLockedError(RuntimeError):
    pass


class AccountRow(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), unique=True)
    starting_capital: Mapped[Decimal] = mapped_column(DecimalType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class CapitalChangeRow(Base):
    __tablename__ = "capital_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8))
    old_value: Mapped[Decimal] = mapped_column(DecimalType)
    new_value: Mapped[Decimal] = mapped_column(DecimalType)
    changed_by: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(String(255), default="")
    ts: Mapped[datetime] = mapped_column(UTCDateTime)


class SettingRow(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class OrderRow(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(String(64))
    client_order_id: Mapped[str] = mapped_column(String(128), unique=True)
    mode: Mapped[str] = mapped_column(String(8))
    session_id: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    order_type: Mapped[str] = mapped_column(String(8))
    limit_price: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)
    stop_price: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)
    oco_group: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    reject_reason: Mapped[str] = mapped_column(String(255), default="")
    strategy: Mapped[str] = mapped_column(String(32), default="")
    filled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class LedgerRow(Base):
    """Append-only transaction ledger: one row per executed fill (or reversal)."""

    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts_utc: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    ts_berlin: Mapped[str] = mapped_column(String(40))
    day: Mapped[date] = mapped_column(Date, index=True)
    mode: Mapped[str] = mapped_column(String(8), index=True)
    session_id: Mapped[str] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    isin: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(128))
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(DecimalType)
    gross_amount: Mapped[Decimal] = mapped_column(DecimalType)
    commission: Mapped[Decimal] = mapped_column(DecimalType)
    exchange_fee: Mapped[Decimal] = mapped_column(DecimalType)
    third_party_fee: Mapped[Decimal] = mapped_column(DecimalType)
    fees_total: Mapped[Decimal] = mapped_column(DecimalType)
    net_amount: Mapped[Decimal] = mapped_column(DecimalType)  # cash movement: buy < 0, sell > 0
    realized_pnl: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)
    order_id: Mapped[str] = mapped_column(String(64))
    client_order_id: Mapped[str] = mapped_column(String(128))
    strategy: Mapped[str] = mapped_column(String(32), default="")
    reversal_of: Mapped[int | None] = mapped_column(ForeignKey("ledger.id"), nullable=True)
    note: Mapped[str] = mapped_column(String(255), default="")


Index("ix_ledger_mode_ts", LedgerRow.mode, LedgerRow.ts_utc)


class PositionRow(Base):
    __tablename__ = "positions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8), index=True)
    session_id: Mapped[str] = mapped_column(String(64))
    day: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(32), default="")
    status: Mapped[str] = mapped_column(String(8), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    avg_price: Mapped[Decimal] = mapped_column(DecimalType)
    cost_basis: Mapped[Decimal] = mapped_column(DecimalType)  # price * qty + buy fees
    stop: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)
    target: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)
    worst_case_loss: Mapped[Decimal] = mapped_column(DecimalType)
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    realized_pnl: Mapped[Decimal | None] = mapped_column(DecimalType, nullable=True)


class DailyBookRow(Base):
    __tablename__ = "daily_books"
    __table_args__ = (UniqueConstraint("mode", "day", name="uq_book_mode_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mode: Mapped[str] = mapped_column(String(8))
    day: Mapped[date] = mapped_column(Date, index=True)
    session_id: Mapped[str] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))
    profile: Mapped[str] = mapped_column(String(32))
    depot: Mapped[str] = mapped_column(String(8))
    opening_equity: Mapped[Decimal] = mapped_column(DecimalType)
    closing_equity: Mapped[Decimal] = mapped_column(DecimalType)
    gross_pnl: Mapped[Decimal] = mapped_column(DecimalType)
    fees: Mapped[Decimal] = mapped_column(DecimalType)
    net_pnl: Mapped[Decimal] = mapped_column(DecimalType)
    trades: Mapped[int] = mapped_column(Integer)
    reconciled: Mapped[bool] = mapped_column(Boolean)
    reconciliation_notes: Mapped[str] = mapped_column(Text, default="")
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    closed_at: Mapped[datetime] = mapped_column(UTCDateTime)


class AuditRow(Base):
    """Append-only audit log of every decision."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    mode: Mapped[str] = mapped_column(String(8))
    category: Mapped[str] = mapped_column(String(24), index=True)
    action: Mapped[str] = mapped_column(String(64))
    actor: Mapped[str] = mapped_column(String(64), default="system")
    details: Mapped[str] = mapped_column(Text, default="{}")


class SignalRow(Base):
    __tablename__ = "signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    mode: Mapped[str] = mapped_column(String(8))
    session_id: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32))
    strategy: Mapped[str] = mapped_column(String(32))
    entry: Mapped[Decimal] = mapped_column(DecimalType)
    stop: Mapped[Decimal] = mapped_column(DecimalType)
    target: Mapped[Decimal] = mapped_column(DecimalType)
    accepted: Mapped[bool] = mapped_column(Boolean)
    quantity: Mapped[int] = mapped_column(Integer, default=0)
    net_edge: Mapped[Decimal] = mapped_column(DecimalType)
    edge_to_cost: Mapped[Decimal] = mapped_column(DecimalType)
    reasons: Mapped[str] = mapped_column(Text, default="")


class BacktestRow(Base):
    __tablename__ = "backtests"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    data_source: Mapped[str] = mapped_column(String(16))
    profile: Mapped[str] = mapped_column(String(32))
    depot: Mapped[str] = mapped_column(String(8))
    start_day: Mapped[date] = mapped_column(Date)
    end_day: Mapped[date] = mapped_column(Date)
    params: Mapped[str] = mapped_column(Text)
    result: Mapped[str] = mapped_column(Text)


# --- immutability guards ----------------------------------------------------------
def _refuse_update(_mapper: object, _conn: object, target: object) -> None:
    raise AppendOnlyError(f"{type(target).__name__} rows are append-only")


for _model in (LedgerRow, AuditRow):
    event.listen(_model, "before_update", _refuse_update)
    event.listen(_model, "before_delete", _refuse_update)


def _was_locked(target: DailyBookRow) -> bool:
    hist = sa_inspect(target).attrs.locked.history
    old = list(hist.unchanged) + list(hist.deleted)
    return bool(old and old[0])


def _guard_locked_book(_mapper: object, _conn: object, target: DailyBookRow) -> None:
    if _was_locked(target):
        raise DayLockedError("daily book is locked")


event.listen(DailyBookRow, "before_update", _guard_locked_book)
event.listen(DailyBookRow, "before_delete", _guard_locked_book)
