"""Extra dashboard endpoints: demo day, win-probability calibration, admin token setup, backup."""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import Field

from trading_platform.api.app import AppState, MoneyJSONResponse, ok
from trading_platform.api.schemas import MAX_BACKTEST_DAYS, DateRange, _Body
from trading_platform.api.security import (
    MAX_TOKEN_LENGTH,
    MIN_TOKEN_LENGTH,
    Role,
    _open_test_access,
    hash_token,
    require,
)
from trading_platform.backtest import run_backtest
from trading_platform.brokers import SimulatedBroker
from trading_platform.config import DISCLAIMER
from trading_platform.costs import CostModel
from trading_platform.data.demo import DEMO_INSTRUMENT, DemoProvider
from trading_platform.db import LedgerFilter, Store
from trading_platform.domain import DepotType, Mode
from trading_platform.engine import EngineConfig, TradingEngine
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.risk import PROFILES
from trading_platform.scanner import Scanner
from trading_platform.strategies import default_strategies

log = logging.getLogger(__name__)

MIN_CALIBRATION_TRADES = 30
PERMISSIVE_WIN_P = Decimal("0.95")  # lets (almost) every signal through so hit rates are measured
P_FLOOR, P_CEIL = Decimal("0.05"), Decimal("0.95")
DEMO_WIN_P = Decimal("0.70")


class AdminTokenRequest(_Body):
    token: str = Field(min_length=MIN_TOKEN_LENGTH, max_length=MAX_TOKEN_LENGTH)


def wilson_lower(wins: int, n: int, z: Decimal = Decimal("1.96")) -> Decimal:
    """Lower end of the Wilson score interval for a hit rate (a cautious estimate)."""
    if n <= 0:
        return Decimal(0)
    p = Decimal(wins) / Decimal(n)
    nn = Decimal(n)
    z2 = z * z
    centre = p + z2 / (2 * nn)
    margin = z * (p * (1 - p) / nn + z2 / (4 * nn * nn)).sqrt()
    return (centre - margin) / (1 + z2 / nn)


def calibrate(trades: list[Any], strategies: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in strategies:
        mine = [t for t in trades if t.strategy == name]
        wins = sum(1 for t in mine if t.gross_pnl > 0)
        row: dict[str, Any] = {"strategy": name, "trades": len(mine), "wins": wins}
        if len(mine) < MIN_CALIBRATION_TRADES:
            row.update(hit_rate=None, suggested=None, note="not enough trades for an estimate")
        else:
            hit = (Decimal(wins) / Decimal(len(mine))).quantize(Decimal("0.01"), ROUND_DOWN)
            low = wilson_lower(wins, len(mine)).quantize(Decimal("0.01"), ROUND_DOWN)
            row.update(
                hit_rate=hit,
                suggested=min(P_CEIL, max(P_FLOOR, low)),
                note="cautious estimate (lower end of the 95 % interval)",
            )
        rows.append(row)
    return rows


def _demo_engine(
    store: Store, calendar: XetraCalendar, depot: DepotType, capital: Decimal
) -> TradingEngine:
    cost = CostModel(depot)
    profile = PROFILES["aggressive"].with_changes(allowed_strategies=("orb",))
    provider = DemoProvider()
    return TradingEngine(
        broker=SimulatedBroker(cost, capital),
        scanner=Scanner(default_strategies(), cost, {"orb": DEMO_WIN_P}),
        store=store,
        calendar=calendar,
        instruments=provider.universe(),
        config=EngineConfig(
            mode=Mode.TEST,
            depot=depot,
            profile=profile,
            data_source=provider.source,
            session_id="demo",
        ),
    )


def register_extras(app: FastAPI, st: AppState) -> None:
    operator = require(Role.OPERATOR)
    admin = require(Role.ADMIN)

    def admin_configured() -> bool:
        return st.settings.admin_token is not None or bool(st.store.get_setting("admin_token_hash"))

    app.state.admin_configured = admin_configured
    app.state.auth.stored_admin = lambda: st.store.get_setting("admin_token_hash")

    # --- demo day ---------------------------------------------------------------------
    @app.post("/api/demo/run")
    def demo_run(_: Role = Depends(operator)) -> MoneyJSONResponse:
        """One scripted breakout on a throw-away database. The real books are never touched."""
        cfg = st.config()
        day = st.last_trading_day()
        capital = st.starting_capital()
        store = Store()
        provider = DemoProvider()
        engine = _demo_engine(store, st.calendar, DepotType(cfg["depot"]), capital)
        res = engine.run_day(day, provider)
        rows, totals = store.query_ledger(
            LedgerFilter(mode=Mode.TEST.value, newest_first=False, limit=None)
        )
        bars = provider.get_bars(DEMO_INSTRUMENT.symbol, day)
        return ok(
            {
                "label": "DEMO: scripted prices, not market data",
                "day": day,
                "symbol": DEMO_INSTRUMENT.symbol,
                "name": DEMO_INSTRUMENT.name,
                "capital": capital,
                "depot": cfg["depot"],
                "assumptions": {
                    "profile": "aggressive",
                    "strategy": "orb",
                    "win_probability": DEMO_WIN_P,
                },
                "bars": [
                    {
                        "ts": b.ts.isoformat(),
                        "open": b.open,
                        "high": b.high,
                        "low": b.low,
                        "close": b.close,
                        "volume": b.volume,
                    }
                    for b in bars
                ],
                "fills": [
                    {
                        "ts": r["ts_berlin"],
                        "side": r["side"],
                        "quantity": r["quantity"],
                        "price": r["price"],
                        "fees": r["fees_total"],
                        "strategy": r["strategy"],
                    }
                    for r in rows
                ],
                "result": {
                    "opening_equity": res.book["opening_equity"],
                    "closing_equity": res.book["closing_equity"],
                    "gross_pnl": res.book["gross_pnl"],
                    "fees": res.book["fees"],
                    "net_pnl": res.book["net_pnl"],
                    "trades": res.book["trades"],
                    "fees_total": totals["fees_total"],
                },
                "disclaimer": DISCLAIMER,
            }
        )

    # --- calibration ------------------------------------------------------------------
    @app.post("/api/calibration")
    def calibration(body: DateRange, _: Role = Depends(operator)) -> MoneyJSONResponse:
        days = st.trading_days(body.start, body.end, MAX_BACKTEST_DAYS)
        cfg = st.config()
        if not st.run_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="another run is in progress")
        try:
            names = [s.name for s in default_strategies()]
            result = run_backtest(
                st.provider(),
                days,
                depot=DepotType(cfg["depot"]),
                profile=PROFILES[cfg["profile"]],
                capital=st.starting_capital(),
                win_probability={n: PERMISSIVE_WIN_P for n in names},
            )
        finally:
            st.run_lock.release()
        return ok(
            {
                "start": body.start,
                "end": body.end,
                "days": len(days),
                "data_source": result.data_source,
                "min_trades": MIN_CALIBRATION_TRADES,
                "strategies": calibrate(result.trades, names),
                "note": (
                    "Hit rates come from the chosen data. They are estimates, not forecasts. "
                    "On synthetic (random) data they only show costs, not an edge."
                ),
                "disclaimer": DISCLAIMER,
            }
        )

    # --- admin token ------------------------------------------------------------------
    @app.post("/api/admin-token")
    def set_admin_token(
        body: AdminTokenRequest, request: Request, role: Role = Depends(operator)
    ) -> MoneyJSONResponse:
        """Set or rotate the admin token. First-run claim only from the open local TEST dashboard."""
        first_run = not admin_configured()
        if role < Role.ADMIN and not (first_run and _open_test_access(request)):
            raise HTTPException(status_code=403, detail="insufficient permissions")
        st.store.set_setting("admin_token_hash", hash_token(body.token))
        st.store.audit(
            "admin_token", "set" if first_run else "rotated", {}, actor=role.name.lower()
        )
        return ok({"admin_configured": True})

    # --- backup -----------------------------------------------------------------------
    @app.get("/api/backup")
    def backup(role: Role = Depends(admin)) -> Response:
        url = st.store.engine.url
        if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
            raise HTTPException(
                status_code=409, detail="backup is only available for a file-based SQLite database"
            )
        fd, tmp_name = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            src = sqlite3.connect(url.database)
            dst = sqlite3.connect(tmp_name)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            data = Path(tmp_name).read_bytes()
        except sqlite3.Error as exc:
            log.error("backup failed", exc_info=exc)
            raise HTTPException(status_code=500, detail="backup failed") from exc
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        st.store.audit("backup", "downloaded", {"bytes": len(data)}, actor=role.name.lower())
        stamp = datetime.now(BERLIN).strftime("%Y%m%d-%H%M%S")
        return Response(
            content=data,
            media_type="application/vnd.sqlite3",
            headers={"Content-Disposition": f'attachment; filename="trading-backup-{stamp}.db"'},
        )
