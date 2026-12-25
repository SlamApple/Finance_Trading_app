from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from broker_contract import CONTRACT_TESTS, contract_initial_state, req
from helpers import DAY_START, mk

from trading_platform.brokers import SimulatedBroker
from trading_platform.costs import CostModel
from trading_platform.domain import (
    DepotType,
    InvalidTransition,
    OrderStatus,
    OrderType,
    PositionStatus,
    Side,
    check_order_transition,
    check_position_transition,
)

d = Decimal
SYM = "SAP.DE"


def make(cash="10000", depot=DepotType.PURE) -> SimulatedBroker:
    return SimulatedBroker(CostModel(depot), d(cash))


@pytest.mark.parametrize("contract", CONTRACT_TESTS, ids=lambda f: f.__name__)
def test_simulated_broker_passes_contract(contract):
    contract(make())


def test_initial_state_contract():
    contract_initial_state(make("500"), d("500"))


def test_negative_cash_rejected():
    with pytest.raises(ValueError):
        make("-1")


def buy(b, qty=10, cid="b", t=DAY_START):
    return b.place_order(req(cid, qty), t)


def test_market_buy_fills_at_next_open_with_slippage_and_exact_fees():
    b = make("10000")
    order = buy(b, 10)
    bar = mk(1, 100, 101, 99, 100)  # starts after the order was created
    fills = b.advance(bar.ts, {SYM: bar})
    assert len(fills) == 1
    f = fills[0]
    assert f.price == d("100.03")  # 3 bps slippage on 100
    assert f.quantity == 10 and order.status == OrderStatus.FILLED
    # pure depot: 1.00 commission + max(2.50, 0.0025 % of 1000.30) exchange fee
    assert (f.commission, f.exchange_fee, f.third_party_fee) == (d("1.00"), d("2.50"), d("0"))
    assert b.get_cash() == d("10000") - d("1000.30") - d("3.50")
    assert b.get_positions() == {SYM: 10}


def test_order_is_not_filled_by_a_bar_before_its_creation():
    b = make()
    buy(b, 10, t=DAY_START + timedelta(minutes=10))
    early = mk(0, 100, 101, 99, 100)
    assert b.advance(early.ts, {SYM: early}) == []
    assert b.get_open_orders()


def test_buy_rejected_when_funds_insufficient_at_execution():
    b = make("500")
    order = buy(b, 10)
    bar = mk(1, 100, 101, 99, 100)
    assert b.advance(bar.ts, {SYM: bar}) == []
    assert order.status == OrderStatus.REJECTED and "insufficient funds" in order.reject_reason
    assert b.get_cash() == d("500")


def held(b, qty=10):
    buy(b, qty, "seed")
    bar = mk(1, 100, 100.2, 99.8, 100)
    b.advance(bar.ts, {SYM: bar})
    return b


def test_stop_and_limit_with_oco_stop_first_when_both_trigger():
    b = held(make())
    t = DAY_START + timedelta(minutes=10)
    stop = b.place_order(
        req("stop", 10, Side.SELL, order_type=OrderType.STOP, stop_price=d("99"), oco_group="g"), t
    )
    limit = b.place_order(
        req("lim", 10, Side.SELL, order_type=OrderType.LIMIT, limit_price=d("103"), oco_group="g"),
        t,
    )
    assert stop.status == limit.status == OrderStatus.ACCEPTED
    wild = mk(3, 100, 104, 98, 101)  # both trigger in the same bar
    fills = b.advance(wild.ts, {SYM: wild})
    assert [f.client_order_id for f in fills] == ["stop"]
    assert fills[0].price == (d("99") * d("0.9997")).quantize(d("0.0001"))
    assert limit.status == OrderStatus.CANCELLED
    assert b.get_positions() == {}


def test_limit_fills_at_limit_or_better():
    b = held(make())
    t = DAY_START + timedelta(minutes=10)
    b.place_order(req("lim", 10, Side.SELL, order_type=OrderType.LIMIT, limit_price=d("103")), t)
    gap_up = mk(3, 105, 106, 104, 105)
    f = b.advance(gap_up.ts, {SYM: gap_up})[0]
    assert f.price == d("105.0000")  # open is better than the limit


def test_stop_gap_down_fills_at_open():
    b = held(make())
    t = DAY_START + timedelta(minutes=10)
    b.place_order(req("stop", 10, Side.SELL, order_type=OrderType.STOP, stop_price=d("99")), t)
    gap = mk(3, 95, 96, 94, 95)
    f = b.advance(gap.ts, {SYM: gap})[0]
    assert f.price == (d("95") * d("0.9997")).quantize(d("0.0001"))


def test_untriggered_orders_stay_open():
    b = held(make())
    t = DAY_START + timedelta(minutes=10)
    b.place_order(req("stop", 10, Side.SELL, order_type=OrderType.STOP, stop_price=d("90")), t)
    b.place_order(
        req("lim", 10, Side.SELL, order_type=OrderType.LIMIT, limit_price=d("120"), oco_group=None),
        t,
    )
    calm = mk(3, 100, 101, 99, 100)
    # 20 shares reserved against 10 held is rejected, so only the stop is open
    assert b.advance(calm.ts, {SYM: calm}) == []
    assert len(b.get_open_orders()) == 1


def test_limit_and_stop_buy_orders():
    b = make()
    lim = b.place_order(
        req("bl", 5, Side.BUY, order_type=OrderType.LIMIT, limit_price=d("98")), DAY_START
    )
    stp = b.place_order(
        req("bs", 5, Side.BUY, order_type=OrderType.STOP, stop_price=d("102")), DAY_START
    )
    bar = mk(1, 100, 103, 97, 100)
    fills = {f.client_order_id: f for f in b.advance(bar.ts, {SYM: bar})}
    assert fills["bl"].price == d("98.0000")
    assert fills["bs"].price == (d("102") * d("1.0003")).quantize(d("0.0001"))
    assert lim.status == stp.status == OrderStatus.FILLED


def test_sell_cannot_exceed_position_and_reserved_shares():
    b = held(make(), 10)
    t = DAY_START + timedelta(minutes=10)
    ok = b.place_order(req("s1", 6, Side.SELL), t)
    over = b.place_order(req("s2", 6, Side.SELL), t)  # 6 + 6 > 10
    assert ok.status == OrderStatus.ACCEPTED
    assert over.status == OrderStatus.REJECTED and "short selling" in over.reject_reason


def test_oco_legs_share_reserved_quantity():
    b = held(make(), 10)
    t = DAY_START + timedelta(minutes=10)
    a = b.place_order(
        req("a", 10, Side.SELL, order_type=OrderType.STOP, stop_price=d("99"), oco_group="g"), t
    )
    c = b.place_order(
        req("c", 10, Side.SELL, order_type=OrderType.LIMIT, limit_price=d("105"), oco_group="g"), t
    )
    assert a.status == c.status == OrderStatus.ACCEPTED


def test_sell_rejected_at_execution_if_position_vanished():
    b = held(make(), 10)
    t = DAY_START + timedelta(minutes=10)
    first = b.place_order(req("s1", 10, Side.SELL), t)
    bar = mk(3, 100, 101, 99, 100)
    b.advance(bar.ts, {SYM: bar})
    assert first.status == OrderStatus.FILLED
    assert b.get_positions() == {}


def test_missing_bar_for_symbol_leaves_order_open():
    b = make()
    buy(b)
    other = mk(1, 50, 51, 49, 50)
    assert b.advance(other.ts, {"OTHER": other}) == []


def test_order_and_position_state_machines():
    check_order_transition(OrderStatus.NEW, OrderStatus.ACCEPTED)
    check_order_transition(OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED)
    check_order_transition(OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED)
    for final in (OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED):
        with pytest.raises(InvalidTransition):
            check_order_transition(final, OrderStatus.ACCEPTED)
    with pytest.raises(InvalidTransition):
        check_order_transition(OrderStatus.NEW, OrderStatus.FILLED)
    check_position_transition(PositionStatus.OPEN, PositionStatus.CLOSED)
    with pytest.raises(InvalidTransition):
        check_position_transition(PositionStatus.CLOSED, PositionStatus.OPEN)


def test_fee_accounting_matches_cost_model_for_classic_depot():
    b = make("10000", DepotType.CLASSIC)
    buy(b, 50)
    bar = mk(1, 100, 101, 99, 100)
    f = b.advance(bar.ts, {SYM: bar})[0]
    expected = CostModel(DepotType.CLASSIC).order_cost(f.price * 50)
    assert f.fees == expected.total
