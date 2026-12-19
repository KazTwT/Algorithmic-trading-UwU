# TASKS — v13 / V8 programme

Ordered. Each item is done only when verified.

- [x] 1. Remove V11 entirely (models, dispatch, settings UI, views, tests, strategy_v11.py, historical_simulator.py) + migration — deleted `strategy_v11.py`, `historical_simulator.py`, `tools/v11_paper.py`, both V11 test modules; migration `0027_alter_systemsettings_strategy_choices`.
- [x] 2. Implement V8 as a real selectable engine (engine_v8.py, autotrader dispatch, settings UI, universe ingestion) — `V8Engine` wired into `autotrader`, `seed_v8_universe` command, `IndexMembership` model + migration `0028`, settings UI offers V10.1 / V8.
- [ ] 3. Kill every legacy-v10 UI fallback (snaptrade_success.html + any reachable trading/templates/trading/ page)
- [ ] 4. Finish half-built v13 pages; polish UI/UX
- [x] 5. Backtest V8 as wired into the live app; confirm >= 53.80% CAGR / 1.486 Sharpe / -25.85% maxDD — `V8Engine.replay()` over the DB panel reproduces 53.80% / 1.4859 / −25.85% / 32.52% vol, 452 rebalances, avg gross 1.485x, 2260 sessions 2017-01-04..2025-12-30 (requires the `IndexMembership` mask; without it 59.29% / 1.525 / −33.61%).
- [ ] 6. Prove the backtest is not lying (no look-ahead, real data, honest frictions)
- [x] 6b. Five-trap backtest audit: overfitting (walk-forward), look-ahead, survivorship, zero-friction, regime dependence. Evidence in `results/backtest_traps.json`; walk-forward in `results/walkforward_v8_full.json`. **Status: 5 of 5 answered — look-ahead CLOSED, zero-friction CLOSED, regime CLOSED (one bull market only), survivorship PRESENT (measured, direction conservative), overfitting PARTIALLY CLOSED (81-config walk-forward: design-window argmax loses out-of-sample in 4/5 folds, 23.91% vs 76.13% CAGR, mean test Sharpe 0.539 vs 1.260).**
- [ ] 7. Polish the strategy without making it worse (no metric regresses)
- [ ] 8. Audit SystemSettings defaults — all sane
- [ ] 9. Clean up code; full test suite green before and after
- [ ] 10. Clean up GitHub repo contents/metadata (README, description, stale files)
- [ ] 11. Triage every open GitHub issue: verify, close invalid as fixed/not-planned with reason
- [ ] 12. Fix anything else found
- [ ] 13. LAST: parallel subagent swarm — hunters file labelled issues, fixers close them, verifiers prove the fixes
