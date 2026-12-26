# Architecture: Strategy V8

This document maps the running system. The live book is Strategy V8
(`SystemSettings.strategy='v8'`, portfolio 4, broker mode). Strategy V10.1
(leveraged-ETF rotation) was retired on 2026-12-25 — see
[v10_retirement.md](v10_retirement.md); the lineage is V8 → V9 (candidate,
paper only). The V8 audit is [v8_backtest_audit.md](v8_backtest_audit.md) and
the written kill criteria are [v8_kill_criteria.md](v8_kill_criteria.md). For
operating policy and known risks, see [PROJECT.md](../PROJECT.md) and the
GitHub issue tracker.

## 1. High-level view

```text
+---------------------+        +-----------------------------+
| Browser dashboard   |  HTTP  | Django views / templates    |
| v12 UI (SVG charts) | -----> | trading/ui_views.py         |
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
              | V8Engine          |                     | OrderRouter       |
              | replay + sizing   |                     | netting + orders  |
              +---------+---------+                     +---------+---------+
                        |                                           |
                        v                                           v
              +-------------------+                     +-------------------+
              | trading_pricedata |                     | Paper ledger or   |
              | equity panel +    |                     | Alpaca / SnapTrade|
              | SPY/QQQ/HYG/IWM   |                     +-------------------+
              +-------------------+
```

The web process and the daemon are separate processes. They share the database
but not a process-local cache; every rebalance, batch and pending-order path
takes the same OS-level portfolio lock, so overlapping cycles cannot submit
opposite orders.

## 2. Request and cycle paths

### Web request path

1. A dashboard request enters `momentum_trader.urls`.
2. `trading.urls` routes the site root to `trading/ui_views.py` (the v12 UI);
   the pre-v12 pages in `trading/views.py` are mounted under `/legacy/` only
   while `LEGACY_UI_ENABLED` is on.
3. Views read the portfolio ledger and the latest stored prices.
4. Operator actions (manual trade, sync, run cycle, liquidate) call the same
   service layer used by the daemon.
5. Templates render portfolio state, open orders, regime telemetry and activity.

### Automated cycle path

1. `run_autotrader` acquires the OS single-instance lock.
2. It applies schema checks, restores the connected portfolio if needed, seeds
   the SPY benchmark and refreshes the V8 panel tail (`refresh_v8_panel_if_stale`).
3. `AutoTraderService.run_cycle()` checks the kill switch, automation interval,
   market-hours gate and manual-liquidation cooldown.
4. In broker mode it syncs broker positions and refuses to continue if the sync
   is not confirmed.
5. `V8Engine.plan()` replays the stored panel, checks freshness, sizes whole
   shares and returns the target book. `rebalance_due()` gates the cycle to the
   backtest's rebalance grid (anchored at `REBAL_ANCHOR`); an off-grid cycle is
   a logged no-op and a grid session is traded once
   (`SystemSettings.v8_last_rebalance_session`).
6. `AutoTraderService.rebalance()` acquires its cache lock and calls
   `OrderRouter.rebalance()`.
7. The router computes net deltas, sells first, then buys, and records trades.
8. `AutomationLog` and the trade audit logger record the outcome.

## 3. Strategy and sizing

`trading/services/strategy_v8.py` is the single source of truth: the live
engine and `manage.py backtest_v8` both call `replay()` and `select()` from it,
so a backtest number and a live plan cannot drift apart.

The audited defaults (`V8Config`):

| Parameter | Value | Meaning |
|---|---|---|
| `top_n` | 4 | Names held |
| `rank_buffer` | 40 | Incumbent kept while still inside the top 40 |
| `rebal` | 5 | Rebalance every 5 sessions on the SPY calendar |
| `signal_window` | 60 | Sessions in the t-stat signal |
| `vol_look` | 60 | Realised-vol window for the vol target |
| `target_vol` | 0.99 | Vol target |
| `look` | 85 | Beta lookback |
| `min_dollar_vol` | 1e8 | 60-session median dollar-volume floor |
| `windows` | 10..300 (11) | SPY SMA windows in the regime vote |
| `gross_ceiling` | 3.50 | Gross exposure ceiling |
| `cap_reference_ceiling` | 2.50 | Ceiling the beta caps were derived at |
| `cost_bps` | 2.5 | Cost per side |
| `financing` | 0.025 | Annual financing on the debit |

The book:

- **Signal** — a 60-session t-stat of daily returns (`mean/std * sqrt(60)`),
  z-scored across the universe each session.
- **Eligibility** — close above its own 200-session SMA, 60-session median
  dollar volume above `min_dollar_vol`, positive ATR, positive volume.
- **Selection** — top `top_n` by signal, with the `rank_buffer` keep rule.
- **Regime** — the fraction of 11 SPY SMA windows in which SPY closes above its
  own average; a continuous gross multiplier in `[0, 1]`.
- **Vol target** — 60-session realised vol of the equal-weight picks, scaled to
  `target_vol` and clipped to `[0.2, gross_ceiling]`.
- **Caps** — four beta caps (SPY 0.95, QQQ-residual 1.25, HYG-residual 0.75,
  IWM-residual 0.50), each multiplying gross by `min(1, cap/beta)`.
- **Ceiling** — gross never exceeds 3.50x; the realised average is ~1.49x.

`engine_v8.py` converts the replay into whole-share targets:

- equity comes from the portfolio's calculated total value;
- the budget is capped by `CASH_CUSHION = 0.997` and the replay's gross;
- each target uses the latest stored close;
- a stale decision session, a short cross-section, an unproven RTH close, a
  missing target quote or a book above the $10M capacity ceiling returns
  `ready=False` with a message, never a partial book;
- every held ticker not named by the target is queued for a sell to zero.

The engine does not persist strategy state. It replays the stored panel each
cycle (cached by a data fingerprint), so a restart or missed cycle cannot leave
a stale counter behind.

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

- the V8 gross ceiling and per-name weight (`gross_ceiling / top_n`) when the
  caller passes the V8 strategy context; manual orders stay on the generic
  1.0x margin ceiling and 30% concentration rule;
- cash availability after committed buys;
- duplicate-order and in-flight-order checks;
- circuit breaker and kill-switch gates.

### Leverage policy

V8 is a leveraged book: gross runs up to 3.50x and pays 2.5% financing on the
debit, inside the audit's $10M capacity ceiling. The engine's own caps are the
only place the leverage is set; the risk gate defers to them only for the V8
context.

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

`trading/services/v8_panel.py` keeps the stored V8 universe panel current. The
staged CSV panel (`data/stage_a`, `data/tsmom`, `data/refs/membership.csv`) is
a snapshot cut on one date, so the live book fetches the missing tail and
splices it onto the stored adjusted scale (Yahoo re-bases adjusted prices for
every dividend, so a raw append would print a fake return on the join date).
The refresh is a no-op when the previous completed session is already stored.

Data-path guarantees:

- `seed_v8_universe` loads the staged panel, the four reference series and the
  survivorship mask into `trading_pricedata` / `trading_indexmembership`.
- `refresh_v8_panel` fetches the missing tail and splices it onto the stored
  scale; the daemon calls it on boot and the live cycle calls it on demand when
  the stored tail is stale.
- `expected_decision_session()` returns the just-completed session after the
  regular/early close, so a post-close cycle is not misclassified as stale.

### 23/5 overnight policy

From 2026-12-06 Nasdaq and NYSE Arca trade a 23-hour weekday session. V8 reads
only regular-session (09:30-16:00 ET) closes: `PriceData` rows carry
`session_kind`/`close_minute_et`, and `V8Engine` refuses any bar it cannot
prove is an RTH close. The V10.1 overnight execution policy was retired with
V10.1; its design notes remain as historical references in
[23-5-overnight.md](23-5-overnight.md).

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

- `desk.html` - equity, P/L, buying power, open orders, holdings, order history
  and operational controls.
- `account.html` - per-portfolio holdings, trades and CSV exports.
- `activity.html` - the activity feed.
- `signals.html` - signal queue and momentum columns.
- `settings.html` - execution mode, risk settings and automation controls.
- `simulator.html` - V8 historical simulation over the research panel.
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
