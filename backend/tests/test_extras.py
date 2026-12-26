from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from test_api import (
    ADMIN,
    D1,
    DASH,
    OPERATOR,
    VIEWER,
    h,
    make_client,
    make_settings,
    open_client,
    prime,
    simulate,
)
from test_engine import STOP_HIT

from trading_platform.api import create_app
from trading_platform.api.extras import calibrate, wilson_lower
from trading_platform.api.security import hash_token, verify_token

NEW_ADMIN = "n" * 30
ROTATED = "y" * 30


def test_demo_day_shows_a_profitable_breakout_without_touching_the_books():
    c = make_client()
    c.app.state.st.last_trading_day = lambda: D1
    assert c.post("/api/demo/run", headers=h(VIEWER)).status_code == 403
    r = c.post("/api/demo/run", headers=h(OPERATOR)).json()
    assert r["label"].startswith("DEMO") and r["symbol"] == "DEMO.DE"
    assert [f["side"] for f in r["fills"]] == ["BUY", "SELL"]
    assert r["result"]["trades"] == 1 and Decimal(r["result"]["net_pnl"]) > 0
    assert Decimal(r["result"]["fees"]) > 0 and len(r["bars"]) == 102
    assert c.get("/api/daily-books", headers=h(VIEWER)).json() == []
    assert c.get("/api/transactions", headers=h(VIEWER)).json()["rows"] == []


def test_wilson_lower_is_cautious_and_grows_with_data():
    assert wilson_lower(0, 0) == 0
    small, large = wilson_lower(6, 10), wilson_lower(60, 100)
    assert small < large < Decimal("0.6")


def test_calibrate_needs_enough_trades_and_suggests_a_bounded_value():
    def trade(win: bool) -> SimpleNamespace:
        return SimpleNamespace(strategy="orb", gross_pnl=Decimal(1 if win else -1))

    few = calibrate([trade(True)] * 5, ["orb", "momentum"])
    assert few[0]["suggested"] is None and few[1]["trades"] == 0
    rows = calibrate([trade(True)] * 40 + [trade(False)] * 60, ["orb"])
    assert rows[0]["trades"] == 100 and rows[0]["hit_rate"] == Decimal("0.40")
    assert Decimal("0.05") <= rows[0]["suggested"] < Decimal("0.40")


def test_calibration_endpoint_reports_not_enough_data():
    c = make_client()
    body = {"start": "2026-03-03", "end": "2026-03-05"}
    assert c.post("/api/calibration", json=body, headers=h(VIEWER)).status_code == 403
    r = c.post("/api/calibration", json=body, headers=h(OPERATOR))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["days"] == 3 and out["min_trades"] == 30 and "disclaimer" in out
    assert {s["strategy"] for s in out["strategies"]} == {"orb", "mean_reversion", "momentum"}
    assert all(s["suggested"] is None for s in out["strategies"])


def test_hash_token_round_trip_and_no_plaintext():
    rec = hash_token(NEW_ADMIN)
    assert NEW_ADMIN not in str(rec)
    assert verify_token(NEW_ADMIN, rec) and not verify_token("x" * 30, rec)


def test_first_run_admin_token_claim_from_the_open_local_dashboard():
    c = open_client(viewer_token=None, operator_token=None, admin_token=None)
    assert c.get("/api/status", headers=DASH).json()["admin_configured"] is False
    assert c.post("/api/admin-token", json={"token": "short"}, headers=DASH).status_code == 422
    r = c.post("/api/admin-token", json={"token": NEW_ADMIN}, headers=DASH)
    assert r.status_code == 200 and NEW_ADMIN not in r.text
    assert c.get("/api/status", headers=DASH).json()["admin_configured"] is True
    assert c.get("/api/me", headers=h(NEW_ADMIN)).json() == {"role": "admin"}
    assert c.get("/api/me", headers=h("z" * 30)).status_code == 401
    # a second claim without the admin token is refused; with it the token rotates
    assert c.post("/api/admin-token", json={"token": ROTATED}, headers=DASH).status_code == 403
    rotate = c.post("/api/admin-token", json={"token": ROTATED}, headers=h(NEW_ADMIN))
    assert rotate.status_code == 200
    assert c.get("/api/me", headers=h(NEW_ADMIN)).status_code == 401
    audit = c.get("/api/audit", params={"category": "admin_token"}, headers=DASH).text
    assert NEW_ADMIN not in audit and "rotated" in audit


def test_admin_token_cannot_be_claimed_by_a_token_operator_or_a_remote_client():
    c = TestClient(create_app(make_settings(admin_token=None)))
    body = {"token": NEW_ADMIN}
    assert c.post("/api/admin-token", json=body, headers=h(OPERATOR)).status_code == 403
    remote = open_client(
        host="192.168.1.5", viewer_token=None, operator_token=None, admin_token=None
    )
    assert remote.post("/api/admin-token", json=body, headers=DASH).status_code == 401


def test_backup_is_admin_only_and_needs_a_file_database(tmp_path):
    c = make_client()
    assert c.get("/api/backup", headers=h(OPERATOR)).status_code == 403
    assert c.get("/api/backup", headers=h(ADMIN)).status_code == 409  # in-memory database
    f = TestClient(create_app(make_settings(database_url=f"sqlite:///{tmp_path / 't.db'}")))
    f.post("/api/kill", headers=h(OPERATOR))
    r = f.get("/api/backup", headers=h(ADMIN))
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
    assert "attachment" in r.headers["content-disposition"]


def test_built_frontend_is_served_only_when_enabled():
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist" / "index.html"
    off = TestClient(create_app(make_settings()))
    assert off.get("/").status_code == 404
    on = TestClient(create_app(make_settings(serve_frontend=True)))
    assert on.get("/api/health").json() == {"status": "ok"}
    if dist.is_file():
        assert on.get("/").status_code == 200 and "<html" in on.get("/").text.lower()


def test_daily_book_and_audit_csv_exports_keep_negative_numbers_and_neutralize_text():
    c = make_client(STOP_HIT)
    prime(c)
    simulate(c, D1, D1)
    books = c.get("/api/daily-books/export", headers=h(VIEWER))
    assert books.status_code == 200 and "attachment" in books.headers["content-disposition"]
    lines = books.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Day,Mode") and "2026-03-03" in lines[1]
    assert ",-" in lines[1] and "'-" not in lines[1]  # a loss stays a number
    audit = c.get("/api/audit/export", headers=h(VIEWER))
    assert audit.status_code == 200 and audit.content.decode("utf-8-sig").startswith("ID,Time")
    assert c.get("/api/audit/export").status_code == 401
