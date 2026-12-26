from __future__ import annotations

import csv
import io
import time
from datetime import date
from decimal import Decimal

import pytest
from engine_helpers import A, ScriptedProvider, breakout_day
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from test_engine import STOP_HIT, TARGET_HIT

from trading_platform.api import CONFIRM_PHRASE, create_app
from trading_platform.api.export import neutralize
from trading_platform.api.security import Authenticator, RateLimiter
from trading_platform.config import Settings
from trading_platform.domain import DataSource

VIEWER = "v" * 32
OPERATOR = "o" * 32
ADMIN = "a" * 32
D1, D2, D3 = date(2026, 3, 3), date(2026, 3, 4), date(2026, 3, 5)


def make_settings(**kw) -> Settings:
    base = {
        "database_url": "sqlite:///:memory:",
        "viewer_token": VIEWER,
        "operator_token": OPERATOR,
        "admin_token": ADMIN,
        "rate_limit_per_minute": 10_000,
        "worker_bar_seconds": 0,
    }
    base.update(kw)
    return Settings(_env_file=None, **base)


def provider_for(pattern=TARGET_HIT, days=(D1, D2, D3), source=DataSource.SYNTHETIC):
    bars = []
    for day in days:
        bars += breakout_day(pattern, day=day)
    prov = ScriptedProvider({A.symbol: bars}, source)
    return lambda _src: prov


def make_client(pattern=TARGET_HIT, **kw) -> TestClient:
    app = create_app(make_settings(), provider_factory=provider_for(pattern), **kw)
    return TestClient(app)


def h(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def client() -> TestClient:
    return make_client()


def prime(client: TestClient) -> None:
    """Make the scripted breakout tradable: aggressive profile, pure depot, 70 % assumed win rate."""
    r = client.put(
        "/api/settings",
        json={"profile": "aggressive", "depot": "pure", "win_probability": {"orb": "0.7"}},
        headers=h(OPERATOR),
    )
    assert r.status_code == 200, r.text


def simulate(client: TestClient, start=D1, end=D3):
    return client.post(
        "/api/simulation/run",
        json={"start": start.isoformat(), "end": end.isoformat()},
        headers=h(OPERATOR),
    )


# --- auth, roles, generic errors, headers ------------------------------------------------
def test_health_is_public_and_other_endpoints_need_a_token(client):
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers=h("wrong" * 8)).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Basic abc"}).status_code == 401


def test_roles_are_enforced(client):
    body = {"start": "2026-03-03", "end": "2026-03-03"}
    assert client.get("/api/status", headers=h(VIEWER)).status_code == 200
    assert client.post("/api/simulation/run", json=body, headers=h(VIEWER)).status_code == 403
    assert client.post("/api/kill", headers=h(VIEWER)).status_code == 403
    assert client.post("/api/kill/release", headers=h(OPERATOR)).status_code == 403
    assert client.post("/api/mode", json={"mode": "TEST"}, headers=h(OPERATOR)).status_code == 403
    assert client.post("/api/mode", json={"mode": "TEST"}, headers=h(ADMIN)).status_code == 200


def test_me_reports_the_role(client):
    assert client.get("/api/me", headers=h(VIEWER)).json() == {"role": "viewer"}
    assert client.get("/api/me", headers=h(ADMIN)).json() == {"role": "admin"}
    assert client.get("/api/me").status_code == 401


def test_no_tokens_configured_means_everything_is_denied():
    c = TestClient(
        create_app(make_settings(viewer_token=None, operator_token=None, admin_token=None))
    )
    assert c.get("/api/status", headers=h("x" * 32)).status_code == 401


DASH = {"X-TP-Client": "dashboard"}


def open_client(host: str = "127.0.0.1", **kw) -> TestClient:
    settings = make_settings(open_test_mode=True, **kw)
    return TestClient(create_app(settings), client=(host, 50000))


def test_open_test_mode_is_off_by_default(client):
    assert client.get("/api/status", headers=DASH).status_code == 401


def test_open_test_mode_gives_operator_rights_without_a_token():
    c = open_client(viewer_token=None, operator_token=None, admin_token=None)
    assert c.get("/api/me", headers=DASH).json() == {"role": "operator"}
    assert c.post("/api/kill", headers=DASH).status_code == 200
    # admin actions and ACTIVE need the admin token
    assert c.post("/api/kill/release", headers=DASH).status_code == 403
    body = {"mode": "ACTIVE", "confirm": CONFIRM_PHRASE}
    assert c.post("/api/mode", json=body, headers=DASH).status_code == 403


def test_open_test_mode_needs_dashboard_header_loopback_client_and_no_bad_token():
    c = open_client()
    assert c.get("/api/status").status_code == 401  # no dashboard header (cross-site request)
    assert c.get("/api/status", headers={**DASH, **h("wrong" * 8)}).status_code == 401
    assert open_client(host="192.168.1.5").get("/api/status", headers=DASH).status_code == 401


def test_open_test_mode_ends_when_the_mode_is_not_test(monkeypatch):
    c = open_client()
    state = c.app.state.st
    real = state.config
    monkeypatch.setattr(state, "config", lambda: {**real(), "mode": "ACTIVE"})
    assert c.get("/api/status", headers=DASH).status_code == 401
    assert c.get("/api/status", headers=h(VIEWER)).status_code == 200


def test_admin_token_still_switches_the_mode_in_open_test_mode():
    c = open_client()
    assert c.post("/api/mode", json={"mode": "TEST"}, headers=h(ADMIN)).status_code == 200


def test_short_tokens_are_rejected_at_startup():
    with pytest.raises(ValueError):
        create_app(make_settings(viewer_token="short"))


def test_unknown_profile_in_environment_is_rejected():
    with pytest.raises(ValueError):
        create_app(make_settings(risk_profile="reckless"))


def test_errors_are_generic_and_do_not_echo_input(client):
    r = client.put("/api/settings", json={"starting_capital": "secret-xyz"}, headers=h(ADMIN))
    assert (
        r.status_code == 422
        and "secret-xyz" not in r.text
        and r.json()["error"] == "invalid request"
    )
    r = client.put("/api/settings", json={"unknown_field": 1}, headers=h(OPERATOR))
    assert r.status_code == 422


def test_unexpected_errors_return_500_without_details():
    def boom(_src):
        raise RuntimeError("secret internal detail")

    c = TestClient(
        create_app(make_settings(), provider_factory=boom), raise_server_exceptions=False
    )
    r = c.get("/api/scanner", headers=h(VIEWER))
    assert r.status_code == 500 and r.json() == {"error": "internal error"}


def test_security_headers_and_cors(client):
    r = client.get("/api/health")
    assert (
        r.headers["x-content-type-options"] == "nosniff"
        and r.headers["cache-control"] == "no-store"
    )
    ok_origin = client.options(
        "/api/status",
        headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "GET"},
    )
    assert ok_origin.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
    bad = client.options(
        "/api/status",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in bad.headers


def test_rate_limit_returns_429():
    c = TestClient(create_app(make_settings(rate_limit_per_minute=3)))
    codes = [c.get("/api/health").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]


def test_rate_limiter_window_and_authenticator_units():
    rl = RateLimiter(2)
    assert rl.allow("a", 0) and rl.allow("a", 1) and not rl.allow("a", 2) and rl.allow("a", 61)
    auth = Authenticator(make_settings())
    assert (
        auth.role_for(ADMIN).name == "ADMIN"
        and auth.role_for(None) is None
        and auth.role_for("nope") is None
    )


# --- status, settings, profiles ----------------------------------------------------------
def test_status_reports_mode_equity_and_active_blockers(client):
    s = client.get("/api/status", headers=h(VIEWER)).json()
    assert (
        s["mode"] == "TEST"
        and Decimal(s["equity"]) == 2000
        and Decimal(s["starting_capital"]) == 2000
    )
    assert "Profit is NOT guaranteed" in s["disclaimer"]
    assert any("real-time" in b for b in s["active_blockers"]) and not s["gate_passed"]


def test_settings_roundtrip_capital_rules_and_audit(client):
    r = client.put(
        "/api/settings",
        json={"starting_capital": "5000", "capital_reason": "top up"},
        headers=h(ADMIN),
    )
    assert r.status_code == 200 and Decimal(r.json()["starting_capital"]) == 5000
    assert Decimal(client.get("/api/status", headers=h(VIEWER)).json()["equity"]) == 5000
    assert Decimal(r.json()["capital_history"][0]["new_value"]) == 5000
    assert (
        client.put(
            "/api/settings", json={"starting_capital": "6000"}, headers=h(OPERATOR)
        ).status_code
        == 403
    )
    assert (
        client.put("/api/settings", json={"starting_capital": "1"}, headers=h(ADMIN)).status_code
        == 422
    )
    assert (
        client.put("/api/settings", json={"starting_capital": "0"}, headers=h(ADMIN)).status_code
        == 422
    )
    assert (
        client.put("/api/settings", json={"profile": "reckless"}, headers=h(OPERATOR)).status_code
        == 422
    )
    assert (
        client.put(
            "/api/settings", json={"win_probability": {"magic": "0.5"}}, headers=h(OPERATOR)
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/settings", json={"win_probability": {"orb": "0.99"}}, headers=h(OPERATOR)
        ).status_code
        == 422
    )
    audit = client.get("/api/audit", params={"category": "settings"}, headers=h(VIEWER)).json()
    assert {a["action"] for a in audit} >= {"starting_capital_changed"}


def test_profiles_list_hard_caps(client):
    p = client.get("/api/profiles", headers=h(VIEWER)).json()
    assert [x["name"] for x in p["profiles"]] == ["conservative", "balanced", "aggressive"]
    assert p["hard_caps"]["risk_per_trade_pct"] == "0.03"


# --- costs ------------------------------------------------------------------------------
def test_cost_calculator_matches_comdirect_pure_depot(client):
    r = client.get(
        "/api/costs/calculate", params={"volume": "1000", "depot": "pure"}, headers=h(VIEWER)
    ).json()
    assert (
        r["commission"] == "1.00" and r["venue"] == "GETTEX" and Decimal(r["round_trip_fees"]) > 2
    )
    assert (
        client.get("/api/costs/calculate", params={"volume": "0"}, headers=h(VIEWER)).status_code
        == 422
    )
    assert (
        client.get("/api/costs/calculate", params={"volume": "abc"}, headers=h(VIEWER)).status_code
        == 422
    )
    c = client.get("/api/costs/compare", params={"volume": "2000"}, headers=h(VIEWER)).json()
    assert c["cheaper"] == "pure" and Decimal(c["classic"]["fees_round_trip"]) > Decimal(
        c["pure"]["fees_round_trip"]
    )


# --- scanner ----------------------------------------------------------------------------
def test_scanner_shows_signal_and_cost_gate(client):
    prime(client)
    r = client.get(
        "/api/scanner", params={"day": "2026-03-03", "bars": 8}, headers=h(VIEWER)
    ).json()
    orb = [c for c in r["candidates"] if c["strategy"] == "orb"]
    assert orb and orb[0]["accepted"] and orb[0]["symbol"] == "AAA.DE" and "assumptions" not in r
    client.put("/api/settings", json={"win_probability": {"orb": "0.05"}}, headers=h(OPERATOR))
    r = client.get(
        "/api/scanner", params={"day": "2026-03-03", "bars": 8}, headers=h(VIEWER)
    ).json()
    assert all(
        not c["accepted"] and c["reject_reason"] for c in r["candidates"] if c["strategy"] == "orb"
    )
    assert (
        client.get("/api/scanner", params={"day": "2026-03-07"}, headers=h(VIEWER)).status_code
        == 422
    )
    assert client.get("/api/scanner", params={"bars": 3}, headers=h(VIEWER)).status_code == 422


# --- simulation and records ---------------------------------------------------------------
def test_simulation_books_days_updates_equity_and_is_idempotent(client):
    prime(client)
    r = simulate(client)
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert [x["status"] for x in results] == ["booked"] * 3 and all(
        x["reconciled"] for x in results
    )
    equity = Decimal(r.json()["equity"])
    assert equity > Decimal("2000")
    books = client.get("/api/daily-books", headers=h(VIEWER)).json()
    assert len(books) == 3 and all(b["locked"] for b in books)
    assert Decimal(books[0]["closing_equity"]) == equity
    again = simulate(client).json()["results"]
    assert [x["status"] for x in again] == ["already_booked"] * 3
    assert Decimal(client.get("/api/status", headers=h(VIEWER)).json()["equity"]) == equity
    assert client.get("/api/orders", headers=h(VIEWER)).json()
    assert client.get("/api/signals", headers=h(VIEWER)).status_code == 200
    closed = client.get("/api/positions", params={"status": "CLOSED"}, headers=h(VIEWER)).json()
    assert (
        len(closed) == 3
        and client.get("/api/positions", params={"status": "OPEN"}, headers=h(VIEWER)).json() == []
    )


def test_simulation_with_losing_pattern_reports_loss():
    c = make_client(STOP_HIT)
    prime(c)
    r = simulate(c, D1, D1).json()
    assert Decimal(r["results"][0]["net_pnl"]) < 0 and Decimal(r["equity"]) < Decimal("2000")


def wait_worker(client, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = client.get("/api/worker", headers=h(VIEWER)).json()
        if s["state"] != "running":
            return s
        time.sleep(0.02)
    raise AssertionError("worker did not finish")


def test_worker_trades_the_last_trading_day_once(client, monkeypatch):
    prime(client)
    monkeypatch.setattr(client.app.state.st, "last_trading_day", lambda: D1)
    assert client.get("/api/worker", headers=h(VIEWER)).json()["state"] == "idle"
    assert client.post("/api/worker/start", headers=h(VIEWER)).status_code == 403
    assert client.post("/api/worker/start", headers=h(OPERATOR)).status_code == 200
    done = wait_worker(client)
    assert done["state"] == "finished" and done["result"]["status"] == "booked"
    assert done["result"]["trades"] == 1 and done["explanation"]["accepted"] >= 1
    assert done["day"] == "2026-03-03" and done["heartbeat"] and done["bars_done"] > 0
    books = client.get("/api/daily-books", headers=h(VIEWER)).json()
    assert [b["day"] for b in books] == ["2026-03-03"] and books[0]["locked"]
    again = client.post("/api/worker/start", headers=h(OPERATOR)).json()
    assert again["state"] == "finished" and "already booked" in again["message"]
    assert len(client.get("/api/daily-books", headers=h(VIEWER)).json()) == 1


def test_worker_refuses_when_killed_and_explains_a_day_without_trades():
    c = make_client()
    c.post("/api/kill", headers=h(OPERATOR))
    assert c.post("/api/worker/start", headers=h(OPERATOR)).status_code == 409
    c = make_client()  # default 40 % win probability: the cost gate rejects the breakout
    c.app.state.st.last_trading_day = lambda: D1
    c.post("/api/worker/start", headers=h(OPERATOR))
    done = wait_worker(c)
    assert done["result"]["trades"] == 0 and done["explanation"]["accepted"] == 0
    assert done["explanation"]["rejected"] >= 1 and done["explanation"]["top_reasons"]


def test_worker_stop_flattens_and_books_the_day():
    c = make_client()
    prime(c)
    c.app.state.st.last_trading_day = lambda: D1
    c.app.state.worker._bar_delay = 0.05
    c.post("/api/worker/start", headers=h(OPERATOR))
    c.post("/api/worker/stop", headers=h(OPERATOR))
    done = wait_worker(c)
    assert done["state"] == "stopped" and done["open_positions"] == 0
    assert done["result"]["reconciled"] and "operator" in done["message"]
    assert c.get("/api/positions", params={"status": "OPEN"}, headers=h(VIEWER)).json() == []


def test_worker_blocks_other_runs_while_running(client, monkeypatch):
    prime(client)
    monkeypatch.setattr(client.app.state.st, "last_trading_day", lambda: D1)
    client.app.state.worker._bar_delay = 0.05
    client.post("/api/worker/start", headers=h(OPERATOR))
    assert simulate(client).status_code == 409
    client.post("/api/worker/stop", headers=h(OPERATOR))
    wait_worker(client)


def test_simulation_validates_input_and_blocks_when_killed(client):
    prime(client)
    assert (
        client.post(
            "/api/simulation/run",
            json={"start": "2026-03-05", "end": "2026-03-03"},
            headers=h(OPERATOR),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/simulation/run",
            json={"start": "2026-03-07", "end": "2026-03-08"},
            headers=h(OPERATOR),
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/simulation/run",
            json={"start": "2026-01-01", "end": "2026-12-31"},
            headers=h(OPERATOR),
        ).status_code
        == 422
    )
    assert client.post("/api/kill", headers=h(OPERATOR)).json() == {"killed": True}
    r = simulate(client)
    assert r.status_code == 409 and r.json()["error"] == "kill switch is active"
    assert client.get("/api/status", headers=h(VIEWER)).json()["killed"] is True
    assert client.post("/api/kill/release", headers=h(ADMIN)).json() == {"killed": False}
    assert simulate(client, D1, D1).status_code == 200
    actions = {
        a["action"]
        for a in client.get(
            "/api/audit", params={"category": "kill_switch"}, headers=h(VIEWER)
        ).json()
    }
    assert actions == {"activated", "released"}


def test_concurrent_run_is_refused(client):
    prime(client)
    st = client.app.state.st
    assert st.run_lock.acquire(blocking=False)
    try:
        assert simulate(client).status_code == 409
    finally:
        st.run_lock.release()


# --- transactions and export -----------------------------------------------------------------
def test_transactions_filters_totals_and_pagination(client):
    prime(client)
    simulate(client)
    r = client.get("/api/transactions", headers=h(VIEWER)).json()
    assert r["totals"]["count"] == 6 and len(r["rows"]) == 6
    assert r["rows"][0]["ts_berlin"] >= r["rows"][-1]["ts_berlin"]  # newest first
    assert Decimal(r["totals"]["fees_total"]) == Decimal("21.00")  # 6 fills x 3.50 (pure depot)
    sells = client.get("/api/transactions", params={"side": "SELL"}, headers=h(VIEWER)).json()
    assert sells["totals"]["count"] == 3 and all(x["realized_pnl"] for x in sells["rows"])
    day = client.get(
        "/api/transactions", params={"start": "2026-03-04", "end": "2026-03-04"}, headers=h(VIEWER)
    ).json()
    assert day["totals"]["count"] == 2 and all(x["day"] == "2026-03-04" for x in day["rows"])
    page = client.get(
        "/api/transactions", params={"limit": 2, "offset": 2}, headers=h(VIEWER)
    ).json()
    assert len(page["rows"]) == 2 and page["totals"]["count"] == 6
    assert (
        client.get(
            "/api/transactions", params={"symbol": "AAA.DE", "strategy": "orb"}, headers=h(VIEWER)
        ).json()["totals"]["count"]
        == 6
    )
    assert (
        client.get("/api/transactions", params={"symbol": "ZZZ"}, headers=h(VIEWER)).json()[
            "totals"
        ]["count"]
        == 0
    )
    assert (
        client.get(
            "/api/transactions", params={"symbol": "A;DROP TABLE"}, headers=h(VIEWER)
        ).status_code
        == 422
    )
    assert (
        client.get("/api/transactions", params={"side": "HOLD"}, headers=h(VIEWER)).status_code
        == 422
    )
    assert (
        client.get("/api/transactions", params={"limit": 100000}, headers=h(VIEWER)).status_code
        == 422
    )


def test_export_csv_and_xlsx_contain_timestamps_and_totals(client):
    prime(client)
    simulate(client)
    r = client.get("/api/transactions/export", params={"format": "csv"}, headers=h(VIEWER))
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert (
        rows[0][1] == "Time (Europe/Berlin)" and len(rows) == 1 + 6 + 1 and rows[-1][1] == "TOTAL"
    )
    assert rows[1][1].startswith("2026-03-03T09:40")  # oldest first, with a timestamp
    assert Decimal(rows[-1][15]) == Decimal("21.00")
    x = client.get(
        "/api/transactions/export", params={"format": "xlsx", "side": "SELL"}, headers=h(VIEWER)
    )
    ws = load_workbook(io.BytesIO(x.content))["Transactions"]
    assert (
        ws.max_row == 1 + 3 + 1
        and ws["B2"].value.startswith("2026-03-03T")
        and ws["P2"].value is not None
    )
    assert (
        client.get(
            "/api/transactions/export", params={"format": "pdf"}, headers=h(VIEWER)
        ).status_code
        == 422
    )
    assert client.get("/api/transactions/export").status_code == 401


def test_export_neutralizes_formula_injection():
    for value in ("=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx"):
        assert neutralize(value).startswith("'")
    assert neutralize("AAA.DE") == "AAA.DE" and neutralize(None) == ""
    from trading_platform.api import export

    row = {
        "id": 1,
        "symbol": '=HYPERLINK("http://evil")',
        "name": "-x",
        "price": "1.5",
        "net_amount": "-608.48",
    }
    totals = {"fees_total": "0", "net_amount": "0", "realized_pnl": "0"}
    cells = list(csv.reader(io.StringIO(export.to_csv([row], totals).decode("utf-8-sig"))))[1]
    assert (
        cells[5].startswith("'=") and cells[7] == "'-x" and cells[16] == "-608.48"
    )  # numbers stay numbers
    ws = load_workbook(io.BytesIO(export.to_xlsx([row], totals)))["Transactions"]
    assert ws["F2"].value.startswith("'=") and ws["F2"].data_type == "s"
    assert float(ws["Q2"].value) == -608.48


# --- backtests, validation, mode ---------------------------------------------------------------
def test_backtest_endpoint_runs_stores_and_lists(client):
    prime(client)
    r = client.post(
        "/api/backtests", json={"start": "2026-03-03", "end": "2026-03-05"}, headers=h(OPERATOR)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (
        body["metrics"]["trades"] == 3
        and Decimal(body["metrics"]["net_pnl"]) > 0
        and "NOT guaranteed" in body["disclaimer"]
    )
    listed = client.get("/api/backtests", headers=h(VIEWER)).json()
    assert listed[0]["id"] == body["id"] and listed[0]["result"]["metrics"]["trades"] == 3
    assert (
        client.get("/api/daily-books", headers=h(VIEWER)).json() == []
    )  # backtests never touch real books
    assert (
        client.post(
            "/api/backtests", json={"start": "2026-03-03", "end": "2026-03-05"}, headers=h(VIEWER)
        ).status_code
        == 403
    )


def test_validation_never_passes_on_synthetic_data():
    days = [date(2026, 3, d) for d in range(2, 14)]
    app = create_app(make_settings(), provider_factory=provider_for(days=days))
    c = TestClient(app)
    prime(c)
    r = c.post(
        "/api/validation", json={"start": "2026-03-02", "end": "2026-03-13"}, headers=h(OPERATOR)
    )
    assert r.status_code == 200, r.text
    assert r.json()["gate"]["passed"] is False
    assert c.get("/api/validation", headers=h(VIEWER)).json()["last"]["passed"] is False
    too_short = c.post(
        "/api/validation", json={"start": "2026-03-02", "end": "2026-03-04"}, headers=h(OPERATOR)
    )
    assert too_short.status_code == 422


def test_switching_to_active_needs_phrase_and_all_safeguards(client):
    r = client.post("/api/mode", json={"mode": "ACTIVE"}, headers=h(ADMIN))
    assert r.status_code == 422 and CONFIRM_PHRASE in r.json()["error"]
    r = client.post(
        "/api/mode", json={"mode": "ACTIVE", "confirm": CONFIRM_PHRASE}, headers=h(ADMIN)
    )
    assert r.status_code == 409 and r.json()["error"] == "ACTIVE mode is locked"
    assert any("real-time" in x for x in r.json()["reasons"]) and any(
        "broker" in x for x in r.json()["reasons"]
    )
    assert client.get("/api/status", headers=h(VIEWER)).json()["mode"] == "TEST"
    actions = {
        a["action"]
        for a in client.get("/api/audit", params={"category": "mode"}, headers=h(VIEWER)).json()
    }
    assert "active_refused" in actions


def test_active_mode_blocks_simulation_and_capital_edits_once_unlocked():
    c = make_client(live_broker=object())  # type: ignore[arg-type]  # any non-simulated object is a "real broker"
    st = c.app.state.st
    st.store.set_setting("gate", {"passed": True})
    st.store.set_setting("data_source", "synthetic")
    # data is still synthetic, so ACTIVE must remain locked even with a broker and a passed gate
    r = c.post("/api/mode", json={"mode": "ACTIVE", "confirm": CONFIRM_PHRASE}, headers=h(ADMIN))
    assert (
        r.status_code == 409
        and len(r.json()["reasons"]) == 1
        and "real-time" in r.json()["reasons"][0]
    )
    st.store.set_setting("mode", "ACTIVE")  # simulate an unlocked state directly
    assert simulate(c).status_code == 409
    assert (
        c.put("/api/settings", json={"starting_capital": "3000"}, headers=h(ADMIN)).status_code
        == 409
    )
