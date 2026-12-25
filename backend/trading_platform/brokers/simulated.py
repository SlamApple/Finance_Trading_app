"""Deterministic simulated broker used in TEST mode, backtests and paper trading.

Realism rules (all conservative):
* Market orders fill at the open of the next bar, worsened by the assumed slippage.
* Stop sell orders fill at min(open, stop) minus slippage (gaps fill at the open).
* Limit sell orders fill at max(open, limit), no slippage.
* If a stop and a limit of the same bar both trigger, the stop is assumed to hit first.
* Fees come from the exact comdirect cost model. No leverage, no short selling.
Orders always fill completely (partial fills are not simulated).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal

from trading_platform.brokers.base import Broker
from trading_platform.costs import CostModel
from trading_platform.domain import (
    Bar,
    Fill,
    Order,
    OrderRequest,
    OrderStatus,
    OrderType,
    Side,
)
from trading_platform.money import eur

BPS = Decimal(10000)


class SimulatedBroker(Broker):
    name = "simulated"

    def __init__(self, cost_model: CostModel, cash: Decimal) -> None:
        if cash < 0:
            raise ValueError("cash must not be negative")
        self.cost = cost_model
        self._cash = cash
        self._positions: dict[str, int] = {}
        self._orders: dict[str, Order] = {}
        self._by_client_id: dict[str, str] = {}
        self._counter = 0

    # --- interface ----------------------------------------------------------------
    def place_order(self, request: OrderRequest, now: datetime) -> Order:
        existing = self._by_client_id.get(request.client_order_id)
        if existing:
            return self._orders[existing]
        self._counter += 1
        order = Order(request=request, order_id=f"SIM-{self._counter:06d}", created_at=now)
        self._orders[order.order_id] = order
        self._by_client_id[request.client_order_id] = order.order_id
        problem = self._validate(request)
        if problem:
            order.reject_reason = problem
            order.to(OrderStatus.REJECTED)
        else:
            order.to(OrderStatus.ACCEPTED)
        return order

    def cancel_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.status not in (OrderStatus.NEW, OrderStatus.ACCEPTED):
            return False
        order.to(OrderStatus.CANCELLED)
        return True

    def get_order(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    def get_open_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.status == OrderStatus.ACCEPTED]

    def get_positions(self) -> dict[str, int]:
        return {s: q for s, q in self._positions.items() if q != 0}

    def get_cash(self) -> Decimal:
        return self._cash

    def advance(self, now: datetime, bars: Mapping[str, Bar]) -> list[Fill]:
        fills: list[Fill] = []
        rank = {OrderType.STOP: 0, OrderType.MARKET: 1, OrderType.LIMIT: 2}
        pending = sorted(
            self.get_open_orders(), key=lambda o: (rank[o.request.order_type], o.order_id)
        )
        for order in pending:
            if order.status != OrderStatus.ACCEPTED:
                continue  # cancelled by an OCO sibling earlier in this loop
            bar = bars.get(order.request.symbol)
            if bar is None or (order.created_at is not None and order.created_at > bar.ts):
                continue
            price = self._trigger_price(order.request, bar)
            if price is None:
                continue
            fill = self._execute(order, price, bar)
            if fill is not None:
                fills.append(fill)
        return fills

    # --- internals ----------------------------------------------------------------
    def _reserved_sell_quantity(self, symbol: str) -> int:
        groups: dict[str, int] = {}
        total = 0
        for o in self.get_open_orders():
            r = o.request
            if r.symbol != symbol or r.side != Side.SELL:
                continue
            if r.oco_group:
                groups[r.oco_group] = max(groups.get(r.oco_group, 0), r.quantity)
            else:
                total += r.quantity
        return total + sum(groups.values())

    def _validate(self, r: OrderRequest) -> str:
        if r.quantity <= 0:
            return "quantity must be positive"
        if r.order_type == OrderType.LIMIT and (r.limit_price is None or r.limit_price <= 0):
            return "limit order needs a positive limit price"
        if r.order_type == OrderType.STOP and (r.stop_price is None or r.stop_price <= 0):
            return "stop order needs a positive stop price"
        if r.side == Side.SELL:
            held = self._positions.get(r.symbol, 0)
            reserved = self._reserved_sell_quantity(r.symbol)
            # the order just created is not yet ACCEPTED, so it is not part of `reserved`
            if r.oco_group:
                same = max(
                    (
                        o.request.quantity
                        for o in self.get_open_orders()
                        if o.request.oco_group == r.oco_group and o.request.symbol == r.symbol
                    ),
                    default=0,
                )
                reserved -= same
                needed = max(r.quantity, same)
            else:
                needed = r.quantity
            if reserved + needed > held:
                return "short selling is not allowed (insufficient position)"
        return ""

    def _slip(self, r: OrderRequest) -> Decimal:
        return self.cost.schedule.slippage_bps[r.liquidity] / BPS

    def _trigger_price(self, r: OrderRequest, bar: Bar) -> Decimal | None:
        slip = self._slip(r)
        if r.order_type == OrderType.MARKET:
            return bar.open * (1 + slip) if r.side == Side.BUY else bar.open * (1 - slip)
        if r.order_type == OrderType.STOP:
            assert r.stop_price is not None
            if r.side == Side.SELL and bar.low <= r.stop_price:
                return min(bar.open, r.stop_price) * (1 - slip)
            if r.side == Side.BUY and bar.high >= r.stop_price:
                return max(bar.open, r.stop_price) * (1 + slip)
            return None
        assert r.limit_price is not None
        if r.side == Side.SELL and bar.high >= r.limit_price:
            return max(bar.open, r.limit_price)
        if r.side == Side.BUY and bar.low <= r.limit_price:
            return min(bar.open, r.limit_price)
        return None

    def _execute(self, order: Order, raw_price: Decimal, bar: Bar) -> Fill | None:
        r = order.request
        price = raw_price.quantize(Decimal("0.0001"))
        volume = eur(price * r.quantity)
        cost = self.cost.order_cost(volume)
        if r.side == Side.BUY:
            total = volume + cost.total
            if total > self._cash:
                order.reject_reason = "insufficient funds at execution"
                order.to(OrderStatus.REJECTED)
                return None
            self._cash -= total
            self._positions[r.symbol] = self._positions.get(r.symbol, 0) + r.quantity
        else:
            if self._positions.get(r.symbol, 0) < r.quantity:
                order.reject_reason = "insufficient position at execution"
                order.to(OrderStatus.REJECTED)
                return None
            self._cash += volume - cost.total
            self._positions[r.symbol] -= r.quantity
        order.filled_quantity = r.quantity
        order.to(OrderStatus.FILLED)
        if r.oco_group:
            for sibling in self.get_open_orders():
                if sibling.request.oco_group == r.oco_group and sibling is not order:
                    sibling.to(OrderStatus.CANCELLED)
        return Fill(
            order_id=order.order_id,
            client_order_id=r.client_order_id,
            symbol=r.symbol,
            side=r.side,
            quantity=r.quantity,
            price=price,
            commission=cost.commission,
            exchange_fee=cost.exchange_fee,
            third_party_fee=cost.third_party_fee,
            ts=bar.ts,
        )
