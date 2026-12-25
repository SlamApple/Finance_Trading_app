# Trading Platform Plan (comdirect-ready, intraday, TEST and ACTIVE modes)

## Top-Level Overview

**Goal:** Build a trading platform that scans Xetra stocks and ETFs, generates intraday trade candidates, filters them by true comdirect trading cost, sizes them by a selectable risk profile, and executes them either in a simulated broker (TEST mode) or, later, through comdirect (ACTIVE mode). All books are closed every trading day (no overnight positions).

**Important and non-negotiable framing:** earnings cannot be guaranteed. No design can guarantee profit. What this plan guarantees instead is:
- Every trade must clear a **cost gate** (expected edge greater than the full comdirect round-trip cost plus spread and slippage).
- Hard **risk limits** (per trade, per day, per profile) that cap the maximum loss.
- **Daily book close**: all positions are flattened before market close and a daily P&L book is closed and reconciled.
- **ACTIVE mode is locked** until the strategy passes backtest, out-of-sample and paper-trading thresholds, and each live session needs explicit manual approval.
- Full **audit trail** and a **kill switch**.
- The UI and README state clearly that profit is not guaranteed and trading is at the user's own risk.

**Confirmed choices (from the requirements discussion):**
- Style: intraday / day trading.
- **Capital and currency:** the default starting capital is **EUR 2,000** and it is **editable** (setting in the dashboard and API). The platform is **EUR only**: all amounts, fees, P&L, exports and the UI use EUR (German number formatting), and the instrument universe is limited to EUR-denominated Xetra instruments. No foreign currency or FX handling.
- **No leverage:** a position can never exceed available cash (no margin, no short selling with borrowed funds, no leveraged products) in the first version. Position size is therefore a percentage of current capital set by the risk profile and capped by available cash (so with EUR 2,000 the largest single position is about EUR 2,000). The earlier EUR 1,000 to EUR 10,000 range only applies if the user raises the capital accordingly.
- Stack: Python backend (FastAPI), PostgreSQL, web dashboard in **IBM Carbon Design System** (React, `@carbon/react`).
- Universe: German/European stocks and ETFs on Xetra.
- Data: free or low-cost delayed provider first (for example yfinance or Alpha Vantage) behind a swappable interface. Delayed data is fine for backtest and paper trading, but ACTIVE intraday execution needs real-time data (a prerequisite, flagged in the UI).
- comdirect integration happens later, behind a broker interface, and is built as a late sub-task.

**Evidence for the comdirect constraints (from comdirect's own pages and community, to be re-verified against the current Preis- und Leistungsverzeichnis at implementation time):**
- Classic depot, domestic: base fee EUR 4.90 + 0.25% of order volume, minimum EUR 9.90, maximum EUR 59.90.
- Exchange fee: 0.0025% (minimum EUR 2.50) at Xetra, Tradegate, L&S and Stuttgart. 0.005% (minimum EUR 5.00) at other regional exchanges. No exchange fee for LiveTrading (off-exchange).
- Foreign exchanges: EUR 7.90 + 0.25% (minimum EUR 12.90, maximum EUR 62.90).
- Pure Depot: EUR 1 per order + exchange fee, traded via gettex only.
- Possible extra: third-party costs (Fremdspesen), for example EUR 0.95 for registered share transfers.
- comdirect REST API supports orders, changes, cancellations, LiveTrading and depot data. Orders need a TAN challenge (photoTAN or pushTAN). A session TAN covers later orders. The refresh token expires after about 20 minutes and must be renewed, and the first TAN needs a human. Fully unattended all-day operation is therefore an open constraint to verify.

**Fee impact (illustration, Classic depot, Xetra, one side + exchange fee):**

| Position | Fee per side | Round trip | Break-even move |
|---|---|---|---|
| EUR 1,000 | 12.40 | 24.80 | about 2.5% |
| EUR 2,000 (default start capital, fully invested) | 12.40 | 24.80 | about 1.24% |
| EUR 10,000 | 32.40 | 64.80 | about 0.65% |

Pure Depot round trip is about EUR 7 (EUR 3.50 per side), which is about 0.35% on EUR 2,000 and about 0.7% on EUR 1,000. **With EUR 2,000 of capital the Classic depot costs about 1.24% per round trip, which a typical intraday move rarely covers, so the platform will show this prominently and the cost gate will reject most trades there. The Pure Depot (or LiveTrading) is far more suitable for this capital size.** This is a fact about fees, not a defect to be engineered away.

**Architecture (logical flow):**
Data provider interface -> Scanner -> Strategy signals -> Cost gate -> Risk manager (profile limits) -> Execution layer -> Simulated broker (TEST) or comdirect broker (ACTIVE) -> PostgreSQL (orders, fills, positions, daily books, audit) -> FastAPI -> Carbon dashboard, with kill switch and mode control.

**Cross-cutting rules (apply to every sub-task):**
- Security policy from the project rules: latest stable, maintained dependency versions (verified at implementation time, with lock files). Bind services to 127.0.0.1 only. Secrets only via environment variables (never committed, `.gitignore` created). TLS 1.2+ for external calls with certificate validation and timeouts. Structured JSON logging with no sensitive data. Parameterized DB access. Generic client error messages, detailed errors only in server logs. If containers are used, use Red Hat registry minimal images, a non-root user and a read-only filesystem.
- Money uses `Decimal`, never floats.
- All times are timezone-aware (Europe/Berlin and UTC), with an exchange calendar for Xetra holidays and trading hours (verify the current Xetra hours, including the closing auction, at implementation time).
- Testing standard: see the **Testing Strategy** section.

---

## Sub-Tasks

### 1. Project scaffolding and tooling
- **Intent:** Establish a reproducible, secure, testable foundation so every later sub-task lands in a consistent structure.
- **Expected Outcomes:** Repository layout for backend and frontend, dependency lock files, linting, type-checking, test runner, pre-commit and CI-style local scripts, `.gitignore`, `.env.example`, README with the risk disclaimer.
- **Todo List:**
  1. Create the layout: `backend/` (FastAPI app, `domain/`, `costs/`, `data/`, `strategies/`, `scanner/`, `risk/`, `brokers/`, `engine/`, `backtest/`, `api/`, `db/`), `frontend/`, `docs/`.
  2. Choose and pin the latest stable versions (Python, FastAPI, SQLAlchemy, Alembic, pytest, a linter and a type checker) and check each for maintenance and known vulnerabilities.
  3. Add configuration loading from environment variables with validation (including a safe default of TEST mode and localhost binding).
  4. Add structured logging setup that redacts sensitive fields.
  5. Add `.gitignore`, `.env.example`, and README with the "no guaranteed profit" disclaimer.
  6. Add a local check script that runs lint, type-check and tests.
- **Relevant Context:** Greenfield workspace (empty). Project security rules apply.
- **Status:** [x] done

### 2. Domain model and persistence
- **Intent:** Define the core data model and storage so orders, fills, positions and daily books are consistent and auditable.
- **Expected Outcomes:** PostgreSQL schema with migrations. Entities for instrument, signal, order, fill, position, daily book, risk event, audit log, run/session, account and settings. Monetary fields as exact decimals, all in EUR (currency stored as a fixed constant, not a free-form field).
- **Todo List:**
  1. Model the entities and their state machines (order: new, accepted, partially filled, filled, cancelled, rejected; position: open, closed).
  2. Create migrations (Alembic) and a repository layer using parameterized access only.
  3. Add an append-only audit log for every decision (signal accepted or rejected with the reason, risk checks, mode changes, kill switch).
  3a. Add an append-only **transaction ledger**: one row per executed transaction (fill, fee, and cash movement) with an exact UTC timestamp and the Europe/Berlin local time, trading mode (TEST or ACTIVE), run/session id, instrument (ISIN and name), side, quantity, price, gross amount, each fee component (base fee, percentage fee, exchange fee, third-party costs), net amount, realized P&L for closing trades, related order id, strategy and the daily book it belongs to. Rows are never updated or deleted (corrections are new reversing rows). TEST and ACTIVE transactions are stored separately and are always labeled.
  4. Add a daily book entity: opening state, realized and unrealized P&L, fees paid, closing state, reconciliation status, locked flag after close.
  4a. Add an **account** entity per mode (TEST and ACTIVE): starting capital (default EUR 2,000, editable, validated as a positive amount within sane bounds), current cash, equity, and a history of capital changes (who, when, old value, new value, reason). In TEST mode, changing the starting capital resets the simulated account only when there are no open positions, and the previous run's data is kept. In ACTIVE mode the real balance comes from comdirect, and the editable value acts as a cap on capital the platform may use.
  5. Unit tests for state transitions and constraints. Integration tests against a real PostgreSQL test database.
- **Relevant Context:** Depends on sub-task 1.
- **Status:** [x] done

### 3. comdirect cost model
- **Intent:** Make trading cost a first-class, exactly computed concept, since it decides whether intraday trading can be profitable at all.
- **Expected Outcomes:** A pure, well-tested fee calculator for Classic depot, Pure Depot and LiveTrading, returning a cost breakdown for a given order and for a round trip, plus a break-even calculator.
- **Todo List:**
  1. Encode the fee schedule as versioned configuration (not hard-coded in logic) with a source reference and effective date, so changes to the Preis- und Leistungsverzeichnis are easy to apply.
  2. Implement: base fee, percentage fee with min/max, exchange fee by venue with minimums, optional third-party costs, domestic vs foreign.
  3. Implement round-trip cost, cost in basis points, and break-even price move for a position size.
  4. Add a spread and slippage assumption model (configurable per instrument liquidity class).
  5. Expose a depot-type comparison (which depot is cheaper for the user's order pattern).
  6. Tests: table-driven cases from the published examples (for example EUR 1,000 and EUR 10,000), boundary cases at the minimum and maximum fee, and property-based tests (cost never negative, round trip is the sum of sides, monotonic behavior).
- **Relevant Context:** Fee figures above. Re-verify against comdirect's current Preis- und Leistungsverzeichnis before finalizing.
- **Status:** [x] done

### 4. Market data provider interface and Xetra calendar
- **Intent:** Decouple strategies from the data vendor and make market time handling correct, including the daily close.
- **Expected Outcomes:** A provider interface (historical bars, latest quotes, instrument universe), a first adapter for a free or low-cost delayed source, a caching layer, and a Xetra trading calendar.
- **Todo List:**
  1. Define the provider interface and normalized bar/quote models (timezone-aware, decimal prices).
  2. Implement the first adapter (for example yfinance or Alpha Vantage) with timeouts, rate-limit handling, retries and data-quality checks (gaps, stale data, outliers).
  3. Mark data as `delayed` or `realtime`, and let the engine refuse ACTIVE mode on delayed data.
  4. Implement the Xetra calendar (trading days, holidays, session hours, closing auction) and the configured "flatten by" time.
  5. Implement the instrument universe (Xetra stocks and ETFs) with liquidity classification and filters (minimum volume, maximum spread).
  6. Tests with recorded fixtures (no live network in unit tests). A provider contract test that any adapter must pass.
- **Relevant Context:** Depends on sub-task 1. Calendar is also used by sub-task 8.
- **Status:** [x] done

### 5. Strategies and market scanner
- **Intent:** Find candidate trades and rank them by cost-adjusted expected edge.
- **Expected Outcomes:** A pluggable strategy interface, a small set of well-known intraday strategies, and a scanner that produces a ranked candidate list with reasons.
- **Todo List:**
  1. Define the strategy interface (input: bars and context; output: signal with direction, entry, stop, target, confidence and rationale).
  2. Implement a small initial set (for example opening-range breakout, intraday mean reversion, momentum with a volume filter). Keep them simple and parameterized.
  3. Implement the scanner: run strategies over the universe, apply liquidity and spread filters, compute expected gross edge, then net edge after the cost model, and rank.
  4. Enforce no look-ahead: strategies only see data available at decision time.
  5. Tests: deterministic signal tests on synthetic and recorded bars, a look-ahead guard test, ranking tests.
- **Relevant Context:** Depends on sub-tasks 3 and 4.
- **Status:** [x] done

### 6. Risk profiles and risk manager
- **Intent:** Support various risk and aggressiveness levels while enforcing hard loss limits that cannot be bypassed.
- **Expected Outcomes:** Configurable profiles (Conservative, Balanced, Aggressive and custom), and a risk manager that approves, resizes or rejects each trade, plus a circuit breaker.
- **Todo List:**
  1. Define profile parameters as percentages of current capital (so they scale with the editable starting capital, default EUR 2,000): maximum position size, risk per trade, maximum daily loss, maximum open positions, maximum trades per day, stop and target distances, minimum edge-to-cost ratio, and allowed strategies. Also enforce a minimum viable position size so that fees do not dominate (reject when round-trip cost exceeds a configured share of the position).
  2. Implement the cost gate: reject when net expected edge divided by round-trip cost is below the profile threshold.
  3. Implement position sizing from the stop distance and risk per trade, capped by profile and by available cash (no leverage), rounded down to whole shares.
  4. Implement the daily loss circuit breaker and a trade-count limit, which halt new entries and trigger flattening.
  5. Implement absolute hard caps that even the Aggressive profile cannot exceed.
  6. Tests: table-driven per profile, boundary tests at each limit, and property-based tests (position never exceeds caps, loss never exceeds the daily limit in simulation).
- **Relevant Context:** Depends on sub-tasks 3 and 5.
- **Status:** [x] done

### 7. Broker interface and simulated broker (TEST mode)
- **Intent:** Provide one execution interface so strategies and risk logic are identical in TEST and ACTIVE, and provide a realistic simulator.
- **Expected Outcomes:** A broker interface (place, modify, cancel, positions, orders, balance) and a simulated broker that applies the comdirect fee model, spread and slippage, and realistic order types (market, limit, stop).
- **Todo List:**
  1. Define the broker interface and the order/fill events.
  2. Implement the simulated broker with fees from the cost model, slippage, partial fills where relevant, and rejection cases.
  3. Make simulation deterministic with a seed for reproducible tests.
  4. Tests: order lifecycle, fee accounting equals the cost model exactly, stop and limit behavior.
  5. Add a contract test suite that the future comdirect adapter must also pass (using a mock server).
- **Relevant Context:** Depends on sub-tasks 2, 3 and 6.
- **Status:** [x] done

### 8. Trading engine, mode control and daily book close
- **Intent:** Orchestrate the full loop and guarantee that every trading day ends flat with a closed, reconciled book.
- **Expected Outcomes:** An engine that runs scan -> signal -> cost gate -> risk -> execute -> monitor, with TEST and ACTIVE modes, a kill switch, and an end-of-day close procedure.
- **Todo List:**
  1. Implement the engine loop and scheduling aligned to the Xetra calendar. No new entries after a configurable cutoff time.
  2. Implement mode control: TEST by default. ACTIVE requires the validation gate (sub-task 9), real-time data, a configured broker and explicit manual session approval. Mode changes are audited.
  3. Implement the kill switch: stop new orders, cancel open orders, flatten positions.
  4. Implement the **daily close**: at the "flatten by" time (before the closing auction, configurable), cancel open orders and close all positions. Then compute realized P&L, total fees and slippage, reconcile positions against zero and against the broker's reported state, write the daily book, and lock it. Alert if anything is left open or does not reconcile.
  5. Implement startup recovery: after a crash or restart, reload state, reconcile with the broker, and never double-submit orders (idempotency keys).
  6. Tests: simulated full-day runs, forced flatten, crash and restart mid-day, kill switch, a day with a circuit-breaker trip, a holiday and a half-day.
- **Relevant Context:** Depends on sub-tasks 4, 6 and 7.
- **Status:** [x] done (engine runs per day via the simulation endpoint; no live loop or scheduler yet)

### 9. Backtesting, paper trading and the ACTIVE validation gate
- **Intent:** Provide the evidence needed before real money is used, and prevent unvalidated strategies from going live.
- **Expected Outcomes:** A backtester using the same engine components, walk-forward and out-of-sample evaluation, a paper-trading run on live (delayed) data, and a formal gate that unlocks ACTIVE only when thresholds are met.
- **Todo List:**
  1. Implement the event-driven backtester that reuses the scanner, cost gate, risk manager and simulated broker, including daily flattening.
  2. Add walk-forward and out-of-sample splits, and metrics: net P&L after all costs, win rate, expectancy, profit factor, maximum drawdown, Sharpe-like ratio, trade count, cost share of gross profit.
  3. Add overfitting guards: parameter sensitivity checks and a minimum trade count.
  4. Implement the validation gate with configurable thresholds (for example positive net expectancy out of sample, drawdown below a limit, a minimum number of paper-trading days). The gate result is stored and shown in the UI.
  5. Tests: a known synthetic dataset with a known result, a no-look-ahead test, gate pass and fail cases.
- **Relevant Context:** Depends on sub-tasks 5, 6, 7 and 8. Be explicit in reports that backtest results do not predict live results.
- **Status:** [x] done

### 10. Backend API, authentication and operations endpoints
- **Intent:** Expose controlled access for the dashboard and operators.
- **Expected Outcomes:** FastAPI endpoints for scanner results, signals, orders, positions, daily books, P&L, risk profiles, settings, backtests, mode status, and the kill switch. Authenticated and authorized.
- **Todo List:**
  1. Define the API with request/response validation (type, length, range, allowlists) and generic error responses. Include a settings endpoint to read and edit the starting capital (EUR, audited, role-restricted, rules from sub-task 2) and a read-only transactions endpoint (filter by date range, mode, instrument, side and strategy, with pagination and sorting by timestamp) and an export endpoint (CSV and XLSX, with timestamps and all fee columns, spreadsheet formula injection neutralized in text cells).
  2. Add authentication (OpenID Connect or an equivalent standards-based mechanism, to be confirmed with the user) with role-based access control. Sensitive actions (mode switch to ACTIVE, kill switch release, profile changes) need elevated permission and are audited.
  3. Add a live event stream (WebSocket or server-sent events) for positions, P&L and engine status.
  4. Bind to 127.0.0.1, restrict CORS to the frontend origin, add rate limiting and request timeouts.
  5. Tests: endpoint tests, authorization tests per role, input validation and injection tests, and API contract (OpenAPI) tests.
- **Relevant Context:** Depends on sub-tasks 2 and 8.
- **Status:** [x] done

### 11. Carbon Design System dashboard (professional frontend)
- **Intent:** Give a clear, professional operator interface that makes risk, cost and mode visible at all times.
- **Expected Outcomes:** A React + TypeScript app using IBM Carbon (`@carbon/react`), responsive, accessible (WCAG), themeable (light and dark Carbon themes).
- **Todo List:**
  1. Set up the frontend with the latest stable Carbon packages and the Carbon UI shell (header, side navigation) and a typed API client generated from the OpenAPI schema.
  2. Build the pages:
     - **Overview:** mode banner (TEST or ACTIVE, with a prominent warning in ACTIVE), starting capital, current equity and cash in EUR, today's P&L, fees, open positions, risk usage versus limits, engine status, and a kill-switch button with confirmation.
     - **Settings:** editable starting capital (default EUR 2,000) with validation, a clear explanation of what changing it does in TEST and ACTIVE mode, a confirmation step, and the capital change history. All amounts display in EUR with German formatting.
     - **Scanner:** ranked candidates with net edge, round-trip cost, and the reason a trade was accepted or rejected.
     - **Positions and Orders:** live tables with filtering and sorting.
     - **Daily Books:** closed days, P&L breakdown, fees, reconciliation status.
     - **Risk Profiles:** view and edit profiles with validation against hard caps.
     - **Backtests and Validation Gate:** run backtests, metrics and equity curve charts (Carbon Charts), and the gate status that explains why ACTIVE is locked or unlocked.
     - **Cost Calculator:** the comdirect fee breakdown and break-even for a position size, with Classic versus Pure comparison.
     - **Audit Log:** searchable decision history.
     - **Transactions (extra sheet):** a table of every transaction ever performed, with the exact timestamp (UTC and Berlin time), mode, instrument, side, quantity, price, fee breakdown, net amount and realized P&L. Includes sorting, filtering by date, mode, instrument and side, a totals row (fees and P&L for the filtered set), and an export button for CSV and XLSX.
  3. Show the "profit is not guaranteed" notice in the shell footer or about page.
  4. Handle loading, empty and error states and session expiry.
  5. Tests: component tests, accessibility checks, and end-to-end browser tests of the main flows (switch mode, kill switch, view daily book).
- **Relevant Context:** Depends on sub-task 10. Follow Carbon patterns for data tables, notifications and charts.
- **Status:** [x] done

### 12. comdirect broker adapter (ACTIVE mode)
- **Intent:** Connect the platform to comdirect for real order execution, once everything else is validated.
- **Expected Outcomes:** A broker adapter that implements the same broker interface, passes the shared contract tests, and supports a dry-run mode that validates orders without placing them.
- **Todo List:**
  1. Verify prerequisites with the user: comdirect REST API access and credentials, TAN method (photoTAN or pushTAN), and whether the account allows API trading.
  2. Implement OAuth and the session TAN flow with token refresh before expiry. Credentials and tokens are held only in environment variables or a secrets store and are never logged.
  3. Implement order validation, placement, change, cancellation, order book and depot queries, with the TAN challenge handled through a human-in-the-loop prompt in the dashboard. Add retries with idempotency, and protection against the three-wrong-TAN account block.
  4. Implement the dry-run (validate only) mode and make it the default for ACTIVE until the user explicitly enables real orders.
  5. Handle session expiry mid-day: halt new entries, alert the operator, and make sure flattening still works or escalates.
  6. Tests: contract tests against a mock comdirect server (success, TAN required, session expired, rejected order, network failure). Any live check uses a tiny, explicitly approved order sequence and nothing else.
- **Relevant Context:** Depends on sub-tasks 7, 8 and 9. Confirm API behavior against comdirect's current REST API documentation before implementation. The first TAN needs a human, so fully unattended operation may not be possible.
- **Status:** [x] done (adapter built and mock-tested only; OAuth/TAN headers unverified, dry run by default, not wired into the API entry point)

### 13. End-to-end verification, hardening and documentation
- **Intent:** Prove the whole system works together and is safe to operate.
- **Expected Outcomes:** A green full test suite, simulated multi-day end-to-end runs, security checks, and operator documentation.
- **Todo List:**
  1. Run complete multi-day simulations (TEST mode) through the API and dashboard, and verify that every day ends flat with a closed, reconciled book.
  2. Run failure drills: data outage, stale data, broker disconnect, restart mid-day, circuit breaker, kill switch, TAN expiry.
  3. Run dependency vulnerability scanning and static analysis, and fix findings according to the severity timelines in the security rules.
  4. Containerize if wanted (Red Hat minimal base images, non-root user, read-only filesystem, no secrets in images) and verify startup from a clean checkout.
  5. Write operator documentation: setup, modes, the validation gate, the daily close procedure, the fee model and how to update it, runbooks for failures, and the disclaimer. Include notes on German tax treatment as information only (not tax advice).
- **Relevant Context:** Depends on all previous sub-tasks.
- **Status:** [x] done (deviations: no Alembic, no SSE/WebSocket, static role tokens instead of OIDC, no FX fees, PostgreSQL not integration-tested; see README)

---

## Testing Strategy

"Everything tested and running perfect" cannot be proven absolutely. The plan targets the highest practical assurance:
- **Unit tests:** fee calculator, strategies, risk manager, order and position state machines, daily close logic. Target at least 90% coverage on the cost, risk and engine packages, with branch coverage.
- **Property-based tests:** invariants for fees, sizing and loss limits.
- **Integration tests:** real PostgreSQL, API endpoints, the broker contract suite.
- **Simulation tests:** deterministic full-day and multi-day runs, including failure scenarios.
- **Frontend tests:** component, accessibility and end-to-end browser tests.
- **Gates:** lint, type-check and tests must pass before each sub-task is marked done. Live trading stays locked until the validation gate passes.

## Open Items to Confirm During Implementation
- Authentication method for the dashboard (OpenID Connect provider or a simpler local option for a single-user localhost setup).
- Depot type (Classic or Pure) and whether LiveTrading is used.
- Real-time data source for ACTIVE mode, since free delayed data is not suitable for live intraday execution.
- Exact "flatten by" time and entry cutoff relative to Xetra's closing auction.
- comdirect API access, TAN method and the feasibility of unattended operation.
