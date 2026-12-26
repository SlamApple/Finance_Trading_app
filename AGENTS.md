# AGENTS.md

This file provides guidance to agents when working with code in this repository.

Cost-aware intraday trading platform for Xetra (EUR only): `backend/` (FastAPI, SQLAlchemy) and `frontend/` (React, Carbon). Profit is never guaranteed; keep the disclaimer (`config.DISCLAIMER`) in UI and docs.

## Commands
- Everything (ruff, mypy, pytest, tsc, vitest, build): `scripts\check.ps1` (PowerShell).
- Backend commands run from `backend/` with the venv: `.venv\Scripts\python -m pytest tests\test_costs.py::test_name` (single test), `.venv\Scripts\python -m ruff check .`, `... ruff format .`, `... mypy` (strict, only `trading_platform/`).
- Frontend commands run from `frontend/`: `npx vitest run src/api.test.ts` (single file), `npm run build` (runs `tsc --noEmit` first).
- Run the API: `.venv\Scripts\python -m trading_platform.api` (needs `TP_VIEWER_TOKEN`, `TP_OPERATOR_TOKEN`, `TP_ADMIN_TOKEN`, each at least 24 chars, or `TP_OPEN_TEST_MODE=true` for tokenless operator access while the mode is TEST; ACTIVE always needs the admin token). `start.bat` uses the open mode. Vite proxies `/api` to 127.0.0.1:8000.
- pytest turns `DeprecationWarning` from `trading_platform.*` into errors. ruff ignores E501 and B008 (the formatter wraps code; FastAPI `Depends` defaults are intended).

## Code rules that are easy to miss
- Money is `Decimal` only, never float. Use `money.D()`, `money.eur()` (rounds half-up to cents), `floor_int()` for quantities. A `Fill.gross` is already rounded to cents like a broker settlement, so use `fill.gross`, not `price * qty`, when booking.
- All datetimes are timezone-aware. Use `market_calendar.BERLIN` for local time; the DB stores UTC (`db/types.py` rejects naive datetimes).
- Percentages in risk profiles are fractions (`0.03` = 3 %). `risk/profiles.py` `HARD_CAPS` are absolute limits that no profile or API input may exceed.
- The API returns money as 8-decimal strings via `MoneyJSONResponse` (for example `"2000.00000000"`). Tests compare with `Decimal`, and the frontend must not use `Number` for money.
- Client errors are generic. Never put `str(exc)` in a response (security rule); log details server-side.
- Config comes from `TP_`-prefixed env vars (`config.Settings`). Host `0.0.0.0` is rejected by a validator. Never commit secrets; only `.env.example` is tracked.
- Transaction exports go through `api/export.py`, which neutralizes spreadsheet formula injection. New export columns must use it.

## Trading logic gotchas
- The cost gate is the core safeguard: a trade is only taken if expected edge after the comdirect round-trip cost is positive and above the profile's `min_edge_to_cost`. Default strategy win probability is 0.40, which rejects almost everything. Tests pass `win_p={"orb": 0.7}` explicitly. Strategy names: `orb`, `mean_reversion`, `momentum`.
- Fee data lives in `costs/fee_schedule.json` (loaded by `costs/schedule.py`) and must be re-checked against the current comdirect price list when changed. Pure Depot (gettex, EUR 1 flat) vs Classic (EUR 4.90 + 0.25 %, min 9.90) changes results a lot at EUR 2,000.
- Synthetic data (default) is a random walk, so strategies lose after costs and the validation gate never passes on it. Do not "fix" strategies to make synthetic backtests profitable.
- ACTIVE mode must stay locked until `engine/mode.py` `active_blockers()` is empty (real-time data, passed gate, non-dry-run live broker, manual approval) plus the confirm phrase `ACTIVATE LIVE TRADING`. Do not weaken these blockers.
- `brokers/comdirect.py` is only mock-tested against the real API. Dry run is the default (`TP_COMDIRECT_LIVE_ORDERS=false`), auth is never retried automatically, and orders are refused if a TAN would be needed. It is not yet wired into `create_app(live_broker=...)`. There is no live loop for ACTIVE. TEST mode runs via `POST /api/simulation/run` or the replay worker `engine/worker.py` (`/api/worker`, holds `run_lock`, stop and kill switch flatten and book the day); an already booked day is skipped. `/api/demo/run` uses a scripted `data/demo.py` day on a throw-away store, and `/api/admin-token` stores a PBKDF2 hash (first-run claim only from the open loopback TEST dashboard).
- Any new broker must pass the shared contract tests in `tests/broker_contract.py`.

## Tests
- Shared builders: `tests/helpers.py` (`mk`, `flat_bars` build 5-minute bars), `tests/engine_helpers.py`. Tests use SQLite; PostgreSQL is untested.
- Frontend: Carbon needs sass 1.x (`sass` is pinned to 1.109.0; sass 2 breaks the peer dependency). Fonts come from `@ibm/plex` via the `$font-path` setting in `styles.scss`.
