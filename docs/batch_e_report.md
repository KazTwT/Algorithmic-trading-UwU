# Batch E — app/ops E9–E15 status report

Queue delivery 5 (`batch-e-app-ops`). E1–E8 (strategy bar / research) were handled in
queue items 2 and 4 and are not repeated here.

| Item | Status | Evidence | Commit | Tests |
| --- | --- | --- | --- | --- |
| E9 config-as-code, secrets inventory, runbooks | PASS; one BLOCKED (free-plan backups) | `docs/ops_runbook.md`, `docs/render_ops_evidence.md` | `ea981ad2` | `test_ops_runbook.py` (7), `test_rebuild_from_scratch.py` (2), `test_docs_runbook.py` (14) |
| E10 data provider redundancy + cache correctness | PASS | `trading/services/yahoo_bars.py`, `v8_panel.py`, `v8_simulator.py` | `8680aaeb` | `test_data_provider_resilience.py` (18) |
| E11 concurrency / idempotency / soak | PASS; 24–72 h Render soak BLOCKED | `docs/e11_concurrency_soak.md` | `6d734418` | `test_e11_concurrency.py` (15) |
| E12 scheduled digest + alert UX | PASS | `trading/services/digest.py`, `/digest/` page, Settings Digest section | `4da1684d` | `test_e12_digest.py` (54) |
| E13 real-money consent / safety | PASS | typed-phrase gate + audit log, Settings sheet | `000ba7f5`, `60b4def5` | `test_live_mode_consent.py` (18) |
| E14 onboarding / help | PASS | `/help/` page, first-run checklist, error-state links | `290a4810` | `test_ui_e14_help.py` (26) |
| E15 test depth | PASS | `docs/e15_test_depth.md`, `tools/e2e_cross_browser.py` | this commit | `test_e15_test_depth.py` (22) |

## E9 — config-as-code, secrets inventory, runbooks

`docs/ops_runbook.md` documents the Render service (build/start/health/region/disk/plan,
env var **names** only), the keepalive workflow, the database, and runbooks for a Render
outage, a DB outage, broker key rotation, a wrong order and a stale panel. No secret
value is in the repo, logs or output. `test_rebuild_from_scratch.py` rebuilds the app
from an empty SQLite DB; `test_docs_runbook.py` pins the runbook sections.

**BLOCKED (user action):** the live service has no persistent disk, so
`backup_database` writes to the ephemeral container FS and is lost on every deploy.
Fix: upgrade the Render plan to attach a disk, or point `BACKUP_DIR` at external
storage. Recorded in `docs/ops_runbook.md` §4.6.

## E10 — data provider redundancy + cache correctness

Yahoo edges retry 429/5xx with capped `Retry-After` backoff, then the second edge, then
the Polygon/Massive key; a ticker no provider serves raises. A panel refresh
invalidates the latest-close cache and the simulator DB panel cache (stamp-checked),
and a panel that stays stale publishes one alert per expected session. 18 tests in
`test_data_provider_resilience.py`.

## E11 — concurrency, idempotency, soak

`save_settings` no longer clobbers daemon-owned columns (`DAEMON_OWNED_FIELDS` +
`refresh_daemon_owned_fields()` inside the save transaction). Race tests cover the
rebalance daemon vs manual UI actions vs settings saves vs two instances; a bounded
soak harness (`manage.py soak_autotrader`) reports bounded memory, one heartbeat file,
lock acquire/release and zero errors (500 and 2000 iterations). Live `/healthz/` probe
30/30 ok.

**BLOCKED (user action):** the 24–72 h soak on Render cannot finish inside a turn.
Exact follow-up steps are in `docs/e11_concurrency_soak.md` §"BLOCKED: 24–72 h soak on
Render".

## E12 — scheduled digest + alert UX

Daily/weekly digest of equity and P&L, fills, the V8 vs V9 paper comparison, the next
rebalance and the errors in the window. Off by default; the daemon worker mails only
when the slot is due, quiet hours are closed and no SENT row exists for that slot (a
partial unique constraint makes it idempotent). `/digest/` previews the exact text and
keeps the delivery log; Settings gains a Digest section; `manage.py send_digest` sends
or previews. 54 tests in `test_e12_digest.py`.

## E13 — real-money consent / safety

Switching `execution_mode` from paper to broker requires the exact phrase
`ENABLE LIVE TRADING` plus an active, broker-connected target book. A refused switch
writes a BLOCKED `AutomationLog` row and leaves every setting untouched; an allowed
switch writes a SUCCESS row. Broker→paper stays ungated and audited. The Settings page
shows the confirmation field only during the transition and checks the phrase before
posting. 18 tests in `test_live_mode_consent.py`.

## E14 — onboarding / help

`/help/` page (first-run checklist, glossary, FAQ, do/don't, broker/accounts/promotion
anchors), a dismissible first-run checklist on the desk (session pref, hidden on an
empty desk), a topbar Help link on every page, and `?err=` flash lines that link to the
matching help anchor. ELI5 copy stays inside `.e5-simp` spans (dev + ELI5 only).
26 tests in `test_ui_e14_help.py`.

## E15 — test depth

`trading/tests/test_e15_test_depth.py` (22 tests): randomized settings saves over
`SEEDS = range(24)`, hostile-value fuzz over every numeric field, randomized order
lifecycle (partials then a terminal status settles exactly once), the anonymous route
matrix over every `ui:` and `trading:` route, staff-only gates and cross-owner
isolation, notification endpoint isolation (`api_recent_trades` / `api_notification_stream`
404 on a foreign `portfolio_id`, SSE replay drops invisible-portfolio events), and a
6-worker concurrent read smoke. `tools/e2e_cross_browser.py` drives login + 9 pages in
Chromium, Firefox, WebKit and Edge — all four green, 0 console errors, no overflow at
390 px. Coverage on the critical paths: `ui_views.py` 95%, `auth_views.py` 97%,
`models.py` 87%, `digest.py` 91%, `engine_v8.py` 88%, `engine_v9.py` 90%,
`order_router.py` 77%, `views.py` 76%; full suite 2260 tests OK.

Hardening landed with E15 (found by the survey): staff-only gates on the signal
admin, stock admin, notification-stats and bot-activity endpoints plus the account
switch / digest test / compare promote-rollback views; notification APIs scoped to
visible portfolios; signal execution claims the row before routing (double-submit
409); rebalance sells still run when the kill switch blocks buys; LIMIT/STOP orders
require their price; digest sends take a cache lock; settings save ignores hidden
invalid fields. Details in `docs/e15_test_depth.md`.

## Test run

Full suite with coverage: `USE_SQLITE=1 SQLITE_PATH=… python -m coverage run
--source=trading,portfolio --omit="*/migrations/*,*/tests/*" manage.py test trading
portfolio` → **2257 tests OK in 254 s**, overall 78%; latest full-suite run (no
coverage, `--shuffle=1729`) → **2260 tests OK in 224 s**.
