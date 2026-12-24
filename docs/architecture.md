# Architecture: Strategy V8 and V10.1

This document maps the running system. The live book is Strategy V8
(`SystemSettings.strategy='v8'`, portfolio 4, broker mode); V10.1 remains
selectable. Sections 3 and 4 describe the V10.1 engine in detail — the V8
equivalent lives in `trading/services/strategy_v8.py` and `engine_v8.py`, with
the audit in [v8_backtest_audit.md](v8_backtest_audit.md) and the kill criteria
in [v8_kill_criteria.md](v8_kill_criteria.md). For the locked V10.1 strategy
evidence, see [strategy_v10_scorecard.md](strategy_v10_scorecard.md). For
operating policy and known risks, see [PROJECT.md](../PROJECT.md) and the GitHub
issue tracker.

## 1. High-level view

```text
+---------------------+        +-----------------------------+
| Browser dashboard   |  HTTP  | Django views / templates    |
| Bootstrap + Chart.js| -----> | trading/views.py            |
+---------------------+        +--------------+--------------+
                                              |
                                              v
                                  +-----------------------------+
                                  | Portfolio / Position /      |
                                  | Trade / snapshots (SQLite)  |
                                  +--------------+--------------+
                                              ^
                                              |
+---------------------+        +--------------+--------------+
| run_autotrader      | -----> | AutoTraderService           |
| daemon / RapidFire  |        | cycle + rebalance + risk    |
+---------------------+        +--------------+--------------+
                                              |
                        +---------------------+---------------------+
                        |                                           |
                        v                                           v
              +-------------------+                     +-------------------+
              | V10Engine         |                     | OrderRouter       |
              | replay + sizing   |                     | netting + orders  |
              +---------+---------+                     +---------+---------+
                        |                                           |
                        v                                           v
              +-------------------+                     +-------------------+
              | trading_pricedata |                     | Paper ledger or   |
              | QQQ/TQQQ/QLD/BIL  |                     | Alpaca / SnapTrade|
              +-------------------+                     +-------------------+
```

The web process and the daemon are separate processes. They share the database
but not a process-local cache; every rebalance, batch and pending-order path
takes the same OS-level portfolio lock, so overlapping cycles cannot submit
opposite orders.

## 2. Request and cycle paths

### Web request path

1. A dashboard request enters `momentum_trader.urls`.
2. `trading.urls` routes to `trading/views.py`.
3. Views read the portfolio ledger and the latest stored prices.
4. Operator actions (manual trade, sync, run cycle, liquidate) call the same
   service layer used by the daemon.
5. Templates render portfolio state, open orders, regime telemetry and activity.

### Automated cycle path

1. `run_autotrader` acquires the OS single-instance lock.
2. It applies schema checks, restores the connected portfolio if needed, seeds
   the SPY benchmark and refreshes V10 ETF history.
3. `AutoTraderService.run_cycle()` checks the kill switch, automation interval,
   market-hours gate and manual-liquidation cooldown.
4. In broker mode it syncs broker positions and refuses to continue if the sync
   is not confirmed.
5. `V10Engine.plan()` replays the stored QQQ history, checks freshness, sizes
   whole shares and returns one target allocation.
6. `AutoTraderService.rebalance()` acquires its cache lock and calls
   `OrderRouter.rebalance()`.
7. The router computes net deltas, sells first, then buys, and records trades.
8. `AutomationLog` and the trade audit logger record the outcome.

## 3. Strategy and sizing

`trading/services/strategy_v10.py` is a pure state machine. It receives a frame
of QQQ close, SMA50, SMA200, volatility and optional RSI fields, and returns a
`V10Decision`.

The audited defaults:

| Parameter | Value | Meaning |
|---|---|---|
| `slow_sma` | 200 | Regime trend filter |
| `fast_sma` | 50 | Dead-cross guard |
| `confirm_sessions` | 5 | Consecutive closes below SMA200 before risk-off |
| `reentry_confirm` | 3 | Consecutive closes above the re-entry band |
| `reentry_buffer` | 0.0125 | Re-entry must clear SMA200 by 1.25% |
| `vol_window` | 20 | Realised volatility window |
| `vol_calm` | 0.20 | At or below: TQQQ |
| `vol_high` | 0.32 | At or below: QLD; above: QQQ |
| `panic_vol` | 0.60 | Immediate risk-off |
| `cash_asset` | BIL | Risk-off/cash proxy |

`engine_v10.py` converts the decision into whole-share targets:

- equity comes from the portfolio's calculated total value;
- the budget is capped by `CASH_CUSHION = 0.997`;
- each target uses the latest raw close, not the adjusted close;
- a stale quote, missing quote or unaffordable target refuses the whole cycle;
- every held ticker not named by the target is queued for a sell to zero.

The engine does not persist strategy state. It replays the stored bars each
cycle, so a restart or missed cycle cannot leave a stale counter behind.

## 4. Execution and risk controls

`trading/services/order_router.py` owns:

- duplicate ticker collapsing;
- net-delta calculation (`target_shares - current_shares`);
- minimum rebalance threshold (`MIN_REBALANCE_SHARES = 2`);
- open-order symbol lockout;
- sell-before-buy sequencing;
- paper-ledger versus broker routing;
- broker-side cancellation and order status updates.

`trading/services/risk_manager.py` owns:

- 1.0x margin ceiling clamping for V10;
- cash availability after committed buys;
- concentration limits, with the V10 ETF carve-out;
- duplicate-order and in-flight-order checks;
- circuit breaker and kill-switch gates.

### Cash-only policy

The account is never intentionally leveraged. TQQQ and QLD provide embedded
fund leverage; the portfolio itself remains at or below 1.0x gross. A stale
`SystemSettings` row cannot raise the V10 margin ceiling above 1.0x.

Broker sync persists settled cash as the spending limit and ignores RegT
buying-power figures, matching the execution cap.

## 5. Data layer

Core models:

| Model | Role |
|---|---|
| `Stock` | Ticker identity and display metadata. |
| `PriceData` | Daily raw OHLC, adjusted close and volume. Unique per stock/date. |
| `Portfolio` | Cash, equity, broker identifiers, sync state and target status. |
| `Position` | Current quantity, cost basis, price and unrealised P/L. |
| `Trade` | Order lifecycle, fills, source, settlement and broker IDs. |
| `TradeFill` | Individual fill records linked to a trade. |
| `PerformanceMetric` | Historical equity snapshots for charts and guardrails. |
| `AutomationLog` | Human-readable cycle and risk event history. |
| `SystemSettings` | Execution mode, interval, strategy, kill-switch and risk settings. |

`trading/services/v10_history.py` is the readiness authority. It reports row
counts, first/last dates and missing adjusted closes for QQQ, TQQQ, QLD and BIL.
`completed_sessions_only()` prevents a live same-day Yahoo bar from being stored
as a close.

Data-path guarantees:

- Daemon boot seeds only the four V10.1 ETFs, never the retired S&P 500
  scanner universe.
- On-demand backfill runs per missing ticker (QQQ, TQQQ, QLD or BIL), with a
  bounded lookback and a cooldown.
- `expected_decision_session()` returns the just-completed session after the
  regular/early close, so a post-close cycle is not misclassified as stale.

### 23/5 overnight policy

From 2026-12-06 Nasdaq and NYSE Arca trade a 23-hour weekday session. V10.1
still reads only regular-session (09:30-16:00 ET) closes: `PriceData` rows carry
`session_kind`/`close_minute_et`, and `V10Engine` refuses any bar it cannot
prove is an RTH close. Optional overnight execution is a separate, default-off
policy (limit-only, 20:00-20:30 ET, 20:30 cancel, no bracket/OCO). See
[23-5-overnight.md](23-5-overnight.md) for the sourced design and failure modes.

## 6. Broker integration

### SnapTrade

`trading/services/snaptrade_client.py` handles user/account registration,
position and balance sync, order placement, order status and portfolio restore.
The deprecated holdings/account-details/account-orders calls are not used in the
live path; the current code uses the v2 account-information endpoints.

### Alpaca

`trading/services/alpaca_client.py` handles direct Alpaca account and position
sync plus order placement. Direct execution can be selected through the order
router or `ALPACA_DIRECT_EXECUTION=true`.

### Sync contract

A broker-mode cycle must confirm position sync. If the positions endpoint
fails, the cycle is skipped rather than sizing from local rows. Broker state and
local state can still differ between sync intervals; the dashboard timestamp
must be read as "last successful sync", not a live tick.

## 7. Web UI

The site root is the Instrument v12 UI: `trading/ui_views.py` and
`trading/ui_urls.py` render real ORM state into `trading/templates/ui/` with
`trading/static/ui/v12.css` and `v12.js` (hand-rolled CSS, SVG charts, no
Bootstrap or Chart.js):

- `desk.html` - equity, P/L, buying power, open orders, holdings, rotation
  desk, order history and operational controls.
- `account.html` - per-portfolio holdings, trades and CSV exports.
- `activity.html` - the activity feed.
- `signals.html` - signal queue and momentum columns.
- `settings.html` - execution mode, risk settings and automation controls.
- `simulator.html` - historical simulation tools.
- `universe.html` - universe and coverage.
- `how.html` - the strategy explainer.

The pre-v12 pages (`trading/views.py`, `trading/templates/trading/`) live under
`/legacy/` and are mounted only while `LEGACY_UI_ENABLED` is on (the test
suite); in production that tree 404s.

## 8. Deployment

Local Windows:

- `.venv\Scripts\python.exe manage.py migrate`
- `.venv\Scripts\python.exe manage.py runserver`
- `.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire`

Render:

- `build.sh` installs dependencies and collects static files.
- `render_start.sh` applies migrations, starts the daemon as a separate OS
  process, then runs Gunicorn; the web process never runs trading cycles.
- Set `SQLITE_PATH=/var/data/db.sqlite3` when using a persistent disk, or set
  `DATABASE_URL` for PostgreSQL.
- Health probes: `/health/`, `/healthz/`, `/api/health/`; the Render health
  check path is `/healthz/`.

## 9. Extension rules

- Add strategy variants only behind an explicit config and a scorecard update;
  do not add a second production selector.
- Keep strategy calculations pure and database-free.
- Put broker calls behind the existing service clients.
- Add canonical tests under `trading/tests/`.
- Treat the issue tracker as the source of truth for known defects. Do not
  silently change execution, data readiness or broker behavior while doing
  documentation or UI cleanup.
