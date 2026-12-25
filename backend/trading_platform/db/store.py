"""Persistence facade. Short transactions, parameterised access only (SQLAlchemy ORM/Core)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from trading_platform.db.models import (
    AccountRow,
    AuditRow,
    BacktestRow,
    Base,
    CapitalChangeRow,
    DailyBookRow,
    DayLockedError,
    LedgerRow,
    OrderRow,
    PositionRow,
    SettingRow,
    SignalRow,
)
from trading_platform.domain import Fill, Instrument, Mode, Order, PositionStatus, Side
from trading_platform.market_calendar import to_berlin
from trading_platform.money import ZERO

MIN_CAPITAL = Decimal("100")
MAX_CAPITAL = Decimal("10000000")


class CapitalChangeError(ValueError):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


def dump(row: Any) -> dict[str, Any]:
    """Row -> JSON friendly dict (Decimal and datetime become strings)."""
    out: dict[str, Any] = {}
    for col in row.__table__.columns:
        v = getattr(row, col.name)
        if isinstance(v, Decimal):
            v = str(v)
        elif isinstance(v, datetime | date):
            v = v.isoformat()
        out[col.name] = v
    return out


@dataclass
class LedgerFilter:
    start: datetime | None = None
    end: datetime | None = None
    mode: str | None = None
    symbol: str | None = None
    side: str | None = None
    strategy: str | None = None
    newest_first: bool = True
    limit: int | None = 100
    offset: int = 0


class Store:
    def __init__(self, url: str = "sqlite:///:memory:") -> None:
        self.engine = _make_engine(url)
        Base.metadata.create_all(self.engine)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        s = self._sessions()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()

    # --- settings -----------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.session() as s:
            row = s.get(SettingRow, key)
            return default if row is None else json.loads(row.value)

    def set_setting(self, key: str, value: Any) -> None:
        with self.session() as s:
            row = s.get(SettingRow, key)
            if row is None:
                s.add(SettingRow(key=key, value=json.dumps(value), updated_at=utcnow()))
            else:
                row.value = json.dumps(value)
                row.updated_at = utcnow()

    # --- accounts and capital -----------------------------------------------------
    def get_starting_capital(self, mode: Mode, default: Decimal) -> Decimal:
        with self.session() as s:
            row = s.scalar(select(AccountRow).where(AccountRow.mode == mode.value))
            if row is None:
                now = utcnow()
                row = AccountRow(
                    mode=mode.value, starting_capital=default, created_at=now, updated_at=now
                )
                s.add(row)
            return row.starting_capital

    def set_starting_capital(
        self, mode: Mode, new: Decimal, actor: str, reason: str = "", open_positions: int = 0
    ) -> Decimal:
        if not (MIN_CAPITAL <= new <= MAX_CAPITAL):
            raise CapitalChangeError(f"capital must be between {MIN_CAPITAL} and {MAX_CAPITAL} EUR")
        if open_positions > 0:
            raise CapitalChangeError("cannot change capital while positions are open")
        with self.session() as s:
            row = s.scalar(select(AccountRow).where(AccountRow.mode == mode.value))
            now = utcnow()
            old = row.starting_capital if row else new
            if row is None:
                s.add(
                    AccountRow(
                        mode=mode.value, starting_capital=new, created_at=now, updated_at=now
                    )
                )
            else:
                row.starting_capital = new
                row.updated_at = now
            s.add(
                CapitalChangeRow(
                    mode=mode.value,
                    old_value=old,
                    new_value=new,
                    changed_by=actor,
                    reason=reason,
                    ts=now,
                )
            )
        self.audit(
            "settings",
            "starting_capital_changed",
            {"old": str(old), "new": str(new), "reason": reason},
            mode=mode,
            actor=actor,
        )
        return new

    def capital_history(self, mode: Mode | None = None) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(CapitalChangeRow).order_by(CapitalChangeRow.id.desc())
            if mode:
                q = q.where(CapitalChangeRow.mode == mode.value)
            return [dump(r) for r in s.scalars(q)]

    # --- audit --------------------------------------------------------------------
    def audit(
        self,
        category: str,
        action: str,
        details: dict[str, Any] | None = None,
        mode: Mode = Mode.TEST,
        actor: str = "system",
        ts: datetime | None = None,
    ) -> None:
        with self.session() as s:
            s.add(
                AuditRow(
                    ts=ts or utcnow(),
                    mode=mode.value,
                    category=category,
                    action=action,
                    actor=actor,
                    details=json.dumps(details or {}, default=str),
                )
            )

    def list_audit(
        self,
        category: str | None = None,
        mode: Mode | None = None,
        search: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(AuditRow).order_by(AuditRow.id.desc())
            if category:
                q = q.where(AuditRow.category == category)
            if mode:
                q = q.where(AuditRow.mode == mode.value)
            if search:
                like = f"%{search}%"
                q = q.where(AuditRow.action.like(like) | AuditRow.details.like(like))
            return [dump(r) for r in s.scalars(q.limit(limit).offset(offset))]

    # --- orders and signals -------------------------------------------------------
    def save_order(self, order: Order, mode: Mode, session_id: str) -> None:
        r = order.request
        now = utcnow()
        with self.session() as s:
            row = s.scalar(select(OrderRow).where(OrderRow.client_order_id == r.client_order_id))
            if row is None:
                s.add(
                    OrderRow(
                        order_id=order.order_id,
                        client_order_id=r.client_order_id,
                        mode=mode.value,
                        session_id=session_id,
                        symbol=r.symbol,
                        side=r.side.value,
                        quantity=r.quantity,
                        order_type=r.order_type.value,
                        limit_price=r.limit_price,
                        stop_price=r.stop_price,
                        oco_group=r.oco_group,
                        status=order.status.value,
                        reject_reason=order.reject_reason,
                        strategy=r.strategy,
                        filled_quantity=order.filled_quantity,
                        created_at=order.created_at or now,
                        updated_at=now,
                    )
                )
            else:
                row.status = order.status.value
                row.reject_reason = order.reject_reason
                row.filled_quantity = order.filled_quantity
                row.updated_at = now

    def list_orders(self, mode: Mode | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(OrderRow).order_by(OrderRow.id.desc()).limit(limit)
            if mode:
                q = q.where(OrderRow.mode == mode.value)
            return [dump(r) for r in s.scalars(q)]

    def add_signal(self, **kw: Any) -> None:
        with self.session() as s:
            s.add(SignalRow(**kw))

    def list_signals(self, mode: Mode | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(SignalRow).order_by(SignalRow.id.desc()).limit(limit)
            if mode:
                q = q.where(SignalRow.mode == mode.value)
            return [dump(r) for r in s.scalars(q)]

    # --- ledger -------------------------------------------------------------------
    def add_fill(
        self,
        fill: Fill,
        *,
        mode: Mode,
        session_id: str,
        data_source: str,
        instrument: Instrument,
        strategy: str,
        realized_pnl: Decimal | None,
    ) -> int:
        berlin = to_berlin(fill.ts)
        gross = fill.gross
        net = -(gross + fill.fees) if fill.side == Side.BUY else gross - fill.fees
        with self.session() as s:
            row = LedgerRow(
                ts_utc=fill.ts,
                ts_berlin=berlin.isoformat(),
                day=berlin.date(),
                mode=mode.value,
                session_id=session_id,
                data_source=data_source,
                symbol=fill.symbol,
                isin=instrument.isin,
                name=instrument.name,
                side=fill.side.value,
                quantity=fill.quantity,
                price=fill.price,
                gross_amount=gross,
                commission=fill.commission,
                exchange_fee=fill.exchange_fee,
                third_party_fee=fill.third_party_fee,
                fees_total=fill.fees,
                net_amount=net,
                realized_pnl=realized_pnl,
                order_id=fill.order_id,
                client_order_id=fill.client_order_id,
                strategy=strategy,
            )
            s.add(row)
            s.flush()
            return row.id

    def add_reversal(self, entry_id: int, reason: str) -> int:
        """Correct a ledger row by appending its exact negation (rows are never edited)."""
        with self.session() as s:
            orig = s.get(LedgerRow, entry_id)
            if orig is None:
                raise KeyError(entry_id)
            if s.scalar(select(LedgerRow.id).where(LedgerRow.reversal_of == entry_id)):
                raise ValueError("entry already reversed")
            rev = LedgerRow(
                ts_utc=utcnow(),
                ts_berlin=to_berlin(utcnow()).isoformat(),
                day=orig.day,
                mode=orig.mode,
                session_id=orig.session_id,
                data_source=orig.data_source,
                symbol=orig.symbol,
                isin=orig.isin,
                name=orig.name,
                side=orig.side,
                quantity=-orig.quantity,
                price=orig.price,
                gross_amount=-orig.gross_amount,
                commission=-orig.commission,
                exchange_fee=-orig.exchange_fee,
                third_party_fee=-orig.third_party_fee,
                fees_total=-orig.fees_total,
                net_amount=-orig.net_amount,
                realized_pnl=None if orig.realized_pnl is None else -orig.realized_pnl,
                order_id=orig.order_id,
                client_order_id=orig.client_order_id,
                strategy=orig.strategy,
                reversal_of=entry_id,
                note=f"reversal: {reason}"[:255],
            )
            s.add(rev)
            s.flush()
            return rev.id

    def query_ledger(self, f: LedgerFilter) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Returns (page of rows, totals over ALL rows matching the filter)."""
        with self.session() as s:
            q = select(LedgerRow)
            if f.start:
                q = q.where(LedgerRow.ts_utc >= f.start)
            if f.end:
                q = q.where(LedgerRow.ts_utc < f.end)
            if f.mode:
                q = q.where(LedgerRow.mode == f.mode)
            if f.symbol:
                q = q.where(LedgerRow.symbol == f.symbol)
            if f.side:
                q = q.where(LedgerRow.side == f.side)
            if f.strategy:
                q = q.where(LedgerRow.strategy == f.strategy)
            order = (
                (LedgerRow.ts_utc.desc(), LedgerRow.id.desc())
                if f.newest_first
                else (LedgerRow.ts_utc.asc(), LedgerRow.id.asc())
            )
            rows = list(s.scalars(q.order_by(*order)))
        totals = {
            "count": len(rows),
            "fees_total": str(sum((r.fees_total for r in rows), ZERO)),
            "realized_pnl": str(sum((r.realized_pnl or ZERO for r in rows), ZERO)),
            "net_amount": str(sum((r.net_amount for r in rows), ZERO)),
        }
        end = None if f.limit is None else f.offset + f.limit
        return [dump(r) for r in rows[f.offset : end]], totals

    def has_fill(self, client_order_id: str, mode: Mode) -> bool:
        with self.session() as s:
            q = select(LedgerRow.id).where(
                LedgerRow.client_order_id == client_order_id,
                LedgerRow.mode == mode.value,
                LedgerRow.reversal_of.is_(None),
            )
            return s.scalar(q.limit(1)) is not None

    def count_orders(self, mode: Mode, client_prefix: str) -> int:
        with self.session() as s:
            q = select(func.count(OrderRow.id)).where(
                OrderRow.mode == mode.value, OrderRow.client_order_id.like(f"{client_prefix}%")
            )
            return int(s.scalar(q) or 0)

    # --- positions ----------------------------------------------------------------
    def open_position(self, **kw: Any) -> int:
        with self.session() as s:
            row = PositionRow(status=PositionStatus.OPEN.value, **kw)
            s.add(row)
            s.flush()
            return row.id

    def update_position(self, position_id: int, **changes: Any) -> None:
        with self.session() as s:
            row = s.get(PositionRow, position_id)
            if row is None:
                raise KeyError(position_id)
            for k, v in changes.items():
                setattr(row, k, v)

    def close_position(self, position_id: int, closed_at: datetime, realized_pnl: Decimal) -> None:
        with self.session() as s:
            row = s.get(PositionRow, position_id)
            if row is None:
                raise KeyError(position_id)
            if row.status != PositionStatus.OPEN.value:
                raise ValueError("position already closed")
            row.status = PositionStatus.CLOSED.value
            row.quantity = 0
            row.closed_at = closed_at
            row.realized_pnl = realized_pnl

    def list_positions(
        self, mode: Mode | None = None, status: PositionStatus | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(PositionRow).order_by(PositionRow.id.desc()).limit(limit)
            if mode:
                q = q.where(PositionRow.mode == mode.value)
            if status:
                q = q.where(PositionRow.status == status.value)
            return [dump(r) for r in s.scalars(q)]

    # --- daily books ----------------------------------------------------------------
    def save_daily_book(self, **kw: Any) -> None:
        with self.session() as s:
            row = s.scalar(
                select(DailyBookRow).where(
                    DailyBookRow.mode == kw["mode"], DailyBookRow.day == kw["day"]
                )
            )
            if row is None:
                s.add(DailyBookRow(**kw))
                return
            if row.locked:
                raise DayLockedError(f"daily book {kw['day']} is locked")
            for k, v in kw.items():
                setattr(row, k, v)

    def list_daily_books(self, mode: Mode | None = None, limit: int = 400) -> list[dict[str, Any]]:
        with self.session() as s:
            q = select(DailyBookRow).order_by(DailyBookRow.day.desc()).limit(limit)
            if mode:
                q = q.where(DailyBookRow.mode == mode.value)
            return [dump(r) for r in s.scalars(q)]

    # --- backtests ----------------------------------------------------------------
    def add_backtest(self, **kw: Any) -> int:
        with self.session() as s:
            row = BacktestRow(created_at=utcnow(), **kw)
            s.add(row)
            s.flush()
            return row.id

    def list_backtests(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.session() as s:
            rows = s.scalars(select(BacktestRow).order_by(BacktestRow.id.desc()).limit(limit))
            return [dump(r) for r in rows]


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        kwargs: dict[str, Any] = {"connect_args": {"check_same_thread": False}}
        if ":memory:" in url:
            kwargs["poolclass"] = StaticPool
        engine = create_engine(url, **kwargs)

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn: Any, _rec: Any) -> None:
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        return engine
    return create_engine(url, pool_pre_ping=True)
