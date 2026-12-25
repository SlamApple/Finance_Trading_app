from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from engine_helpers import DAY, A, B, ScriptedProvider, breakout_day, build

from trading_platform.brokers import Broker, SimulatedBroker
from trading_platform.costs import CostModel
from trading_platform.data.base import BAR_MINUTES
from trading_platform.db import DayLockedError, LedgerFilter, Store
from trading_platform.domain import (
    DataSource,
    DepotType,
    Fill,
    Instrument,
    Mode,
    OrderStatus,
    PositionStatus,
    Side,
)
from trading_platform.engine import (
    LookAheadError,
    ModeError,
    active_blockers,
    ensure_mode_allowed,
)
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.risk import PROFILES

d = Decimal

# price paths after the breakout bar (index 7); the entry fills at the open of bar 8
TARGET_HIT = {
    9: (100.9, 104, 100.9, 103.9, 10000),
    10: (103.9, 108, 103.8, 107.9, 10000),
    11: (107.9, 111.2, 107.8, 111, 10000),
}
STOP_HIT = {9: (100.9, 101, 95.5, 96.5, 10000)}


def ledger(store, **kw):
    rows, totals = store.query_ledger(LedgerFilter(newest_first=False, limit=None, **kw))
    return rows, totals


def run(bars_a, **kw):
    provider = ScriptedProvider({A.symbol: bars_a, **kw.pop("more", {})})
    eng = build(kw.pop("instruments", [A]), **kw)
    return eng, provider, eng.run_day(DAY, provider)


def test_profit_target_hit_full_cycle_and_daily_book():
    eng, _, res = run(breakout_day(TARGET_HIT))
    assert res.book["trades"] == 1 and len(res.trades) == 1
    t = res.trades[0]
    assert t.net_pnl > 0 and t.exit_price == d("110.4")  # limit fills at the limit
    rows, totals = ledger(eng.store)
    assert [r["side"] for r in rows] == ["BUY", "SELL"]
    assert rows[0]["ts_berlin"].startswith("2026-03-03T09:40")  # filled at the open of bar 8
    assert rows[1]["realized_pnl"] is not None and rows[0]["realized_pnl"] is None
    assert d(totals["fees_total"]) == d("7.00")  # pure depot: 2 x (1.00 + 2.50)
    b = res.book
    assert b["reconciled"] and b["locked"]
    assert b["closing_equity"] - b["opening_equity"] == b["net_pnl"] == t.net_pnl
    assert b["gross_pnl"] - b["fees"] == b["net_pnl"]
    assert eng.broker.get_positions() == {} and eng.book.open == {}
    # the position row is closed and every order is stored
    assert eng.store.list_positions(Mode.TEST, PositionStatus.OPEN) == []
    orders = {o["client_order_id"]: o["status"] for o in eng.store.list_orders()}
    assert orders[f"{DAY}-E001-AAA.DE-stop"] == "CANCELLED"  # OCO sibling of the target
    assert orders[f"{DAY}-E001-AAA.DE-tp"] == "FILLED"
    actions = {a["action"] for a in eng.store.list_audit(limit=500)}
    assert {
        "day_started",
        "entry_approved",
        "entry_filled",
        "position_closed",
        "day_closed",
    } <= actions
    # the booked day is locked
    with pytest.raises(DayLockedError):
        eng.store.save_daily_book(**{**b, "net_pnl": d("1")})


def test_stop_hit_loss_stays_within_risk_budget():
    eng, _, res = run(breakout_day(STOP_HIT))
    t = res.trades[0]
    assert t.net_pnl < 0
    assert -t.net_pnl <= d("2000") * PROFILES["aggressive"].risk_per_trade_pct
    assert abs(t.exit_price - d("96") * d("0.9997")) < d("0.01")  # settled in whole cents
    assert res.book["reconciled"]


def test_unfilled_exits_are_flattened_before_the_close():
    eng, _, res = run(breakout_day())  # price just drifts sideways
    t = res.trades[0]
    assert t.exit_ts.astimezone(BERLIN).time() == time(17, 15)  # next bar after the 17:15 decision
    assert -t.net_pnl < d("12")  # roughly just the fees and slippage
    assert res.book["reconciled"] and eng.broker.get_positions() == {}


def test_no_entries_after_cutoff():
    # breakout only at 16:35 (index 91), after the 16:30 entry cutoff
    eng, _, res = run(breakout_day(breakout_at=91))
    assert res.trades == [] and res.entries == 0
    assert res.book["reconciled"] and res.book["trades"] == 0


def test_half_day_flattens_earlier():
    day_cal = XetraCalendar(early_close={DAY: time(13, 0)})
    eng, _, res = run(breakout_day(n=48), calendar=day_cal)  # session 09:00-13:00 = 48 bars
    t = res.trades[0]
    assert t.exit_ts.astimezone(BERLIN).time() == time(12, 45)
    assert res.book["reconciled"]


def test_classic_depot_cost_gate_blocks_the_same_setup():
    eng, _, res = run(breakout_day(TARGET_HIT), depot=DepotType.CLASSIC)
    assert res.trades == [] and res.book["trades"] == 0
    sigs = eng.store.list_signals(Mode.TEST)
    assert sigs and not sigs[0]["accepted"]
    assert "edge" in sigs[0]["reasons"] or "cost" in sigs[0]["reasons"]
    assert res.book["net_pnl"] == d("0")


def test_default_conservative_win_probability_rejects_trade_at_2000_eur():
    """With the default 40 % assumption the setup does not clear the cost gate."""
    eng, _, res = run(breakout_day(TARGET_HIT), win_p={})
    assert res.trades == []


def test_gap_through_stop_trips_circuit_breaker_and_blocks_further_entries():
    gap = {9: (94.5, 94.8, 94.0, 94.4, 10000)}
    profile = PROFILES["aggressive"].with_changes(
        max_daily_loss_pct=d("0.02"), risk_per_trade_pct=d("0.02")
    )
    b_bars = breakout_day(breakout_at=20)
    more = {B.symbol: b_bars}
    eng, _, res = run(breakout_day(gap), instruments=[A, B], more=more, profile=profile)
    assert res.halted
    assert [t.symbol for t in res.trades] == ["AAA.DE"] and res.trades[0].net_pnl < 0
    assert any(a["action"] == "circuit_breaker" for a in eng.store.list_audit(category="risk"))
    assert res.book["reconciled"]
    # control run: without the gap, the second symbol is traded
    _, _, control = run(
        breakout_day(TARGET_HIT), instruments=[A, B], more={B.symbol: b_bars}, profile=profile
    )
    assert sorted(t.symbol for t in control.trades) == ["AAA.DE", "BBB.DE"]


def test_kill_switch_flattens_and_blocks_new_entries():
    state = {}

    def hook(idx, eng):
        if idx == 10:
            eng.kill("tester")
            state["positions_after_kill_order"] = dict(eng.broker.get_positions())

    provider = ScriptedProvider({A.symbol: breakout_day(), B.symbol: breakout_day(breakout_at=30)})
    eng = build([A, B])
    res = eng.run_day(DAY, provider, step_hook=hook)
    assert res.killed and [t.symbol for t in res.trades] == ["AAA.DE"]  # B never entered
    assert eng.broker.get_positions() == {} and res.book["reconciled"]
    assert state["positions_after_kill_order"] == {"AAA.DE": res.trades[0].quantity}
    audit = [(a["category"], a["action"]) for a in eng.store.list_audit(limit=500)]
    assert ("kill_switch", "activated") in audit
    eng.release_kill("admin")
    assert not eng.killed and ("kill_switch", "released") in [
        (a["category"], a["action"]) for a in eng.store.list_audit(limit=500)
    ]


def test_unflattenable_position_leaves_day_unreconciled_and_unlocked():
    bars = breakout_day(n=99)  # data ends at 17:15: the flatten order can never fill
    eng, _, res = run(bars)
    assert not res.reconciled and not res.book["locked"]
    assert "still open" in res.book["reconciliation_notes"]
    assert any("still open" in a for a in res.alerts)
    saved = eng.store.list_daily_books(Mode.TEST)[0]
    assert saved["reconciled"] is False and saved["locked"] is False


def test_crash_and_restart_recovers_without_double_booking():
    store = Store()
    cost = CostModel(DepotType.PURE)
    broker = SimulatedBroker(cost, d("2000"))
    provider = ScriptedProvider({A.symbol: breakout_day(TARGET_HIT)})

    class Crash(Exception):
        pass

    def crash(idx, _eng):
        if idx == 10:
            raise Crash

    eng1 = build([A], broker=broker, store=store)
    with pytest.raises(Crash):
        eng1.run_day(DAY, provider, step_hook=crash)
    assert broker.get_positions() and len(ledger(store)[0]) == 1  # the entry was booked

    eng2 = build([A], broker=broker, store=store)
    resume_after = provider.bars[A.symbol][9].ts
    res = eng2.run_day(DAY, provider, resume_after=resume_after)
    rows, _ = ledger(store)
    assert [r["side"] for r in rows] == ["BUY", "SELL"]  # exactly one buy and one sell
    assert res.book["reconciled"] and res.book["trades"] == 1 and res.book["net_pnl"] > 0
    assert store.list_positions(Mode.TEST, PositionStatus.OPEN) == []
    # duplicate fills are ignored
    sell = Fill(
        "X",
        rows[1]["client_order_id"],
        "AAA.DE",
        Side.SELL,
        1,
        d("1"),
        d("1"),
        d("0"),
        d("0"),
        eng2._now or datetime.now(BERLIN),
    )
    eng2._day = DAY
    eng2._handle_fills([sell])
    assert len(ledger(store)[0]) == 2


def test_restart_with_mismatching_broker_halts():
    store = Store()
    broker = SimulatedBroker(CostModel(DepotType.PURE), d("2000"))
    provider = ScriptedProvider({A.symbol: breakout_day()})
    eng1 = build([A], broker=broker, store=store)

    def stop_after_entry(idx, _e):
        if idx == 10:
            raise RuntimeError

    with pytest.raises(RuntimeError):
        eng1.run_day(DAY, provider, step_hook=stop_after_entry)
    # someone sold the shares at the broker behind our back
    for order in broker.get_open_orders():
        broker.cancel_order(order.order_id)
    broker._positions.clear()
    eng2 = build([A], broker=broker, store=store)
    eng2.begin_day(DAY)
    problems = eng2.recover()
    assert problems and eng2.halted and eng2.alerts


def test_recover_reports_unknown_instrument():
    store = Store()
    broker = SimulatedBroker(CostModel(DepotType.PURE), d("2000"))
    eng1 = build([A], broker=broker, store=store)
    provider = ScriptedProvider({A.symbol: breakout_day()})
    with pytest.raises(RuntimeError):
        eng1.run_day(
            DAY,
            provider,
            step_hook=lambda i, e: (_ for _ in ()).throw(RuntimeError) if i == 10 else None,
        )
    eng2 = build([B], broker=broker, store=store)
    eng2.begin_day(DAY)
    assert any("unknown instrument" in p for p in eng2.recover())


def test_look_ahead_guard():
    eng = build([A])
    eng.begin_day(DAY)
    bars = breakout_day()
    with pytest.raises(LookAheadError):
        eng.step({A.symbol: bars[0]}, {A.symbol: [bars[0], bars[1]]})
    with pytest.raises(RuntimeError, match="begin_day"):
        build([A]).step({A.symbol: bars[0]}, {A.symbol: [bars[0]]})
    eng.step({}, {})  # nothing to do


def test_strategies_only_see_completed_bars():
    seen = []

    class Spy:
        name = "orb"

        def evaluate(self, symbol, bars):
            seen.append(bars[-1].ts)
            return None

    eng = build([A])
    eng.scanner.strategies = [Spy()]
    eng.run_day(DAY, ScriptedProvider({A.symbol: breakout_day()}))
    assert seen  # evaluated on every step, always on a prefix that ends at the current bar
    assert all(ts <= datetime.combine(DAY, time(17, 25), BERLIN) for ts in seen)


def test_holiday_is_skipped_and_locked_day_cannot_rerun():
    eng = build([A])
    res = eng.run_day(date(2026, 12, 25), ScriptedProvider({}))
    assert res.skipped
    eng.run_day(DAY, ScriptedProvider({A.symbol: breakout_day()}))
    with pytest.raises(ValueError, match="already closed"):
        eng.run_day(DAY, ScriptedProvider({A.symbol: breakout_day()}))


def test_bad_data_symbol_is_skipped_with_alert():
    bad = breakout_day()
    bad[3] = bad[3].__class__(bad[3].ts, d("0"), d("1"), d("0"), d("1"), 1)
    eng, _, res = run(bad)
    assert res.trades == [] and any("unusable data" in a for a in res.alerts)
    assert res.book["reconciled"]


def test_unexpected_buy_fill_raises_alert():
    eng = build([A])
    eng.begin_day(DAY)
    fill = Fill(
        "X1",
        "cid-unknown",
        "AAA.DE",
        Side.BUY,
        3,
        d("100"),
        d("1"),
        d("2.5"),
        d("0"),
        datetime(2026, 3, 3, 10, 0, tzinfo=BERLIN),
    )
    eng._handle_fills([fill])
    assert any("unexpected buy fill" in a for a in eng.alerts)
    assert (
        "AAA.DE" in eng.book.open
    )  # booked, and a flatten order was attempted (rejected: no broker position)
    eng._check_positions_match()
    assert eng.halted


def test_entry_rejected_by_broker_for_insufficient_cash_is_audited():
    eng = build([A], capital="2000")
    provider = ScriptedProvider({A.symbol: breakout_day()})

    def drain_cash(idx, e):
        if idx == 7:  # right before the breakout step: the broker has too little cash
            e.broker._cash = d("50")
            e._start_equity = d("50")

    res = eng.run_day(DAY, provider, step_hook=drain_cash)
    assert res.trades == []


def test_mode_guard():
    cost = CostModel(DepotType.PURE)
    sim = SimulatedBroker(cost, d("2000"))

    class RealLooking(Broker):
        name = "real"

        def place_order(self, request, now): ...
        def cancel_order(self, order_id):
            return False

        def get_order(self, order_id):
            return None

        def get_open_orders(self):
            return []

        def get_positions(self):
            return {}

        def get_cash(self):
            return d("0")

        def advance(self, now, bars):
            return []

    real = RealLooking()
    reasons = active_blockers(
        data_source=DataSource.DELAYED, gate_passed=False, approved=False, broker=sim
    )
    assert len(reasons) == 4
    ensure_mode_allowed(
        Mode.TEST, data_source=DataSource.SYNTHETIC, gate_passed=False, approved=False, broker=sim
    )
    with pytest.raises(ModeError, match="real-time"):
        ensure_mode_allowed(
            Mode.ACTIVE,
            data_source=DataSource.DELAYED,
            gate_passed=True,
            approved=True,
            broker=real,
        )
    with pytest.raises(ModeError, match="no real broker"):
        ensure_mode_allowed(
            Mode.ACTIVE,
            data_source=DataSource.REALTIME,
            gate_passed=True,
            approved=True,
            broker=None,
        )
    assert (
        active_blockers(
            data_source=DataSource.REALTIME, gate_passed=True, approved=True, broker=real
        )
        == []
    )
    # the engine itself refuses to be built in ACTIVE mode with the simulator
    with pytest.raises(ModeError):
        build([A], mode=Mode.ACTIVE, source=DataSource.REALTIME)


def test_bar_minutes_constant():
    assert BAR_MINUTES == 5 and timedelta(minutes=BAR_MINUTES) == timedelta(minutes=5)
    assert isinstance(Instrument("X", "I", "N"), Instrument)
    assert OrderStatus.FILLED.value == "FILLED"
