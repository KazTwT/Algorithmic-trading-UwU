# Observability and operator runbook

Use this when the bot looks wrong before the market does. Every **diagnostic**
command below is read-only with respect to orders: the probes, metrics, calendar,
migration and database checks never place, cancel, or modify an order. A broker
*sync* reconciles local cash/positions but does not submit an order.

Two commands are explicitly **remediation**, not diagnostics: restarting the
daemon resumes normal trading, and the 20:30 ET policy sweep cancels any remaining
night order. Run those only after the book and broker agree; never use them to
"test" a theory.

The two probes this runbook depends on are:

```bash
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/metrics/ | python -m json.tool
```

On Windows PowerShell, use:

```powershell
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/health/).Content | ConvertFrom-Json | ConvertTo-Json -Depth 8
(Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/metrics/).Content | ConvertFrom-Json | ConvertTo-Json -Depth 8
```

`/api/health/` answers `200` when every check is healthy and `503` when the
database is unusable or automation is enabled while the daemon/broker state is
not trustworthy. `/api/metrics/` is always `200` for `GET`; it is a snapshot, not
a gate. `POST` to either probe returns `405` and changes nothing.

## State contract

The runbook and the health payload use the same state vocabulary. The regression
test `trading/tests/test_observability_runbook.py` parses this table and proves
that `/api/health/` contains every documented field and state.

| State id | `/api/health/` field | Healthy | Degraded |
| --- | --- | --- | --- |
| `daemon_asleep` | `checks.autotrader` | `running` | `asleep` |
| `broker_down` | `checks.broker_sync` | `fresh` | `stale` |
| `database_locked` | `checks.database` | `ok` | `down` |
| `schema_mismatch` | `checks.database` | `ok` | `schema_error` |
| `partial_sync` | `checks.broker_sync` | `fresh` | `partial` |
| `never_synced` | `checks.broker_sync` | `fresh` | `never_synced` |
| `session_boundary` | `session.regular_open` | `true` | `false` |

Supporting fields used in the sections below:

* `autotrader.active`, `autotrader.status`, `autotrader.last_pulse_iso`,
  `autotrader.age_seconds`, `autotrader.stage`
* `broker_sync.fresh`, `broker_sync.status`, `broker_sync.state`,
  `broker_sync.age_seconds`, `broker_sync.stale_after_seconds`,
  `broker_sync.last_attempt_ok`, `broker_sync.error_present`
* `database.connected`, `database.schema_ok`
* `trade_sync.consecutive_failures`, `order_cancels.consecutive_unconfirmed`
* `session.regular_open`, `session.overnight_window`,
  `session.overnight_entry_open`, `session.overnight_maintenance_due`
* metrics: `cycle.last_duration_seconds`, `broker.failures`,
  `broker.last_latency_ms`, `order_rejects.total`, `gate_failures.by_reason`,
  `sync.state`, `sync.age_seconds`, `sync.last_confirmed_at`

## First triage (every incident)

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/metrics/ | python -m json.tool
tail -n 100 logs/autotrader.log
```

Expected on a healthy deployment:

```text
System check identified no issues (0 silenced).
No changes detected
```

```json
{
  "status": "healthy",
  "checks": {
    "database": "ok",
    "autotrader": "running",
    "broker_sync": "fresh"
  }
}
```

HTTP `200`. The metrics payload has `"read_only": true` and
`"redaction": {"applied": true, "raw_error_text_exposed": false}`.

Do **not** paste a raw broker/driver exception into a ticket. It is redacted at
the logger, metrics and health boundaries; the metrics payload deliberately
shows only the exception class and `***` in `broker.last_error`.

## 1. Market open but the daemon is asleep

### Confirm the session and the daemon

```bash
python manage.py market_calendar
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/watchdog/status/ | python -m json.tool
```

Expected while the regular session is open and the daemon is healthy:

```text
Date: 2026-12-02 (Wednesday)
Trading day: yes
NYSE holiday: no
Early close: no
Regular session: 09:30 ET - 16:00 ET
Previous trading session: 2026-12-01
Next trading session: 2026-12-03
```

```json
{
  "status": "healthy",
  "checks": {"autotrader": "running"},
  "autotrader": {
    "active": true,
    "status": "HEALTHY",
    "stage": "sleeping",
    "age_seconds": 3.1
  },
  "session": {"regular_open": true}
}
```

If the market is open but the daemon is asleep, the same probe shows:

```json
{
  "status": "degraded",
  "checks": {"autotrader": "asleep"},
  "autotrader": {
    "active": false,
    "status": "DEAD",
    "last_pulse_iso": "2026-12-02T14:05:11+00:00",
    "age_seconds": 2412.7
  }
}
```

HTTP `503` when `auto_trading_enabled` is true. A `STALLED` status means the
heartbeat is 60–150 seconds old; `DEAD` means it is older than 150 seconds.
`OFFLINE` means no heartbeat has ever been recorded in this database.

### Confirm the process exists

POSIX:

```bash
ps -eo pid,etime,cmd | grep '[r]un_autotrader'
```

Windows PowerShell:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like '*run_autotrader*' } |
  Select-Object ProcessId, CommandLine
```

Expected: exactly one daemon process. If a second process is refused, the log
contains:

```text
[AutoTrader Singleton Lock] Another autotrader daemon is already running.
```

Do not delete a live lock file. Stop the stale process cleanly and restart.

### Restart and verify

```bash
python manage.py run_autotrader --once
```

Expected in the regular session:

```text
Executing single macro automation cycle...
Macro Cycle Result: {'success': True, ...}
```

Then re-check:

```bash
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/metrics/ | python -m json.tool
```

Expect `checks.autotrader` to return to `running`, `autotrader.age_seconds`
under 60, and `cycle.runs` to increase by one. If a cycle is skipped at the
market-hours gate, the daemon is alive but the session is closed; see section 5.

## 2. Broker is down or returning 5xx

### What the probes show

```bash
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/metrics/ | python -m json.tool
```

Expected while a broker-mode daemon is failing to confirm the book:

```json
{
  "status": "degraded",
  "checks": {"broker_sync": "stale"},
  "broker_sync": {
    "required": true,
    "fresh": false,
    "status": "OK",
    "state": "stale",
    "age_seconds": 4120.2,
    "stale_after_seconds": 2700,
    "last_attempt_ok": false,
    "error_present": true
  },
  "trade_sync": {"consecutive_failures": 3, "healthy": false}
}
```

```json
{
  "broker": {
    "requests": 7,
    "failures": 3,
    "failure_rate": 0.4286,
    "last_latency_ms": 5012.4,
    "last_error_class": "HTTPError",
    "last_error": "broker 503 token=*** account_id=***"
  },
  "sync": {
    "state": "stale",
    "fresh": false,
    "age_seconds": 4120.2,
    "failures": 3
  }
}
```

HTTP `503` while automation is enabled. The health payload never contains the
raw broker text; `error_present: true` is the signal that an explanation exists
server-side. The metrics text is already redacted (`***`).

### Confirm the local timestamps without printing the error

```bash
python manage.py shell -c "from portfolio.models import Portfolio; p=Portfolio.objects.filter(is_active=True).first(); print({'portfolio': p.name if p else None, 'sync_status': p.sync_status if p else None, 'last_synced_at': str(p.last_synced_at) if p else None, 'last_attempt_at': str(p.last_sync_attempt_at) if p and p.last_sync_attempt_at else None, 'last_attempt_ok': p.last_sync_attempt_ok if p else None, 'error_present': bool(p.broker_sync_error) if p else None})"
```

Expected:

```text
{'portfolio': 'V10 Live', 'sync_status': 'OK', 'last_synced_at': '2026-12-02 13:20:04+00:00', 'last_attempt_at': '2026-12-02 14:30:09+00:00', 'last_attempt_ok': False, 'error_present': True}
```

A `PARTIAL` status means positions came back but cash/equity/orders did not; a
stale `OK` with `last_attempt_ok: false` means the last *attempt* failed but the
old confirmation is still on disk. Neither is safe to size a rotation from.

### Reconcile once, then verify

Wait for the broker status page/incident to clear. Then, when it is safe to
read the book again:

```bash
python manage.py sync_portfolio --portfolio "V10 Live"
```

Expected:

```text
Syncing portfolio "V10 Live"
Syncing positions from SnapTrade...
Successfully synced 4 positions
Sync completed successfully
```

Then re-check health. Expect `checks.broker_sync: "fresh"`,
`broker_sync.fresh: true`, `broker_sync.error_present: false`, and HTTP `200`.
If the broker is still failing, do not substitute paper/ledger values for live
confirmation, and do not lower the freshness gate.

## 3. Database is locked or migrations do not match

### Read-only checks

```bash
python manage.py check
python manage.py showmigrations --plan
python manage.py makemigrations --check --dry-run
```

Healthy expected output:

```text
System check identified no issues (0 silenced).
[X] 0025_alter_automationlog_action
No changes detected
```

A migration mismatch shows an unapplied `[ ]` row in `showmigrations --plan`, or
`makemigrations --check` reports pending model changes. On the probe:

```json
{
  "status": "degraded",
  "checks": {"database": "schema_error"},
  "database": {
    "connected": true,
    "schema_ok": false,
    "vendor": "sqlite",
    "error": "OperationalError"
  }
}
```

HTTP `503`. A locked SQLite database instead shows:

```json
{
  "status": "unhealthy",
  "checks": {"database": "down"},
  "database": {
    "connected": false,
    "schema_ok": false,
    "vendor": "sqlite",
    "error": "OperationalError"
  }
}
```

The raw driver text (which can contain a database host or user) is not echoed.

### Find the lock holder and the migration state

```bash
tail -n 100 logs/autotrader.log | grep -i -E "database is locked|locked|migration|no such table"
```

POSIX:

```bash
lsof "$(python manage.py shell -c "from django.db import connection; print(connection.settings_dict['NAME'])")" 2>/dev/null || true
```

Windows PowerShell:

```powershell
Get-Process python | Select-Object Id, StartTime
```

Expected: one writer (the daemon) and no second long-running `manage.py` process
holding the SQLite file. A `no such table:` message with `connected: true` is a
migration/schema incident, not a network incident.

### Repair safely

1. Stop the daemon and any scheduled `manage.py` job.
2. Back up the database file and `logs/`.
3. If a migration is missing:

   ```bash
   python manage.py migrate
   python manage.py showmigrations --plan
   ```

   Expected: every row is `[X]`, ending with the current migration.

4. If the database itself is corrupt, restore the last known-good backup; do not
   delete the live database to clear a lock.
5. Restart with `python manage.py run_autotrader --once`, then verify
   `checks.database: "ok"` and HTTP `200`.

## 4. Partial broker sync (positions present, cash or total missing)

### What the probes show

```bash
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
curl -s http://127.0.0.1:8000/api/metrics/ | python -m json.tool
```

```json
{
  "status": "degraded",
  "checks": {"broker_sync": "partial"},
  "broker_sync": {
    "required": true,
    "fresh": false,
    "status": "PARTIAL",
    "state": "partial",
    "error_present": true
  }
}
```

```json
{
  "sync": {
    "state": "partial",
    "fresh": false,
    "age_seconds": 95.4,
    "error_present": true
  }
}
```

HTTP `503` while automation is enabled. This is deliberate: a rotation sized
from positions without confirmed cash/equity is not the audited V10.1 book.

### Prove which half is missing without printing balances

```bash
python manage.py shell -c "from portfolio.models import Portfolio; p=Portfolio.objects.filter(is_active=True).first(); print({'portfolio': p.name if p else None, 'positions_present': p.positions.filter(quantity__gt=0).exists() if p else None, 'cash_present': bool(p.current_cash is not None) if p else None, 'total_present': bool(p.total_value is not None) if p else None, 'broker_equity_present': bool(p.broker_total_equity is not None) if p else None, 'buying_power_present': bool(p.broker_buying_power is not None) if p else None, 'sync_status': p.sync_status if p else None, 'last_synced_at': str(p.last_synced_at) if p else None, 'error_present': bool(p.broker_sync_error) if p else None})"
```

Expected example for the documented failure:

```text
{'portfolio': 'V10 Live', 'positions_present': True, 'cash_present': True, 'total_present': True, 'broker_equity_present': False, 'buying_power_present': False, 'sync_status': 'PARTIAL', 'last_synced_at': '2026-12-02 14:18:41+00:00', 'error_present': True}
```

The exact missing half is reported by the persisted explanation, which stays
server-side. Do not copy it into chat or a ticket without redaction.

### Reconcile and verify

```bash
python manage.py sync_portfolio --portfolio "V10 Live"
```

A complete sync ends with `Successfully synced N positions` and health returns
`checks.broker_sync: "fresh"`, `broker_sync.status: "OK"`,
`broker_sync.error_present: false`. If it stays `PARTIAL`, leave the daemon in
its fail-closed state and fix the broker endpoint; do not hand-edit cash or
total to “make it trade”.

## 5. The 23/5 session boundary

V10.1 signals from the **16:00 ET RTH close only**. The optional guarded night
book is a separate execution path, not a second daily bar.

### Commands

```bash
python manage.py market_calendar
python manage.py overnight_preflight
curl -s http://127.0.0.1:8000/api/health/ | python -m json.tool
```

Expected at a healthy pre-close (for example 15:55 ET):

```text
Regular session: 09:30 ET - 16:00 ET
[OK] overnight_window: phase=pre_entry, entry_open=False, ...
```

```json
{
  "checks": {"autotrader": "running"},
  "session": {
    "regular_open": true,
    "overnight_window": "pre_entry",
    "overnight_entry_open": false,
    "next_market_open": "Thu Dec 03 at 09:30 AM ET"
  }
}
```

At 20:00–20:30 ET the health page flips to:

```json
{
  "session": {
    "regular_open": false,
    "overnight_window": "entry",
    "overnight_entry_open": true,
    "overnight_maintenance_due": false
  }
}
```

Only a `LIMIT` / `DAY` / `extended_hours=True` order without a bracket is legal
in that window. Any gate refusal is visible in metrics, never as a secret:

```json
{
  "gate_failures": {
    "total": 2,
    "by_reason": {
      "OVERNIGHT_SPREAD_TOO_WIDE": 1,
      "UNVERIFIED_RTH_CLOSE": 1
    }
  }
}
```

At 20:30 ET the close signal has already been fixed; the sweep cancels any
remaining night order:

```bash
python manage.py run_autotrader --once
```

Expected:

```text
20:30 ET overnight cutoff: 1 night order(s) cancelled; V10.1 re-armed for 09:30.
```

If no night order remained:

```text
20:30 ET overnight cutoff: no night orders remained open; V10.1 re-armed for 09:30.
```

The health page then shows `session.overnight_window: "after_entry"` (or
`"closed"` on a weekend/holiday) and `overnight_maintenance_due` true only
during the 20:30–21:00 cleanup window.

### Next open

At 09:30 ET the regular session reopens:

```json
{
  "session": {
    "regular_open": true,
    "overnight_window": "closed",
    "overnight_entry_open": false
  },
  "checks": {"autotrader": "running"}
}
```

Expected log sequence:

```text
[RapidFire] Macro execution interval elapsed. Executing full V10.1 rebalance...
[AutoTrader] V10.1 target=... equity=$... cash=$... buying_power=$... mode=broker
```

`cycle.runs` and `cycle.last_duration_seconds` advance in `/api/metrics/`. The
decision still uses the N-1 RTH close → N open contract. A missing or unproven
session is `checks.broker_sync`/`v10_data` evidence to fail closed, never a
reason to lower SMA200 + 1.25 %, the 20-day vol ladder, or cash-only sizing.

## Escalation

1. Preserve `logs/`, `data/`, the audit JSONL and its sidecars; do not delete
   evidence to clear an alert.
2. Record the health snapshot, the metrics snapshot, the exact `CYCLE_RUN` /
   `[Overnight]` code, and the broker order id (order ids are not secrets).
3. Keep the kill switch engaged until the local book and the broker agree.
4. Re-run `python manage.py check`, `python manage.py makemigrations --check
   --dry-run`, and the full `python manage.py test trading portfolio` gate
   before declaring the incident closed.
