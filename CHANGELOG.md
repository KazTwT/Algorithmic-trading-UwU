# QuantTrader changelog

Release notes for each shipped version. The same notes live in `CHANGELOG.md`
at the repo root and are rendered on the `/changelog/` page.

## Unreleased

### External alert delivery (email)
- System alerts now deliver externally by email in addition to the in-app queue
  and broadcast. `NotificationPublisher.publish_alert()` calls
  `_send_external_alert()` after queueing/broadcast, deduped per
  `alert:<title>:<alert_type>` with a 600 s TTL (`ALERT_DEDUPE_SECONDS`) so a
  15-minute cycle that keeps failing does not spam the inbox. Details are
  redacted before they reach the wire (`redact_secrets_in_obj`). The recipient
  is `SystemSettings.digest_recipient`, else the first superuser with an email.
- Watchdog: `_handle_hang()` publishes a DANGER alert ("Autotrader thread
  frozen") with thread/silence/threshold details once per hang episode.
- Backup: `backup_if_due()` failure path publishes a DANGER alert ("Nightly
  backup failed") with `dest_dir` detail.

### Changelog page
- New `/changelog/` page (`ui:changelog`) reading `CHANGELOG.md` and rendering
  it as plain text, so the page never depends on a markdown library.

## v13 — 2026-12-29

### Reliability (E7)
- `fix(reliability): retry idempotent 5xx on Alpaca transport, add chaos tests`
  (`f2a97107`): idempotent 5xx retries on the Alpaca transport plus a 19-test
  chaos-reliability suite (`test_chaos_reliability.py`).

### Settings (E11/E14/E15)
- `fix(settings): preview developer tool rows on draft toggle` (`81c31612`).
- `fix(settings): save theme and developer prefs only with Save changes`
  (`d4dd5651`).
- `feat(e15): add 22-test depth suite and harden authz on admin/notification
  endpoints` (`6144a47a`).

### V8 engine
- `fix(v8): count the opening equity as a peak in stats() maxdd` (`44ef24c1`):
  flat-scenario maxDD −24.70% → −25.85% (published maxDD unchanged).

### Simulator
- `feat(simulator): add four V8 stress scenarios sliced from the published
  curve` (`5d9bdf30`), browser-verified.

## v13 — 2026-12-28

### E15 test depth
- `feat(e15): add 22-test depth suite and harden authz on admin/notification
  endpoints` (`6144a47a`): 22 tests, authz hardening, full suite 2260 tests OK,
  CI green.

## v13 — 2026-12-27

### Digest email (E12)
- `feat(digest): add the scheduled digest email, /digest/ page and settings`
  (`4da1684d`): scheduled digest email, `/digest/` preview page and settings.

### Settings hardening
- `fix(settings): stop a settings save from clobbering daemon-owned columns`
  (`6d734418`, E11).
- `feat(ui): add /help/ onboarding, glossary, FAQ and error-state help links`
  (`290a4810`, E14).
- `feat(settings): wire the live-confirm phrase into the v12 settings sheet`
  (`60b4def5`).
- `feat(settings): gate the paper->broker switch behind a typed phrase and audit
  log` (`000ba7f5`, E13, live-mode paper→broker typed-phrase consent gate).

### V9
- `docs(readme): document the backtest_v9 and v9_forward_report commands`
  (`a2654a02`).
- `docs(tasks): check off the V9 loop (GO + build) and add the calendar-gated
  V9 forward test` (`3a8e78b8`).
- `feat(v9): add the V8 vs V9 comparison page and the promotion gate`
  (`785ddd45`).
- `feat(v9): pre-register the V9 forward test and record its start on the first
  paper cycle` (`c4ed8109`).
- `feat(v9): add the V9 settings selector behind the v9_enabled flag` (`f91c9718`).
- `feat(v9): replay V9 in the simulator behind the v9_enabled flag` (`ea761f33`).
- `feat(v9): add the V9 paper book, feature flag and cycle dispatch` (`686b16e1`).
- `feat(v9): add the V9Engine live dispatch host (V8 selection, drawdown-gated
  gross)` (`b2183f76`).
- `data(v9): record the backtest_v9 reproduction of the iteration-12 claim`
  (`834b7b00`).
- `feat(v9): add the strategy_v9 module, backtest_v9 command and tests`
  (`3ead3f2e`).
- `docs(v9): record iteration-12 GO (H33 thr 0.18 hi 1.10 clears B1-B5 +
  bootstrap + flatness)` (`1a3151ad`).
- `feat(v9): add the iteration-12 research script and evidence (16 trials,
  H33 thr 0.18 hi 1.10 clears the full bar)` (`09faf3cf`).
- `docs(v9): record iteration-11 NO-GO and pre-register iteration 12
  (drawdown-gated up-scale)` (`6ccae2e5`).
- `feat(v9): evaluate B5 for all seven iteration-11 gate-clearing candidates`
  (`856f40e0`).

## v13 — 2026-12-26

### Data / ops (E9/E10)
- `feat(data): retry/fallback Yahoo bars, fresh panel caches and a stale-panel
  alert (E10)` (`8680aaeb`).
- `docs(ops): add the ops runbook, secrets inventory and rebuild-from-scratch
  tests (E9)` (`ea981ad2`).

### V9 research loop (iterations 6–11)
- `docs(v9): record iteration-10 NO-GO (H26 h1.1 clears B1-B4 + bootstrap,
  fails B5a turnover and B5c COVID)` (`87a9fa94`).
- `docs(v9): record iteration-9 NO-GO and pre-register iteration 10 (vol target
  kept + up-scale, larger c_ref)` (`4f1ed206`).
- `feat(v9): add the iteration-9 research script and evidence (6 trials, H25
  h1.1 clears B1-B4 + bootstrap, fails B5 COVID and flatness)` (`3aa9bc19`).
- `docs(v9): record iteration-8 NO-GO and pre-register iteration 9
  (correlation-conditioned gross frontier)` (`e36b9bd1`).
- `feat(v9): add the iteration-8 research script and evidence (6 trials, two
  clear the bootstrap gate, all NO-GO)` (`273fdad3`).
- `docs(v9): record iteration-7 NO-GO and pre-register iteration 8
  (correlation-conditioned gross)` (`b8575b5f`).
- `feat(v9): add the iteration-7 research script and evidence (5 trials, all
  NO-GO)` (`3463aa48`).
- `docs(v9): record iteration-6 NO-GO and pre-register iteration 7 (leverage
  family: constant leverage, gate power)` (`c62a7922`).
- `feat(v9): add the iteration-6 research script and evidence (8 trials, all
  NO-GO)` (`7ea680e6`).
- `docs(v9): record iteration-5 NO-GO and pre-register iteration 6 (leverage
  cadence, ERC weights, vol-target window)` (`52b0ef03`).
- `feat(v9): add the iteration-5 research script and evidence (7 trials, all
  NO-GO)` (`49e9262d`).
- `docs(v9): record iteration-4 NO-GO and pre-register iteration 5 (gate-crossing
  trigger, correlation-aware selection, smoothed gate)` (`d931187e`).
- `feat(v9): add the iteration-4 research script and evidence (11 trials, all
  NO-GO)` (`10ccc7a5`).
- `docs(v9): pre-register iteration-4 hypotheses (band fine grid, rank tilt,
  partial rebalance)` (`f0147b89`).
- `docs(v9): record iteration-2 NO-GO and iteration-3 NO-GO (6 trials, best p5
  -0.0042)` (`16ba408c`).
- `feat(v9): add the iteration-2 research script, cashflow hook and evidence`
  (`9b23b43e`).
- `docs(v9): record iteration-1 audit errata and correct the holdout record`
  (`32a30187`).
- `feat(integrity): add read-only data-integrity report; excuse expected V8
  margin` (`850e5aeb`).
- `docs(v9): pre-register iteration-2 hypotheses (no-trade band, trailing stop,
  tail hedge)` (`ab9c0a92`).
- `docs(v9): record iteration-1 NO-GO — no candidate clears the bar`
  (`827d0852`).
- `feat(v9): add vol_fn/weight_fn hooks and the iteration-1 research script`
  (`049523c5`).
- `docs(v9): pre-register the V9 research charter and iteration-1 hypotheses`
  (`79c8db7d`).

## v13 — 2026-12-25

### V10.1 retirement
- `refactor(v10): retire V10.1 — V8 is the only engine` (`2320ad16`): V10
  modules deleted, `bar_provenance.py`/`yahoo_bars.py` hold the shared helpers,
  migrations 0033/0018, docs rewritten V8-only.
- `refactor(v10): delete the retired V10.1 modules, templates and tests`
  (`f5537b7a`).
- `data(v8): commit the strategy-excellence evidence trail` (`182b7fa7`).

### UI dev tools + settings save-return
- `feat(ui): gate dev tools behind developer mode; settings save returns to
  origin page` (`8f5d4831`): granular per-tool dev toggles, ELI5 moved to
  `#sec-dev`, master switch never forces tools on, settings save returns to
  `?next=` origin.

### Strategy-excellence program (closed)
- `feat(ui): show why the book is sized where it is, and what the flat stretches
  cost` (`bddb1899`): `/how/` gained "What the flat stretches cost" and the desk
  a "why this size" block.
- `feat(ui): add /how/ flat-stretch panel from the V8 flat-period study`
  (`9337f471`): "What flat stretches look like" panel.

## v13 — earlier

- `feat(ui): add /help/ onboarding, glossary, FAQ and error-state help links`
  (E14, `290a4810`).
- `feat(ui): gate dev tools behind developer mode; settings save returns to
  origin page` (`8f5d4831`).
- Full test suite 2074 OK at 2026-12-26 (~210 s); CI quality gate
  (`ruff check trading portfolio momentum_trader tools`, makemigrations --check,
  mypy, `python manage.py test trading portfolio -v 2 --shuffle=1729`) green on
  every push.
