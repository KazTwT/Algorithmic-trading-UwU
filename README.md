# QuantTrader: Strategy V10.1

A Django-based, cash-only ETF rotation system for QQQ, TQQQ, QLD, and BIL.
V10.1 is the only trading model in this repository: it holds one fund at a time,
uses no account-level margin, and reconciles the book to a single target
allocation at each session's open.

This README describes the system as it exists today. It deliberately does not
describe the retired V5/V6/V7 multi-stock scanner, the old S&P 500 universe
roadmap, or the removed scratch research scripts.

## Strategy at a glance

| Item | Current implementation |
|---|---|
| Model | Strategy V10.1 leveraged-ETF rotation |
| Universe | `QQQ`, `TQQQ`, `QLD`, `BIL` (`SPY` is the benchmark only) |
| Decision clock | Session-N close |
| Execution clock | Session-N+1 open |
| Trend gate | QQQ versus its 200-day SMA, with a 1.25% re-entry buffer |
| Volatility ladder | 20-day realised volatility: TQQQ / QLD / QQQ |
| Risk-off asset | BIL |
| Gross exposure | At most 1.0x; no account margin |
| Order style | Whole-share market orders after net-delta rebalance |
| State | Replayed from stored daily bars; no hidden strategy state |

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

- **$0 margin debt.** V10.1 is a 1.0x cash strategy. Leverage comes from TQQQ
  (3x) or QLD (2x), never from borrowing against the account.
- **One fund at a time.** The output is one target allocation, not a ranked
  basket of stocks.
- **Fresh data or no trade.** A stale decision session, a missing target quote,
  or an unconfirmed broker position sync must stop the cycle rather than size
  an order from old state.
- **Open orders lock the symbol.** A pending or partially filled order prevents
  another order for the same ticker until it settles or is explicitly
  reconciled.
- **Tests use a separate database.** The canonical suite runs against Django's
  test database with mocked broker/network paths. The known audit-log isolation
  gap is tracked as GitHub issue #2; do not assume test order activity is safe
  to inspect as live trading history.

## Stack

| Layer | Technology |
|---|---|
| Runtime | Python 3.12.8 (3.11+ supported by the codebase) |
| Web | Django 5.2+, Bootstrap 5.3, Chart.js |
| Persistence | SQLite by default; optional PostgreSQL via `DATABASE_URL` |
| Market data | Yahoo daily bars through `seed_v10_history`; Massive optional |
| Brokers | Alpaca direct API and SnapTrade aggregation |
| Serving | Gunicorn + WhiteNoise for deployment; Django development server locally |
| Analysis | pandas, NumPy |

## Repository map

```text
manage.py                     Django entrypoint and Render worker bootstrap
momentum_trader/              Django settings, URLs, WSGI/ASGI
trading/
  services/
    strategy_v10.py           Pure V10.1 regime state machine (locked rules)
    engine_v10.py             DB adapter, replay, target sizing and plan()
    autotrader.py             Cycle orchestration, rebalance and risk checks
    order_router.py           Order validation, netting and broker routing
    v10_history.py            V10 data readiness, backfill and diagnostics
    snaptrade_client.py       SnapTrade sync and execution
    alpaca_client.py          Alpaca sync and execution
    risk_manager.py           Cash, margin, concentration and kill-switch gates
  management/commands/        run_autotrader, seed_v10_history, paper cycle
  templates/trading/          Django dashboard and operational pages
  tests/                      Canonical test suite (`trading.tests`)
portfolio/                    Portfolio, Position, Trade, snapshots and ledger
docs/                         Strategy scorecard and architecture notes
```

## Quick start (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set SECRET_KEY plus any broker/data credentials you use.

.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py seed_v10_history
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test trading.tests -v 1
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

On macOS/Linux, use `python3 -m venv .venv` and `.venv/bin/python` in place of
the Windows paths.

Open <http://127.0.0.1:8000/> for the dashboard. The health probe is available
at `/health/` and `/healthz/`.

## Environment configuration

Start from [`.env.example`](.env.example). Only placeholders belong in that
file; never commit a real credential or `.env`.

| Variable | Required | Purpose |
|---|---|---|
| `SECRET_KEY` | Production | Django session/CSRF signing key. If absent, an ephemeral key is generated and sessions do not survive restarts. |
| `DEBUG` | No | `1` enables Django debug mode. Defaults to off. |
| `ALLOWED_HOSTS` | Production | Comma-separated hostnames. Defaults to localhost/testserver. |
| `DATABASE_URL` | No | PostgreSQL URL. When absent or unreachable, SQLite is used. |
| `USE_SQLITE` | No | Force SQLite with `1` even when `DATABASE_URL` is set. |
| `SQLITE_PATH` | No | SQLite file path. Defaults to `db.sqlite3` in the project root. |
| `MASSIVE_API_KEY` | Optional | Massive market-data access. |
| `SNAPTRADE_CLIENT_ID` | Broker only | SnapTrade application client ID. |
| `SNAPTRADE_CLIENT_SECRET` | Broker only | SnapTrade application client secret. |
| `APCA_API_KEY_ID` | Alpaca only | Alpaca API key ID. |
| `APCA_API_SECRET_KEY` | Alpaca only | Alpaca API secret. |
| `SAVED_SNAPTRADE_*` | Optional | Optional boot-time restore of an existing SnapTrade connection. |

Additional optional variables used by specific deployment paths are documented
with comments in `.env.example`.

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

The daemon uses an OS-level single-instance lock. A dashboard-triggered cycle is
a separate process; the cross-process rebalance lock is a known open risk
tracked as GitHub issue #1.

## Data

V10.1 needs several years of QQQ, TQQQ, QLD, and BIL bars so the 200-day SMA and
volatility windows are warm. Seed or refresh them with:

```powershell
.venv\Scripts\python.exe manage.py seed_v10_history
.venv\Scripts\python.exe manage.py seed_v10_history --gap-check
```

The live cycle also performs an on-demand backfill when it can prove the V10
history is stale. Missing target-price and post-close readiness gaps are tracked
as issues #4 and #5.

## Testing and checks

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test trading.tests -v 1
```

The current canonical suite contains 173 tests and covers the V10 state machine,
sizing, netting, broker sync gates, market calendar, signal hygiene, API
contracts, and template/CSS contracts. A separate set of root-level
`trading/tests_*.py` modules is retained for broker and UI regression coverage;
the canonical command above runs the `trading.tests` package.

For a guarded offline run, the review loop uses `mission_checks.py`, which wraps
`manage.py check` and the test suite. See `CONTRIBUTING.md`.

## Known operational risks

The following are tracked in GitHub Issues and are intentionally **not** changed
by documentation work:

- #1 cross-process rebalance locking
- #2 test writes into the production audit log
- #3 legacy S&P 500 universe hydration at daemon boot
- #4 history backfill not triggered for a missing target quote
- #5 post-close completed session classified as stale
- #6 SnapTrade RegT buying-power display versus the cash-only policy
- #7 never-synced portfolio shown as "Last synced: Just now"
- #8 legacy momentum fields and labels on the Signals page
- #9 mobile dashboard header overflow

## Deployment notes

- `build.sh` installs dependencies and collects static files for WhiteNoise.
- `render_start.sh` starts Gunicorn and the background daemon on Render.
- On Render, attach a persistent disk at `/var/data` or set `SQLITE_PATH`;
  otherwise SQLite data is lost on redeploy.
- `DATABASE_URL` is optional. If PostgreSQL is unreachable, settings fall back
  to SQLite and log a warning.
- Keep one daemon per database. The OS lock prevents duplicate daemons, but not
  overlapping web-triggered cycles (issue #1).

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
- [docs/strategy_v10_scorecard.md](docs/strategy_v10_scorecard.md) - locked
  strategy evidence and audit history
- [trading-ui-ux-spec.md](trading-ui-ux-spec.md) - historical UI design reference

## License

No license file is present in this repository. Treat it as private/internal
software unless the repository owner states otherwise.
