# QuantTrader: Strategy V8 and V10.1

A Django-based trading system with two engines over one ledger:

- **Strategy V8** — cross-sectional momentum over a US equity panel. It is the
  live book since 2026-12-21 (`SystemSettings.strategy='v8'`, portfolio 4,
  broker mode): TOP_N=4, a 60-session t-stat signal, an 11-window SPY regime
  vote, a 0.99 volatility target, four beta caps and a 3.50x gross ceiling.
- **Strategy V10.1** — cash-only leveraged-ETF rotation over QQQ, TQQQ, QLD and
  BIL. Still selectable in Settings; it holds one fund at a time and never
  borrows against the account.

The V8 headline (53.80% CAGR / 1.486 Sharpe / −25.85% max drawdown / 88.8%
bootstrap survival, $100k → $4.75M) is a **backtest**, not live performance.
The audit behind it is [docs/v8_backtest_audit.md](docs/v8_backtest_audit.md);
the written kill criteria are
[docs/v8_kill_criteria.md](docs/v8_kill_criteria.md).

This README describes the system as it exists today. It deliberately does not
describe the retired V5/V6/V7 multi-stock scanner, the old S&P 500 universe
roadmap, or the removed scratch research scripts.

## Strategy at a glance

| Item | V8 (live book) | V10.1 |
|---|---|---|
| Model | Cross-sectional momentum | Leveraged-ETF rotation |
| Universe | staged US equity panel (`data/stage_a`) plus SPY/QQQ/HYG/IWM references | `QQQ`, `TQQQ`, `QLD`, `BIL` (`SPY` benchmark only) |
| Signal | 60-session t-stat rank, hold until out of the top 40 | QQQ versus its 200-day SMA, 1.25% re-entry buffer |
| Sizing | 0.99 vol target, four beta caps (SPY 0.95, QQQ 1.25, HYG 0.75, IWM 0.50) | 20-day realised vol ladder: TQQQ / QLD / QQQ, else BIL |
| Gross exposure | up to 3.50x, 2.5% financing on the debit | at most 1.0x, no account margin |
| Rebalance | every 5 sessions on the SPY calendar | every session, net-delta |
| Decision clock | Session-N close | Session-N close |
| Execution clock | Session-N+1 open | Session-N+1 open |
| Order style | Whole-share market orders after net-delta rebalance | Whole-share market orders after net-delta rebalance |
| State | Replayed from stored daily bars; no hidden strategy state | Replayed from stored daily bars; no hidden strategy state |

## How V8 decides

1. **Build the cross-section.** The engine reads adjusted daily bars from
   `trading_pricedata` — the staged panel loaded by `seed_v8_universe` plus the
   tail spliced on by `refresh_v8_panel` — and the four reference series
   SPY/QQQ/HYG/IWM.
2. **Rank and hold.** Names are scored on a 60-session t-stat; a holding is kept
   until it drops out of the top 40 (`rank_buffer`), so the book trades a
   hold-until-you-drop-out rule rather than a pure top-4 churn.
3. **Vote the regime.** An 11-window SPY SMA vote sets the exposure multiplier
   and a 0.99 volatility target sizes the book.
4. **Cap the betas.** Four beta caps — SPY 0.95, QQQ-residual 1.25,
   HYG-residual 0.75, IWM-residual 0.50 — are derived from the 2.50x reference
   book and applied at the 3.50x ceiling.
5. **Rebalance every 5 sessions.** Costs are 2.5 bp per side and financing is
   2.5% a year on negative cash. The engine fails closed: a short cross-section,
   an unproven RTH close, a stale decision session or a book above the $10M
   capacity ceiling returns `ready=False` with a message, never a partial book.
   The live cycle runs every `execution_interval_minutes` but only trades the
   grid: an off-grid cycle is a no-op, and a grid session is traded once
   (`SystemSettings.v8_last_rebalance_session`).

## How V10.1 decides

1. **Load completed sessions.** The engine reads adjusted daily bars from
   `trading_pricedata`. A same-day bar is not used as a close until the session
   has completed.
2. **Classify the QQQ regime.** The state machine uses a 200-day SMA and a
   20-day volatility estimate. It requires five consecutive closes below the
   SMA200 (or a volatility panic, or a 50/200-day dead cross) before going to
   cash. Re-entry requires three consecutive closes at least 1.25% above the
   SMA200.
3. **Pick one target.** The ladder maps volatility to one fund:
   - `CALM`: vol20 <= 20% -> 100% TQQQ
   - `ELEVATED`: vol20 <= 32% -> 100% QLD
   - `CHOPPY`: vol20 > 32% -> 100% QQQ
   - `RISK_OFF`: 100% BIL
4. **Size in whole shares.** Sizing uses the latest raw close and a 99.7% cash
   cushion. It never intentionally spends more than the account's equity.
5. **Rebalance the net delta.** The execution layer sells first, then buys,
   collapses duplicate ticker rows, skips deltas below two shares, and locks a
   symbol that already has an open order.

The optional DIP sleeve, fast-SMA exit, volatility hysteresis, and multi-slot
split are present in the configuration surface but are off at the audited
defaults. The locked defaults live in
`trading/services/strategy_v10.py` (`DEFAULT_V10_CONFIG`).

## Operating rules

- **V10.1 never borrows.** It is a 1.0x cash strategy: leverage comes from TQQQ
  (3x) or QLD (2x), never from borrowing against the account, and its output is
  one target allocation rather than a ranked basket.
- **V8 is a leveraged book.** Gross runs up to 3.50x with 2.5% financing charged
  on the debit; the audit's capacity ceiling is $10M.
- **Fresh data or no trade.** A stale decision session, a missing target quote,
  or an unconfirmed broker position sync must stop the cycle rather than size
  an order from old state.
- **Open orders lock the symbol.** A pending or partially filled order prevents
  another order for the same ticker until it settles or is explicitly
  reconciled.
- **Tests use a separate database.** The canonical suite runs against Django's
  test database with mocked broker/network paths, and audits are redirected to a
  temp runtime so tests never append to the production trade audit log.

## Overnight (23/5) and execution quality (V10.1 book)

The guarded overnight book is **off by default**. When enabled in Settings, it
may submit only simple LIMIT orders in the 20:00-20:30 ET window, using a fresh
two-sided quote and a verified prior RTH close; every remaining night order is
cancelled at 20:30 ET. Night orders are LIMIT-only with DAY time-in-force;
MARKET, bracket/OCO/OTO, and stop/trailing orders are never sent into the night
book. Before enabling it, run
`python manage.py overnight_preflight`; the read-only check verifies the broker
connection, quote feed, current window, and a proven RTH close for every V10
ticker. See
[docs/23-5-overnight.md](docs/23-5-overnight.md) for the policy and
[docs/overnight-asymmetry.md](docs/overnight-asymmetry.md) for the measured
asymmetry.

Every broker fill records the decision reference, submit reference, realized
slippage, and the cap-breach alert state (25 bps default). Use
`python manage.py execution_quality_report --json` or
[docs/execution-quality.md](docs/execution-quality.md) for the report and
[docs/23-5-execution-economics.md](docs/23-5-execution-economics.md) for the
cost model.

## Stack

| Layer | Technology |
|---|---|
| Runtime | Python 3.15.0 (matches `.python-version` and the resolved lock) |
| Web | Django 6.1 (pinned in `requirements.lock`), the hand-rolled v12 UI (`trading/static/ui/v12.css`, `v12.js`, SVG charts) |
| Persistence | SQLite by default; optional PostgreSQL via `DATABASE_URL` |
| Market data | Yahoo daily bars through `seed_v10_history` / `refresh_v8_panel`; Massive optional |
| Brokers | Alpaca direct API and SnapTrade aggregation |
| Serving | Gunicorn + WhiteNoise for deployment; Django development server locally |
| Analysis | pandas, NumPy |

## Repository map

```text
manage.py                     Django entrypoint and Render worker bootstrap
momentum_trader/              Django settings, URLs, WSGI/ASGI
trading/
  services/
    strategy_v8.py            Pure V8 cross-sectional momentum arithmetic (locked rules)
    engine_v8.py              V8 DB adapter: panel replay, sizing and plan()
    v8_panel.py               Fetch and splice the V8 panel tail onto the stored scale
    v8_decay.py               Read-only V8 decay monitor and kill criteria
    v8_friction.py            V8 cost model (cost_bps_at(nav))
    strategy_v10.py           Pure V10.1 regime state machine (locked rules)
    engine_v10.py             DB adapter, replay, target sizing and plan()
    autotrader.py             Cycle orchestration, rebalance and risk checks
    order_router.py           Order validation, netting and broker routing
    v10_history.py            V10 data readiness, backfill and diagnostics
    snaptrade_client.py       SnapTrade sync and execution
    alpaca_client.py          Alpaca sync and execution
    risk_manager.py           Cash, margin, concentration and kill-switch gates
  ui_views.py / ui_urls.py    Instrument v12 pages mounted at the site root
  views.py / urls.py          Pre-v12 pages, mounted under /legacy/ only in tests
  management/commands/        run_autotrader, seed_v8_universe, refresh_v8_panel, ...
  templates/ui/               v12 page templates (desk, accounts, signals, ...)
  static/ui/                  v12.css, v12.js, Inter font, favicons
  templates/trading/          Pre-v12 dashboard and operational pages
  tests/                      Canonical test suite (`trading.tests`)
portfolio/                    Portfolio, Position, Trade, snapshots and ledger
docs/                         Strategy audits, scorecards and architecture notes
```

## Quick start (Windows PowerShell)

```powershell
py -3.15 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.lock
Copy-Item .env.example .env
# Edit .env and set SECRET_KEY plus any broker/data credentials you use.
# The dev server below is plain HTTP: set SECURE_HTTPS=0 for local runs.
# Render (HTTPS) keeps the default SECURE_HTTPS=1.

.venv\Scripts\python.exe manage.py migrate --noinput
# One-time operator login: every page and API requires authentication.
.venv\Scripts\python.exe manage.py createsuperuser
.venv\Scripts\python.exe manage.py seed_v10_history
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test trading portfolio -v 1 --shuffle=1729
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

On macOS/Linux, use `python3 -m venv .venv` and `.venv/bin/python` in place of
the Windows paths.

Open <http://127.0.0.1:8000/> for the dashboard. The health probe is available
at `/health/` and `/healthz/`; anonymous probes get the liveness-only payload
(`status`, `timestamp`, `database.connected`, `database.schema_ok`) and the
full diagnostics require an authenticated operator session.

On Render there is no interactive shell for `createsuperuser`. Set
`DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_PASSWORD`, and
`DJANGO_SUPERUSER_EMAIL` in the service environment; `build.sh` and
`render_start.sh` run `manage.py ensure_superuser`, which creates the operator
only when missing and never resets an existing password (set
`DJANGO_SUPERUSER_FORCE_PASSWORD=1` for one deploy if a reset is intended).

## Management commands

| Command | Purpose |
|---|---|
| `run_autotrader` | Long-lived daemon: cycles, pending-order evaluation, risk and overnight maintenance. |
| `seed_v10_history` | Fetch/repair the four V10 ETFs' adjusted RTH daily history. |
| `run_v10_paper_cycle` | Dry-run the V10.1 plan and share deltas; never submits an order. |
| `backtest_v8` | Replay Strategy V8 over the staged CSV panel and compare to the published headline. |
| `seed_v8_universe` | Load the V8 universe (stage_a panel, four reference series, survivorship mask) into `trading_pricedata` / `trading_indexmembership`. |
| `refresh_v8_panel` | Fetch the missing tail of the V8 universe panel from Yahoo and splice it onto the stored scale. |
| `refresh_research_panel` | Append the missing tail to the staged research CSVs (`data/stage_a`, `data/tsmom`) from Yahoo, on each file's own adjusted scale. |
| `backfill_equity_history` | Fill `EquitySnapshot` from the broker's own account-value history (SnapTrade balance history, Alpaca portfolio history fallback) so the desk hero has a dated equity curve. |
| `execution_quality_report` | Print realized slippage versus the decision reference. |
| `v8_decay_report` | Read-only V8 decay report: the four written kill criteria (drawdown, tracking gap, slippage drift, capacity) and their status. |
| `v8_forward_report` | Read-only pre-registered V8 forward-test read (`docs/v8_forward_test.md`): forward sessions elapsed, and the decision rule at the decision date. Computes nothing before the interim date. |
| `overnight_preflight` | Read-only broker/quote-feed/window/RTH-close check before enabling 23/5. |
| `market_calendar` | Read-only trading-day, holiday, session-window and adjacent-session diagnostic. |
| `v10_readiness` | Read-only V10 expected-session, per-ticker gap and repair-window diagnostic. |
| `verify_audit_trail` | Read-only SHA-256 audit-chain verification; caches status for `/healthz/`. |
| `system_health` | Read-only shell copy of the `/health/` probe payload; exits non-zero when degraded. |
| `snaptrade_check` | Read-only SnapTrade key check: prints a masked client id and reports whether the API accepted the request signature. |
| `check_data_integrity` | Read-only ledger/settings/V10-history audit. |
| `universe_audit` | Read-only stock-universe audit: size, empty/raw-only rows, symbol duplicates, bundled coverage. |
| `ensure_superuser` | Create the first operator from `DJANGO_SUPERUSER_*` on deploy. |
| `backup_database` | Write a gzipped JSONL database dump plus manifest, prune old backups, optionally run the restore drill (`--verify`). |
| `restore_drill` | Restore a backup into a scratch SQLite database, compare row counts with the manifest, exit non-zero on mismatch. |
| `sync_portfolio` | Reconcile one portfolio with the connected broker. |
| `pull_massive_data` | Backfill daily bars from the Massive provider. |
| `backfill_data` | Retired momentum-scanner backfill, kept for research only. |
| `update_momentum_scores` | Retired scanner scoring, kept for research only. |
| `cleanup_zero_quantity_trades` | One-off cleanup of legacy zero/negative-quantity rows. |
| `flush_demo_data` | Remove demo rows from a development database. |

## Environment configuration

Start from [`.env.example`](.env.example). Only placeholders belong in that
file; never commit a real credential or `.env`.

| Variable | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | Production | Django session/CSRF signing key. If absent, an ephemeral key is generated and sessions do not survive restarts. |
| `DJANGO_SUPERUSER_USERNAME` / `DJANGO_SUPERUSER_PASSWORD` / `DJANGO_SUPERUSER_EMAIL` | Deploy | First operator login: `ensure_superuser` creates it from these variables on Render. |
| `DJANGO_SUPERUSER_FORCE_PASSWORD` | Deploy (one-off) | `1` resets an existing operator password from the deploy environment; omit otherwise. |
| `DEBUG` | No | `1` enables Django debug mode. Defaults to off. |
| `ALLOWED_HOSTS` | Production | Comma-separated hostnames. Defaults to localhost/testserver. |
| `DATABASE_URL` | No | PostgreSQL URL. When set (and `USE_SQLITE` is not `1`) it is authoritative; an unreachable database fails startup instead of silently using SQLite. |
| `USE_SQLITE` | No | `1` forces the local SQLite ledger even when `DATABASE_URL` is set. |
| `TRADING_SESSION_MODE` | No | `regular` (default), `extended`, or `twenty_three_hour` test window. |
| `ALPACA_DIRECT_EXECUTION` | Alpaca direct | `true` routes execution through the Alpaca API. |
| `SQLITE_PATH` | No | SQLite file path. Defaults to `db.sqlite3` in the project root. |
| `MASSIVE_API_KEY` | Optional | Massive market-data access. |
| `SNAPTRADE_CLIENT_ID` | Broker only | SnapTrade application client ID. |
| `SNAPTRADE_CLIENT_SECRET` | Broker only | SnapTrade application client secret. |
| `APCA_API_KEY_ID` | Alpaca only | Alpaca API key ID. |
| `APCA_API_SECRET_KEY` | Alpaca only | Alpaca API secret. |
| `SAVED_SNAPTRADE_*` | Optional | Optional boot-time restore of an existing SnapTrade connection. |
| `SNAPTRADE_USER_ID` / `SNAPTRADE_USER_SECRET` / `SNAPTRADE_ACCOUNT_ID` | Optional | Non-`SAVED_` aliases accepted by the boot-time portfolio restorer. |
| `ALPACA_OVERNIGHT_QUOTE_FEED` | Overnight only | Alpaca quote feed for the 20:00-20:30 ET book: `overnight` (default/free) or `boats` (paid). |
| `TRADING_KILL_SWITCH` | No | `1`/`true` halts all order emission without touching the database or filesystem. |
| `EMERGENCY_HALT` | No | Alias for `TRADING_KILL_SWITCH`. |
| `AUDIT_LOG_DIR` | No | Directory for the hash-chained `trade_execution_audit.jsonl`. Defaults to `/var/data/logs` when the persistent disk exists, else `logs/`. |
| `DATA_DIR` | No | Directory for runtime snapshots. Defaults to `/var/data/data` when the persistent disk exists, else `data/`. |
| `BACKUP_DIR` | No | Directory for the nightly gzipped JSONL database dumps and their manifests. Defaults to `DATA_DIR/backups`. |
| `PERSISTENT_DATA_DIR` | No | Root of the persistent data mount used to derive the audit/data defaults (default `/var/data`). |
| `QUANTTRADER_LOCK_NAMESPACE` | No | Overrides the cross-process lock namespace; use only when two interpreters must agree on a lock for the same database. |

All of the variables above are also listed with comments in `.env.example`.

## Running the trader

The web dashboard and the background trader are separate processes:

```powershell
# Terminal 1: web dashboard
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000

# Terminal 2: autonomous cycle loop
.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire
```

On Windows, the checked-in launchers apply pending migrations first:

- `Start-Web-And-Trader.bat` starts the web server and the daemon.
- `Start-Autonomous-Trader.bat` starts the daemon only.

The daemon uses an OS-level single-instance lock, and every rebalance path
(daemon, dashboard, batch execution, pending-order fills) shares the
cross-process portfolio lock, so overlapping cycles cannot submit opposite
orders.

## Data

V10.1 needs several years of QQQ, TQQQ, QLD, and BIL bars so the 200-day SMA and
volatility windows are warm. Seed or refresh them with:

```powershell
.venv\Scripts\python.exe manage.py seed_v10_history
.venv\Scripts\python.exe manage.py seed_v10_history --gap-check
```

The live cycle also performs an on-demand backfill when it can prove the V10
history is stale. Missing target-price, post-close readiness, mid-window gaps,
and history-upsert behavior are covered by regression tests in
`trading/tests/`.

V8 reads its cross-section out of `trading_pricedata` as well. The staged panel
(`data/stage_a`, `data/tsmom`, `data/refs/membership.csv`) is gitignored, so it
has to be staged on the host first:

```powershell
.venv\Scripts\python.exe manage.py seed_v8_universe
.venv\Scripts\python.exe manage.py refresh_v8_panel
.venv\Scripts\python.exe manage.py backtest_v8
```

## Testing and checks

```powershell
.venv\Scripts\python.exe manage.py check
$env:USE_SQLITE="1"; .venv\Scripts\python.exe manage.py test trading portfolio -v 1 --shuffle=1729
```

`USE_SQLITE=1` is required when `.env` carries a `DATABASE_URL`: without it
Django tries to create the test database on the remote PostgreSQL and the run
hangs before the first test. The test database is in-memory SQLite either way.

`manage.py test trading portfolio` is the canonical guarded suite: it runs the
`trading.tests` package plus the root-level broker/UI regression modules. The
suite covers the V10 state machine, sizing, netting, broker sync gates, market
calendar, data readiness, signal hygiene, API contracts, security and
template/CSS contracts.

`manage.py check` plus the full test command above are the release gate. See
`CONTRIBUTING.md`.

## Deployment notes

- `build.sh` installs dependencies and collects static files for WhiteNoise.
- `render_start.sh` starts the autotrader daemon as its own OS process (restarted
  if it exits) and then runs Gunicorn; the web process never runs trading cycles.
- Render health check path: `/healthz/` (503 when the database is down or the
  daemon heartbeat is stale while auto-trading is enabled).
- On Render, attach a persistent disk at `/var/data` or set `SQLITE_PATH`;
  otherwise SQLite data is lost on redeploy.
- `DATABASE_URL` is optional. When configured it is authoritative: an
  unreachable PostgreSQL fails startup rather than falling back to a second
  SQLite ledger. Set `USE_SQLITE=1` to explicitly choose SQLite.
- Keep one daemon per database. The OS lock prevents duplicate daemons and the
  shared portfolio lock prevents overlapping web-triggered cycles.

## Security

- Never commit `.env`, `db.sqlite3`, audit logs, broker account numbers, or API
  keys.
- `.env.example` contains placeholders only.
- Rotate any credential that has ever appeared in a tracked file or log.
- Treat `logs/`, `data/`, `tmp/`, `scratch/`, and `.agents/` as local runtime
  state. They are ignored and must remain untracked.

## Documentation

- [PROJECT.md](PROJECT.md) - project charter, scope and module ownership
- [CONTRIBUTING.md](CONTRIBUTING.md) - development, testing and review workflow
- [docs/architecture.md](docs/architecture.md) - request, data and execution flows
- [docs/v8_backtest_audit.md](docs/v8_backtest_audit.md) - the V8 backtest audit:
  look-ahead, data, rebuild, frictions, survivorship and decomposition
- [docs/v8_kill_criteria.md](docs/v8_kill_criteria.md) - the written V8 decay
  criteria (drawdown, tracking gap, slippage drift, capacity) and what to do
- [docs/v8_forward_test.md](docs/v8_forward_test.md) - the pre-registered V8
  forward test: `rebal 7` and the 60-day t-stat window, window, dates and bar
- [docs/settings_defaults_audit.md](docs/settings_defaults_audit.md) - every
  `SystemSettings` default checked against both live engines
- [docs/strategy_v10_scorecard.md](docs/strategy_v10_scorecard.md) - locked
  strategy evidence and audit history
- [docs/23-5-overnight.md](docs/23-5-overnight.md) - guarded 23/5 overnight
  window, quote gates and 20:30 cutoff
- [docs/23-5-execution-economics.md](docs/23-5-execution-economics.md) -
  overnight execution economics and cost assumptions
- [docs/execution-quality.md](docs/execution-quality.md) - decision-reference
  slippage, cap alerts and reporting
- [docs/overnight-asymmetry.md](docs/overnight-asymmetry.md) - measured
  overnight/regular-session asymmetry
- [docs/troubleshooting.md](docs/troubleshooting.md) - operator runbook for
  daemon, sync, health, overnight, audit and configuration failures
- [docs/dependencies.md](docs/dependencies.md) - pinned versions, the weekly
  dependency-rot run and the yearly upgrade window
- [trading-ui-ux-spec.md](trading-ui-ux-spec.md) - historical UI design reference

## License

No license file is present in this repository. Treat it as private/internal
software unless the repository owner states otherwise.
