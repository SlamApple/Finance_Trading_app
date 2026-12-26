"""Background worker that trades one day in TEST mode and reports its progress.

The day is a replay of stored bars, paced one bar per `bar_delay` seconds. The worker holds the
shared run lock for the whole run, so a backtest or manual simulation cannot overlap with it.
A stop request or the kill switch flattens all positions; the day is then closed and booked.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from trading_platform.data.base import DataProvider
from trading_platform.db import Store
from trading_platform.domain import Mode
from trading_platform.engine.engine import DayResult, TradingEngine
from trading_platform.market_calendar import BERLIN

log = logging.getLogger(__name__)

BARS_PER_DAY = 102  # Xetra 09:00-17:30 in 5-minute bars
SIGNAL_LOOKUP_LIMIT = 5000


class WorkerRefused(Exception):  # noqa: N818 - reads better than "...Error" for an expected refusal
    """The worker cannot start now (wrong mode, kill switch, busy). The message is client-safe."""


@dataclass
class Prepared:
    engine: TradingEngine | None  # None: the day is already booked, nothing to run
    provider: DataProvider
    day: date


class AutoTradeWorker:
    def __init__(
        self,
        prepare: Callable[[], Prepared],
        run_lock: threading.Lock,
        store: Store,
        bar_delay: float = 0.2,
    ) -> None:
        self._prepare = prepare
        self._run_lock = run_lock
        self._store = store
        self._bar_delay = bar_delay
        self._mutex = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = self._blank()

    @staticmethod
    def _blank() -> dict[str, Any]:
        return {
            "state": "idle",
            "day": None,
            "bars_done": 0,
            "bars_total": BARS_PER_DAY,
            "open_positions": 0,
            "equity": None,
            "heartbeat": None,
            "started_at": None,
            "message": "",
            "result": None,
            "explanation": None,
        }

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        with self._mutex:
            return dict(self._state)

    def _set(self, **changes: Any) -> None:
        with self._mutex:
            self._state.update(changes)

    def _reset(self, **changes: Any) -> None:
        with self._mutex:
            self._state = {**self._blank(), **changes}

    # --- control ------------------------------------------------------------------
    def start(self) -> dict[str, Any]:
        """Start the day; a no-op while running. Raises WorkerRefused."""
        if self.running:
            return self.status()
        if not self._run_lock.acquire(blocking=False):
            raise WorkerRefused("another run is in progress")
        try:
            prepared = self._prepare()
        except BaseException:
            self._run_lock.release()
            raise
        if prepared.engine is None:
            self._run_lock.release()
            self._reset(
                state="finished",
                day=prepared.day.isoformat(),
                message=f"{prepared.day} is already booked; nothing to trade.",
            )
            return self.status()
        self._stop.clear()
        self._reset(
            state="running",
            day=prepared.day.isoformat(),
            started_at=datetime.now(BERLIN).isoformat(),
            heartbeat=datetime.now(BERLIN).isoformat(),
            message="Replaying the day bar by bar.",
        )
        self._thread = threading.Thread(
            target=self._run, args=(prepared.engine, prepared), name="auto-trade", daemon=True
        )
        self._thread.start()
        return self.status()

    def stop(self) -> dict[str, Any]:
        """Ask the running day to flatten and close. Safe when idle."""
        self._stop.set()
        return self.status()

    def join(self, timeout: float = 10.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    # --- the run ------------------------------------------------------------------
    def _run(self, engine: TradingEngine, prepared: Prepared) -> None:
        stopped_by = ""

        def hook(idx: int, eng: TradingEngine) -> None:
            nonlocal stopped_by
            self._set(
                bars_done=idx,
                open_positions=len(eng.book.open),
                equity=eng.equity(),
                heartbeat=datetime.now(BERLIN).isoformat(),
            )
            if not eng.killed:
                self._stop.wait(self._bar_delay)
            if not eng.killed:
                if self._stop.is_set():
                    stopped_by = "stopped by the operator"
                elif self._store.get_setting("kill_switch", False):
                    stopped_by = "stopped by the kill switch"
                if stopped_by:
                    eng.kill("auto trade worker")  # flattens everything

        try:
            result = engine.run_day(prepared.day, prepared.provider, step_hook=hook)
            self._finish(engine, result, stopped_by)
        except Exception:
            log.exception("auto trade failed")
            self._set(
                state="error",
                message="Auto trade failed; see the server log.",
                heartbeat=datetime.now(BERLIN).isoformat(),
            )
        finally:
            self._run_lock.release()

    def _finish(self, engine: TradingEngine, result: DayResult, stopped_by: str) -> None:
        book = result.book
        self._set(
            state="stopped" if stopped_by else "finished",
            message=(stopped_by.capitalize() + "; positions flattened and the day booked.")
            if stopped_by
            else "Day finished and booked.",
            bars_done=BARS_PER_DAY if not stopped_by else self._state["bars_done"],
            open_positions=0,
            equity=engine.equity(),
            heartbeat=datetime.now(BERLIN).isoformat(),
            result={
                "status": "booked" if result.reconciled else "not_reconciled",
                "net_pnl": book.get("net_pnl"),
                "fees": book.get("fees"),
                "trades": book.get("trades"),
                "reconciled": result.reconciled,
                "alerts": result.alerts,
            },
            explanation=self._explain(engine.config.session_id),
        )

    def _explain(self, session_id: str) -> dict[str, Any]:
        rows = [
            r
            for r in self._store.list_signals(Mode.TEST, SIGNAL_LOOKUP_LIMIT)
            if r["session_id"] == session_id
        ]
        rejected = [r for r in rows if not r["accepted"]]
        reasons = Counter(r["reasons"] for r in rejected if r["reasons"])
        return {
            "signals": len(rows),
            "accepted": len(rows) - len(rejected),
            "rejected": len(rejected),
            "top_reasons": [{"reason": k, "count": v} for k, v in reasons.most_common(3)],
        }
