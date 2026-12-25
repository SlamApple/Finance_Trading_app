"""comdirect REST API adapter (ACTIVE mode broker).

STATUS: implemented against the public comdirect REST API documentation (Swagger file and the
OAuth2 + session-TAN flow) and tested ONLY against a mock server. It has never talked to the real
API. Before any real order: run it supervised, with `dry_run=True` first, and compare every
request against the current official documentation.

Safety rules built in:
* `dry_run=True` is the default: no order, validation or cancellation request is ever sent.
* Authentication is explicit and is never retried automatically (three wrong TANs block the
  account). When a token cannot be refreshed a human has to authenticate again.
* The first TAN needs a human (photoTAN or pushTAN approval). A session TAN then covers the
  following orders; if a TAN would be needed for an order, the order is refused, never guessed.
* HTTPS only, explicit timeouts, certificate validation on, credentials never logged.
* Fills are reported once an order is completely executed. Fees are computed from the fee
  schedule (the API does not return them per execution); reconcile with the official statement.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from trading_platform.brokers.base import Broker, BrokerError
from trading_platform.costs import CostModel
from trading_platform.domain import (
    Bar,
    Fill,
    Instrument,
    Order,
    OrderRequest,
    OrderStatus,
    OrderType,
    Side,
)
from trading_platform.money import ZERO, eur

log = logging.getLogger(__name__)

BASE_URL = "https://api.comdirect.de"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
TOKEN_SAFETY_SECONDS = 30
FINAL_REMOTE = {"EXECUTED", "SETTLED"}
CANCELLED_REMOTE = {"CANCELLED_USER", "CANCELLED_SYSTEM", "CANCELLED_TRADE", "EXPIRED"}


class AuthenticationError(BrokerError):
    """Login or token refresh failed. Never retried automatically."""


class BrokerUnavailable(BrokerError):
    """comdirect answered with a server error: whether an order was accepted is unknown."""


@dataclass(frozen=True)
class Credentials:
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    username: str = field(repr=False)  # comdirect "Zugangsnummer"
    password: str = field(repr=False)  # PIN


@dataclass(frozen=True)
class TanChallenge:
    challenge_id: str
    tan_type: str  # e.g. P_TAN_PUSH, P_TAN, M_TAN
    available_types: tuple[str, ...] = ()


# Returns the TAN typed by the user (photoTAN/mTAN) or None once a pushTAN was approved in the app.
TanHandler = Callable[[TanChallenge], str | None]


class ComdirectClient:
    def __init__(
        self,
        credentials: Credentials,
        tan_handler: TanHandler,
        *,
        base_url: str = BASE_URL,
        http: httpx.Client | None = None,
    ) -> None:
        if not base_url.startswith("https://"):
            raise ValueError("comdirect API access requires https")
        self._creds = credentials
        self._tan_handler = tan_handler
        self._base = base_url.rstrip("/")
        self._http = http or httpx.Client(timeout=TIMEOUT)
        self._session_id = secrets.token_hex(16)  # 32 characters, used in x-http-request-info
        self._request_no = int(time.time()) % 10**9
        self._access: str | None = None
        self._refresh: str | None = None
        self._expires_at = 0.0
        self.authenticated = False

    # --- authentication ---------------------------------------------------------------
    def authenticate(self) -> None:
        """OAuth2 password flow, session TAN activation, secondary token. Call once, supervised."""
        c = self._creds
        primary = self._token(
            {"grant_type": "password", "username": c.username, "password": c.password}
        )
        bearer = {"Authorization": f"Bearer {primary['access_token']}"}
        sessions = self._send("GET", "/api/session/clients/user/v1/sessions", headers=bearer)
        try:
            session_uuid = str(sessions.json()[0]["identifier"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AuthenticationError("unexpected session response") from exc
        body = {"identifier": session_uuid, "sessionTanActive": True, "activated2FA": True}
        path = f"/api/session/clients/user/v1/sessions/{session_uuid}"
        validated = self._send("POST", f"{path}/validate", json_body=body, headers=bearer)
        challenge = self._challenge(validated)
        tan = self._tan_handler(challenge)
        headers = {
            **bearer,
            "x-once-authentication-info": json.dumps({"id": challenge.challenge_id}),
        }
        if tan:
            headers["x-once-authentication"] = tan
        self._send("PATCH", path, json_body=body, headers=headers)
        secondary = self._token({"grant_type": "cd_secondary", "token": primary["access_token"]})
        self._store_tokens(secondary)
        self.authenticated = True
        log.info("comdirect session authenticated")

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        data = {
            "client_id": self._creds.client_id,
            "client_secret": self._creds.client_secret,
            **form,
        }
        try:
            resp = self._http.post(
                f"{self._base}/oauth/token", data=data, headers={"Accept": "application/json"}
            )
        except httpx.HTTPError as exc:
            raise AuthenticationError("token endpoint not reachable") from exc
        if resp.status_code != 200:
            raise AuthenticationError(f"token request refused (HTTP {resp.status_code})")
        try:
            payload: dict[str, Any] = resp.json()
            _ = payload["access_token"]
        except (ValueError, KeyError, TypeError) as exc:
            raise AuthenticationError("unexpected token response") from exc
        return payload

    def _store_tokens(self, payload: Mapping[str, Any]) -> None:
        self._access = str(payload["access_token"])
        self._refresh = str(payload["refresh_token"]) if payload.get("refresh_token") else None
        self._expires_at = (
            time.monotonic() + float(payload.get("expires_in", 600)) - TOKEN_SAFETY_SECONDS
        )

    def _ensure_token(self) -> str:
        if not self.authenticated or self._access is None:
            raise AuthenticationError(
                "not authenticated; authenticate() needs a human TAN approval"
            )
        if time.monotonic() >= self._expires_at:
            if self._refresh is None:
                raise AuthenticationError("session expired; authenticate again")
            self._store_tokens(
                self._token({"grant_type": "refresh_token", "refresh_token": self._refresh})
            )
        return self._access

    @staticmethod
    def _challenge(resp: httpx.Response) -> TanChallenge:
        raw = resp.headers.get("x-once-authentication-info")
        try:
            info = json.loads(raw or "")
            return TanChallenge(
                str(info["id"]), str(info["typ"]), tuple(info.get("availableTypes", ()))
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise BrokerError("missing or unreadable TAN challenge") from exc

    # --- requests ---------------------------------------------------------------------
    def _info_header(self) -> str:
        self._request_no += 1
        return json.dumps(
            {
                "clientRequestId": {
                    "sessionId": self._session_id,
                    "requestId": f"{self._request_no % 10**9:09d}",
                }
            }
        )

    def _send(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        merged = {
            "Accept": "application/json",
            "x-http-request-info": self._info_header(),
            **(headers or {}),
        }
        if json_body is not None:
            merged["Content-Type"] = "application/json"
        resp = self._http.request(
            method, f"{self._base}{path}", json=json_body, params=params, headers=merged
        )
        if resp.status_code >= 400:
            code = ""
            try:
                code = str(resp.json().get("code", ""))[:40]
            except (ValueError, AttributeError):
                pass
            if resp.status_code in (401, 403):
                raise AuthenticationError(f"not authorized (HTTP {resp.status_code})")
            if resp.status_code >= 500:
                raise BrokerUnavailable(f"comdirect server error (HTTP {resp.status_code})")
            raise BrokerError(f"comdirect request failed (HTTP {resp.status_code} {code})".strip())
        return resp

    def call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        bearer = {"Authorization": f"Bearer {self._ensure_token()}"}
        return self._send(
            method, path, json_body=json_body, params=params, headers={**bearer, **(headers or {})}
        )

    def tan_free_headers(self, validation_path: str, body: Any) -> dict[str, str]:
        """Validate an order action; only proceeds when the session TAN covers it."""
        resp = self.call("POST", validation_path, json_body=body)
        challenge = self._challenge(resp)
        if challenge.tan_type != "TAN_FREE":
            raise BrokerError("session TAN is not active: this order would need a TAN")
        return {
            "x-once-authentication-info": json.dumps({"id": challenge.challenge_id}),
            "x-once-authentication": "TAN_FREE",
        }


# --- broker ---------------------------------------------------------------------------------
@dataclass
class _Remote:
    remote_id: str
    legs: dict[str, Order]  # "plain" or "LIMIT"/"STOP_MARKET" for OCO legs


def _amount(value: Decimal | int, unit: str) -> dict[str, str]:
    return {"value": str(value), "unit": unit}


def _dec(raw: Any) -> Decimal:
    try:
        return Decimal(str(raw))
    except InvalidOperation as exc:
        raise BrokerError("unreadable number in broker response") from exc


class ComdirectBroker(Broker):
    name = "comdirect"

    def __init__(
        self,
        client: ComdirectClient,
        instruments: Mapping[str, Instrument],
        cost_model: CostModel,
        *,
        dry_run: bool = True,
        venue_hint: str = "XETRA",
        depot_id: str | None = None,
    ) -> None:
        self.client = client
        self.instruments = dict(instruments)
        self.cost = cost_model
        self.dry_run = dry_run
        self._venue_hint = venue_hint.upper()
        self._depot_id = depot_id
        self._settlement_account: str | None = None
        self._venues: dict[str, str] = {}
        self._orders: dict[str, Order] = {}
        self._by_client_id: dict[str, str] = {}
        self._remote: dict[str, _Remote] = {}  # remote id -> legs
        self._oco_waiting: dict[str, Order] = {}  # first leg held until its partner arrives
        self._counter = 0

    # --- lookups (read-only, also used in dry-run) ----------------------------------------
    def _depot(self) -> str:
        if self._depot_id is None:
            values = (
                self.client.call("GET", "/api/brokerage/clients/user/v3/depots")
                .json()
                .get("values", [])
            )
            if not values:
                raise BrokerError("no depot found")
            self._depot_id = str(values[0]["depotId"])
            self._settlement_account = (
                str(values[0].get("defaultSettlementAccountId") or "") or None
            )
        return self._depot_id

    def _venue(self, isin: str) -> str:
        if isin not in self._venues:
            resp = self.client.call(
                "GET", "/api/brokerage/v3/orders/dimensions", params={"instrumentId": isin}
            )
            for dim in resp.json().get("values", []):
                for venue in dim.get("venues", []):
                    if self._venue_hint in str(venue.get("name", "")).upper():
                        self._venues[isin] = str(venue["venueId"])
                        break
            if isin not in self._venues:
                raise BrokerError(f"venue {self._venue_hint} not available for {isin}")
        return self._venues[isin]

    def get_cash(self) -> Decimal:
        self._depot()
        values = (
            self.client.call("GET", "/api/banking/clients/user/v2/accounts/balances")
            .json()
            .get("values", [])
        )
        for v in values:
            if self._settlement_account is None or v.get("accountId") == self._settlement_account:
                return _dec(v["availableCashAmountEUR"]["value"])
        raise BrokerError("settlement account balance not found")

    def get_positions(self) -> dict[str, int]:
        depot = self._depot()
        values = (
            self.client.call("GET", f"/api/brokerage/v3/depots/{depot}/positions")
            .json()
            .get("values", [])
        )
        by_isin = {i.isin: s for s, i in self.instruments.items()}
        out: dict[str, int] = {}
        for v in values:
            symbol = by_isin.get(str(v.get("instrument", {}).get("isin", "")))
            qty = int(_dec(v["quantity"]["value"]))
            if symbol is not None and qty != 0:
                out[symbol] = qty
            elif symbol is None and qty != 0:
                log.warning("depot holds an instrument the platform does not trade")
        return out

    # --- orders -----------------------------------------------------------------------------
    def place_order(self, request: OrderRequest, now: datetime) -> Order:
        existing = self._by_client_id.get(request.client_order_id)
        if existing:
            return self._orders[existing]
        self._counter += 1
        prefix = "DRY" if self.dry_run else "CD"
        order = Order(request=request, order_id=f"{prefix}-{self._counter:06d}", created_at=now)
        self._orders[order.order_id] = order
        self._by_client_id[request.client_order_id] = order.order_id
        problem = self._validate(request)
        if problem:
            return self._reject(order, problem)
        order.to(OrderStatus.ACCEPTED)
        if self.dry_run:
            return order
        try:
            if request.oco_group:
                self._place_oco_leg(order)
            else:
                self._submit(order, self._plain_body(request), [("plain", order)])
        except (AuthenticationError, BrokerUnavailable):
            raise  # outcome unknown: let the engine's recovery reconcile with the broker
        except BrokerError as exc:
            return self._reject(order, str(exc))
        return order

    @staticmethod
    def _reject(order: Order, reason: str) -> Order:
        order.reject_reason = reason
        order.to(OrderStatus.REJECTED)
        return order

    def _validate(self, r: OrderRequest) -> str:
        if r.symbol not in self.instruments:
            return "instrument is not in the trading universe"
        if r.quantity <= 0:
            return "quantity must be positive"
        if r.order_type == OrderType.LIMIT and (r.limit_price is None or r.limit_price <= 0):
            return "limit order needs a positive limit price"
        if r.order_type == OrderType.STOP and (r.stop_price is None or r.stop_price <= 0):
            return "stop order needs a positive stop price"
        if r.side == Side.SELL:
            held = self.get_positions().get(r.symbol, 0)
            reserved = sum(
                o.request.quantity
                for o in self.get_open_orders()
                if o.request.symbol == r.symbol
                and o.request.side == Side.SELL
                and not o.request.oco_group
            )
            if reserved + r.quantity > held:
                return "short selling is not allowed (insufficient position)"
        return ""

    def _base_body(self, r: OrderRequest) -> dict[str, Any]:
        inst = self.instruments[r.symbol]
        return {
            "depotId": self._depot(),
            "side": r.side.value,
            "instrumentId": inst.isin,
            "venueId": self._venue(inst.isin),
            "quantity": _amount(r.quantity, "XXX"),
            "validityType": "GFD",
        }

    def _plain_body(self, r: OrderRequest) -> dict[str, Any]:
        body = self._base_body(r)
        if r.order_type == OrderType.MARKET:
            body["orderType"] = "MARKET"
        elif r.order_type == OrderType.LIMIT:
            assert r.limit_price is not None
            body.update(orderType="LIMIT", limit=_amount(r.limit_price, "EUR"))
        else:
            assert r.stop_price is not None
            body.update(orderType="STOP_MARKET", triggerLimit=_amount(r.stop_price, "EUR"))
        return body

    def _place_oco_leg(self, order: Order) -> None:
        r = order.request
        assert r.oco_group is not None
        first = self._oco_waiting.pop(r.oco_group, None)
        if first is None:
            if r.order_type not in (OrderType.LIMIT, OrderType.STOP):
                raise BrokerError("OCO legs must be a limit and a stop order")
            self._oco_waiting[r.oco_group] = order  # wait for the partner, then send one OCO order
            return
        a, b = first.request, r
        kinds = {a.order_type, b.order_type}
        if (
            kinds != {OrderType.LIMIT, OrderType.STOP}
            or a.symbol != b.symbol
            or a.quantity != b.quantity
            or a.side != b.side
        ):
            self._reject(first, "inconsistent OCO legs")
            raise BrokerError("inconsistent OCO legs")
        limit_leg, stop_leg = (first, order) if a.order_type == OrderType.LIMIT else (order, first)
        assert limit_leg.request.limit_price is not None and stop_leg.request.stop_price is not None
        body = self._base_body(r)
        body.update(
            orderType="ONE_CANCELS_OTHER",
            subOrders=[
                {"orderType": "LIMIT", "limit": _amount(limit_leg.request.limit_price, "EUR")},
                {
                    "orderType": "STOP_MARKET",
                    "triggerLimit": _amount(stop_leg.request.stop_price, "EUR"),
                },
            ],
        )
        body.pop("validityType", None)
        try:
            self._submit(order, body, [("LIMIT", limit_leg), ("STOP_MARKET", stop_leg)])
        except BrokerError as exc:
            self._reject(first, str(exc))
            raise

    def _submit(self, order: Order, body: dict[str, Any], legs: list[tuple[str, Order]]) -> None:
        headers = self.client.tan_free_headers("/api/brokerage/v3/orders/validation", body)
        resp = self.client.call("POST", "/api/brokerage/v3/orders", json_body=body, headers=headers)
        try:
            remote_id = str(resp.json()["orderId"])
        except (ValueError, KeyError, TypeError) as exc:
            raise BrokerError(
                "order accepted but no order id returned; reconcile manually"
            ) from exc
        self._remote[remote_id] = _Remote(remote_id, dict(legs))
        log.info(
            "comdirect order submitted", extra={"client_order_id": order.request.client_order_id}
        )

    def cancel_order(self, order_id: str) -> bool:
        order = self._orders.get(order_id)
        if order is None or order.status not in (OrderStatus.NEW, OrderStatus.ACCEPTED):
            return False
        group = order.request.oco_group
        if group and self._oco_waiting.get(group) is order:
            self._oco_waiting.pop(group)
        remote = next((r for r in self._remote.values() if order in r.legs.values()), None)
        if remote is not None and not self.dry_run:
            path = f"/api/brokerage/v3/orders/{remote.remote_id}"
            headers = self.client.tan_free_headers(f"{path}/validation", {})
            self.client.call("DELETE", path, headers=headers)
        targets = list(remote.legs.values()) if remote else [order]
        for leg in targets:
            if leg.status in (OrderStatus.NEW, OrderStatus.ACCEPTED):
                leg.to(OrderStatus.CANCELLED)
        return True

    def get_order(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    def get_open_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.status == OrderStatus.ACCEPTED]

    # --- execution polling --------------------------------------------------------------------
    def advance(self, now: datetime, bars: Mapping[str, Bar]) -> list[Fill]:
        """Poll comdirect for executions of submitted orders (the market data is not used)."""
        if self.dry_run:
            return []
        fills: list[Fill] = []
        for remote in list(self._remote.values()):
            if all(
                o.status not in (OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED)
                for o in remote.legs.values()
            ):
                continue
            data = self.client.call("GET", f"/api/brokerage/v3/orders/{remote.remote_id}").json()
            parts = data.get("subOrders") or []
            if remote.legs.keys() == {"plain"}:
                fills += self._apply(remote.legs["plain"], data, now)
                continue
            for part in parts:
                leg = remote.legs.get(str(part.get("orderType")))
                if leg is not None:
                    fills += self._apply(leg, part, now)
            if str(data.get("orderStatus")) in FINAL_REMOTE | CANCELLED_REMOTE:
                for leg in remote.legs.values():
                    if leg.status == OrderStatus.ACCEPTED:
                        leg.to(OrderStatus.CANCELLED)
        return fills

    def _apply(self, order: Order, remote_state: Mapping[str, Any], now: datetime) -> list[Fill]:
        status = str(remote_state.get("orderStatus", "UNKNOWN"))
        if order.status not in (OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED):
            return []
        if status in CANCELLED_REMOTE:
            order.to(OrderStatus.CANCELLED)
            return []
        if status not in FINAL_REMOTE:
            return []
        executions = remote_state.get("executions") or []
        qty = sum((int(_dec(e["executedQuantity"]["value"])) for e in executions), 0)
        if qty != order.request.quantity:
            raise BrokerError("executed quantity does not match the order; reconcile manually")
        value = sum(
            (
                _dec(e["executedQuantity"]["value"]) * _dec(e["executionPrice"]["value"])
                for e in executions
            ),
            ZERO,
        )
        price = (value / qty).quantize(Decimal("0.0001"))
        cost = self.cost.order_cost(eur(price * qty))
        order.filled_quantity = qty
        order.to(OrderStatus.FILLED)
        last = executions[-1].get("executionTimestamp")
        ts = now if not last else _parse_ts(str(last), now)
        r = order.request
        return [
            Fill(
                order_id=order.order_id,
                client_order_id=r.client_order_id,
                symbol=r.symbol,
                side=r.side,
                quantity=qty,
                price=price,
                commission=cost.commission,
                exchange_fee=cost.exchange_fee,
                third_party_fee=cost.third_party_fee,
                ts=ts,
            )
        ]


def _parse_ts(raw: str, fallback: datetime) -> datetime:
    """comdirect timestamps look like 2026-03-03T09:40:00,123456+00 (UTC)."""
    try:
        text = raw.replace(",", ".")
        if text[-3] in "+-" and ":" not in text[-3:]:
            text += ":00"
        return datetime.fromisoformat(text).astimezone(UTC)
    except ValueError:
        return fallback


def console_tan_handler(challenge: TanChallenge) -> str | None:
    """Interactive TAN prompt for a supervised start (never used in unattended mode)."""
    if challenge.tan_type.endswith("PUSH"):
        input("Approve the login in your comdirect pushTAN app, then press Enter… ")
        return None
    return input(f"Enter the {challenge.tan_type} TAN: ").strip()
