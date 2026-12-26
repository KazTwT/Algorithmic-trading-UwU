# Render ops evidence — uxw8 cutover sanity (2026-12-26)

Read-only checks against the Render API and the live service. Nothing was
changed on Render: no plan change, no restart, no env edit.

Evidence captured 2026-12-26 ~04:20–04:27 UTC (2026-12-25 ~23:20 ET).

## Verdict

| # | Check | Evidence | Verdict |
|---|-------|----------|---------|
| 1 | Render API auth | `GET /v1/owners/tea-d7igl10sfn5c738isil0` → 200, owner "Trading Bot" (team); `GET /v1/services` → 200 | PASS |
| 2 | Exactly two services | `web_service` = 2; `cron_job` = 0; `background_worker` = 0; `private_service` = 0; `static_site` = 0 | PASS |
| 3 | uxw8 is the live one | `srv-dcmtkf6k1f9s73f1tt4g` "Algorithmic trading bot" → `suspended: not_suspended` | PASS |
| 4 | xpd7 is suspended | `srv-db4k5mpsrm7s7381d2dg` "Trading Bot" → `suspended: suspended` | PASS |
| 5 | uxw8 config | region `virginia`, `numInstances: 1`, `healthCheckPath: /healthz/`, `autoDeploy: yes` (branch `main`), build `bash build.sh`, start `bash render_start.sh` | PASS |
| 6 | Live deploy | `dep-dcnith5ckfvc738vr72g` → `live` at `f5537b7a`, finished 2026-12-26T03:10:25Z | PASS |
| 7 | `/healthz/` | 200, `status: healthy`, `database.connected: true`, `schema_ok: true`, vendor `postgresql`, latency 13.54 ms | PASS |
| 8 | Autotrader heartbeat | watchdog `source: run_autotrader`, `status: HEALTHY`, `active: true`, `age_seconds: 1.89`, `mode: rapid_fire`, `stage: market_closed_sleep`, `consecutive_errors: 0` | PASS |
| 9 | V8 panel freshness | `v8_panel.expected_session: 2026-12-24`, `last_session: 2026-12-24`, `stale: false` | PASS |
| 10 | Broker sync | `last_attempt_at: 2026-12-24T17:58:42Z`, `last_attempt_ok: true`, `stale_expected: true` (market closed), `session_open: false` | PASS |
| 11 | Positions | `portfolio.positions_count: 4` | PASS |
| 12 | One daemon only | 1 non-suspended web service × 1 instance, 0 cron jobs, 0 workers; `SingleInstanceLock` (OS file lock) in `run_autotrader`; keepalive workflow pings `/healthz/` every 5 min | PASS |
| 13 | DB reachable from the repo | `.env` `DATABASE_URL` → `postgresql aws-2-us-east-1.pooler.supabase.com`; `AutomationLog` latest `CYCLE_RUN` 2026-12-24T17:58:51Z SUCCESS; `PriceData` max date 2026-12-24 (459,074 rows) | PASS |
| 14 | Live settings | `strategy: v8`, `execution_mode: broker`, `auto_trading_enabled: True`, `kill_switch_active: False`, updated 2026-12-25T03:21:24Z | PASS |
| 15 | V8 rebalance gate | `v8_last_rebalance_session: None` — the gate shipped 2026-12-24, after the 2026-12-22 execution; next decision 2026-12-29 (executed 12-30) | PASS (expected) |
| 16 | Always-on plan | `serviceDetails.plan: free` (buildPlan starter) | **BLOCKER** |

## BLOCKER — free plan is not always-on

- uxw8 runs on Render's **free** plan. Free web services spin down after ~15
  minutes without traffic, so "always-on" is **not met**.
- The plan cannot be changed through the API: `PATCH /v1/services/{id}` with
  `{"serviceDetails":{"plan":"starter"}}` returns HTTP 400 "cannot change
  between free and paid plans".
- **User action required:** Render dashboard → uxw8 → Settings → Instance Type
  → upgrade from Free to Starter (or higher). Nothing else is needed.
- Workaround in place: `.github/workflows/keepalive.yml` pings `/healthz/`
  every 5 minutes (`cron: */5 * * * *`), which keeps the instance warm but is
  not a substitute for an always-on plan.

## Page-switch performance (a842 item 4)

Live timings on uxw8 (logged-in GET, 2026-12-26 ~04:26Z, deploy `f5537b7a`):

| Page | Status | Time | Size |
|------|--------|------|------|
| `/` (desk) | 200 | 921 ms | 37.7 KB |
| `/signals/` | 200 | 513 ms | 29.2 KB |
| `/universe/` | 200 | 1563 ms | 171.7 KB |
| `/how/` | 200 | 712 ms | 42.7 KB |
| `/simulator/` | 200 | 1099 ms | 45.4 KB |
| `/settings/` | 200 | 294 ms | 44.5 KB |
| `/activity/` | 200 | 318 ms | 57.6 KB |

(`/ui/...` is the alias mount; the canonical paths are root-level.) Login page
0.64 s; login POST 10.56 s (password hashing + first request after the probe's
cold connection — one-time per login, not a page switch).

Query counts per page (local sqlite copy, warm, logged in, simulator tool on;
`tmp/page_query_counts.py`):

| Page | Queries | Local render | Size |
|------|---------|--------------|------|
| `/` | 16 | 32 ms | 44.3 KB |
| `/signals/` | 14 | 16 ms | 40.0 KB |
| `/universe/` | 6 | 33 ms | 186.1 KB |
| `/how/` | 14 | 80 ms | 50.9 KB |
| `/simulator/` | 6 | 22 ms warm / ~8 s cold panel | 55.2 KB |
| `/settings/` | 5 | 12 ms | 56.4 KB |
| `/activity/` | 7 | 13 ms | 42.1 KB |

What is already in place (item 32, 2026-12-24):

- Query budgets pinned by `trading/tests/test_ui_page_query_budget.py` — the
  universe page no longer runs one close-price query per ticker, the desk does
  not query per book, and `SystemSettings` is read once per request.
- `/universe/` paged server-side (100 rows per page): 882,595 → 189,927 bytes
  raw, 1,692 → 338 buttons.
- `CONN_MAX_AGE` 600 + `CONN_HEALTH_CHECKS`; Inter font preloaded; pandas/massive
  imports deferred off the cold desk request; the regime fingerprint memoised
  per request.
- Static assets: `v12.css` 67 KB, `v12.js` 66 KB, WhiteNoise compressed and
  `/static/ui/` immutable (`max-age=315360000`) with the `?v=` token as the
  cache key.
- Region: uxw8 is in **virginia**, the same region as Supabase
  (`aws-2-us-east-1`) — the Oregon→Virginia lever from item 32 is resolved by
  the uxw8 cutover; `/healthz/` reports 13.54 ms DB latency.

Remaining outliers, none a page-switch blocker: `/universe/` 1563 ms (186 KB
page), `/simulator/` 1099 ms (cold V8 panel load, cached in-process for 300 s),
login POST 10.56 s (one-time). No Render dashboard change is needed beyond the
plan upgrade (BLOCKER above): region and health check path are already correct.

## V10.1 absence (a842 item 3, superseded by the retirement)

- V10.1 was retired on 2026-12-25 (`2320ad16`, cleanup `f5537b7a`): the V10
  modules, templates and tests are deleted; the strategy selector offers only
  `v8`; the only remaining "V10.1" strings in the UI are the note that it was
  retired.
- No V10.1 selector, route or fallback exists to gate behind developer mode.

## UI gaps evidence (8b81 items 1–3, a842 item 6)

- **Granular developer toggles** — `trading/dev_tools.py` is the registry
  (`simulator`, `eli5`); the session pref `ui_prefs["dev_tools"]` holds one
  switch per tool and the effective state is developer mode AND the tool's own
  switch. Turning the master on never turns a tool on. `/prefs/` accepts a
  `dev_tools` object, ignores unknown keys, 400 on a non-object. Backend gates:
  `ui_views._require_dev_tool` (404) on the simulator page, saved-run JSON,
  delete and both CSV exports; `views.api_random_simulation_date` and
  `views.api_run_v8_simulation` return 403 JSON when the tool is off.
- **ELI5 is Developer-only** — moved out of `#sec-display` into `#sec-dev`
  (Beta badge kept), rendered from the registry as `data-switch="dev_tool:eli5"`,
  hidden with the other tool rows while developer mode is off, and its CSS only
  applies under `html[data-dev="on"][data-eli5="on"]`. Root attrs `data-dev`,
  `data-dev-tools`, `data-eli5`; localStorage `instrument-dev`,
  `instrument-dev-tools`, `instrument-eli5`; the legacy bare `eli5` pref is
  still honoured.
- **Save changes returns to the originating page** — the account-menu Settings
  link carries `?next=<current path>`; `ui_views._settings_return` validates it
  with `url_has_allowed_host_and_scheme` (same host, not Settings itself) and
  falls back to the desk; the form carries `data-return`, the X and Cancel
  hrefs use the same target, and `v12.js` navigates there after the save.
- **Tests** — `trading/tests/test_ui_dev_tools.py` (19) and
  `trading/tests/test_ui_settings_save_return.py` (8); `enable_dev_tool()` in
  `trading/tests/support.py` opts a test client into dev mode + named tools.
- **Browser probe** — `tmp/ui3_verify.js` (Playwright, 1440×900 and 390×844):
  52/52 checks passed — ELI5 only in Developer with Beta, per-tool switches,
  master off hides tool rows and plain copy, tool choice kept while master off,
  simulator nav hidden/shown by its own switch, persistence across reload,
  Save returns to `/how/` and to the desk on direct entry, Cancel/X return to
  `/signals/`, offsite `next` falls back to `/`, no horizontal overflow, no
  console errors. Screenshots `tmp/ui3_dev_1440.png`, `tmp/ui3_dev_390.png`.
