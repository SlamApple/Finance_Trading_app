from __future__ import annotations

from decimal import Decimal

import pytest
from helpers import mk
from hypothesis import given, settings
from hypothesis import strategies as st

from trading_platform.costs import CostModel
from trading_platform.domain import DepotType, Instrument, LiquidityClass, Signal
from trading_platform.risk import (
    HARD_CAPS,
    PROFILES,
    ProfileError,
    RiskManager,
    RiskProfile,
    RiskState,
)
from trading_platform.scanner import Scanner

d = Decimal
INST = Instrument("X", "DE0000000000", "X AG", LiquidityClass.HIGH)
TS = mk(0, 1, 1, 1, 1).ts


def candidate(
    entry="100", stop="99", target="106", strategy="orb", depot=DepotType.PURE, symbol="X"
):
    scanner = Scanner([], CostModel(depot))
    sig = Signal(symbol, strategy, TS, d(entry), d(stop), d(target), "")
    return scanner.evaluate_signal(sig, INST, d("1500"), d("1"))


def state(**kw) -> RiskState:
    base = {"equity": d("2000"), "cash": d("2000"), "start_of_day_equity": d("2000")}
    base.update(kw)
    return RiskState(**base)


def manager(profile="balanced", depot=DepotType.PURE) -> RiskManager:
    return RiskManager(PROFILES[profile], CostModel(depot))


def test_default_profiles_are_valid_and_ordered_by_aggressiveness():
    c, b, a = (PROFILES[n] for n in ("conservative", "balanced", "aggressive"))
    assert c.risk_per_trade_pct < b.risk_per_trade_pct < a.risk_per_trade_pct
    assert c.max_daily_loss_pct < b.max_daily_loss_pct < a.max_daily_loss_pct
    assert c.min_edge_to_cost > b.min_edge_to_cost > a.min_edge_to_cost


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"max_position_pct": d("1.01")}, "max_position_pct"),
        ({"max_position_pct": d("0")}, "max_position_pct"),
        ({"risk_per_trade_pct": d("0.031")}, "risk_per_trade_pct"),
        ({"max_daily_loss_pct": d("0.051")}, "max_daily_loss_pct"),
        ({"risk_per_trade_pct": d("0.03"), "max_daily_loss_pct": d("0.02")}, "daily loss limit"),
        ({"max_open_positions": 6}, "max_open_positions"),
        ({"max_open_positions": 0}, "max_open_positions"),
        ({"max_trades_per_day": 21}, "max_trades_per_day"),
        ({"min_edge_to_cost": d("1.19")}, "min_edge_to_cost"),
        ({"max_cost_share": d("0.016")}, "max_cost_share"),
        ({"allowed_strategies": ()}, "strategy"),
        ({"name": " "}, "name"),
    ],
)
def test_hard_caps_cannot_be_exceeded(change, match):
    with pytest.raises(ProfileError, match=match):
        PROFILES["aggressive"].with_changes(**change)


def test_profile_roundtrip_and_invalid_data():
    p = PROFILES["balanced"]
    assert RiskProfile.from_dict(p.to_dict()) == p
    with pytest.raises(ProfileError):
        RiskProfile.from_dict({"name": "x"})
    bad = p.to_dict()
    bad["max_position_pct"] = "abc"
    with pytest.raises(ProfileError):
        RiskProfile.from_dict(bad)
    assert HARD_CAPS["max_position_pct"] == 1


def test_approves_and_sizes_within_all_limits():
    m = manager("balanced")
    dec = m.assess(candidate(), state())
    assert dec.approved and dec.quantity > 0
    assert dec.notional <= d("2000") * d("0.75")
    assert dec.worst_case_loss <= d("2000") * d("0.0125")
    assert dec.round_trip_cost / dec.notional <= PROFILES["balanced"].max_cost_share


@pytest.mark.parametrize(
    ("kwargs", "text"),
    [
        ({"halted": True}, "halted"),
        ({"realized_pnl_today": d("-50")}, "daily loss limit"),
        ({"trades_today": 5}, "max trades"),
        ({"open_symbols": {"A", "B"}}, "max open positions"),
        ({"open_symbols": {"X"}, "equity": d("2000")}, "already open"),
    ],
)
def test_state_based_rejections(kwargs, text):
    dec = manager("balanced").assess(candidate(), state(**kwargs))
    assert not dec.approved and any(text in r for r in dec.reasons)


def test_strategy_not_allowed():
    profile = PROFILES["balanced"].with_changes(allowed_strategies=("momentum",))
    dec = RiskManager(profile, CostModel(DepotType.PURE)).assess(candidate(strategy="orb"), state())
    assert not dec.approved and "not allowed" in dec.reasons[0]


def test_circuit_breaker_uses_realized_and_unrealized_loss():
    m = manager("balanced")  # budget = 2.5 % of 2000 = 50
    assert not m.circuit_breaker_tripped(state(realized_pnl_today=d("-49.99")))
    assert m.circuit_breaker_tripped(state(realized_pnl_today=d("-30"), unrealized_pnl=d("-20")))
    assert not m.circuit_breaker_tripped(state(realized_pnl_today=d("100")))


def test_committed_open_risk_reduces_budget():
    m = manager("balanced")
    assert not m.assess(candidate(), state(open_risk=d("50"))).approved
    small = m.assess(candidate(), state(open_risk=d("30")))
    assert small.approved and small.worst_case_loss <= d("20")


def test_not_enough_cash_or_too_expensive_to_size():
    dec = manager("balanced").assess(candidate(), state(cash=d("50")))
    assert not dec.approved and "cannot size" in dec.reasons[0]


def test_classic_depot_fails_cost_share_gate_on_small_positions():
    cons = manager("conservative", DepotType.CLASSIC).assess(
        candidate(depot=DepotType.CLASSIC), state()
    )
    assert not cons.approved  # risk budget is smaller than the fees
    dec = manager("aggressive", DepotType.CLASSIC).assess(
        candidate(depot=DepotType.CLASSIC), state()
    )
    assert not dec.approved
    assert any("round-trip cost" in r for r in dec.reasons)


def test_final_size_edge_gate():
    # tiny reward: net edge not positive once sized
    dec = manager("aggressive").assess(candidate(target="100.3"), state())
    assert not dec.approved and any("not positive" in r for r in dec.reasons)
    # positive edge, but below the profile's required ratio
    profile = PROFILES["aggressive"].with_changes(min_edge_to_cost=d("50"))
    dec = RiskManager(profile, CostModel(DepotType.PURE)).assess(candidate(), state())
    assert not dec.approved and any("below profile minimum" in r for r in dec.reasons)


def test_budget_exhausted_message():
    dec = manager("balanced").assess(candidate(), state(open_risk=d("10000")))
    assert not dec.approved and "fully committed" in dec.reasons[0]


def test_sequential_approvals_never_commit_more_than_daily_budget():
    m = manager("aggressive")
    st_ = state()
    for i in range(10):
        dec = m.assess(candidate(symbol=f"S{i}"), st_)
        if not dec.approved:
            break
        st_.open_risk += dec.worst_case_loss
        st_.open_symbols.add(f"S{i}")
        assert st_.open_risk <= m.daily_loss_budget(st_)


@settings(max_examples=60, deadline=None)
@given(
    entry=st.integers(min_value=5, max_value=500),
    stop_pct=st.integers(min_value=2, max_value=40),
    reward=st.integers(min_value=2, max_value=10),
    equity=st.integers(min_value=500, max_value=50_000),
    profile=st.sampled_from(["conservative", "balanced", "aggressive"]),
)
def test_property_sizing_never_exceeds_caps(entry, stop_pct, reward, equity, profile):
    e = d(entry)
    stop = e * (1 - d(stop_pct) / 1000)
    target = e * (1 + d(stop_pct) * reward / 1000)
    cand = candidate(
        entry=str(e), stop=str(stop.quantize(d("0.01"))), target=str(target.quantize(d("0.01")))
    )
    st_ = state(equity=d(equity), cash=d(equity), start_of_day_equity=d(equity))
    m = manager(profile)
    dec = m.assess(cand, st_)
    if dec.approved:
        p = PROFILES[profile]
        assert dec.notional <= d(equity) * p.max_position_pct
        assert dec.notional <= st_.cash
        assert dec.worst_case_loss <= d(equity) * p.risk_per_trade_pct
        assert dec.worst_case_loss <= m.daily_loss_budget(st_)
        assert dec.quantity >= 1
