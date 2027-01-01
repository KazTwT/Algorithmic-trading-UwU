# Ops runbook — config-as-code, secrets inventory, rebuild, incidents

Everything an operator needs to rebuild, rotate and recover the live service.
**No secret values live in this repo or in this document** — only variable
names, where each one is set, and how to rotate it.

Companion docs: [troubleshooting.md](troubleshooting.md) (symptom → fix),
[render_ops_evidence.md](render_ops_evidence.md) (the 2026-12-26 read-only
audit), [architecture.md](architecture.md) (process model).

## 1. Service inventory (config-as-code)

| Thing | Value | Source of truth |
|---|---|---|
| Render service | `srv-dcmtkf6k1f9s73f1tt4g` "Algorithmic trading bot" (uxw8) | Render API |
| URL | https://algorithmic-trading-bot-uxw8.onrender.com | Render API |
| Repo / branch | `KazTwT/Algorithmic-trading-UwU` · `main` · autoDeploy on commit | Render API |
| Region | `virginia` (same region as the Supabase pooler) | Render API |
| Plan | `free` — **not always-on** (spins down after ~15 min idle) | Render API |
| Instances | 1 | Render API |
| Build command | `bash build.sh` | Render API `envSpecificDetails` |
| Start command | `bash render_start.sh` | Render API `envSpecificDetails` |
| Health check | `/healthz/` (503 when DB down, daemon stale, broker sync stale) | Render API |
| Disk | **none on the live service** — the `render.yaml` disk block is not applied | Render API |
| Keepalive | `.github/workflows/keepalive.yml`, `*/5 * * * *` → `curl /healthz/` | repo |
| CI gate | `.github/workflows/quality-gates.yml` — ruff + `manage.py test trading portfolio` | repo |
| Database | Supabase pooler `aws-2-us-east-1.pooler.supabase.com` via `DATABASE_URL` | Render env (name only) |
| Suspended service | `srv-db4k5mpsrm7s7381d2dg` (xpd7) — **never resume** (two daemons, one account) | Render API |

`render.yaml` is the blueprint (plan starter, 10 GB disk at `/var/data`,
`PYTHON_VERSION`, `TRADING_SESSION_MODE`, `USE_SQLITE`, `DATABASE_URL` from a
Render Postgres). The **live** service was created in the dashboard and differs:
free plan, no disk, and its own env-var set. Treat `render.yaml` as the
documented target, not as the live state; the table above is the live state.

### Process model

- `render_start.sh`: `check --deploy` → `migrate` → `ensure_superuser` →
  `snaptrade_check` (masked) → portfolio restore → `collectstatic` → spawn
  `run_autotrader --rapid-fire --interval 5 --standalone` in a restart loop →
  `exec gunicorn --workers 1 --threads 4`.
- `manage.py` (when Render runs it with `PORT` set) does the same: pre-warm,
  migrate, ensure_superuser, snaptrade_check, collectstatic, then a supervisor
  thread runs the daemon as a **separate OS process** and gunicorn serves.
- The web process never runs trading cycles. One daemon only: the OS
  single-instance lock in `run_autotrader` (`$TMPDIR/quanttrader-locks/…`).
- The daemon is the only writer of `AutomationLog` `CYCLE_RUN` rows; the V8
  rebalance gate (`V8Engine.rebalance_due`) is anchored at `REBAL_ANCHOR`.

## 2. Secrets inventory (names only)

Live Render env vars (8, read from the Render API — names only):

| Name | What it is | Rotation | Blast radius if leaked |
|---|---|---|---|
| `SECRET_KEY` | Django signing key | Render → Environment → edit → redeploy | session/CSRF forgery; rotate and redeploy |
| `DATABASE_URL` | Supabase pooler connection string (contains the DB password) | Supabase → reset DB password → update Render env → redeploy | full DB read/write |
| `MASSIVE_API_KEY` | market-data vendor key | vendor dashboard → rotate → Render env → redeploy | data spend / quota |
| `SNAPTRADE_CLIENT_ID` | SnapTrade client id (not secret alone) | SnapTrade dashboard | — |
| `SNAPTRADE_CLIENT_SECRET` | SnapTrade consumer key | SnapTrade dashboard → copy **both** id and secret → Render env → redeploy | broker read/order authority for connected users |
| `DJANGO_SUPERUSER_USERNAME` | first operator login | Render env → redeploy | — |
| `DJANGO_SUPERUSER_EMAIL` | first operator email | Render env → redeploy | — |
| `DJANGO_SUPERUSER_PASSWORD` | first operator password | Render env → redeploy (set `DJANGO_SUPERUSER_FORCE_PASSWORD=1` for one deploy to reset an existing login) | operator login |
| `DEBUG` | `0` in production | Render env | verbose errors if `1` |

Optional names the code reads (unset on the live service today):

| Name | Purpose |
|---|---|
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `DEFAULT_FROM_EMAIL` | outbound email (password reset, digest) |
| `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` (aliases `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`) | Alpaca direct execution |
| `SNAPTRADE_USER_ID`, `SNAPTRADE_USER_SECRET`, `SNAPTRADE_ACCOUNT_ID`, `SAVED_SNAPTRADE_USER_ID`, `SAVED_SNAPTRADE_USER_SECRET`, `SAVED_SNAPTRADE_ACCOUNT_ID`, `SAVED_PORTFOLIO_NAME` | boot-time portfolio restore aliases |
| `TRADING_KILL_SWITCH`, `EMERGENCY_HALT` | emergency stop (no DB needed) |
| `PERSISTENT_DATA_DIR`, `AUDIT_LOG_DIR`, `DATA_DIR`, `BACKUP_DIR`, `SQLITE_PATH`, `USE_SQLITE` | storage paths |
| `QUANTTRADER_LOCK_NAMESPACE`, `HEALTH_COUNTER_DIR` | cross-process lock namespace, health counters |
| `TRADING_SESSION_MODE`, `ALLOWED_HOSTS`, `SECURE_HTTPS`, `PORT`, `RENDER`, `RENDER_EXTERNAL_HOSTNAME`, `RENDER_EXTERNAL_URL`, `AUTOTRADER_STANDALONE`, `AUTOTRADER_TICK_SECRET`, `TZ`, `CONN_MAX_AGE` | runtime |

Rules: never echo a value (`snaptrade_check` prints a masked client id and the
secret length only); never commit `.env`; `.env.example` carries names and
placeholders only. `trading/tests/test_ops_runbook.py` fails the build if a
secret-shaped value appears in this document or if a name the code reads is
missing from it.

## 3. Rebuild from scratch (staging)

The rebuild is scripted and tested: `trading/tests/test_rebuild_from_scratch.py`
runs the deploy pipeline against a throwaway SQLite database in a temp dir —
`check --deploy --fail-level WARNING` → `makemigrations --check --dry-run` →
`migrate --noinput` → `collectstatic --noinput` → `system_health` → a
`/healthz/` request — and asserts every step exits 0.

Manual staging rebuild:

```bash
export USE_SQLITE=1 SQLITE_PATH=/tmp/rebuild.sqlite3 DEBUG=0 SECURE_HTTPS=0
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')"
python manage.py check --deploy --fail-level WARNING
python manage.py makemigrations --check --dry-run --noinput
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py ensure_superuser          # needs DJANGO_SUPERUSER_* set
python manage.py system_health --pretty
python manage.py runserver 127.0.0.1:8000  # then GET /healthz/
```

A fresh Render rebuild is the same pipeline: the build command runs
`pip install -r requirements.lock`, `pip check`, `check --deploy`,
`makemigrations --check`; the start command runs the rest. A rebuild that
cannot reach `DATABASE_URL` must fail loudly — `render_start.sh` never falls
back to SQLite (two ledgers on one account is worse than a failed deploy).

## 4. Incident runbooks

### 4.1 Render outage (service down, 502/503, deploy stuck)

1. `curl -s https://algorithmic-trading-bot-uxw8.onrender.com/healthz/` — 503
   with `database.connected: false` is a DB incident (§4.2), not a Render one.
2. Render dashboard → uxw8 → Logs: look for the last `[Render]` line and the
   `RenderAutoTraderSupervisor` restarts.
3. Free plan: the instance spins down after ~15 min idle; the keepalive
   workflow pings every 5 min. If the workflow is disabled the service sleeps —
   re-enable it (`.github/workflows/keepalive.yml`).
4. A failed deploy: Render → Deploys → the failing step is in the build log
   (`pip check`, `check --deploy`, `makemigrations --check`). Fix forward on
   `main`; do not "roll back" by editing the running container.
5. While the web is down the daemon is down too (same container). The book is
   not traded; no action on positions. On recovery confirm `/healthz/` 200 and
   the watchdog heartbeat `age_seconds` < 60.
6. Never resume the suspended xpd7 service to "get capacity back".

### 4.2 Database outage (Supabase down / pooler unreachable)

1. `/healthz/` → 503, `database.connected: false`; the daemon logs
   `CYCLE_RUN ERROR` and refuses to plan.
2. Check Supabase status; the pooler host is `aws-2-us-east-1.pooler.supabase.com`.
3. Do **not** set `USE_SQLITE=1` on Render to "keep trading": a second ledger
   on the same broker account is a split-brain. The deploy fails loudly by
   design (`render_start.sh`).
4. When the DB returns: `/healthz/` 200, then `python manage.py system_health
   --pretty`, then confirm the next `CYCLE_RUN` row is `SUCCESS`.
5. If the DB is lost entirely: restore the latest backup
   (`python manage.py backup_database` writes to `BACKUP_DIR`; on the free plan
   there is no persistent disk, so backups are ephemeral — see §4.6).

### 4.3 Broker key rotation (SnapTrade / Alpaca)

1. Rotate in the broker dashboard first; the old secret dies immediately.
2. Render → uxw8 → Environment: update `SNAPTRADE_CLIENT_ID` **and**
   `SNAPTRADE_CLIENT_SECRET` together (a mismatched pair answers 401 code
   1076 on every read), or `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY`.
3. Redeploy. The deploy log prints the masked verdict from
   `python manage.py snaptrade_check` (`SIGNATURE OK` / `SIGNATURE REJECTED`).
4. `python manage.py snaptrade_check --portfolio-id <id>` verifies the stored
   per-user credentials; `1083` means the user secret is dead and the
   brokerage must be reconnected from the dashboard.
5. Until the verdict is `SIGNATURE OK` the daemon refuses to plan — that is
   the intended behaviour, not a bug to work around.

### 4.4 Wrong order (bad fill, wrong symbol, wrong size, duplicate)

1. Engage the kill switch first: `POST /api/kill-switch/reset/` cannot engage
   it; use the dashboard toggle or `TRADING_KILL_SWITCH=1` in the Render env
   (no DB needed) and redeploy.
2. Capture evidence: the broker order id, the `CYCLE_RUN` row, the
   `trade_execution_audit.jsonl` line, `logs/autotrader.log`.
3. Cancel the working order at the broker (dashboard → Orders → Cancel).
4. Reconcile: `python manage.py sync_portfolio` then check
   `portfolio.sync_status` is not `PARTIAL`.
5. Only then reset the kill switch. Record what happened in the incident note;
   do not delete audit sidecars.

### 4.5 Stale panel (V8 panel behind the last completed session)

1. `python manage.py refresh_v8_panel --dry-run` then `refresh_v8_panel`.
2. The cycle refuses to trade on an incomplete or stale panel by design: the
   decision session must be the previous completed NYSE session and every bar
   a proven RTH close.
3. If the vendor is throttling or down, wait — do not lower the freshness gate.
   `python manage.py check_data_integrity` and `data_integrity_report` show
   which sessions are missing.
4. `/healthz/` exposes `v8_panel.expected_session` / `last_session` / `stale`.

### 4.6 Backups on the free plan (known gap)

The live service has **no persistent disk**: `backup_database` writes to the
container filesystem and the file is lost on every deploy. There is no offsite
backup. This is a BLOCKED item — the fix is a user action (upgrade the plan to
attach a disk, or point `BACKUP_DIR` at external storage). Until then the
Supabase database is the only copy.

## 5. Change checklist

- [ ] `python manage.py check --deploy --fail-level WARNING`
- [ ] `python manage.py makemigrations --check --dry-run --noinput`
- [ ] `ruff check trading portfolio momentum_trader tools`
- [ ] `USE_SQLITE=1 SQLITE_PATH=… python manage.py test trading portfolio`
- [ ] no secret value in the diff (`git diff | grep -iE 'sk-|secret|password'`)
- [ ] `render.yaml` still matches the documented target, or the table in §1 is
      updated with the live difference
