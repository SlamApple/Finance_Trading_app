# Trading platform (comdirect, Xetra intraday)

A cost-aware intraday trading platform for Xetra stocks and ETFs in EUR, with a TEST mode (simulated
broker) and an ACTIVE mode (comdirect, locked behind safeguards). The dashboard uses the IBM Carbon
Design System.

> **Disclaimer: profit is NOT guaranteed, and no software can guarantee it.** Trading involves the
> risk of losing money. Backtest and paper-trading results do not predict live results. This is not
> investment or tax advice. Use at your own risk.

## What the platform guarantees (instead of profit)

- **Cost gate:** a trade is only taken if its expected edge, after the comdirect round-trip cost
  (commission, exchange fee, spread/slippage), is positive and above the profile's minimum ratio.
- **Hard risk limits:** position size (percent of capital, no leverage), risk per trade, daily loss
  limit, open positions, trades per day. No profile can exceed the absolute caps in `risk/profiles.py`.
- **Daily flatten, reconcile and lock:** all positions are closed before the close, the books are
  reconciled, and a booked day cannot be re-run.
- **Kill switch** and a complete **audit trail**.
- **ACTIVE validation gate:** ACTIVE cannot be switched on until backtest, out-of-sample and
  paper-trading results pass, real-time data is used, a live (non-dry-run) broker is configured and
  the session is manually approved. The switch also needs the phrase `ACTIVATE LIVE TRADING`.

## Fees

Fees are modelled in `backend/trading_platform/costs/` from a fee schedule (classic depot: EUR 4.90 +
0.25 % (min EUR 9.90, max EUR 59.90); Pure Depot: EUR 1 flat via gettex; plus exchange fees).
**Re-verify them against the current comdirect price list before relying on them.** At EUR 2,000
capital, fees are the dominant factor and the cost gate rejects most trades.

## Run it

Quick start on Windows: double-click `start.bat`. On the first run it creates `backend\.venv`,
installs the dependencies and writes `backend\.env` with `TP_OPEN_TEST_MODE=true`. It then opens the
API and the dashboard in two windows and the browser at http://127.0.0.1:5173. The app starts in
TEST mode and needs no API token. The admin token is asked for only when you switch to ACTIVE: set
one in the "Switch to ACTIVE" dialog (stored as a PBKDF2 hash in the database) or put
`TP_ADMIN_TOKEN` (at least 24 characters) in `backend\.env`. In ACTIVE mode every request needs a
token again. `start.bat prod` builds the dashboard and serves it from the API on
http://127.0.0.1:8000 (one process, `TP_SERVE_FRONTEND=true`). The manual steps are below.

Backend (Python, FastAPI, binds to 127.0.0.1 only):

```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt   # add requirements-yfinance.txt for yfinance data
# Tokens: python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:TP_VIEWER_TOKEN='...'; $env:TP_OPERATOR_TOKEN='...'; $env:TP_ADMIN_TOKEN='...'
.venv\Scripts\python -m trading_platform.api
```

Settings come from environment variables with the `TP_` prefix (see [`.env.example`](.env.example);
copy it to `backend/.env`, which is gitignored). `TP_DATABASE_URL` defaults to local SQLite; use
PostgreSQL for real use. Default starting capital is EUR 2,000 and is editable in the dashboard.

Frontend:

```powershell
cd frontend
npm install
npm run dev     # http://127.0.0.1:5173, proxies /api to 127.0.0.1:8000
```

Sign in with one of the tokens (viewer = read only, operator = run, admin = settings and mode).

All checks (ruff, mypy, pytest, tsc, vitest, build): `scripts\check.ps1`. GitHub Actions runs the same
steps (`.github/workflows/ci.yml`). A browser smoke test (Playwright with the installed Edge) runs
against a running app: start `start.bat prod`, then `npm run e2e` in `frontend\`. It is not part of
`check.ps1` because it needs the running app.

## Modes

- **TEST:** simulated broker with the same cost model. Run it with the "Simulation" page or
  `POST /api/simulation/run`. Every fill is written to the ledger and shown on the "Transactions"
  page, which can be exported as CSV or XLSX (timestamps in Europe/Berlin and UTC).
  When the dashboard opens, a background worker (`/api/worker`) replays the last trading day bar by
  bar, with progress, a heartbeat and Start/Stop. Stop and the kill switch flatten all positions and
  book the day. If it makes no trades, it says why. `POST /api/demo/run` shows one scripted
  breakout on a throw-away database (labelled DEMO), and `POST /api/calibration` estimates
  per-strategy win rates from a backtest (needs at least 30 trades per strategy).
- **ACTIVE:** uses the comdirect adapter. It is locked until every blocker in `GET /api/status` is
  cleared.

## Current status and known limits

- **The comdirect adapter has only been tested against a mock server.** The OAuth/TAN flow follows
  the official swagger, but the extra headers and the TAN-free session handling are unverified. It
  defaults to dry run (`TP_COMDIRECT_LIVE_ORDERS=false`) and refuses any order that would need a TAN.
- **There is no live trading loop for ACTIVE,** and the comdirect broker is not constructed by the
  API entry point. So ACTIVE is effectively locked. The TEST worker replays stored bars; it is not
  a real-time feed.
- The default data source is synthetic (a random walk), so strategies lose after costs on it and the
  validation gate cannot pass on it. Real data via yfinance is delayed; ACTIVE needs real-time data.
- Win probabilities per strategy are assumptions (default 0.40) and are editable in Settings.
- Not implemented: a real-time data provider (needs a paid data contract), Alembic migrations
  (tables are created with `create_all`), SSE/WebSocket (the dashboard polls, and pauses while the
  tab is hidden), OIDC/SAML/MFA (static bearer tokens with roles are used; needs an identity
  provider), i18n (English only), cancelling a server-side backtest, FX fees. PostgreSQL has not
  been integration-tested, only SQLite. `GET /api/backup` (admin) downloads a copy of a file-based
  SQLite database only.
