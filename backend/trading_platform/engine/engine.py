"""Trading engine: scan -> signal -> cost gate -> risk -> execute -> monitor, plus daily close.

The same code runs in TEST (simulated broker) and ACTIVE (real broker). Time model:
`step()` is called once per completed 5-minute bar. Decisions are made at the END of that
bar (bar start + 5 min) using only completed bars; resulting orders can fill from the
NEXT bar onward. Every trading day ends flat with a closed, reconciled and locked book.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from trading_platform.brokers import Broker
from trading_platform.costs import CostModel
from trading_platform.data.base import BAR_MINUTES, DataProvider, DataQualityError, validate_bars
from trading_platform.db import LedgerFilter, Store
from trading_platform.domain import (
    Bar,
    ClosedTrade,
    DataSource,
    DepotType,
    Fill,
    Instrument,
    Mode,
    Order,
    OrderRequest,
    OrderStatus,
    OrderType,
    PositionStatus,
    Side,
)
from trading_platform.engine.mode import ensure_mode_allowed
from trading_platform.engine.positions import OpenPosition, PositionBook
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.money import ZERO
from trading_platform.risk import RiskDecision, RiskManager, RiskProfile, RiskState
from trading_platform.scanner import Candidate, Scanner

log = logging.getLogger(__name__)

TOLERANCE = Decimal("0.0001")
MAX_FILL_PASSES = 10


class LookAheadError(RuntimeError):
    """Raised when a strategy would see a bar that is not complete at decision time."""


@dataclass
class EngineConfig:
    mode: Mode
    depot: DepotType
    profile: RiskProfile
    data_source: DataSource
    entry_cutoff: time = time(16, 30)
    flatten_by: time = time(17, 15)
    session_id: str = "session"
    gate_passed: bool = False
    active_approved: bool = False


@dataclass
class _Pending:
    candidate: Candidate
    decision: RiskDecision
    reserved_cash: Decimal


@dataclass
class DayResult:
    day: date
    skipped: bool = False
    book: dict[str, Any] = field(default_factory=dict)
    trades: list[ClosedTrade] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    halted: bool = False
    killed: bool = False
    entries: int = 0

    @property
    def reconciled(self) -> bool:
        return bool(self.book.get("reconciled"))


class TradingEngine:
    def __init__(
        self,
        *,
        broker: Broker,
        scanner: Scanner,
        store: Store,
        calendar: XetraCalendar,
        instruments: Sequence[Instrument],
        config: EngineConfig,
    ) -> None:
        ensure_mode_allowed(
            config.mode,
            data_source=config.data_source,
            gate_passed=config.gate_passed,
            approved=config.active_approved,
            broker=broker,
        )
        self.broker = broker
        self.scanner = scanner
        self.store = store
        self.calendar = calendar
        self.config = config
        self.instruments = {i.symbol: i for i in instruments}
        self.cost: CostModel = scanner.cost_model
        self.risk = RiskManager(config.profile, self.cost)
        self.book = PositionBook()
        self.alerts: list[str] = []
        self.killed = False
        self.halted = False
        self.prices: dict[str, Decimal] = {}
        self._orders: dict[str, Order] = {}
        self._saved_status: dict[str, OrderStatus] = {}
        self._pending: dict[str, _Pending] = {}
        self._now: datetime | None = None
        self._day: date | None = None
        self._start_equity = ZERO
        self._start_cash = ZERO
        self._cash_flow = ZERO
        self._realized_today = ZERO
        self._trades_today = 0
        self._closed_start = 0
        self._eod_flattened = False
        self._entry_cutoff: datetime | None = None
        self._flatten_at: datetime | None = None

    # --- helpers ------------------------------------------------------------------
    @property
    def mode(self) -> Mode:
        return self.config.mode

    def equity(self) -> Decimal:
        return self.broker.get_cash() + self.book.market_value(self.prices)

    def _audit(self, category: str, action: str, details: dict[str, Any] | None = None) -> None:
        self.store.audit(
            category, action, details, mode=self.mode, actor="engine", ts=self._now or None
        )

    def _alert(self, message: str) -> None:
        self.alerts.append(message)
        log.warning("engine alert", extra={"message_text": message})
        self._audit("alert", "alert", {"message": message})

    def _risk_state(self) -> RiskState:
        reserved = sum((p.reserved_cash for p in self._pending.values()), ZERO)
        open_risk = sum((p.worst_case_loss for p in self.book.open.values()), ZERO) + sum(
            (p.decision.worst_case_loss for p in self._pending.values()), ZERO
        )
        symbols = set(self.book.open) | {p.candidate.signal.symbol for p in self._pending.values()}
        return RiskState(
            equity=self.equity(),
            cash=self.broker.get_cash() - reserved,
            start_of_day_equity=self._start_equity,
            realized_pnl_today=self._realized_today,
            unrealized_pnl=self.book.unrealized(self.prices),
            open_risk=open_risk,
            open_symbols=symbols,
            trades_today=self._trades_today,
            halted=self.halted or self.killed,
        )

    def _place(self, request: OrderRequest, now: datetime) -> Order:
        order = self.broker.place_order(request, now)
        self._orders[request.client_order_id] = order
        return order

    def _sync_orders(self) -> None:
        for cid, order in self._orders.items():
            if self._saved_status.get(cid) != order.status:
                self.store.save_order(order, self.mode, self.config.session_id)
                self._saved_status[cid] = order.status
        for cid in list(self._pending):
            pending_order = self._orders.get(cid)
            if pending_order is not None and pending_order.status in (
                OrderStatus.REJECTED,
                OrderStatus.CANCELLED,
            ):
                self._pending.pop(cid)
                self._audit(
                    "execution",
                    "entry_not_filled",
                    {
                        "client_order_id": cid,
                        "status": pending_order.status.value,
                        "reason": pending_order.reject_reason,
                    },
                )

    # --- day lifecycle ------------------------------------------------------------
    def begin_day(self, day: date) -> None:
        self._day = day
        self._now = datetime.combine(day, time(0, 0), BERLIN)
        self._entry_cutoff = self.calendar.entry_cutoff(day, self.config.entry_cutoff)
        self._flatten_at = self.calendar.flatten_at(day, self.config.flatten_by)
        for existing in self.store.list_daily_books(self.mode):
            if existing["day"] == day.isoformat() and existing["locked"]:
                raise ValueError(f"{day} is already closed and locked in {self.mode.value} mode")
        key = f"day_start:{self.mode.value}:{day.isoformat()}"
        saved = self.store.get_setting(key)
        if saved:  # restart during the same day: keep the original reference values
            self._start_cash = Decimal(saved["cash"])
            self._start_equity = Decimal(saved["equity"])
        else:
            self._start_cash = self.broker.get_cash()
            self._start_equity = self.equity()
            self.store.set_setting(
                key, {"cash": str(self._start_cash), "equity": str(self._start_equity)}
            )
        totals = self._ledger_totals(day)
        self._cash_flow = Decimal(totals["net_amount"])
        self._realized_today = Decimal(totals["realized_pnl"])
        self._closed_start = len(self.book.closed)
        self._eod_flattened = False
        self._pending.clear()
        self.halted = False
        self._trades_today = self.store.count_orders(self.mode, f"{day.isoformat()}-E")
        self._audit(
            "day",
            "day_started",
            {
                "day": day.isoformat(),
                "equity": str(self._start_equity),
                "profile": self.config.profile.name,
            },
        )

    def recover(self) -> list[str]:
        """After a crash: rebuild positions from the database and reconcile with the broker."""
        problems: list[str] = []
        for row in self.store.list_positions(self.mode, PositionStatus.OPEN):
            inst = self.instruments.get(row["symbol"])
            if inst is None:
                problems.append(f"unknown instrument {row['symbol']} in open position")
                continue
            qty = int(row["quantity"])
            cost_basis = Decimal(row["cost_basis"])
            avg = Decimal(row["avg_price"])
            self.book.open[row["symbol"]] = OpenPosition(
                instrument=inst,
                strategy=row["strategy"],
                quantity=qty,
                avg_price=avg,
                cost_basis=cost_basis,
                opened_at=datetime.fromisoformat(row["opened_at"]),
                stop=Decimal(row["stop"]),
                target=Decimal(row["target"]),
                worst_case_loss=Decimal(row["worst_case_loss"]),
                entry_fees=cost_basis - avg * qty,
                db_id=row["id"],
            )
        for order in self.broker.get_open_orders():
            r = order.request
            self._orders[r.client_order_id] = order
            self._saved_status[r.client_order_id] = order.status
            if r.side == Side.BUY:
                self.broker.cancel_order(order.order_id)  # unknown entry intent: do not keep it
            elif r.symbol in self.book.open:
                self.book.open[r.symbol].exit_client_ids.append(r.client_order_id)
        if self.book.quantities() != self.broker.get_positions():
            problems.append(
                f"positions differ: book {self.book.quantities()} vs broker {self.broker.get_positions()}"
            )
        for p in problems:
            self._alert(f"recovery: {p}")
        if problems:
            self.halted = True
        self._audit("day", "recovered", {"positions": list(self.book.open), "problems": problems})
        return problems

    def kill(self, actor: str = "operator") -> None:
        """Kill switch: stop new orders, cancel open orders, flatten all positions."""
        self.killed = True
        self._audit("kill_switch", "activated", {"actor": actor})
        self.flatten("kill switch")

    def release_kill(self, actor: str = "admin") -> None:
        self.killed = False
        self._audit("kill_switch", "released", {"actor": actor})

    # --- the per-bar step ---------------------------------------------------------
    def step(self, current: Mapping[str, Bar], history: Mapping[str, Sequence[Bar]]) -> None:
        if self._day is None:
            raise RuntimeError("begin_day() must be called first")
        if not current:
            return
        bar_ts = max(b.ts for b in current.values())
        now = bar_ts + timedelta(minutes=BAR_MINUTES)
        for sym, bars in history.items():
            if bars and bars[-1].ts + timedelta(minutes=BAR_MINUTES) > now:
                raise LookAheadError(f"{sym}: history contains a bar that is not yet complete")
        self._now = now

        self._advance(bar_ts, current)
        self.prices.update({s: b.close for s, b in current.items()})
        self._check_positions_match()
        self._sync_orders()

        if not self.halted and self.risk.circuit_breaker_tripped(self._risk_state()):
            self.halted = True
            self._audit(
                "risk",
                "circuit_breaker",
                {"net_loss": str(self.risk.net_loss_today(self._risk_state()))},
            )
            self.flatten("daily loss circuit breaker")
        assert self._flatten_at is not None and self._entry_cutoff is not None
        if now >= self._flatten_at and not self._eod_flattened:
            self._eod_flattened = True
            self.flatten("end of day")
        if not (self.halted or self.killed or now > self._entry_cutoff or self._eod_flattened):
            self._scan_and_enter(now, history)
        self._sync_orders()

    def _advance(self, bar_ts: datetime, current: Mapping[str, Bar]) -> None:
        for _ in range(MAX_FILL_PASSES):
            fills = self.broker.advance(bar_ts, current)
            if not fills:
                return
            self._handle_fills(fills)
        self._alert("fill processing did not settle")

    def _check_positions_match(self) -> None:
        if self.book.quantities() != self.broker.get_positions() and not self.halted:
            self.halted = True
            self._alert(
                f"position mismatch: book {self.book.quantities()} vs broker {self.broker.get_positions()}"
            )

    # --- fills --------------------------------------------------------------------
    def _handle_fills(self, fills: list[Fill]) -> None:
        for f in fills:
            if self.store.has_fill(f.client_order_id, self.mode):
                continue  # already booked (idempotent after restart)
            inst = self.instruments[f.symbol]
            self._cash_flow += -(f.gross + f.fees) if f.side == Side.BUY else f.gross - f.fees
            if f.side == Side.BUY:
                self._on_buy(f, inst)
            else:
                self._on_sell(f, inst)

    def _ledger(self, f: Fill, inst: Instrument, strategy: str, pnl: Decimal | None) -> None:
        self.store.add_fill(
            f,
            mode=self.mode,
            session_id=self.config.session_id,
            data_source=self.config.data_source.value,
            instrument=inst,
            strategy=strategy,
            realized_pnl=pnl,
        )

    def _on_buy(self, f: Fill, inst: Instrument) -> None:
        pending = self._pending.pop(f.client_order_id, None)
        if pending is None:
            self._alert(f"unexpected buy fill {f.client_order_id}; flattening it")
            stop, target, strategy = f.price * Decimal("0.98"), f.price * Decimal("1.02"), "unknown"
            worst = ZERO
        else:
            sig = pending.candidate.signal
            stop, target, strategy, worst = (
                sig.stop,
                sig.target,
                sig.strategy,
                pending.decision.worst_case_loss,
            )
        pos = self.book.apply_buy(f, inst, strategy, stop, target, worst)
        self._ledger(f, inst, strategy, None)
        pos.db_id = self.store.open_position(
            mode=self.mode.value,
            session_id=self.config.session_id,
            day=f.ts.astimezone(BERLIN).date(),
            symbol=f.symbol,
            strategy=strategy,
            quantity=f.quantity,
            avg_price=f.price,
            cost_basis=pos.cost_basis,
            stop=stop,
            target=target,
            worst_case_loss=worst,
            opened_at=f.ts,
        )
        self._audit(
            "execution",
            "entry_filled",
            {"symbol": f.symbol, "qty": f.quantity, "price": str(f.price)},
        )
        if pending is None:
            self._flatten_symbol(f.symbol, f.ts, "unexpected fill")
        else:
            self._place_exits(pos, f)

    def _place_exits(self, pos: OpenPosition, f: Fill) -> None:
        base = f.client_order_id
        group = f"{base}-oco"
        stop = OrderRequest(
            client_order_id=f"{base}-stop",
            symbol=f.symbol,
            side=Side.SELL,
            quantity=pos.quantity,
            order_type=OrderType.STOP,
            stop_price=pos.stop,
            oco_group=group,
            liquidity=pos.instrument.liquidity,
            strategy=pos.strategy,
        )
        take = OrderRequest(
            client_order_id=f"{base}-tp",
            symbol=f.symbol,
            side=Side.SELL,
            quantity=pos.quantity,
            order_type=OrderType.LIMIT,
            limit_price=pos.target,
            oco_group=group,
            liquidity=pos.instrument.liquidity,
            strategy=pos.strategy,
        )
        # Exits are valid from the entry bar on: the position is never unprotected.
        orders = [self._place(stop, f.ts), self._place(take, f.ts)]
        pos.exit_client_ids = [stop.client_order_id, take.client_order_id]
        if any(o.status == OrderStatus.REJECTED for o in orders):
            self._alert(f"protective exit orders rejected for {f.symbol}; flattening")
            self._flatten_symbol(f.symbol, f.ts, "exit orders rejected")

    def _on_sell(self, f: Fill, inst: Instrument) -> None:
        pos = self.book.open.get(f.symbol)
        strategy = pos.strategy if pos else ""
        realized, trade = self.book.apply_sell(f)
        self._ledger(f, inst, strategy, realized)
        if trade is not None:
            self._realized_today += trade.net_pnl
            if pos is not None and pos.db_id is not None:
                self.store.close_position(pos.db_id, f.ts, trade.net_pnl)
            self._audit(
                "execution",
                "position_closed",
                {"symbol": f.symbol, "net_pnl": str(trade.net_pnl), "fees": str(trade.fees)},
            )

    # --- entries ------------------------------------------------------------------
    def _scan_and_enter(self, now: datetime, history: Mapping[str, Sequence[Bar]]) -> None:
        profile = self.config.profile
        state = self._risk_state()
        nominal = min(state.equity * profile.max_position_pct, state.cash)
        if nominal <= 0:
            return
        candidates = self.scanner.scan(
            history, self.instruments, nominal, profile.min_edge_to_cost, profile.allowed_strategies
        )
        for cand in candidates:
            sig = cand.signal
            if not cand.accepted:
                self._record_signal(cand, False, 0, cand.reject_reason)
                continue
            decision = self.risk.assess(cand, self._risk_state())
            self._record_signal(
                cand, decision.approved, decision.quantity, "; ".join(decision.reasons)
            )
            self._audit(
                "risk",
                "entry_approved" if decision.approved else "entry_rejected",
                {
                    "symbol": sig.symbol,
                    "strategy": sig.strategy,
                    "qty": decision.quantity,
                    "reasons": list(decision.reasons),
                },
            )
            if decision.approved:
                self._enter(cand, decision, now)

    def _record_signal(self, c: Candidate, accepted: bool, qty: int, reasons: str) -> None:
        s = c.signal
        self.store.add_signal(
            ts=s.ts,
            mode=self.mode.value,
            session_id=self.config.session_id,
            symbol=s.symbol,
            strategy=s.strategy,
            entry=s.entry,
            stop=s.stop,
            target=s.target,
            accepted=accepted,
            quantity=qty,
            net_edge=c.net_edge,
            edge_to_cost=c.edge_to_cost,
            reasons=reasons[:2000],
        )

    def _enter(self, cand: Candidate, decision: RiskDecision, now: datetime) -> None:
        assert self._day is not None
        sig = cand.signal
        cid = f"{self._day.isoformat()}-E{self._trades_today + 1:03d}-{sig.symbol}"
        request = OrderRequest(
            client_order_id=cid,
            symbol=sig.symbol,
            side=Side.BUY,
            quantity=decision.quantity,
            order_type=OrderType.MARKET,
            liquidity=cand.instrument.liquidity,
            strategy=sig.strategy,
        )
        order = self._place(request, now)
        if order.status == OrderStatus.REJECTED:
            self._audit(
                "execution",
                "entry_rejected_by_broker",
                {"symbol": sig.symbol, "reason": order.reject_reason},
            )
            return
        self._trades_today += 1
        reserved = self.risk.cash_needed(decision.quantity, cand)
        self._pending[cid] = _Pending(cand, decision, reserved)

    # --- flattening and day close -------------------------------------------------
    def flatten(self, reason: str) -> None:
        """Cancel entries and exits and sell everything at market."""
        now = self._now or datetime.now(BERLIN)
        for cid in list(self._pending):
            order = self._orders.get(cid)
            if order is not None:
                self.broker.cancel_order(order.order_id)
            self._pending.pop(cid, None)
        for sym in list(self.book.open):
            self._flatten_symbol(sym, now, reason)
        self._sync_orders()
        self._audit("day", "flatten", {"reason": reason})

    def _flatten_symbol(self, symbol: str, now: datetime, reason: str) -> None:
        pos = self.book.open.get(symbol)
        if pos is None or pos.flattening:
            return
        for cid in pos.exit_client_ids:
            order = self._orders.get(cid)
            if order is not None:
                self.broker.cancel_order(order.order_id)
        assert self._day is not None
        request = OrderRequest(
            client_order_id=f"{self._day.isoformat()}-{symbol}-flat",
            symbol=symbol,
            side=Side.SELL,
            quantity=pos.quantity,
            order_type=OrderType.MARKET,
            liquidity=pos.instrument.liquidity,
            strategy=pos.strategy,
        )
        order = self._place(request, now)
        pos.flattening = True
        if order.status == OrderStatus.REJECTED:
            self._alert(f"flatten order for {symbol} rejected: {order.reject_reason}")
        else:
            self._audit(
                "execution",
                "flatten_order",
                {"symbol": symbol, "qty": pos.quantity, "reason": reason},
            )

    def _ledger_totals(self, day: date) -> dict[str, Any]:
        start = datetime.combine(day, time(0, 0), BERLIN)
        rows, totals = self.store.query_ledger(
            LedgerFilter(
                start=start, end=start + timedelta(days=1), mode=self.mode.value, limit=None
            )
        )
        totals["sells"] = sum(1 for r in rows if r["side"] == "SELL" and r["reversal_of"] is None)
        return totals

    def close_day(self) -> DayResult:
        """Verify the day ended flat, reconcile, write and lock the daily book."""
        assert self._day is not None
        day = self._day
        notes: list[str] = []
        for order in self.broker.get_open_orders():
            self.broker.cancel_order(order.order_id)
            notes.append(f"cancelled leftover order {order.request.client_order_id}")
        self._sync_orders()
        if self.book.open:
            notes.append(f"positions still open in book: {self.book.quantities()}")
        broker_positions = self.broker.get_positions()
        if broker_positions:
            notes.append(f"positions still open at broker: {broker_positions}")
        if self.book.quantities() != broker_positions:
            notes.append("book and broker positions differ")
        cash_end = self.broker.get_cash()
        if abs((cash_end - self._start_cash) - self._cash_flow) > TOLERANCE:
            notes.append("broker cash change does not match booked fills")
        trades = self.book.closed[self._closed_start :]
        totals = self._ledger_totals(day)  # the ledger is the source of truth for the day
        net = Decimal(totals["realized_pnl"])
        fees = Decimal(totals["fees_total"])
        gross = net + fees
        closing_equity = self.equity()
        if not self.book.open and abs((closing_equity - self._start_equity) - net) > TOLERANCE:
            notes.append("equity change does not match realized P&L")
        reconciled = (
            not any(not n.startswith("cancelled leftover") for n in notes) and not self.book.open
        )
        for n in notes:
            self._alert(f"day close {day}: {n}")
        book = {
            "mode": self.mode.value,
            "day": day,
            "session_id": self.config.session_id,
            "data_source": self.config.data_source.value,
            "profile": self.config.profile.name,
            "depot": self.config.depot.value,
            "opening_equity": self._start_equity,
            "closing_equity": closing_equity,
            "gross_pnl": gross,
            "fees": fees,
            "net_pnl": net,
            "trades": totals["sells"],
            "reconciled": reconciled,
            "reconciliation_notes": "; ".join(notes),
            "locked": reconciled,
            "closed_at": self._now or datetime.now(BERLIN),
        }
        self.store.save_daily_book(**book)
        self._audit(
            "day",
            "day_closed",
            {"day": day.isoformat(), "net_pnl": str(net), "reconciled": reconciled},
        )
        self._day = None
        return DayResult(
            day=day,
            book=book,
            trades=list(trades),
            alerts=list(self.alerts),
            halted=self.halted,
            killed=self.killed,
            entries=self._trades_today,
        )

    # --- convenience: run a whole day from a data provider ---------------------------
    def run_day(
        self,
        day: date,
        provider: DataProvider,
        step_hook: Callable[[int, TradingEngine], None] | None = None,
        resume_after: datetime | None = None,
    ) -> DayResult:
        """Run (or, with `resume_after`, resume after a crash) one whole trading day."""
        if not self.calendar.is_trading_day(day):
            return DayResult(day=day, skipped=True)
        series: dict[str, dict[datetime, Bar]] = {}
        for inst in self.instruments.values():
            try:
                bars = provider.get_bars(inst.symbol, day)
                validate_bars(bars)
            except DataQualityError as exc:
                self._alert(f"{inst.symbol}: unusable data on {day}: {exc}")
                continue
            if bars:
                series[inst.symbol] = {b.ts: b for b in bars}
        self.begin_day(day)
        if resume_after is not None:
            self.recover()
        history: dict[str, list[Bar]] = {s: [] for s in series}
        timeline = sorted({ts for s in series.values() for ts in s})
        for idx, ts in enumerate(timeline):
            current = {sym: s[ts] for sym, s in series.items() if ts in s}
            for sym, bar in current.items():
                history[sym].append(bar)
            if resume_after is not None and ts <= resume_after:
                self.prices.update({s: b.close for s, b in current.items()})
                self._now = ts + timedelta(minutes=BAR_MINUTES)
                continue
            if step_hook:
                step_hook(idx, self)
            self.step(current, history)
        return self.close_day()
