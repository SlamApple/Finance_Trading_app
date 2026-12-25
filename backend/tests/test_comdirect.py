from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

import httpx
import pytest
from broker_contract import CONTRACT_TESTS, req
from helpers import DAY_START

from trading_platform.brokers import SimulatedBroker
from trading_platform.brokers.base import BrokerError
from trading_platform.brokers.comdirect import (
    AuthenticationError,
    BrokerUnavailable,
    ComdirectBroker,
    ComdirectClient,
    Credentials,
    TanChallenge,
    _parse_ts,
)
from trading_platform.costs import CostModel
from trading_platform.domain import (
    DataSource,
    DepotType,
    Instrument,
    Mode,
    OrderStatus,
    OrderType,
    Side,
)
from trading_platform.engine import ModeError, active_blockers, ensure_mode_allowed

d = Decimal
SAP = Instrument("SAP.DE", "DE0007164600", "SAP SE")
CREDS = Credentials("client-id", "client-secret", "12345678", "9876")
BASE = "https://api.comdirect.de"


class FakeComdirect:
    """A tiny stand-in for the comdirect API (just enough state to exercise the adapter)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.token_requests: list[dict[str, str]] = []
        self.orders: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.positions: list[dict] = []
        self.cash = "2000.00"
        self.tan_type = "TAN_FREE"
        self.password_ok = True
        self.order_status = 201
        self.validation_status = 200
        self.venues = [
            {"name": "Xetra", "venueId": "V-XETRA"},
            {"name": "gettex", "venueId": "V-GETTEX"},
        ]
        self.session_tan_patched = False
        self._n = 0

    # helper for tests: mark an order (or one OCO leg) as executed
    def execute(self, order_id: str, price: str, qty: int, leg: str | None = None) -> None:
        o = self.orders[order_id]
        execution = [
            {
                "executedQuantity": {"value": str(qty), "unit": "XXX"},
                "executionPrice": {"value": price, "unit": "EUR"},
                "executionTimestamp": "2026-03-03T09:41:00,000000+00",
            }
        ]
        if leg:
            for sub in o["subOrders"]:
                if sub["orderType"] == leg:
                    sub.update(orderStatus="EXECUTED", executions=execution)
                else:
                    sub["orderStatus"] = "CANCELLED_SYSTEM"
            o["orderStatus"] = "EXECUTED"
        else:
            o.update(orderStatus="EXECUTED", executions=execution)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if path == "/oauth/token":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            self.token_requests.append(form)
            grant = form["grant_type"]
            if grant == "password" and not self.password_ok:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={"access_token": f"tok-{grant}", "refresh_token": "ref-1", "expires_in": 600},
            )
        if request.headers.get("authorization") not in (
            f"Bearer tok-{g}" for g in ("password", "cd_secondary", "refresh_token")
        ):
            if not (request.headers.get("authorization") or "").startswith("Bearer tok-"):
                return httpx.Response(401, json={"code": "unauthorized"})
        if path.endswith("/v1/sessions") and method == "GET":
            return httpx.Response(200, json=[{"identifier": "sess-1"}])
        if path.endswith("/validate"):
            info = {"id": "ch-1", "typ": "P_TAN_PUSH", "availableTypes": ["P_TAN_PUSH", "P_TAN"]}
            return httpx.Response(
                201, json={}, headers={"x-once-authentication-info": json.dumps(info)}
            )
        if path.endswith("/v1/sessions/sess-1") and method == "PATCH":
            assert json.loads(request.headers["x-once-authentication-info"]) == {"id": "ch-1"}
            self.session_tan_patched = True
            return httpx.Response(200, json={})
        if path.endswith("/v3/depots") and method == "GET":
            return httpx.Response(
                200, json={"values": [{"depotId": "D-1", "defaultSettlementAccountId": "ACC-1"}]}
            )
        if path.endswith("/accounts/balances"):
            return httpx.Response(
                200,
                json={
                    "values": [
                        {
                            "accountId": "OTHER",
                            "availableCashAmountEUR": {"value": "1.00", "unit": "EUR"},
                        },
                        {
                            "accountId": "ACC-1",
                            "availableCashAmountEUR": {"value": self.cash, "unit": "EUR"},
                        },
                    ]
                },
            )
        if path.endswith("/orders/dimensions"):
            return httpx.Response(200, json={"values": [{"venues": self.venues}]})
        if path.endswith("/positions"):
            return httpx.Response(200, json={"values": self.positions})
        if path == "/api/brokerage/v3/orders/validation" or path.endswith("/validation"):
            if self.validation_status != 200:
                return httpx.Response(self.validation_status, json={"code": "boom"})
            info = {"id": "ch-2", "typ": self.tan_type}
            return httpx.Response(
                200, json={}, headers={"x-once-authentication-info": json.dumps(info)}
            )
        if path == "/api/brokerage/v3/orders" and method == "POST":
            if self.order_status >= 400:
                return httpx.Response(self.order_status, json={"code": "TAN.REJECTED"})
            assert request.headers["x-once-authentication"] == "TAN_FREE"
            self._n += 1
            oid = f"R{self._n}"
            body = json.loads(request.content)
            body.update(orderId=oid, orderStatus="OPEN")
            for sub in body.get("subOrders", []):
                sub["orderStatus"] = "OPEN"
            self.orders[oid] = body
            return httpx.Response(201, json={"orderId": oid})
        if "/v3/orders/" in path and method == "GET":
            return httpx.Response(200, json=self.orders[path.rsplit("/", 1)[1]])
        if "/v3/orders/" in path and method == "DELETE":
            oid = path.rsplit("/", 1)[1]
            self.deleted.append(oid)
            self.orders[oid]["orderStatus"] = "CANCELLED_USER"
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"code": "not found"})


def make(fake: FakeComdirect | None = None, *, dry_run=True, tan=None, authenticate=True):
    fake = fake or FakeComdirect()
    seen: list[TanChallenge] = []

    def handler(ch: TanChallenge):
        seen.append(ch)
        return tan

    client = ComdirectClient(CREDS, handler, http=httpx.Client(transport=httpx.MockTransport(fake)))
    if authenticate:
        client.authenticate()
    broker = ComdirectBroker(client, {SAP.symbol: SAP}, CostModel(DepotType.PURE), dry_run=dry_run)
    return broker, fake, client, seen


# --- authentication -----------------------------------------------------------------------------
def test_authentication_flow_uses_tan_handler_and_secondary_token():
    _, fake, client, seen = make(tan="123456")
    assert client.authenticated and fake.session_tan_patched
    assert [s.tan_type for s in seen] == ["P_TAN_PUSH"] and seen[0].available_types == (
        "P_TAN_PUSH",
        "P_TAN",
    )
    assert [t["grant_type"] for t in fake.token_requests] == ["password", "cd_secondary"]
    assert fake.token_requests[1]["token"] == "tok-password"
    patch = next(r for r in fake.requests if r.method == "PATCH")
    assert patch.headers["x-once-authentication"] == "123456"
    info = json.loads(patch.headers["x-http-request-info"])["clientRequestId"]
    assert len(info["sessionId"]) == 32 and len(info["requestId"]) == 9


def test_push_tan_sends_no_tan_value():
    _, fake, _, _ = make(tan=None)
    patch = next(r for r in fake.requests if r.method == "PATCH")
    assert "x-once-authentication" not in patch.headers


def test_wrong_credentials_fail_once_without_retry_and_without_leaking_secrets():
    fake = FakeComdirect()
    fake.password_ok = False
    with pytest.raises(AuthenticationError) as exc:
        make(fake)
    assert (
        len(fake.token_requests) == 1
    )  # never retried: three wrong attempts would block the account
    assert "9876" not in str(exc.value) and "client-secret" not in str(exc.value)
    assert "client-secret" not in repr(CREDS) and "9876" not in repr(CREDS)


def test_requests_before_authentication_are_refused_and_http_is_rejected():
    broker, fake, _, _ = make(authenticate=False)
    with pytest.raises(AuthenticationError):
        broker.get_cash()
    assert fake.requests == []
    with pytest.raises(ValueError):
        ComdirectClient(CREDS, lambda c: None, base_url="http://api.comdirect.de")


def test_expired_token_is_refreshed_and_a_dead_refresh_needs_a_human():
    broker, fake, client, _ = make()
    client._expires_at = 0.0
    assert broker.get_cash() == d("2000.00")
    assert fake.token_requests[-1]["grant_type"] == "refresh_token"
    client._expires_at = 0.0
    client._refresh = None
    with pytest.raises(AuthenticationError):
        broker.get_cash()


def test_401_on_a_request_is_reported_as_authentication_error():
    broker, fake, client, _ = make()
    client._access = "bogus"
    with pytest.raises(AuthenticationError):
        broker.get_cash()


# --- read-only data ---------------------------------------------------------------------------------
def test_cash_uses_the_settlement_account_and_positions_map_isin_to_symbol():
    broker, fake, _, _ = make()
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "6", "unit": "XXX"}},
        {
            "instrument": {"isin": "XX0000000000"},
            "quantity": {"value": "3", "unit": "XXX"},
        },  # not ours
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "0", "unit": "XXX"}},
    ]
    assert broker.get_cash() == d("2000.00")
    assert broker.get_positions() == {"SAP.DE": 6}


# --- dry run ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("contract", CONTRACT_TESTS, ids=lambda f: f.__name__)
def test_dry_run_broker_satisfies_the_broker_contract(contract):
    broker, _, _, _ = make(dry_run=True)
    contract(broker)


def test_dry_run_never_sends_order_validation_or_cancel_requests():
    broker, fake, _, _ = make(dry_run=True)
    order = broker.place_order(req("a"), DAY_START)
    broker.cancel_order(order.order_id)
    assert broker.advance(DAY_START, {}) == []
    sent = {(r.method, r.url.path) for r in fake.requests}
    assert not any(
        p.startswith("/api/brokerage/v3/orders") and m in ("POST", "DELETE") for m, p in sent
    )
    assert order.order_id.startswith("DRY-") and broker.dry_run is True


def test_dry_run_still_refuses_to_sell_what_is_not_held():
    broker, _, _, _ = make(dry_run=True)
    assert broker.place_order(req("s", side=Side.SELL), DAY_START).status == OrderStatus.REJECTED


# --- live orders (against the mock) --------------------------------------------------------------------
def test_market_buy_is_sent_with_isin_venue_quantity_and_tan_free_headers_and_fills_once():
    broker, fake, _, _ = make(dry_run=False)
    order = broker.place_order(req("m1", qty=6), DAY_START)
    assert order.status == OrderStatus.ACCEPTED and order.order_id.startswith("CD-")
    body = fake.orders["R1"]
    assert (
        body["instrumentId"] == SAP.isin
        and body["venueId"] == "V-XETRA"
        and body["depotId"] == "D-1"
    )
    assert (
        body["orderType"] == "MARKET"
        and body["side"] == "BUY"
        and body["quantity"] == {"value": "6", "unit": "XXX"}
    )
    assert broker.advance(DAY_START, {}) == []  # still open
    fake.execute("R1", "100.50", 6)
    ts = datetime.fromisoformat("2026-03-03T10:00:00+01:00")
    (fill,) = broker.advance(ts, {})
    assert fill.quantity == 6 and fill.price == d("100.5000") and fill.client_order_id == "m1"
    cost = CostModel(DepotType.PURE).order_cost(d("603.00"))
    assert fill.fees == cost.total and fill.ts.isoformat() == "2026-03-03T09:41:00+00:00"
    assert order.status == OrderStatus.FILLED and broker.get_open_orders() == []
    assert broker.advance(ts, {}) == []  # no duplicate fill


def test_duplicate_client_id_does_not_send_a_second_order():
    broker, fake, _, _ = make(dry_run=False)
    a = broker.place_order(req("dup"), DAY_START)
    b = broker.place_order(req("dup"), DAY_START)
    assert a is b and len(fake.orders) == 1


def test_venue_hint_selects_gettex_for_the_pure_depot():
    fake = FakeComdirect()
    client = ComdirectClient(
        CREDS, lambda c: None, http=httpx.Client(transport=httpx.MockTransport(fake))
    )
    client.authenticate()
    broker = ComdirectBroker(
        client, {SAP.symbol: SAP}, CostModel(DepotType.PURE), dry_run=False, venue_hint="gettex"
    )
    broker.place_order(req("g"), DAY_START)
    assert fake.orders["R1"]["venueId"] == "V-GETTEX"


def test_missing_venue_rejects_the_order():
    broker, fake, _, _ = make(dry_run=False)
    fake.venues = [{"name": "Tradegate", "venueId": "V-T"}]
    order = broker.place_order(req("v"), DAY_START)
    assert order.status == OrderStatus.REJECTED and "venue" in order.reject_reason


def test_order_needing_a_tan_is_refused_not_guessed():
    broker, fake, _, _ = make(dry_run=False)
    fake.tan_type = "P_TAN_PUSH"
    order = broker.place_order(req("t"), DAY_START)
    assert order.status == OrderStatus.REJECTED and "TAN" in order.reject_reason
    assert fake.orders == {}


def test_business_rejection_is_a_rejected_order_but_a_server_error_propagates():
    broker, fake, _, _ = make(dry_run=False)
    fake.order_status = 422
    assert broker.place_order(req("r"), DAY_START).status == OrderStatus.REJECTED
    fake.order_status = 503
    with pytest.raises(BrokerUnavailable):
        broker.place_order(req("u"), DAY_START)


def test_live_short_selling_is_refused_and_selling_a_held_position_works():
    broker, fake, _, _ = make(dry_run=False)
    assert broker.place_order(req("s1", side=Side.SELL), DAY_START).status == OrderStatus.REJECTED
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "10", "unit": "XXX"}}
    ]
    ok = broker.place_order(req("s2", qty=10, side=Side.SELL), DAY_START)
    assert ok.status == OrderStatus.ACCEPTED
    over = broker.place_order(req("s3", qty=1, side=Side.SELL), DAY_START)
    assert over.status == OrderStatus.REJECTED


def oco_pair(broker, qty=10):
    stop = req(
        "stop",
        qty=qty,
        side=Side.SELL,
        order_type=OrderType.STOP,
        stop_price=d("96"),
        oco_group="g1",
    )
    limit = req(
        "lim",
        qty=qty,
        side=Side.SELL,
        order_type=OrderType.LIMIT,
        limit_price=d("110"),
        oco_group="g1",
    )
    return broker.place_order(stop, DAY_START), broker.place_order(limit, DAY_START)


def test_oco_legs_become_one_comdirect_order_and_the_executed_leg_fills():
    broker, fake, _, _ = make(dry_run=False)
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "10", "unit": "XXX"}}
    ]
    stop, limit = oco_pair(broker)
    assert len(fake.orders) == 1  # sent once both legs were known
    body = fake.orders["R1"]
    assert body["orderType"] == "ONE_CANCELS_OTHER" and body["side"] == "SELL"
    kinds = {s["orderType"]: s for s in body["subOrders"]}
    assert (
        kinds["LIMIT"]["limit"]["value"] == "110"
        and kinds["STOP_MARKET"]["triggerLimit"]["value"] == "96"
    )
    fake.execute("R1", "95.80", 10, leg="STOP_MARKET")
    (fill,) = broker.advance(DAY_START, {})
    assert fill.client_order_id == "stop" and fill.side == Side.SELL and fill.price == d("95.8000")
    assert stop.status == OrderStatus.FILLED and limit.status == OrderStatus.CANCELLED


def test_cancelling_one_oco_leg_cancels_the_whole_remote_order():
    broker, fake, _, _ = make(dry_run=False)
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "10", "unit": "XXX"}}
    ]
    stop, limit = oco_pair(broker)
    assert broker.cancel_order(stop.order_id) is True
    assert fake.deleted == ["R1"] and stop.status == limit.status == OrderStatus.CANCELLED
    assert broker.cancel_order(stop.order_id) is False


def test_a_single_unpaired_oco_leg_is_held_back_and_can_be_cancelled_locally():
    broker, fake, _, _ = make(dry_run=False)
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "10", "unit": "XXX"}}
    ]
    stop = broker.place_order(
        req(
            "stop",
            qty=10,
            side=Side.SELL,
            order_type=OrderType.STOP,
            stop_price=d("96"),
            oco_group="g",
        ),
        DAY_START,
    )
    assert stop.status == OrderStatus.ACCEPTED and fake.orders == {}
    assert broker.cancel_order(stop.order_id) is True and fake.deleted == []


def test_inconsistent_oco_legs_are_rejected():
    broker, fake, _, _ = make(dry_run=False)
    fake.positions = [
        {"instrument": {"isin": SAP.isin}, "quantity": {"value": "10", "unit": "XXX"}}
    ]
    a = broker.place_order(
        req(
            "a",
            qty=10,
            side=Side.SELL,
            order_type=OrderType.STOP,
            stop_price=d("96"),
            oco_group="g",
        ),
        DAY_START,
    )
    b = broker.place_order(
        req(
            "b",
            qty=5,
            side=Side.SELL,
            order_type=OrderType.LIMIT,
            limit_price=d("110"),
            oco_group="g",
        ),
        DAY_START,
    )
    assert (
        a.status == OrderStatus.REJECTED and b.status == OrderStatus.REJECTED and fake.orders == {}
    )


def test_remote_cancellation_is_picked_up_and_partial_quantity_mismatch_is_an_error():
    broker, fake, _, _ = make(dry_run=False)
    order = broker.place_order(req("c", qty=6), DAY_START)
    fake.orders["R1"]["orderStatus"] = "CANCELLED_SYSTEM"
    broker.advance(DAY_START, {})
    assert order.status == OrderStatus.CANCELLED
    other = broker.place_order(req("e", qty=6), DAY_START)
    fake.execute("R2", "100", 4)
    with pytest.raises(BrokerError):
        broker.advance(DAY_START, {})
    assert other.status == OrderStatus.ACCEPTED


def test_timestamp_parsing_falls_back_on_garbage():
    fallback = datetime.fromisoformat("2026-03-03T10:00:00+01:00")
    assert (
        _parse_ts("2026-03-03T09:41:00,123456+00", fallback).isoformat()
        == "2026-03-03T09:41:00.123456+00:00"
    )
    assert _parse_ts("nonsense", fallback) == fallback


# --- ACTIVE mode guard ---------------------------------------------------------------------------------------
def test_a_dry_run_broker_does_not_unlock_active_mode():
    broker, _, _, _ = make(dry_run=True)
    reasons = active_blockers(
        data_source=DataSource.REALTIME, gate_passed=True, approved=True, broker=broker
    )
    assert reasons == ["broker is in dry-run mode (no real orders are sent)"]
    with pytest.raises(ModeError):
        ensure_mode_allowed(
            Mode.ACTIVE,
            data_source=DataSource.REALTIME,
            gate_passed=True,
            approved=True,
            broker=broker,
        )


def test_a_live_comdirect_broker_unlocks_active_only_with_every_other_safeguard():
    broker, _, _, _ = make(dry_run=False)
    assert (
        active_blockers(
            data_source=DataSource.REALTIME, gate_passed=True, approved=True, broker=broker
        )
        == []
    )
    assert (
        len(
            active_blockers(
                data_source=DataSource.DELAYED, gate_passed=False, approved=False, broker=broker
            )
        )
        == 3
    )
    assert isinstance(broker, ComdirectBroker) and not isinstance(broker, SimulatedBroker)
