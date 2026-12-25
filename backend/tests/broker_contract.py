"""Contract tests every Broker implementation must pass (simulator now, comdirect mock later)."""

from __future__ import annotations

from decimal import Decimal

from helpers import DAY_START

from trading_platform.domain import OrderRequest, OrderStatus, OrderType, Side


def req(cid="c1", qty=10, side=Side.BUY, **kw) -> OrderRequest:
    return OrderRequest(client_order_id=cid, symbol="SAP.DE", side=side, quantity=qty, **kw)


def contract_market_buy_is_accepted(broker):
    order = broker.place_order(req(), DAY_START)
    assert order.status == OrderStatus.ACCEPTED
    assert broker.get_order(order.order_id) is order
    assert order in broker.get_open_orders()


def contract_duplicate_client_id_is_idempotent(broker):
    a = broker.place_order(req("dup"), DAY_START)
    b = broker.place_order(req("dup"), DAY_START)
    assert a.order_id == b.order_id
    assert len(broker.get_open_orders()) == 1


def contract_invalid_orders_are_rejected_not_raised(broker):
    zero = broker.place_order(req("z", qty=0), DAY_START)
    assert zero.status == OrderStatus.REJECTED and zero.reject_reason
    sell = broker.place_order(req("s", side=Side.SELL), DAY_START)
    assert sell.status == OrderStatus.REJECTED  # no position, no short selling
    limit = broker.place_order(req("l", order_type=OrderType.LIMIT), DAY_START)
    assert limit.status == OrderStatus.REJECTED


def contract_cancel(broker):
    order = broker.place_order(req("x"), DAY_START)
    assert broker.cancel_order(order.order_id) is True
    assert broker.get_order(order.order_id).status == OrderStatus.CANCELLED
    assert broker.cancel_order(order.order_id) is False
    assert broker.cancel_order("does-not-exist") is False
    assert broker.get_open_orders() == []


def contract_initial_state(broker, cash: Decimal):
    assert broker.get_cash() == cash
    assert broker.get_positions() == {}


CONTRACT_TESTS = [
    contract_market_buy_is_accepted,
    contract_duplicate_client_id_is_idempotent,
    contract_invalid_orders_are_rejected_not_raised,
    contract_cancel,
]
