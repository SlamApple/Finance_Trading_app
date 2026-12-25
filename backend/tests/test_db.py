from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from trading_platform.db import (
    AppendOnlyError,
    CapitalChangeError,
    DayLockedError,
    LedgerFilter,
    Store,
)
from trading_platform.db.models import AuditRow, DailyBookRow, LedgerRow
from trading_platform.db.types import DecimalType, UTCDateTime
from trading_platform.domain import (
    Fill,
    Instrument,
    Mode,
    Order,
    OrderRequest,
    OrderStatus,
    PositionStatus,
    Side,
)
from trading_platform.market_calendar import BERLIN

d = Decimal
INST = Instrument("SAP.DE", "DE0007164600", "SAP SE")
T0 = datetime(2026, 3, 3, 9, 5, tzinfo=BERLIN)


@pytest.fixture
def store() -> Store:
    return Store()


def fill(side=Side.BUY, qty=10, price="100", ts=T0, cid="c1") -> Fill:
    return Fill("SIM-1", cid, "SAP.DE", side, qty, d(price), d("1.00"), d("2.50"), d("0"), ts)


def add(store, f, mode=Mode.TEST, strategy="orb", pnl=None, source="synthetic"):
    return store.add_fill(
        f,
        mode=mode,
        session_id="S1",
        data_source=source,
        instrument=INST,
        strategy=strategy,
        realized_pnl=pnl,
    )


def test_types_roundtrip_and_validation():
    dt = DecimalType()
    pg = SimpleNamespace(name="postgresql")
    lite = SimpleNamespace(name="sqlite")
    assert dt.process_bind_param(d("1.5"), lite) == "1.50000000"
    assert dt.process_bind_param(d("1.5"), pg) == d("1.50000000")
    assert dt.process_bind_param("2", lite) == "2.00000000"
    assert dt.process_bind_param(None, lite) is None
    assert dt.process_result_value("1.5", lite) == d("1.5")
    assert dt.process_result_value(d("1.5"), pg) == d("1.5")
    assert dt.process_result_value(None, lite) is None
    ut = UTCDateTime()
    with pytest.raises(ValueError, match="naive"):
        ut.process_bind_param(datetime(2026, 1, 1), lite)
    aware = datetime(2026, 1, 1, 12, tzinfo=BERLIN)
    assert ut.process_bind_param(aware, lite) == datetime(2026, 1, 1, 11)
    assert ut.process_bind_param(aware, pg).tzinfo is UTC
    assert ut.process_bind_param(None, lite) is None
    assert ut.process_result_value(datetime(2026, 1, 1, 11), lite).tzinfo is UTC
    assert ut.process_result_value(aware, pg).hour == 11
    assert ut.process_result_value(None, lite) is None


def test_file_database_and_settings(tmp_path):
    url = f"sqlite:///{tmp_path / 'x.db'}"
    s = Store(url)
    s.set_setting("mode", "TEST")
    s.set_setting("mode", "ACTIVE")
    assert Store(url).get_setting("mode") == "ACTIVE"
    assert s.get_setting("missing", 5) == 5


def test_starting_capital_default_edit_bounds_and_history(store):
    assert store.get_starting_capital(Mode.TEST, d("2000")) == d("2000")
    assert store.get_starting_capital(Mode.TEST, d("9999")) == d("2000")  # default only once
    store.set_starting_capital(Mode.TEST, d("5000"), actor="admin", reason="more")
    assert store.get_starting_capital(Mode.TEST, d("2000")) == d("5000")
    for bad in (d("99.99"), d("10000001"), d("-5")):
        with pytest.raises(CapitalChangeError):
            store.set_starting_capital(Mode.TEST, bad, actor="admin")
    with pytest.raises(CapitalChangeError, match="positions are open"):
        store.set_starting_capital(Mode.TEST, d("3000"), actor="admin", open_positions=1)
    hist = store.capital_history(Mode.TEST)
    assert (
        len(hist) == 1
        and hist[0]["old_value"] == "2000.00000000"
        and hist[0]["changed_by"] == "admin"
    )
    assert store.capital_history() == hist
    audit = store.list_audit(category="settings")
    assert audit and audit[0]["action"] == "starting_capital_changed"
    # first-ever change for a mode without account row creates it
    store.set_starting_capital(Mode.ACTIVE, d("1500"), actor="admin")
    assert store.get_starting_capital(Mode.ACTIVE, d("2000")) == d("1500")


def test_ledger_values_and_filters(store):
    buy_id = add(store, fill(Side.BUY, 10, "100", T0))
    sell_id = add(
        store,
        fill(Side.SELL, 10, "105", T0 + timedelta(hours=2), "c2"),
        pnl=d("43.5"),
        strategy="momentum",
    )
    add(store, fill(Side.BUY, 1, "50", T0 + timedelta(days=1), "c3"), mode=Mode.ACTIVE)
    rows, totals = store.query_ledger(LedgerFilter(newest_first=False, limit=None))
    assert [r["id"] for r in rows] == [buy_id, sell_id, rows[2]["id"]]
    buy = rows[0]
    assert buy["net_amount"] == "-1003.50000000" and buy["gross_amount"] == "1000.00000000"
    assert buy["fees_total"] == "3.50000000" and buy["ts_berlin"].startswith("2026-03-03T09:05")
    assert buy["ts_utc"].startswith("2026-03-03T08:05") and buy["day"] == "2026-03-03"
    assert buy["isin"] == "DE0007164600" and buy["data_source"] == "synthetic"
    sell = rows[1]
    assert sell["net_amount"] == "1046.50000000" and sell["realized_pnl"] == "43.50000000"
    assert totals["count"] == 3 and totals["realized_pnl"] == "43.50000000"
    # filters
    only_test, t = store.query_ledger(LedgerFilter(mode="TEST", limit=None))
    assert len(only_test) == 2 and t["fees_total"] == "7.00000000"
    assert len(store.query_ledger(LedgerFilter(side="SELL"))[0]) == 1
    assert len(store.query_ledger(LedgerFilter(strategy="momentum"))[0]) == 1
    assert len(store.query_ledger(LedgerFilter(symbol="NOPE"))[0]) == 0
    day2 = store.query_ledger(LedgerFilter(start=T0 + timedelta(days=1)))[0]
    assert len(day2) == 1
    before = store.query_ledger(LedgerFilter(end=T0 + timedelta(hours=1)))[0]
    assert len(before) == 1
    # sorting and pagination, totals cover all matching rows
    newest, _ = store.query_ledger(LedgerFilter(newest_first=True, limit=1))
    assert newest[0]["client_order_id"] == "c3"
    page, tot = store.query_ledger(LedgerFilter(newest_first=False, limit=1, offset=1))
    assert page[0]["id"] == sell_id and tot["count"] == 3


def test_ledger_and_audit_are_append_only(store):
    entry_id = add(store, fill())
    store.audit("risk", "rejected", {"why": "x"})
    with pytest.raises(AppendOnlyError):
        with store.session() as s:
            s.get(LedgerRow, entry_id).quantity = 99
    with pytest.raises(AppendOnlyError):
        with store.session() as s:
            s.delete(s.get(LedgerRow, entry_id))
    with pytest.raises(AppendOnlyError):
        with store.session() as s:
            s.scalar(select(AuditRow)).action = "tampered"
    with pytest.raises(AppendOnlyError):
        with store.session() as s:
            s.delete(s.scalar(select(AuditRow)))
    assert store.query_ledger(LedgerFilter())[1]["count"] == 1


def test_reversal_negates_and_totals_net_out(store):
    entry_id = add(store, fill(Side.SELL), pnl=d("10"))
    rev_id = store.add_reversal(entry_id, "booked twice")
    rows, totals = store.query_ledger(LedgerFilter(newest_first=False, limit=None))
    assert rows[1]["id"] == rev_id and rows[1]["reversal_of"] == entry_id
    assert rows[1]["quantity"] == -10 and rows[1]["realized_pnl"] == "-10.00000000"
    assert "reversal" in rows[1]["note"]
    assert totals["net_amount"] == "0E-8" or d(totals["net_amount"]) == 0
    assert d(totals["fees_total"]) == 0 and d(totals["realized_pnl"]) == 0
    with pytest.raises(ValueError, match="already reversed"):
        store.add_reversal(entry_id, "again")
    with pytest.raises(KeyError):
        store.add_reversal(9999, "x")
    # reversal of a buy without pnl keeps pnl None
    buy_id = add(store, fill(Side.BUY, cid="z"))
    rid = store.add_reversal(buy_id, "oops")
    assert [r for r in store.query_ledger(LedgerFilter(limit=None))[0] if r["id"] == rid][0][
        "realized_pnl"
    ] is None


def test_orders_upsert_by_client_id(store):
    req = OrderRequest("cid-1", "SAP.DE", Side.BUY, 5, strategy="orb")
    order = Order(req, "SIM-1", OrderStatus.NEW, created_at=T0)
    store.save_order(order, Mode.TEST, "S1")
    order.to(OrderStatus.ACCEPTED)
    order.to(OrderStatus.FILLED)
    order.filled_quantity = 5
    store.save_order(order, Mode.TEST, "S1")
    rows = store.list_orders(Mode.TEST)
    assert len(rows) == 1 and rows[0]["status"] == "FILLED" and rows[0]["filled_quantity"] == 5
    assert store.list_orders(Mode.ACTIVE) == [] and len(store.list_orders()) == 1


def test_positions_lifecycle(store):
    pid = store.open_position(
        mode="TEST",
        session_id="S1",
        day=date(2026, 3, 3),
        symbol="SAP.DE",
        strategy="orb",
        quantity=10,
        avg_price=d("100"),
        cost_basis=d("1003.5"),
        stop=d("99"),
        target=d("103"),
        worst_case_loss=d("20"),
        opened_at=T0,
    )
    assert store.list_positions(Mode.TEST, PositionStatus.OPEN)[0]["quantity"] == 10
    store.update_position(pid, quantity=5)
    store.close_position(pid, T0 + timedelta(hours=1), d("12.5"))
    row = store.list_positions()[0]
    assert (
        row["status"] == "CLOSED" and row["quantity"] == 0 and row["realized_pnl"] == "12.50000000"
    )
    assert store.list_positions(Mode.ACTIVE) == []
    with pytest.raises(ValueError):
        store.close_position(pid, T0, d("0"))
    with pytest.raises(KeyError):
        store.update_position(999, quantity=1)
    with pytest.raises(KeyError):
        store.close_position(999, T0, d("0"))


def book(**kw):
    base = dict(
        mode="TEST",
        day=date(2026, 3, 3),
        session_id="S1",
        data_source="synthetic",
        profile="balanced",
        depot="pure",
        opening_equity=d("2000"),
        closing_equity=d("2010"),
        gross_pnl=d("14"),
        fees=d("4"),
        net_pnl=d("10"),
        trades=1,
        reconciled=True,
        reconciliation_notes="",
        locked=False,
        closed_at=T0,
    )
    base.update(kw)
    return base


def test_daily_book_locking(store):
    store.save_daily_book(**book())
    store.save_daily_book(**book(net_pnl=d("11")))  # still unlocked: update allowed
    assert store.list_daily_books(Mode.TEST)[0]["net_pnl"] == "11.00000000"
    store.save_daily_book(**book(locked=True))
    with pytest.raises(DayLockedError):
        store.save_daily_book(**book(net_pnl=d("999")))
    with pytest.raises(DayLockedError):
        with store.session() as s:
            s.scalar(select(DailyBookRow)).trades = 5
    with pytest.raises(DayLockedError):
        with store.session() as s:
            s.delete(s.scalar(select(DailyBookRow)))
    assert store.list_daily_books()[0]["locked"] is True
    store.save_daily_book(**book(day=date(2026, 3, 4)))  # other days unaffected
    assert len(store.list_daily_books(Mode.TEST)) == 2 and store.list_daily_books(Mode.ACTIVE) == []


def test_audit_filters_and_search(store):
    store.audit("mode", "switch", {"to": "ACTIVE"}, mode=Mode.ACTIVE, actor="admin")
    store.audit("risk", "reject", {"reason": "daily loss"})
    assert len(store.list_audit()) == 2
    assert store.list_audit(category="mode")[0]["actor"] == "admin"
    assert len(store.list_audit(mode=Mode.TEST)) == 1
    assert len(store.list_audit(search="daily loss")) == 1
    assert store.list_audit(search="zzz") == []
    assert len(store.list_audit(limit=1, offset=1)) == 1


def test_signals_and_backtests(store):
    store.add_signal(
        ts=T0,
        mode="TEST",
        session_id="S1",
        symbol="SAP.DE",
        strategy="orb",
        entry=d("100"),
        stop=d("99"),
        target=d("103"),
        accepted=False,
        quantity=0,
        net_edge=d("-1"),
        edge_to_cost=d("0"),
        reasons="too costly",
    )
    assert store.list_signals(Mode.TEST)[0]["reasons"] == "too costly"
    assert store.list_signals(Mode.ACTIVE) == []
    bid = store.add_backtest(
        data_source="synthetic",
        profile="balanced",
        depot="pure",
        start_day=date(2026, 3, 2),
        end_day=date(2026, 3, 6),
        params="{}",
        result="{}",
    )
    assert store.list_backtests()[0]["id"] == bid
    store.engine.dispose()


def test_session_rolls_back_on_error(store):
    with pytest.raises(RuntimeError):
        with store.session() as s:
            s.add(AuditRow(ts=T0, mode="TEST", category="x", action="a", actor="s", details="{}"))
            s.flush()
            raise RuntimeError("boom")
    assert store.list_audit() == []
