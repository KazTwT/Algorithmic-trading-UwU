# T-V11B: make V11 beat V10.1 on real data

## Where we are

Committed on this branch:

- `trading/services/strategy_v11.py` — the V11 engine.
- `trading/services/historical_simulator.py` — walk-forward simulator, cost model,
  Yahoo CSV loader (`load_yahoo_snapshot`), V10.1 head-to-head.
- `data/yahoo/*.csv` — real daily bars, 17 US ETFs, 2010-01 .. 2026-12.
- `docs/strategy_v11_backtest.md` — the published real-data report.

Baseline, out-of-sample 2019-01 .. 2026-12, $250,000, same costs:

| Engine | CAGR | Sharpe | Max DD |
|---|---:|---:|---:|
| V11 | 8.59% | 0.86 | 17.4% |
| V10.1 | 29.48% | 0.82 | 39.6% |

V11 is calmer but far behind on return. The promotion gate is closed. Your job is
to close the gap on real data, honestly.

## Goal

Raise V11's **out-of-sample CAGR** toward or past V10.1's while keeping
**max drawdown <= 30%** and Sharpe not worse than the baseline. Same universe
data, same cost model, same `session-N close decision -> N+1 open fill`
execution, fully deterministic.

## Work, one change per turn

1. Land a reusable runner at `tools/v11_backtest_runner.py` that loads
   `data/yahoo`, runs the in-sample (2010-2018) and out-of-sample (2019-2026)
   walk-forward for V11 and V10.1, and prints one metrics table. Deterministic,
   no network, under ~15 minutes. Commit-worthy; the controller commits.
2. Change **one** hypothesis at a time: position sizing, regime filter, volatility
   targeting, number of holdings, rebalance cadence, momentum tilt, defensive
   rotation. State the hypothesis before running.
3. Run the runner. Append one row per variant to `docs/strategy_v11_variants.md`:
   date, hypothesis, IS CAGR/Sharpe, OOS CAGR/Sharpe/MaxDD, verdict.
4. Keep a variant only if OOS CAGR improves and MaxDD stays <= 30%. Otherwise
   revert it before ending the turn.
5. `trading.tests.test_strategy_v10` and `trading.tests.test_strategy_v11` must
   stay green.

## Hard rules

- Never edit `trading/services/strategy_v10.py`, execution, order, broker, risk
  or settings code. V10.1 is the live strategy and must stay byte-identical.
- Never enable trading, never place orders, never touch broker credentials.
- No synthetic data in any reported number; every figure comes from `data/yahoo`.
- Do not edit the data-provenance section of the backtest report.
- Do not commit and do not push; the controller commits after each turn.
- Do not touch `main` or any branch other than this one.

## Definition of done

Reply with a line containing exactly `DONE` when either:

- a variant reaches OOS CAGR >= V10.1's with MaxDD <= 30% and Sharpe >= 0.86, or
- the turn budget is exhausted.

Either way `docs/strategy_v11_variants.md` must be current, and the tests green.

## Anti-gaming rules (added after the first lab run)

A variant that reaches the OOS numbers by weakening the strategy is INVALID,
even if the table would show a pass. Specifically, a variant is rejected if it:

- sets `min_positions`, `target_positions` or `max_positions` below 3,
- sets `max_position_weight` above 0.50 or `max_sector_weight` above 0.60,
- sets `cash_only=False`, `max_gross` above 1.0, or `margin_limit` above 0,
- inflates any safety threshold to disable it: `derisk_drawdown`,
  `halt_drawdown`, `trailing_stop_pct`, `atr_stop_multiple`, `max_entry_loss_pct`,
  `regime_extreme_vol`, `regime_extreme_distance`, or flattens `regime_steps`,
- removes names from `exclude_tickers` to admit leveraged funds (TQQQ, QLD, UPRO,
  SSO, BIL, SHY, SPY).

The downside envelope IS the product. A 30% OOS CAGR delivered by a single
levered name with no brakes is not a V11 improvement and will not be promoted.

The promotion test is now BOTH windows:

- in-sample CAGR >= 7.90% (the baseline), AND
- out-of-sample CAGR >= 29.48% (V10.1), AND
- out-of-sample Sharpe >= 0.86, AND
- out-of-sample max drawdown <= 30%.

Report the full config diff in `docs/strategy_v11_variants.md` for every kept
variant, so the safety settings are auditable.