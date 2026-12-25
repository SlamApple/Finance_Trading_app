"""Mode control: ACTIVE (real money) is only allowed when every safeguard is satisfied."""

from __future__ import annotations

from trading_platform.brokers import Broker, SimulatedBroker
from trading_platform.domain import DataSource, Mode


class ModeError(RuntimeError):
    pass


def active_blockers(
    *,
    data_source: DataSource,
    gate_passed: bool,
    approved: bool,
    broker: Broker | None,
) -> list[str]:
    """Reasons why ACTIVE mode must stay locked (empty list means it may be unlocked)."""
    reasons: list[str] = []
    if data_source != DataSource.REALTIME:
        reasons.append(f"market data is {data_source.value}; ACTIVE needs real-time data")
    if not gate_passed:
        reasons.append("validation gate not passed (backtest, out-of-sample and paper trading)")
    if broker is None or isinstance(broker, SimulatedBroker):
        reasons.append("no real broker configured")
    elif getattr(broker, "dry_run", False):
        reasons.append("broker is in dry-run mode (no real orders are sent)")
    if not approved:
        reasons.append("manual session approval missing")
    return reasons


def ensure_mode_allowed(
    mode: Mode,
    *,
    data_source: DataSource,
    gate_passed: bool,
    approved: bool,
    broker: Broker | None,
) -> None:
    if mode == Mode.TEST:
        return
    reasons = active_blockers(
        data_source=data_source, gate_passed=gate_passed, approved=approved, broker=broker
    )
    if reasons:
        raise ModeError("; ".join(reasons))
