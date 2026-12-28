# E11 — Concurrency, idempotency and soak

Scope: race tests between the rebalance daemon, manual UI actions, settings saves and
two daemon instances; DB lock handling; a bounded soak harness for memory growth,
restart behaviour, session guard and heartbeat leaks.

## Race fixed: settings save clobbered daemon-owned columns

`save_settings` (`trading/views.py`) loaded `SystemSettings` at the start of the
request, rendered the form, and saved the whole row back. Any column the daemon wrote
between the GET and the POST was silently reverted — a tripped circuit breaker, an
engaged kill switch, the last rebalance session, `last_autotrade_at`.

Fix: `SystemSettings.DAEMON_OWNED_FIELDS` + `SystemSettings.refresh_daemon_owned_fields()`
(`trading/models.py`). `save_settings` calls it immediately before
`with transaction.atomic(): s.save()`, re-reading the daemon-owned columns from the DB
inside the same transaction so the user's edit only touches user-owned fields.

Daemon-owned columns:

- `last_autotrade_at`
- `v8_last_rebalance_session`, `v9_last_rebalance_session`, `v9_forward_start`
- `circuit_breaker_triggered`, `circuit_breaker_triggered_at`
- `manual_liquidation_at`
- `short_circuit_breaker_active`
- `kill_switch_active`, `kill_switch_reason`, `kill_switch_activated_at`

Reverting the `refresh_daemon_owned_fields()` call makes 6 of the 7 settings-clobber
tests fail, so the fix is load-bearing rather than decorative.

## Tests — `trading/tests/test_e11_concurrency.py` (15 tests)

| Class | What it proves |
| --- | --- |
| `SettingsSaveDoesNotClobberDaemonFieldsTests` | a settings POST keeps the daemon's rebalance session, V9 forward start, `last_autotrade_at`, a tripped circuit breaker, a kill switch engaged mid-request, and a manual-liquidation timestamp; the field list covers every daemon write |
| `KillSwitchMidCycleTests` | a kill switch engaged mid-cycle halts the next cycle (forced and unforced paths) |
| `TwoInstanceTests` | a second `run_autotrader` instance exits before running a cycle; the lock is released on exit and reacquired on restart; a held lock blocks a second handle |
| `BoundedSoakHarnessTests` | the soak reports bounded memory and exactly one heartbeat file; routine automation logs are pruned; a second soak instance is refused |

## Bounded soak — `manage.py soak_autotrader`

`trading/management/commands/soak_autotrader.py` runs N iterations of the daemon loop
with `--stub-cycle` (default, never places an order) or `--real-cycle`, `--interval`
seconds between iterations, and prints a JSON report: `memory_growth_bytes`,
`rss_growth_bytes`, `heartbeat_files`, `lock_acquired` / `lock_released`, `pruned`,
`errors`.

Local evidence (SQLite, `USE_SQLITE=1`, `SQLITE_PATH=$TEMP\soak_e11.sqlite3`):

| Iterations | tracemalloc growth | RSS growth | Heartbeat files | Wall time | Errors |
| --- | --- | --- | --- | --- | --- |
| 500 | +4,633,921 B | — | 1 | 10.3 s | 0 |
| 2000 | +4,688,883 B | +7,647,232 B | 1 | 43.5 s | 0 |

4× the iterations moved tracemalloc growth by ~55 KB, so memory plateaus rather than
scaling with iteration count — no leak signal. One heartbeat file across both runs
(no heartbeat leak), lock acquired and released every run, routine automation logs
pruned.

## Live liveness probe (Render)

30 probes of `https://algorithmic-trading-bot-uxw8.onrender.com/healthz/` at 2 s
spacing: **30/30 ok**, min 194 ms, max 827 ms, avg 287 ms, `database.connected` and
`schema_ok` true on every response.

## BLOCKED: 24–72 h soak on Render

The queue asks for a 24–72 h soak on Render. That cannot finish inside a turn, so it is
recorded as blocked rather than claimed. Follow-up:

1. Deploy `main` (autoDeploy is on) and confirm the new build is live.
2. Run the soak against the Render service `srv-dcmtkf6k1f9s73f1tt4g`
   ("Algorithmic trading bot", free plan, virginia) with `--stub-cycle` and
   `--interval 60` for 24–72 h, or let the daemon's own heartbeat stand in.
3. Read the JSON report: `memory_growth_bytes` should plateau, `heartbeat_files` should
   stay at 1, `errors` should be 0, and the lock should be released on exit.
4. Note the free plan sleeps after 15 min idle; the keepalive workflow pings `/healthz/`
   every 5 min, so the service stays awake but the soak process itself must be started
   as a Render job or a shell session that outlives the idle window.
