from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from trading_platform.costs import CostModel, FeeSchedule, compare_depots
from trading_platform.domain import DepotType, LiquidityClass, Venue
from trading_platform.money import D

d = Decimal


@pytest.fixture(scope="module")
def schedule() -> FeeSchedule:
    return FeeSchedule.load()


@pytest.mark.parametrize(
    ("volume", "commission", "exchange"),
    [
        ("1000", "9.90", "2.50"),  # minimum commission applies
        ("2000", "9.90", "2.50"),  # 4.90 + 5.00 = 9.90 exactly
        ("2000.01", "9.90", "2.50"),  # 4.90 + 5.00025 rounds to 9.90
        ("4000", "14.90", "2.50"),
        ("10000", "29.90", "2.50"),
        ("50000", "59.90", "2.50"),  # maximum commission applies
        ("100000", "59.90", "2.50"),  # exchange fee exactly 2.50
        ("200000", "59.90", "5.00"),
    ],
)
def test_classic_xetra_side_cost(schedule, volume, commission, exchange):
    cost = CostModel(DepotType.CLASSIC, schedule).order_cost(d(volume))
    assert cost.commission == d(commission)
    assert cost.exchange_fee == d(exchange)
    assert cost.total == d(commission) + d(exchange)


def test_published_round_trip_examples(schedule):
    m = CostModel(DepotType.CLASSIC, schedule)
    assert m.round_trip_fees(d("1000")) == d("24.80")
    assert m.round_trip_fees(d("10000")) == d("64.80")


def test_pure_depot_round_trip(schedule):
    m = CostModel(DepotType.PURE, schedule)
    assert m.venue == Venue.GETTEX
    assert m.order_cost(d("1000")).total == d("3.50")
    assert m.round_trip_fees(d("2000")) == d("7.00")


def test_pure_depot_rejects_other_venues(schedule):
    with pytest.raises(ValueError, match="gettex"):
        CostModel(DepotType.PURE, schedule, Venue.XETRA)


def test_regional_and_livetrading(schedule):
    reg = CostModel(DepotType.CLASSIC, schedule, Venue.REGIONAL).order_cost(d("10000"))
    assert reg.exchange_fee == d("5.00")
    live = CostModel(DepotType.CLASSIC, schedule, Venue.LIVETRADING).order_cost(d("10000"))
    assert live.exchange_fee == d("0")
    assert live.commission == d("29.90")


def test_third_party_cost_is_added(schedule):
    m = CostModel(DepotType.PURE, schedule)
    assert m.order_cost(d("1000"), third_party=d("0.95")).total == d("4.45")


@pytest.mark.parametrize("bad", ["0", "-5"])
def test_invalid_volume_rejected(schedule, bad):
    with pytest.raises(ValueError):
        CostModel(DepotType.PURE, schedule).order_cost(d(bad))


def test_negative_third_party_rejected(schedule):
    with pytest.raises(ValueError):
        CostModel(DepotType.PURE, schedule).order_cost(d("1000"), third_party=d("-1"))


def test_slippage_and_breakeven(schedule):
    m = CostModel(DepotType.PURE, schedule)
    # HIGH: 3 bps per side on 2000 = 0.60 per side
    assert m.slippage_per_side(d("2000"), LiquidityClass.HIGH) == d("0.6")
    assert m.round_trip_cost(d("2000")) == d("7.00") + d("1.2")
    be = m.breakeven_move_pct(d("2000"))
    assert d("0.40") < be < d("0.42")  # (7.00 + 1.20) / 2000 = 0.41 %


def test_classic_2000_is_far_more_expensive_than_pure(schedule):
    cmp = compare_depots(d("2000"), schedule=schedule)
    assert cmp["cheaper"] == "pure"
    classic = cmp["classic"]
    assert classic["fees_round_trip"] == d("24.80")  # type: ignore[index]
    assert d("1.2") < classic["breakeven_move_pct"] < d("1.5")  # type: ignore[index]


def test_exit_volume_may_differ(schedule):
    m = CostModel(DepotType.CLASSIC, schedule)
    assert m.round_trip_fees(d("1000"), d("10000")) == d("12.40") + d("32.40")


def test_schedule_validation_errors(schedule):
    import json

    raw = json.loads(
        (
            __import__("pathlib").Path(__file__).parents[1]
            / "trading_platform"
            / "costs"
            / "fee_schedule.json"
        ).read_text()
    )
    bad = json.loads(json.dumps(raw))
    del bad["exchange_fees"]["XETRA"]
    with pytest.raises(ValueError, match="missing exchange fee"):
        FeeSchedule.from_dict(bad)
    bad = json.loads(json.dumps(raw))
    del bad["assumptions"]["slippage_bps_per_side"]["LOW"]
    with pytest.raises(ValueError, match="missing slippage"):
        FeeSchedule.from_dict(bad)
    bad = json.loads(json.dumps(raw))
    bad["classic"]["min"] = "100"
    with pytest.raises(ValueError, match="min/max"):
        FeeSchedule.from_dict(bad)
    bad = json.loads(json.dumps(raw))
    bad["assumptions"]["slippage_bps_per_side"]["HIGH"] = "-1"
    with pytest.raises(ValueError, match="negative"):
        FeeSchedule.from_dict(bad)


volumes = st.integers(min_value=1, max_value=5_000_000).map(lambda c: D(c) / D(100))


@given(volumes, st.sampled_from(list(DepotType)))
def test_property_cost_never_negative_and_bounded(volume, depot):
    m = CostModel(depot)
    c = m.order_cost(volume)
    assert c.commission > 0 and c.exchange_fee >= 0
    if depot == DepotType.CLASSIC:
        assert d("9.90") <= c.commission <= d("59.90")


@given(volumes, volumes)
def test_property_round_trip_is_sum_of_sides_and_monotonic(a, b):
    m = CostModel(DepotType.CLASSIC)
    assert m.round_trip_fees(a, b) == m.order_cost(a).total + m.order_cost(b).total
    lo, hi = sorted([a, b])
    assert m.order_cost(lo).total <= m.order_cost(hi).total
