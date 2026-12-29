# E15 — Test depth

Scope: property-based / randomized settings and order-lifecycle tests, fuzz inputs,
permission tests, cross-browser E2E (Chrome / Firefox / Safari / Edge), load tests,
deterministic seeds, and a coverage report on the critical paths.

## What was added

| File | What it is |
| --- | --- |
| `trading/tests/test_e15_test_depth.py` | 22 tests: randomized settings saves, hostile-value fuzz, randomized order lifecycle, anonymous route matrix, staff-only gates, notification endpoint isolation, concurrent read smoke |
| `tools/e2e_cross_browser.py` | Playwright smoke that boots a throwaway SQLite app and drives login + 9 pages in Chromium, Firefox, WebKit and Edge |

Every randomized test draws from `SEEDS = tuple(range(24))` and puts the seed in the
assertion message, so a failure reproduces exactly. Nothing in the file touches the
network.

## Test inventory — `trading/tests/test_e15_test_depth.py` (22 tests)

| Class | Tests | What it proves |
| --- | --- | --- |
| `SettingsPropertyTests` | 3 | 24 random settings POSTs (hostile numbers, junk enums, random switches) never 500, never brick the row, keep every column inside its envelope, and leave the desk rendering; the same seed replays to the same stored state; a partial POST never touches the switches it omits |
| `SettingsFuzzTests` | 6 | every numeric field against the hostile-string table (`nan`, `inf`, `1e999`, 40-digit ints, SQL-ish strings, blanks) never 500s or overflows a column; unparseable values keep the stored value; an empty interval falls back to the 15-minute default; interval strings land inside the cadence bounds; hostile `target_portfolio_id` / `v9_portfolio_id` never move the target; hostile digest recipients never store junk |
| `OrderLifecyclePropertyTests` | 2 | 24 random broker report scripts (0–3 partials then FILLED / CANCELLED / REJECTED / EXPIRED) settle the ledger exactly once — no double-counted fill, no cash drift; random BUY-then-SELL sequences conserve cash |
| `AnonymousRouteMatrixTests` | 4 | every `ui:` route (≥30) and every `trading:` route (≥40) redirects an anonymous GET and POST to the login page, except the documented public probes; anonymous POSTs change no portfolio, trade, log or setting |
| `StaffOnlyGateTests` | 3 | a non-staff operator gets 403 on the staff-only POSTs (create/switch account, digest test, compare promote/rollback, save settings, clear logs) and cannot see another operator's book; non-staff can still read the pages |
| `NotificationEndpointIsolationTests` | 3 | `api_recent_trades` only returns trades from visible portfolios and 404s on a foreign `portfolio_id`; `api_notification_stream` 404s on a foreign `portfolio_id` and its SSE replay drops events belonging to invisible portfolios while keeping visible and global events |
| `LoadSmokeTests` | 1 | 6 concurrent workers × 4 requests over the read-only pages all return 200/302 with no exception |

## Findings recorded by the tests

- `target_portfolio_id` with a huge numeric id that resolves to no visible book
  **clears** the target instead of storing a dangling pointer.
- `execution_interval_minutes` garbage falls back to the 15-minute default (documented
  behaviour, not a silent reset of the whole row).
- Unparseable numeric values keep the stored value rather than zeroing the column.
- `is_settled` is true exactly when `filled_quantity > 0` after a terminal report.
- The anonymous baseline is read through `SystemSettings.get_settings()` (the row is
  created on demand).
- The non-staff page list excludes `ui:accounts`, which 302s by design for a
  non-staff operator.

## Cross-browser E2E — `tools/e2e_cross_browser.py`

The script migrates a temp SQLite DB, seeds one staff operator per engine, starts
`runserver --noreload` on a free port, then for each engine: logs in through
`/accounts/login/`, visits `/`, `/accounts/`, `/signals/`, `/universe/`, `/how/`,
`/help/`, `/digest/`, `/settings/`, `/activity/`, and asserts HTTP 200, no console
error, no uncaught page error, and no horizontal overflow at a 390 px viewport.

Run (Playwright 1.65.2, browsers installed with `python -m playwright install
chromium firefox webkit`; Edge is the installed system browser):

```
python tools/e2e_cross_browser.py --server-python .venv\Scripts\python.exe
```

Result — 2026-12-28, all four engines green:

| Engine | Login | Pages 200 | Console errors | Page errors | Max scrollWidth @390 |
| --- | --- | --- | --- | --- | --- |
| Chromium | ok | 9/9 | 0 | 0 | 390 |
| Firefox | ok | 9/9 | 0 | 0 | 390 |
| WebKit (Safari engine) | ok | 9/9 | 0 | 0 | 390 |
| Microsoft Edge | ok | 9/9 | 0 | 0 | 390 |

## Load smoke

`LoadSmokeTests.test_concurrent_reads_all_succeed` runs 6 threads × 4 requests over
the read-only pages. The test database is an in-memory SQLite shared cache, which
answers concurrent table access with an immediate `database table is locked` error
instead of waiting; the test retries a lock a bounded number of times and counts the
retries (asserted to stay under half the requests), while every other exception still
fails the test. Result: 24/24 requests 200/302, 0 errors.

## Coverage report on critical paths

Full suite with coverage: `coverage run --source=trading,portfolio --omit="*/migrations/*,*/tests/*" manage.py test trading portfolio`
→ **2257 tests OK in 254 s**, overall 78% (21,479 statements, 4,626 missed).
Latest full-suite run (no coverage, `--shuffle=1729`): **2260 tests OK in 224 s**.

| Critical module | Stmts | Miss | Cover |
| --- | --- | --- | --- |
| `trading/auth_views.py` | 116 | 4 | 97% |
| `trading/ui_views.py` | 1106 | 50 | 95% |
| `trading/models.py` | 382 | 50 | 87% |
| `trading/views.py` | 2279 | 538 | 76% |
| `trading/services/order_router.py` | 1072 | 245 | 77% |
| `trading/services/active_account.py` | 57 | 6 | 89% |
| `trading/services/digest.py` | 354 | 32 | 91% |
| `trading/services/engine_v8.py` | 429 | 51 | 88% |
| `trading/services/engine_v9.py` | 125 | 13 | 90% |
| `trading/services/v8_forward.py` | 119 | 5 | 96% |
| `trading/services/v9_forward.py` | 71 | 0 | 100% |
| `trading/services/notification_service.py` | 330 | 88 | 73% |
| `trading/services/massive_client.py` | 378 | 218 | 42% |

`massive_client.py` is the lowest because the live HTTP paths are mocked out in
tests; the pure parsing helpers are covered. `views.py` / `order_router.py` misses
are mostly broker-connected branches that need a live broker.

## Hardening landed with E15

Found by the E15 survey and fixed in the same commit:

- Staff-only gates (`_staff_only`) on the signal admin (generate / delete / unpend),
  stock admin (add custom, discover momentum, toggle, delete, refresh all),
  `api_notification_stats`, `api_bot_activity`, and the account switch / digest test /
  compare promote-rollback views.
- Notification APIs (`api_recent_trades`, `api_notification_stream`) scoped to visible
  portfolios; a foreign `portfolio_id` 404s and the SSE replay drops invisible events.
- Signal execution claims the row (`select_for_update`, `is_executed=False`) before
  routing, so a double submit gets 409 instead of two orders; BUY is blocked while the
  kill switch is active.
- Rebalance sells still execute when the kill switch / circuit breaker blocks buys.
- LIMIT / STOP / STOP_LIMIT / TRAILING_STOP orders require their price field (400).
- Digest sends take a cache lock per period+slot (300 s, 60 s for forced sends) so two
  ticks cannot mail the same slot twice; the lock is released on a mail failure.
- Settings save ignores hidden invalid fields instead of blocking the submit.
- `massive_client` uses `timezone.utc` dates; portfolio lookups require `is_active`.

## How to run

```
$env:USE_SQLITE="1"; $env:SQLITE_PATH="$env:TEMP\e15_run.sqlite3"
.\.venv\Scripts\python.exe manage.py test trading.tests.test_e15_test_depth -v 2
```

## Follow-ups

- The cross-browser script needs `playwright` (not in `requirements-dev.txt`); it is
  a manual tool, not part of the CI gate.
- Coverage is a one-off report, not a CI threshold.
