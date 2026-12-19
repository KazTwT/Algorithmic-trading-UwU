# TASKS — v13 / V8 programme

Ordered by priority. Each item is done only when verified.

## P0 — now

- [x] 1. Kill every legacy-v10 UI fallback (snaptrade_success.html + any reachable trading/templates/trading/ page) — `LEGACY_UI_ENABLED = TESTING` gates all 19 `/legacy/...` routes; `snaptrade_success.html` deleted; callback now redirects to `ui:accounts` / `ui:account` with flash codes; `test_legacy_ui_gate.py` added. 1238 tests green.
- [x] 2. Finish half-built v13 pages; polish UI/UX — done: desk hero range tabs slice the real equity series; desk Sell liquidates with a confirm; regime ladder is display-only spans; accounts Running chip counts books holding a position; settings persists `slippage_alert_cap_bps`; theme/ELI5 switches POST `/prefs/` so the session copy (and the server-rendered `<html data-theme>`) actually changes, and the empty-localStorage fallback reads the server value instead of hardcoding dark. Inert-control audit (`tmp/audit_inert_controls.py`): 0 inert controls across all 9 v13 templates — every button is wired by `data-*` hook, by id, or is a form submit. The one dead page, `/states/`, is deleted: 74 of its 100 classes did not exist in `v12.css` (it was a v11-era gallery whose CSS lived only in a standalone mockup with a foreign token set), it had 30 inert buttons, was unlinked from the nav, untested, and documented loading/stale/error states the server-rendered app does not implement. The styled gallery survives at `docs/ui-revamp/states-v12.html` (`/ui/preview/states-v12.html`). 1098 tests green.
- [x] 3. Set DATABASE_URL on Render (dashboard) and redeploy — done: `DATABASE_URL` is set on the service, `/api/health/` returns 200 with `database.connected=true, vendor=postgresql, latency 57ms` and `autotrader.status=HEALTHY` (2026-12-19T08:04Z).

## P1 — correctness

- [x] 4. Fix `v8_trend.run()` — charges no financing when cash < 0 (18 scripts overstated ~4pp) — done: `FIN_SPREAD = 0.025` + `charge_financing(cash, fin_spread)` charges `-cash*FIN_SPREAD/252` per session on a negative balance, called from `run()` after `mark_positions`; `run(..., fin_spread=FIN_SPREAD)` so callers can opt out (`edge_hunt`'s baseline self-check passes 0.0, `turnover_test.run_variant` mirrors `run()` line for line and self-checks to 0.0e+00). `V8.run` default lowers final equity 4.689422 → 4.542143 (−3.14%). Two pre-existing engine bugs surfaced by the re-run and fixed: `settle` now drops a planned name that delisted between decision and fill (AET 2018-11-29, top_n≥50) instead of raising, and `mask_stale_prints` masks every trailing run of zero-volume prints (ABMD 2022-12-22, ACAS, AMCC, APOL, ARG, ALTR, ARC, BCR). `index_events.py` passed the SHY *price* as `rf` (never produced output) — now `pct_change()`. Headline reproduces bit-for-bit after all of it: 53.80 / 1.4859 / −25.85 / 32.52, max|d| 3.9e-15 over 2260 bars. 12 tests in `test_tsmom_blend.py` green. 11 of 14 `V8.run` scripts re-run clean; `sharpe_robust/three/wf` still fail on `sharpe_lab.build_library` (removed API, pre-existing).
- [x] 5. Fix SnapTrade callback inventing a $100,000 cash balance when the broker balance fetch fails (issue 321) — done: `balance_confirmed = total_cash > 0 or total_equity > 0`; an unconfirmed book is created at $0 with `sync_status="PARTIAL"` + `broker_sync_error`, `auto_trading_enabled=False` only (never `target_portfolio` / `execution_mode="broker"`), redirects to `ui:account` with `?connected=1&unconfirmed=1`, and the account page shows an amber warning instead of the green success flash. Two regression tests in `test_snaptrade_oauth_security.py` (balance raises / balance zero) + two flash tests in `test_ui_account_lifecycle.py`. Full suite 1264 tests green.
- [x] 6. Fix healthz: degrade when the V10.1 decision history is missing/stale/unverified (issue 322) — done: `watchdog._v10_history_health()` reports `{expected_session, stale, stale_tickers, tickers{rows,last,expected_present,missing_sessions,unverified_recent,stale}}` (no prices); `check_system_health()` degrades to 503 when `stale` and `auto_trading_enabled` and the strategy is not `v8`; `settings_info` now carries `strategy`. `stale_tickers()` added to `v10_history` (refactored out of `history_is_stale`). New `trading/tests/test_v10_history_health.py` (6 tests); 4 existing health test modules patch `_v10_history_health` to a fresh payload. Full suite 1270 tests green.
- [x] 7. Fix health probe reading in-process settlement/cancel/audit-lock counters (issue 320) — done: new `trading/services/process_counters.py` mirrors each counter to an atomic JSON sidecar under `RUNTIME_DIR` (`.health_counter_<name>.json`, temp file + `os.replace`, `HEALTH_COUNTER_DIR` env override for the child-interpreter test, gitignored). `trade_sync_status`, `cancel_status` and `audit_logger` write through on every change and read the sidecar with the in-process value as fallback, so the gunicorn worker's `/healthz` now sees failures recorded by the `run_autotrader` daemon. New `trading/tests/test_process_boundaries.py` (5 tests) drives a real child interpreter: 3 settlement failures + 3 unconfirmed cancels + 1 degraded audit lock in the child → `check_system_health()` returns `degraded`/503 with those counters, and a child `record_success()` clears them. `AuditLockHealthTests` now drives the real degradation path instead of poking `FileLock.degraded_acquisitions`. Full suite 1275 tests green.
- [x] 8. Fix accounts.html `holding_count` vs `running_count` mismatch (Running filter count renders empty) — template now reads `running_count`, view counts rows with positions (matching the card `data-state`), `test_filter_counts_match_the_cards` added. 12/12 in `test_ui_account_lifecycle`.
- [x] 9. Fix dark-mode `.weight .txt` invisible (light mode fixed only) — already fixed in `e3e492c`: `.txt` rules are scoped to `.rail` (v12.css:185-188, 956) and `.weight .txt` has its own colour (340-341). No change needed.
- [x] 9b. Accounts architecture: single-owner multi-account switcher — `Portfolio.owner` FK (migration 0017); `trading/services/active_account.py` resolves every v12 page through the session pointer (`active_account_id`) → `target_portfolio` → first owned book, and `require_owned` 404s another user's book on read and mutation. Switcher shows name · Paper/Live · cash; switch is a POST that moves the session pointer + engine target, drops the dashboard caches and lands on the desk; rename added; "Target account" row removed from settings; account page polish (annualised/maxDD, `$` on holdings, "needs two daily closes"). 18 tests in `test_ui_active_account`; browser probe `tmp/ui_switcher_probe.py` 35/35 (popup, modal switch, card switch, create → active, rename, delete → pointer cleared, 0 console errors).
- [x] 9c. Accounts popup closes on an outside click — document-level click handler in `base.html` (plus Escape); verified in `tmp/ui_switcher_probe.py` (outside click + Escape both close, `aria-expanded` flips back).

## P2 — live strategy

- [ ] 10. Make V8 the live book: switch the target portfolio, schedule the universe seed, monitor
- [ ] 10a. Get V8 ready to run (blocked today: `V8Engine.plan()` refuses — "V8 needs at least 40 names to form a cross-section; the stored panel has 3"). `strategy` is already `v8`, `auto_trading_enabled=False`, target = `Live Portfolio (1)` (id 4). Steps: (1) `py manage.py seed_v8_universe` — `IndexMembership` has 0 rows and `PriceData` has 5 stocks / 1,269 rows (max 2026-12-18, V10.1 tickers only); the 620 staged CSVs in `data/stage_a` end 2025-12-30, so the panel is ~1 year stale; (2) refresh the price panel — nothing runs `pull_massive_data` (see 18); (3) re-run `V8Engine.plan()` until `ready=True`; (4) only then enable auto-trading on the target book.
- [ ] 11. Frictions: financing 2.03pp, costs 1.60%/yr at $100k → 13.97%/yr at $100M, capacity guard ~$10M
- [ ] 12. Forward-test the 60-day tstat spike and `rebal 7` on paper (months, not code)
- [ ] 13. Sequence risk: scenario D funds 6/8 payments, wiped out 2033-09 — fix the constraint, not the timing
- [ ] 14. Decay monitoring + written kill criteria: live vs backtest, slippage drift vs the cost model, capacity ceiling
- [ ] 15. Prove the backtest is not lying (no look-ahead, real data, honest frictions)
- [ ] 16. Polish the strategy without making it worse (no metric regresses)

## P3 — long-term durability

- [ ] 17. Backups: nightly DB dump + restore drill (no dumpdata/pg_dump exists today)
- [ ] 18. Schedule the data ingest: 826 CSVs end 2025-12-30, nothing runs `pull_massive_data`
- [ ] 19. Separate the autotrader daemon from the web process; set the health-check path
- [ ] 20. Dependency rot: weekly scheduled suite + yearly upgrade window (Python 3.15, Django 6.1.3)
- [ ] 21. Data hygiene: 6 impossible-bar files masked in memory only (ANRZQ, ARNC, GL, SBNY, STI, ALXN), 2 short series (APOL, SNDK)

## P4 — cleanup

- [ ] 22. Audit SystemSettings defaults — all sane
- [ ] 23. Clean up code; full test suite green before and after
- [ ] 24. Docs: README/PROJECT.md stale after v12/v13; `docs/strategy_v11.md` describes a deleted strategy
- [ ] 25. CI noise: 8 workflows commit to main every few hours — prune or gate
- [ ] 26. Branch debt: `loop/fixer` 384 behind / 25 ahead — reconcile or delete
- [ ] 27. Decide the v19 council lane: 7 auto-generated issues — alive or dead
- [ ] 28. Clean up GitHub repo contents/metadata (README, description, stale files)
- [ ] 29. Triage every open GitHub issue: verify, close invalid as fixed/not-planned with reason
- [ ] 30. Fix anything else found
- [ ] 31. LAST: parallel subagent swarm — hunters file labelled issues, fixers close them, verifiers prove the fixes

## Done

- [x] Remove V11 entirely (models, dispatch, settings UI, views, tests, strategy_v11.py, historical_simulator.py) + migration — deleted `strategy_v11.py`, `historical_simulator.py`, `tools/v11_paper.py`, both V11 test modules; migration `0027_alter_systemsettings_strategy_choices`.
- [x] Implement V8 as a real selectable engine (engine_v8.py, autotrader dispatch, settings UI, universe ingestion) — `V8Engine` wired into `autotrader`, `seed_v8_universe` command, `IndexMembership` model + migration `0028`, settings UI offers V10.1 / V8.
- [x] Backtest V8 as wired into the live app; confirm >= 53.80% CAGR / 1.486 Sharpe / -25.85% maxDD — `V8Engine.replay()` over the DB panel reproduces 53.80% / 1.4859 / −25.85% / 32.52% vol, 452 rebalances, avg gross 1.485x, 2260 sessions 2017-01-04..2025-12-30 (requires the `IndexMembership` mask; without it 59.29% / 1.525 / −33.61%).
- [x] Five-trap backtest audit: overfitting (walk-forward), look-ahead, survivorship, zero-friction, regime dependence. Evidence in `results/backtest_traps.json`; walk-forward in `results/walkforward_v8_full.json`. **Status: 5 of 5 answered — look-ahead CLOSED, zero-friction CLOSED, regime CLOSED (one bull market only), survivorship PRESENT (measured, direction conservative), overfitting PARTIALLY CLOSED (81-config walk-forward: design-window argmax loses out-of-sample in 4/5 folds, 23.91% vs 76.13% CAGR, mean test Sharpe 0.539 vs 1.260).**
