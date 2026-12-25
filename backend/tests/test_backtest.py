from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from engine_helpers import A, ScriptedProvider, breakout_day
from test_engine import STOP_HIT, TARGET_HIT

from trading_platform.backtest import (
    GateThresholds,
    compute_metrics,
    evaluate_gate,
    max_drawdown_pct,
    run_backtest,
    split_days,
    validate,
)
from trading_platform.domain import ClosedTrade, DataSource, DepotType
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.risk import PROFILES

d = Decimal
WIN_P = {"orb": d("0.7")}
PROFILE = PROFILES["aggressive"].with_changes(allowed_strategies=("orb",))


def days(n: int, start: date = date(2026, 3, 2)) -> list[date]:
    out = []
    cal = XetraCalendar()
    day = start
    while len(out) < n:
        if cal.is_trading_day(day):
            out.append(day)
        day = date.fromordinal(day.toordinal() + 1)
    return out


def provider(day_list: list[date], pattern, source=DataSource.SYNTHETIC) -> ScriptedProvider:
    bars = []
    for i, day in enumerate(day_list):
        bars += breakout_day(pattern(i), day=day)
    return ScriptedProvider({A.symbol: bars}, source)


def trade(net: str, gross: str | None = None, fees: str = "7") -> ClosedTrade:
    ts = datetime(2026, 3, 3, 10, 0, tzinfo=BERLIN)
    return ClosedTrade("A", "orb", 1, ts, ts, d(1), d(1), d(fees), d(gross or net), d(net))


# --- metrics -----------------------------------------------------------------------
def test_metrics_basic_values():
    m = compute_metrics(
        [trade("30", "37"), trade("-10", "-3"), trade("20", "27")], [d("30"), d("10")], [d("2000")]
    )
    assert m.trades == 3 and m.net_pnl == d("40") and m.fees == d("21")
    assert m.win_rate == pytest.approx(0.6667, abs=1e-4)
    assert m.expectancy == d("40") / 3
    assert m.profit_factor == pytest.approx(5.0)
    assert m.sharpe is not None and m.days == 2
    assert m.fees_to_gross == pytest.approx(21 / 61, abs=1e-3)


def test_metrics_empty_and_no_losses_and_no_variance():
    m = compute_metrics([], [], [])
    assert m.trades == 0 and m.expectancy == 0 and m.profit_factor is None and m.sharpe is None
    m = compute_metrics([trade("5")], [d("5"), d("5")], [d("100")])
    assert m.profit_factor is None and m.sharpe is None  # no losses / zero variance -> undefined
    assert m.to_dict()["net_pnl"] == "5"


def test_max_drawdown():
    assert max_drawdown_pct([d("100"), d("120"), d("90"), d("130")]) == pytest.approx(25.0)
    assert max_drawdown_pct([d("100"), d("110")]) == 0.0
    assert max_drawdown_pct([]) == 0.0


# --- runner ------------------------------------------------------------------------
def test_backtest_profitable_pattern_compounds_and_reconciles():
    dl = days(5)
    res = run_backtest(
        provider(dl, lambda i: TARGET_HIT),
        dl,
        depot=DepotType.PURE,
        profile=PROFILE,
        capital=d("2000"),
        win_probability=WIN_P,
    )
    assert res.metrics.trades == 5 and res.metrics.net_pnl > 0 and res.unreconciled_days == 0
    assert res.metrics.win_rate == 1.0
    equities = [e for _, e in res.equity_curve]
    assert equities == sorted(equities) and equities[0] > d("2000")  # carried over day to day
    assert res.to_dict()["data_source"] == "synthetic"


def test_backtest_losing_pattern_reports_loss_and_drawdown():
    dl = days(5)
    res = run_backtest(
        provider(dl, lambda i: STOP_HIT),
        dl,
        depot=DepotType.PURE,
        profile=PROFILE,
        capital=d("2000"),
        win_probability=WIN_P,
    )
    assert (
        res.metrics.net_pnl < 0 and res.metrics.max_drawdown_pct > 0 and res.metrics.win_rate == 0.0
    )


def test_backtest_default_win_probability_trades_nothing_at_small_capital():
    dl = days(3)
    res = run_backtest(
        provider(dl, lambda i: TARGET_HIT),
        dl,
        depot=DepotType.CLASSIC,
        profile=PROFILE,
        capital=d("2000"),
    )
    assert res.metrics.trades == 0 and res.metrics.net_pnl == 0


def test_backtest_skips_non_trading_days_and_rejects_empty():
    sat = date(2026, 3, 7)
    res = run_backtest(
        provider(days(2), lambda i: TARGET_HIT),
        [sat, *days(2)],
        depot=DepotType.PURE,
        profile=PROFILE,
        capital=d("2000"),
        win_probability=WIN_P,
    )
    assert res.metrics.days == 2
    with pytest.raises(ValueError):
        run_backtest(
            provider([], lambda i: {}), [], depot=DepotType.PURE, profile=PROFILE, capital=d("2000")
        )


def test_split_days_is_chronological_and_validates():
    dl = days(20)
    ins, oos = split_days(dl, 0.3)
    assert ins + oos == dl and max(ins) < min(oos) and len(oos) == 6
    with pytest.raises(ValueError):
        split_days(days(5))
    with pytest.raises(ValueError):
        split_days(dl, 1.5)


# --- gate --------------------------------------------------------------------------
def book(source="realtime", reconciled=True):
    return {"data_source": source, "reconciled": reconciled}


def metrics(trades_n=40, net="5"):
    ts = [trade(net) for _ in range(trades_n)]
    return compute_metrics(ts, [d(net)] * 3, [d("2000"), d("2100")])


def gate(**kw):
    args = {
        "data_source": DataSource.REALTIME,
        "out_of_sample": metrics(),
        "sensitivity": [metrics(), metrics()],
        "paper_books": [book() for _ in range(20)],
    }
    args.update(kw)
    return evaluate_gate(**args)


def failed(result):
    return {c.name for c in result.checks if not c.passed}


def test_gate_passes_only_when_everything_is_met():
    r = gate()
    assert r.passed and not failed(r) and r.to_dict()["passed"] is True


def test_gate_synthetic_data_never_passes_and_paper_days_do_not_count():
    r = gate(data_source=DataSource.SYNTHETIC, paper_books=[book("synthetic") for _ in range(40)])
    assert not r.passed
    assert {"real market data", "paper trading days with real data"} <= failed(r)


@pytest.mark.parametrize(
    ("kw", "name"),
    [
        ({"out_of_sample": metrics(trades_n=29)}, "out-of-sample trades"),
        ({"out_of_sample": metrics(net="-1")}, "out-of-sample net expectancy per trade"),
        ({"out_of_sample": metrics(net="0")}, "out-of-sample net expectancy per trade"),
        (
            {"sensitivity": [metrics(), metrics(net="-1")]},
            "parameter sensitivity (all scaled variants stay profitable)",
        ),
        ({"sensitivity": []}, "parameter sensitivity (all scaled variants stay profitable)"),
        ({"paper_books": [book() for _ in range(19)]}, "paper trading days with real data"),
        ({"paper_books": [book()] * 19 + [book(reconciled=False)]}, "all paper days reconciled"),
    ],
)
def test_gate_each_check_can_fail(kw, name):
    r = gate(**kw)
    assert not r.passed and name in failed(r)


def test_gate_drawdown_threshold_and_custom_thresholds():
    ts = [trade("5") for _ in range(40)]
    deep = compute_metrics(ts, [d("5")] * 3, [d("2000"), d("1500"), d("2100")])
    assert "max drawdown" in failed(gate(out_of_sample=deep))
    assert gate(out_of_sample=deep, thresholds=GateThresholds(max_drawdown_pct=30.0)).passed


# --- validation --------------------------------------------------------------------
def test_validate_never_passes_on_synthetic_data_and_reports_all_parts():
    dl = days(12)
    report = validate(
        provider(dl, lambda i: TARGET_HIT),
        dl,
        depot=DepotType.PURE,
        profile=PROFILE,
        capital=d("2000"),
        win_probability=WIN_P,
        paper_books=[book("synthetic") for _ in range(30)],
    )
    assert not report.gate.passed and "real market data" in failed(report.gate)
    out = report.to_dict()
    assert len(out["sensitivity"]) == 2 and out["in_sample"]["metrics"]["trades"] > 0
    assert report.out_of_sample.start > report.in_sample.end


def test_validate_requires_enough_days():
    dl = days(5)
    with pytest.raises(ValueError):
        validate(
            provider(dl, lambda i: TARGET_HIT),
            dl,
            depot=DepotType.PURE,
            profile=PROFILE,
            capital=d("2000"),
        )
