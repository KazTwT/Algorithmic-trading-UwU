# Operator troubleshooting runbook

Use this when the dashboard looks wrong, the daemon goes quiet, or a health
probe returns 503. Start with the read-only checks; never disable risk gates or
the kill switch to "make it trade".

## First triage

```bash
python manage.py check
python manage.py check --deploy
curl -s http://127.0.0.1:8000/healthz/ | python -m json.tool
tail -n 100 logs/autotrader.log
```

Local `runserver` speaks plain HTTP. If `SECURE_HTTPS` was left at its
`DEBUG=0` default of `1`, the probe returns a `301` redirect to `https://` and
`json.tool` fails; set `SECURE_HTTPS=0` in `.env` for local HTTP runs (leave it
at `1` behind the Render HTTPS proxy).

`/healthz` returns 503 when the database is down, the autotrader heartbeat is
stale/dead while auto-trading is enabled, or broker-mode sync is stale/partial.
Anonymous probes get the liveness-only payload (`status`, `timestamp`,
`database.connected`, `database.schema_ok`); the full diagnostics payload
(`broker_sync`, `audit_lock_degraded`, data readiness, position count) needs an
authenticated operator session, or run `python manage.py system_health --pretty`
from the shell. `broker_sync` in the full payload shows `fresh`, `status`,
`age_seconds`, and `stale_after_seconds`; `audit_lock_degraded` counts writes
that could not take the cross-process audit lock. `/api/watchdog/status/` is
operator telemetry and requires login.

## Web process vs daemon

The web process never runs trading cycles. `manage.py` (the Render start command)
spawns `run_autotrader --standalone` as a child OS process and restarts it after a
non-zero exit; `render_start.sh` runs the same loop in the background before
Gunicorn. If the daemon is down, `/healthz/` returns 503 while auto-trading is
enabled — check `logs/autotrader.log` and the `RenderAutoTraderSupervisor` lines
in the web log. The Render health check path is `/healthz/`.

## Daemon will not start: single-instance lock

The command holds an OS-level lock under the system temp directory
(`$TMPDIR/quanttrader-locks/<hash>.lock`, keyed by the database it trades). A
second process exits with:

```text
[AutoTrader Singleton Lock] Another autotrader daemon is already running.
```

Check for another `run_autotrader` process first. The OS releases the lock when
the last process holding the file description exits. A forked worker can keep
that description open after the daemon exits, so `run_autotrader` reclaims
the lock itself when the watchdog heartbeat is stale (nothing is pulsing) and
logs `stale lock reclaimed`. Do **not** delete the lock file while a pulsing
daemon is alive: removing a locked file can let two POSIX processes lock
different inodes.

## `CYCLE_RUN ERROR` / stale V10 history

Typical messages: `stale data`, `missing trading session`, `unadjusted close`,
or `NO_MARKET_PRICE`.

```bash
python manage.py seed_v10_history --gap-check
python manage.py shell -c "from trading.services.v10_history import history_diagnostics, refresh_v10_history_if_stale; print(history_diagnostics()); print(refresh_v10_history_if_stale())"
```

The cycle refuses to trade on incomplete or stale QQQ/TQQQ/QLD/BIL history by
design. Repair the missing sessions; do not lower the freshness gate.

## Kill switch engaged

The switch is active if `TRADING_KILL_SWITCH`/`EMERGENCY_HALT` is set, the
runtime kill-switch file exists, or `SystemSettings.kill_switch_active` is true.

```bash
python manage.py shell -c "from trading.services.risk_manager import get_risk_manager; print(get_risk_manager().is_kill_switch_active())"
```

Reset only after reviewing the incident:

```bash
curl -X POST http://127.0.0.1:8000/api/kill-switch/reset/
```

The reset URL cannot engage the switch. The toggle URL requires an explicit
`action=engage` or `action=reset`; missing/unknown actions return 400.

## Broker sync is `PARTIAL` or health returns 503

A partial sync means positions, cash/equity, or orders were not all confirmed;
the daemon intentionally refuses to plan. Check `portfolio.sync_status`,
`last_synced_at`, and `_broker_sync_error` in the daemon log. Then use the
dashboard's **Sync Broker** action or:

```bash
curl -X POST http://127.0.0.1:8000/portfolio/<id>/sync/
```

If the broker endpoint is down, wait for it; paper/ledger values are not a
substitute for live broker confirmation.

## Overnight orders are refused

The 20:00-20:30 ET book is limit-only and requires a fresh two-sided quote plus
a verified prior RTH close. Common codes: `NO_QUOTE`, `WIDE_SPREAD`,
`STALE_OVERNIGHT_QUOTE`, `STALE_VERIFIED_CLOSE`. Check
`ALPACA_OVERNIGHT_QUOTE_FEED` (`overnight` free, `boats` paid) and the broker
quote feed. If a sell leg cannot be placed, the funded buy is skipped by design.

At 20:30 ET the cutoff cancels remaining night orders. A `CYCLE_RUN ERROR`
naming an order that could not be cancelled means it may still be working:
cancel it at the broker and verify the position before the next session.

## Audit trail is invalid or lock-degraded

```bash
python manage.py verify_audit_trail
python manage.py verify_audit_trail --json
```

The command is read-only (it does not repair a torn tail), exits non-zero when the
chain is invalid, and caches the result under `audit_chain_status`, which
`/healthz/` exposes as `audit_chain` and uses to degrade the probe.

A torn final JSONL line is quarantined to `trade_execution_audit.jsonl.corrupt`
and the chain continues from the last valid hash. If `audit_lock_degraded` is
non-zero, concurrent writers could not take the audit lock; inspect processes
sharing the database and the lock namespace.

## Missing configuration / deploy checks

```bash
python manage.py check --deploy
```

Warnings cover missing `SECRET_KEY`, an invalid `PERSISTENT_DATA_DIR`, a
malformed `DATABASE_URL`, and broker execution without usable credentials.
On Render, keep the committed `render.yaml` so the lock install,
`check --deploy`, migrations, daemon and Gunicorn start are not skipped.

## SnapTrade answers 401 with code 1076

`Unable to verify signature sent` means SnapTrade did not accept the signature
for `SNAPTRADE_CLIENT_ID`. The signing code is not the problem: a rotated,
mismatched or quote-padded `SNAPTRADE_CLIENT_SECRET` produces this on every
broker read, position sync and authorization revoke. The deploy log prints the
verdict at boot; to run it by hand:

```bash
python manage.py snaptrade_check
```

The probe is read-only and prints only a masked client id and the secret length:

- `SIGNATURE OK` — the pair is accepted. A 1076 seen earlier was transient or
  came from a different instance.
- `SIGNATURE REJECTED (1076)` — copy the **current** Client ID and Consumer Key
  from the SnapTrade dashboard into both environment variables at once, then
  redeploy. Rotating a key invalidates the previous secret immediately.

`python manage.py snaptrade_check --portfolio-id <id>` also verifies the stored
per-user credentials; `1083` there means the user secret is dead and the
brokerage must be reconnected.

## Escalation

1. Preserve `logs/`, `data/`, and the audit sidecars; do not delete evidence.
2. Record the exact health payload, the failing `CYCLE_RUN`/overnight message,
   and the broker order ID.
3. Keep the kill switch engaged until the book and broker agree.
