"""Broker interface shared by the simulator (TEST) and comdirect (ACTIVE)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal

from trading_platform.domain import Bar, Fill, Order, OrderRequest


class BrokerError(RuntimeError):
    pass


class Broker(ABC):
    name: str
    dry_run: bool = False

    @abstractmethod
    def place_order(self, request: OrderRequest, now: datetime) -> Order:
        """Submit an order. Idempotent on `client_order_id`. Invalid orders come back REJECTED."""

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order. Returns False when the order is unknown or already final."""

    @abstractmethod
    def get_order(self, order_id: str) -> Order | None: ...

    @abstractmethod
    def get_open_orders(self) -> list[Order]: ...

    @abstractmethod
    def get_positions(self) -> dict[str, int]:
        """Shares held per symbol (non-zero only)."""

    @abstractmethod
    def get_cash(self) -> Decimal: ...

    @abstractmethod
    def advance(self, now: datetime, bars: Mapping[str, Bar]) -> list[Fill]:
        """Process market movement (simulator) or poll executions (real broker); return new fills."""
