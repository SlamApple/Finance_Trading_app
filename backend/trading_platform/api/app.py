"""FastAPI application: read/write API for the dashboard. Binds to 127.0.0.1 only (see __main__)."""

from __future__ import annotations

import importlib.util
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from trading_platform.api import export
from trading_platform.api.schemas import (
    MAX_BACKTEST_DAYS,
    MAX_SIM_DAYS,
    BacktestRequest,
    DateRange,
    ModeRequest,
    SettingsUpdate,
    SimulationRequest,
)
from trading_platform.api.security import Authenticator, RateLimiter, Role, require
from trading_platform.backtest import run_backtest, validate
from trading_platform.brokers import Broker, SimulatedBroker
from trading_platform.config import DISCLAIMER, Settings
from trading_platform.costs import CostModel, compare_depots
from trading_platform.data import SyntheticProvider
from trading_platform.data.base import DataProvider, DataQualityError
from trading_platform.db import CapitalChangeError, LedgerFilter, Store
from trading_platform.domain import DataSource, DepotType, LiquidityClass, Mode
from trading_platform.engine import EngineConfig, TradingEngine, active_blockers
from trading_platform.engine.worker import AutoTradeWorker, Prepared, WorkerRefused
from trading_platform.market_calendar import BERLIN, XetraCalendar
from trading_platform.money import eur
from trading_platform.risk import HARD_CAPS, PROFILES
from trading_platform.scanner import Scanner
from trading_platform.strategies import default_strategies

log = logging.getLogger(__name__)

CONFIRM_PHRASE = "ACTIVATE LIVE TRADING"
STRATEGY_NAMES = tuple(s.name for s in default_strategies())
ProviderFactory = Callable[[str], DataProvider]


def _json_default(o: object) -> str:
    if isinstance(o, Decimal):
        return str(o)  # money never goes through float
    if isinstance(o, date | datetime):
        return o.isoformat()
    raise TypeError(f"not serializable: {type(o).__name__}")


class MoneyJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(
            content, default=_json_default, ensure_ascii=False, separators=(",", ":")
        ).encode()


def ok(data: Any, status: int = 200) -> MoneyJSONResponse:
    return MoneyJSONResponse(data, status_code=status)


def _error(status: int, message: str, **extra: Any) -> MoneyJSONResponse:
    return MoneyJSONResponse({"error": message, **extra}, status_code=status)


def default_provider_factory(source: str) -> DataProvider:
    if source == "delayed":
        if importlib.util.find_spec("yfinance") is None:
            raise HTTPException(status_code=503, detail="delayed data provider is not installed")
        from trading_platform.data.yfinance_provider import YFinanceProvider  # noqa: PLC0415

        return YFinanceProvider()
    return SyntheticProvider()


@dataclass
class AppState:
    settings: Settings
    store: Store
    provider_factory: ProviderFactory
    live_broker: Broker | None
    calendar: XetraCalendar = field(default_factory=XetraCalendar)
    run_lock: threading.Lock = field(default_factory=threading.Lock)

    # --- settings that the dashboard can change (persisted in the database) ---
    def config(self) -> dict[str, Any]:
        s = self.store
        return {
            "depot": s.get_setting("depot", self.settings.depot_type),
            "profile": s.get_setting("profile", self.settings.risk_profile),
            "data_source": s.get_setting("data_source", "synthetic"),
            "win_probability": {
                k: Decimal(v) for k, v in s.get_setting("win_probability", {}).items()
            },
            "mode": s.get_setting("mode", Mode.TEST.value),
            "killed": bool(s.get_setting("kill_switch", False)),
        }

    def starting_capital(self) -> Decimal:
        return self.store.get_starting_capital(Mode.TEST, self.settings.start_capital)

    def cash(self) -> Decimal:
        """All TEST books are flat between runs, so equity = starting capital + cumulative net cash flow."""
        _rows, totals = self.store.query_ledger(LedgerFilter(mode=Mode.TEST.value, limit=0))
        return self.starting_capital() + Decimal(totals["net_amount"])

    def provider(self) -> DataProvider:
        return self.provider_factory(self.config()["data_source"])

    def build_engine(
        self, cfg: dict[str, Any], provider: DataProvider, session_id: str
    ) -> TradingEngine:
        depot = DepotType(cfg["depot"])
        cost = CostModel(depot)
        return TradingEngine(
            broker=SimulatedBroker(cost, self.cash()),
            scanner=Scanner(default_strategies(), cost, cfg["win_probability"]),
            store=self.store,
            calendar=self.calendar,
            instruments=provider.universe(),
            config=EngineConfig(
                mode=Mode.TEST,
                depot=depot,
                profile=PROFILES[cfg["profile"]],
                data_source=provider.source,
                session_id=session_id,
                entry_cutoff=self.settings.entry_cutoff,
                flatten_by=self.settings.flatten_by,
            ),
        )

    def booked_days(self) -> set[str]:
        return {b["day"] for b in self.store.list_daily_books(Mode.TEST) if b["locked"]}

    def last_trading_day(self) -> date:
        day = datetime.now(BERLIN).date()
        for _ in range(14):
            if self.calendar.is_trading_day(day):
                return day
            day -= timedelta(days=1)
        return day

    def trading_days(self, start: date, end: date, limit: int) -> list[date]:
        days = list(self.calendar.trading_days(start, end))
        if not days:
            raise HTTPException(status_code=422, detail="no trading days in the given range")
        if len(days) > limit:
            raise HTTPException(status_code=422, detail=f"at most {limit} trading days per request")
        return days

    def gate(self) -> dict[str, Any] | None:
        gate: dict[str, Any] | None = self.store.get_setting("gate")
        return gate

    def blockers(self, approved: bool = False) -> list[str]:
        cfg = self.config()
        gate = self.gate()
        return active_blockers(
            data_source=DataSource(cfg["data_source"]),
            gate_passed=bool(gate and gate["passed"]),
            approved=approved,
            broker=self.live_broker,
        )


def _ledger_filter(
    start: date | None,
    end: date | None,
    symbol: str | None,
    side: str | None,
    strategy: str | None,
    mode: str | None,
    limit: int | None,
    offset: int,
    newest_first: bool,
) -> LedgerFilter:
    return LedgerFilter(
        start=datetime.combine(start, time.min, BERLIN) if start else None,
        end=datetime.combine(end + timedelta(days=1), time.min, BERLIN) if end else None,
        mode=mode,
        symbol=symbol,
        side=side,
        strategy=strategy,
        newest_first=newest_first,
        limit=limit,
        offset=offset,
    )


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
    provider_factory: ProviderFactory = default_provider_factory,
    live_broker: Broker | None = None,
) -> FastAPI:
    settings = settings or Settings()
    if settings.risk_profile not in PROFILES:
        raise ValueError(f"unknown risk profile {settings.risk_profile!r}")
    auth = Authenticator(settings)
    if settings.open_test_mode:
        log.info("open TEST mode: no token needed while TEST; ACTIVE needs the admin token")
    elif not auth.configured:
        log.warning("no API tokens configured; every protected endpoint will answer 401")
    st = AppState(settings, store or Store(settings.database_url), provider_factory, live_broker)

    app = FastAPI(
        title="Trading Platform", version="0.1.0", default_response_class=MoneyJSONResponse
    )
    app.state.auth = auth
    app.state.st = st
    limiter = RateLimiter(settings.rate_limit_per_minute)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.cors_origin],
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[..., Any]) -> Response:
        client = request.client.host if request.client else "unknown"
        if not limiter.allow(client):
            return _error(429, "too many requests")
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_r: Request, exc: StarletteHTTPException) -> MoneyJSONResponse:
        return _error(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_r: Request, exc: RequestValidationError) -> MoneyJSONResponse:
        fields = [
            ".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()
        ]  # never echo the input
        return _error(422, "invalid request", fields=fields)

    @app.exception_handler(Exception)
    async def _unexpected(_r: Request, exc: Exception) -> MoneyJSONResponse:
        log.error("unhandled error", exc_info=exc)
        return _error(500, "internal error")

    viewer = require(Role.VIEWER)
    operator = require(Role.OPERATOR)
    admin = require(Role.ADMIN)

    # --- health / status -------------------------------------------------------------
    @app.get("/api/health")
    def health() -> MoneyJSONResponse:
        return ok({"status": "ok"})

    @app.get("/api/me")
    def me(role: Role = Depends(viewer)) -> MoneyJSONResponse:
        return ok({"role": role.name.lower()})

    @app.get("/api/status")
    def status(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        cfg = st.config()
        books = st.store.list_daily_books(Mode.TEST, limit=1)
        gate = st.gate()
        return ok(
            {
                "mode": cfg["mode"],
                "killed": cfg["killed"],
                "starting_capital": st.starting_capital(),
                "equity": st.cash(),
                "profile": cfg["profile"],
                "depot": cfg["depot"],
                "data_source": cfg["data_source"],
                "last_book": books[0] if books else None,
                "gate_passed": bool(gate and gate["passed"]),
                "active_blockers": st.blockers(),
                "admin_configured": app.state.admin_configured(),
                "disclaimer": DISCLAIMER,
            }
        )

    # --- settings ---------------------------------------------------------------------
    @app.get("/api/settings")
    def get_settings(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        cfg = st.config()
        return ok(
            {
                "starting_capital": st.starting_capital(),
                "depot": cfg["depot"],
                "profile": cfg["profile"],
                "data_source": cfg["data_source"],
                "win_probability": cfg["win_probability"],
                "strategies": list(STRATEGY_NAMES),
                "capital_history": st.store.capital_history(Mode.TEST),
                "default_win_probability": "0.40",
            }
        )

    @app.put("/api/settings")
    def put_settings(body: SettingsUpdate, role: Role = Depends(operator)) -> MoneyJSONResponse:
        if st.config()["mode"] != Mode.TEST.value and body.starting_capital is not None:
            raise HTTPException(status_code=409, detail="capital can only be edited in TEST mode")
        if body.profile is not None and body.profile not in PROFILES:
            raise HTTPException(status_code=422, detail="unknown risk profile")
        unknown = set(body.win_probability or {}) - set(STRATEGY_NAMES)
        if unknown:
            raise HTTPException(status_code=422, detail="unknown strategy in win_probability")
        if body.starting_capital is not None:
            if role < Role.ADMIN:
                raise HTTPException(status_code=403, detail="only an admin may change the capital")
            try:
                st.store.set_starting_capital(
                    Mode.TEST,
                    body.starting_capital,
                    actor=role.name.lower(),
                    reason=body.capital_reason,
                )
            except CapitalChangeError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        changed: dict[str, Any] = {}
        for key in ("depot", "profile", "data_source"):
            value = getattr(body, key)
            if value is not None:
                st.store.set_setting(key, value)
                changed[key] = value
        if body.win_probability is not None:
            st.store.set_setting(
                "win_probability", {k: str(v) for k, v in body.win_probability.items()}
            )
            changed["win_probability"] = {k: str(v) for k, v in body.win_probability.items()}
        if changed:
            st.store.audit("settings", "changed", changed, actor=role.name.lower())
        return get_settings()

    @app.get("/api/profiles")
    def profiles(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        return ok(
            {
                "profiles": [p.to_dict() for p in PROFILES.values()],
                "hard_caps": {k: str(v) for k, v in HARD_CAPS.items()},
            }
        )

    # --- scanner ----------------------------------------------------------------------
    @app.get("/api/scanner")
    def scan(
        day: date | None = None,
        bars: int = Query(default=36, ge=6, le=102),
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        cfg = st.config()
        day = day or st.last_trading_day()
        if not st.calendar.is_trading_day(day):
            raise HTTPException(status_code=422, detail="not a trading day")
        provider = st.provider()
        profile = PROFILES[cfg["profile"]]
        cost = CostModel(DepotType(cfg["depot"]))
        data: dict[str, list[Any]] = {}
        for inst in provider.universe():
            try:
                data[inst.symbol] = provider.get_bars(inst.symbol, day)[:bars]
            except DataQualityError:
                continue
        instruments = {i.symbol: i for i in provider.universe()}
        notional = eur(st.cash() * profile.max_position_pct)
        found = Scanner(default_strategies(), cost, cfg["win_probability"]).scan(
            data, instruments, notional, profile.min_edge_to_cost, profile.allowed_strategies
        )
        return ok(
            {
                "day": day,
                "bars_used": bars,
                "notional": notional,
                "note": "Win probabilities are assumptions, not forecasts. Nothing here is a profit promise.",
                "candidates": [
                    {
                        "symbol": c.signal.symbol,
                        "name": c.instrument.name,
                        "strategy": c.signal.strategy,
                        "entry": c.signal.entry,
                        "stop": c.signal.stop,
                        "target": c.signal.target,
                        "win_probability": c.win_probability,
                        "expected_gross_edge": c.expected_gross_edge,
                        "round_trip_cost": c.round_trip_cost,
                        "net_edge": c.net_edge,
                        "edge_to_cost": c.edge_to_cost,
                        "accepted": c.accepted,
                        "reject_reason": c.reject_reason,
                        "rationale": c.signal.rationale,
                    }
                    for c in found
                ],
            }
        )

    # --- records ----------------------------------------------------------------------
    @app.get("/api/positions")
    def positions(
        status: Literal["OPEN", "CLOSED"] | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        from trading_platform.domain import PositionStatus  # noqa: PLC0415

        mode = Mode(st.config()["mode"])
        return ok(st.store.list_positions(mode, PositionStatus(status) if status else None, limit))

    @app.get("/api/orders")
    def orders(
        limit: int = Query(default=100, ge=1, le=500), _: Role = Depends(viewer)
    ) -> MoneyJSONResponse:
        return ok(st.store.list_orders(Mode(st.config()["mode"]), limit))

    @app.get("/api/signals")
    def signals(
        limit: int = Query(default=100, ge=1, le=500), _: Role = Depends(viewer)
    ) -> MoneyJSONResponse:
        return ok(st.store.list_signals(Mode(st.config()["mode"]), limit))

    @app.get("/api/daily-books")
    def daily_books(
        limit: int = Query(default=100, ge=1, le=400), _: Role = Depends(viewer)
    ) -> MoneyJSONResponse:
        return ok(st.store.list_daily_books(Mode(st.config()["mode"]), limit))

    @app.get("/api/audit")
    def audit(
        category: str | None = Query(default=None, pattern=r"^[a-z_]{1,24}$"),
        search: str | None = Query(default=None, max_length=64),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        return ok(st.store.list_audit(category, None, search, limit, offset))

    def _csv_download(name: str, body: bytes) -> Response:
        stamp = datetime.now(BERLIN).strftime("%Y%m%d-%H%M%S")
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}-{stamp}.csv"'},
        )

    @app.get("/api/daily-books/export")
    def daily_books_export(_: Role = Depends(viewer)) -> Response:
        rows = st.store.list_daily_books(Mode(st.config()["mode"]), 400)
        return _csv_download("daily-books", export.table_csv(export.DAILY_BOOK_COLUMNS, rows))

    @app.get("/api/audit/export")
    def audit_export(
        category: str | None = Query(default=None, pattern=r"^[a-z_]{1,24}$"),
        search: str | None = Query(default=None, max_length=64),
        _: Role = Depends(viewer),
    ) -> Response:
        rows = st.store.list_audit(category, None, search, 5000, 0)
        return _csv_download("audit-log", export.table_csv(export.AUDIT_COLUMNS, rows))

    # --- transactions -----------------------------------------------------------------
    @app.get("/api/transactions")
    def transactions(
        start: date | None = None,
        end: date | None = None,
        symbol: str | None = Query(default=None, pattern=r"^[A-Za-z0-9.\-]{1,32}$"),
        side: Literal["BUY", "SELL"] | None = None,
        strategy: str | None = Query(default=None, pattern=r"^[a-z_]{1,32}$"),
        mode: Literal["TEST", "ACTIVE"] | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        flt = _ledger_filter(start, end, symbol, side, strategy, mode, limit, offset, True)
        rows, totals = st.store.query_ledger(flt)
        return ok({"rows": rows, "totals": totals, "limit": limit, "offset": offset})

    @app.get("/api/transactions/export")
    def transactions_export(
        format: Literal["csv", "xlsx"] = "csv",  # noqa: A002 - public query parameter name
        start: date | None = None,
        end: date | None = None,
        symbol: str | None = Query(default=None, pattern=r"^[A-Za-z0-9.\-]{1,32}$"),
        side: Literal["BUY", "SELL"] | None = None,
        strategy: str | None = Query(default=None, pattern=r"^[a-z_]{1,32}$"),
        mode: Literal["TEST", "ACTIVE"] | None = None,
        _: Role = Depends(viewer),
    ) -> Response:
        flt = _ledger_filter(start, end, symbol, side, strategy, mode, None, 0, False)
        rows, totals = st.store.query_ledger(flt)
        stamp = datetime.now(BERLIN).strftime("%Y%m%d-%H%M%S")
        if format == "xlsx":
            body = export.to_xlsx(rows, totals)
            media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        else:
            body = export.to_csv(rows, totals)
            media = "text/csv; charset=utf-8"
        return Response(
            content=body,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="transactions-{stamp}.{format}"'
            },
        )

    # --- costs ------------------------------------------------------------------------
    @app.get("/api/costs/calculate")
    def costs_calculate(
        volume: Decimal = Query(gt=0, le=10_000_000),
        depot: Literal["pure", "classic"] = "pure",
        liquidity: LiquidityClass = LiquidityClass.HIGH,
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        model = CostModel(DepotType(depot))
        side = model.order_cost(volume)
        fees = model.round_trip_fees(volume)
        total = model.round_trip_cost(volume, liquidity)
        return ok(
            {
                "depot": depot,
                "venue": model.venue.value,
                "volume": volume,
                "commission": side.commission,
                "exchange_fee": side.exchange_fee,
                "per_side_total": side.total,
                "round_trip_fees": fees,
                "assumed_slippage": total - fees,
                "round_trip_total": total,
                "breakeven_move_pct": model.breakeven_move_pct(volume, liquidity),
                "note": "Fee schedule must be verified against the current comdirect price list.",
            }
        )

    @app.get("/api/costs/compare")
    def costs_compare(
        volume: Decimal = Query(gt=0, le=10_000_000),
        liquidity: LiquidityClass = LiquidityClass.HIGH,
        _: Role = Depends(viewer),
    ) -> MoneyJSONResponse:
        return ok({"volume": volume, **compare_depots(volume, liquidity)})

    # --- backtests and validation -----------------------------------------------------
    def _locked_run(fn: Callable[[], MoneyJSONResponse]) -> MoneyJSONResponse:
        if not st.run_lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="another run is in progress")
        try:
            return fn()
        finally:
            st.run_lock.release()

    @app.post("/api/backtests")
    def post_backtest(body: BacktestRequest, role: Role = Depends(operator)) -> MoneyJSONResponse:
        days = st.trading_days(body.start, body.end, MAX_BACKTEST_DAYS)
        cfg = st.config()

        def run() -> MoneyJSONResponse:
            provider = st.provider()
            capital = body.capital or st.starting_capital()
            result = run_backtest(
                provider,
                days,
                depot=DepotType(cfg["depot"]),
                profile=PROFILES[cfg["profile"]],
                capital=capital,
                win_probability=cfg["win_probability"],
            )
            out = result.to_dict()
            out["days"] = len(days)
            out["capital"] = capital
            out["profile"] = cfg["profile"]
            out["depot"] = cfg["depot"]
            out["disclaimer"] = DISCLAIMER
            rid = st.store.add_backtest(
                data_source=result.data_source,
                profile=cfg["profile"],
                depot=cfg["depot"],
                start_day=body.start,
                end_day=body.end,
                params=json.dumps(
                    {"capital": str(capital), "win_probability": cfg["win_probability"]},
                    default=str,
                ),
                result=json.dumps(out, default=_json_default),
            )
            st.store.audit(
                "backtest",
                "run",
                {"id": rid, "net_pnl": str(result.metrics.net_pnl)},
                actor=role.name.lower(),
            )
            return ok({"id": rid, **out})

        return _locked_run(run)

    @app.get("/api/backtests")
    def list_backtests(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        rows = st.store.list_backtests()
        for r in rows:
            r["params"] = json.loads(r["params"])
            r["result"] = json.loads(r["result"])
        return ok(rows)

    @app.post("/api/validation")
    def post_validation(body: DateRange, role: Role = Depends(operator)) -> MoneyJSONResponse:
        days = st.trading_days(body.start, body.end, MAX_BACKTEST_DAYS)
        cfg = st.config()

        def run() -> MoneyJSONResponse:
            try:
                report = validate(
                    st.provider(),
                    days,
                    depot=DepotType(cfg["depot"]),
                    profile=PROFILES[cfg["profile"]],
                    capital=st.starting_capital(),
                    win_probability=cfg["win_probability"],
                    paper_books=st.store.list_daily_books(Mode.TEST),
                )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            out = report.to_dict()
            stored = {
                "passed": report.gate.passed,
                "ts": datetime.now(BERLIN).isoformat(),
                "gate": out["gate"],
            }
            st.store.set_setting("gate", stored)
            st.store.audit(
                "validation", "run", {"passed": report.gate.passed}, actor=role.name.lower()
            )
            return ok({**out, "disclaimer": DISCLAIMER})

        return _locked_run(run)

    @app.get("/api/validation")
    def get_validation(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        return ok({"last": st.gate(), "disclaimer": DISCLAIMER})

    # --- simulation (TEST mode) -------------------------------------------------------
    @app.post("/api/simulation/run")
    def simulate(body: SimulationRequest, role: Role = Depends(operator)) -> MoneyJSONResponse:
        cfg = st.config()
        if cfg["mode"] != Mode.TEST.value:
            raise HTTPException(
                status_code=409, detail="simulation runs are only available in TEST mode"
            )
        if cfg["killed"]:
            raise HTTPException(status_code=409, detail="kill switch is active")
        days = st.trading_days(body.start, body.end, MAX_SIM_DAYS)

        def run() -> MoneyJSONResponse:
            provider = st.provider()
            engine = st.build_engine(cfg, provider, f"sim-{datetime.now(BERLIN):%Y%m%d%H%M%S}")
            booked = st.booked_days()
            results: list[dict[str, Any]] = []
            for day in days:
                if day.isoformat() in booked:
                    results.append({"day": day, "status": "already_booked"})
                    continue
                if st.config()["killed"]:
                    results.append({"day": day, "status": "stopped_by_kill_switch"})
                    break
                res = engine.run_day(day, provider)
                results.append(
                    {
                        "day": day,
                        "status": "booked" if res.reconciled else "not_reconciled",
                        "net_pnl": res.book["net_pnl"],
                        "fees": res.book["fees"],
                        "trades": res.book["trades"],
                        "reconciled": res.reconciled,
                        "alerts": res.alerts,
                    }
                )
            st.store.audit("simulation", "run", {"days": len(results)}, actor=role.name.lower())
            return ok({"results": results, "equity": st.cash(), "disclaimer": DISCLAIMER})

        return _locked_run(run)

    # --- auto trade worker (TEST mode) --------------------------------------------------
    def _prepare_worker() -> Prepared:
        cfg = st.config()
        if cfg["mode"] != Mode.TEST.value:
            raise WorkerRefused("auto trade is only available in TEST mode")
        if cfg["killed"]:
            raise WorkerRefused("kill switch is active")
        day = st.last_trading_day()
        provider = st.provider()
        if day.isoformat() in st.booked_days():
            return Prepared(None, provider, day)
        engine = st.build_engine(cfg, provider, f"auto-{datetime.now(BERLIN):%Y%m%d%H%M%S}")
        return Prepared(engine, provider, day)

    worker = AutoTradeWorker(_prepare_worker, st.run_lock, st.store, settings.worker_bar_seconds)
    app.state.worker = worker

    @app.get("/api/worker")
    def worker_status(_: Role = Depends(viewer)) -> MoneyJSONResponse:
        return ok({**worker.status(), "disclaimer": DISCLAIMER})

    @app.post("/api/worker/start")
    def worker_start(role: Role = Depends(operator)) -> MoneyJSONResponse:
        was_running = worker.running
        try:
            current = worker.start()
        except WorkerRefused as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not was_running and current["state"] == "running":
            st.store.audit("worker", "started", {"day": current["day"]}, actor=role.name.lower())
        return ok(current)

    @app.post("/api/worker/stop")
    def worker_stop(role: Role = Depends(operator)) -> MoneyJSONResponse:
        if worker.running:
            st.store.audit("worker", "stop_requested", {}, actor=role.name.lower())
        return ok(worker.stop())

    # --- kill switch and mode -----------------------------------------------------------
    @app.post("/api/kill")
    def kill(role: Role = Depends(operator)) -> MoneyJSONResponse:
        st.store.set_setting("kill_switch", True)
        st.store.audit(
            "kill_switch", "activated", {}, mode=Mode(st.config()["mode"]), actor=role.name.lower()
        )
        return ok({"killed": True})

    @app.post("/api/kill/release")
    def kill_release(role: Role = Depends(admin)) -> MoneyJSONResponse:
        st.store.set_setting("kill_switch", False)
        st.store.audit(
            "kill_switch", "released", {}, mode=Mode(st.config()["mode"]), actor=role.name.lower()
        )
        return ok({"killed": False})

    @app.post("/api/mode")
    def set_mode(body: ModeRequest, role: Role = Depends(admin)) -> MoneyJSONResponse:
        actor = role.name.lower()
        if body.mode == Mode.TEST.value:
            st.store.set_setting("mode", Mode.TEST.value)
            st.store.audit("mode", "switched_to_test", {}, actor=actor)
            return ok({"mode": Mode.TEST.value})
        if body.confirm != CONFIRM_PHRASE:
            raise HTTPException(
                status_code=422, detail=f"type the confirmation phrase: {CONFIRM_PHRASE}"
            )
        reasons = st.blockers(approved=True)
        if reasons:
            st.store.audit(
                "mode", "active_refused", {"reasons": reasons}, mode=Mode.ACTIVE, actor=actor
            )
            return _error(409, "ACTIVE mode is locked", reasons=reasons)
        st.store.set_setting("mode", Mode.ACTIVE.value)
        st.store.audit("mode", "switched_to_active", {}, mode=Mode.ACTIVE, actor=actor)
        return ok({"mode": Mode.ACTIVE.value})

    from trading_platform.api.extras import register_extras  # noqa: PLC0415 - avoids an import cycle

    register_extras(app, st)

    if settings.serve_frontend:
        dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
        if (dist / "index.html").is_file():
            # Mounted last: the API routes above win. The dashboard has no client-side routes.
            app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")
        else:
            log.warning("TP_SERVE_FRONTEND is on but frontend/dist is missing; run npm run build")

    return app
