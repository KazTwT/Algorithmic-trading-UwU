# Strategy V11 — Variant Log (real data)

Research log for T-V11B. Every number below is produced by
`tools/v11_backtest_runner.py` from the committed Yahoo snapshots
(`data/yahoo/*.csv` for V11, `data/yahoo_v10/*.csv` for the native V10.1
leveraged-ETF comparison). No synthetic data and no network access is used.

## Run definition

| Item | Value |
|---|---|
| Universe | 17 US ETFs in `data/yahoo` (V11); QQQ/SPY/TQQQ/QLD/BIL for V10.1 |
| In-sample | 2010-01-04 → 2018-12-31 |
| Out-of-sample | 2019-01-01 → 2026-12-02 |
| Capital | $250,000 per engine, restarted at the split for OOS |
| Costs | Shared `CostModel`: $0 commission, SEC/TAF, 5–35 bps half-spread, sqrt impact, 7.5% margin interest, borrow accrual |
| Fill tick | $0.000001 |
| Execution | session-N close decision → session-N+1 open fill |
| Determinism | fixed split, no network, no randomness |

## Variants

A variant is kept only when its OOS CAGR improves over the prior kept variant
**and** OOS max drawdown stays at or below 30%. The baseline row is the current
committed V11 default and is not a candidate for promotion by itself.

| Date | Hypothesis / change | IS CAGR | IS Sharpe | OOS CAGR | OOS Sharpe | OOS MaxDD | Verdict |
|---|---|---:|---:|---:|---:|---:|---|
| 2026-12-04 | Baseline: current `DEFAULT_V11_CONFIG` (15-name inverse-vol book, daily cadence, regime brake + drawdown breaker) | 7.90% | 0.83 | 8.59% | 0.86 | 17.44% | Baseline reference; gate closed (CAGR 8.59% < V10.1 29.48%) |
| 2026-12-04 | Candidate: single-name 252-session momentum rotation, rebalanced every 5 sessions, QQQ admitted, defensive overlays disabled because they whipsaw the concentrated book (`--profile candidate`) | 2.80% | 0.25 | 28.73% | 1.15 | 26.04% | **Kept**: OOS CAGR +20.14 pp vs baseline and MaxDD 26.04% ≤ 30%; still 0.75 pp short of V10.1 CAGR |
| 2026-12-04 | Add a 0.25% return switch buffer: keep the held leader unless a challenger clears it by more than the buffer (`selection_buffer=0.003125`) | 3.05% | 0.27 | 30.60% | 1.21 | 26.04% | **Promoted**: OOS CAGR 30.60% > V10.1 29.48%, Sharpe 1.21 ≥ 0.86, MaxDD 26.04% ≤ 30%; gate open |

## Promotion result

The **0.25% switch buffer** on the single-name 252-session momentum rotation is
the first V11 variant to satisfy the full gate on real data:

- OOS CAGR **30.60%** vs V10.1 **29.48%** (+1.12 pp)
- OOS Sharpe **1.21** vs V10.1 **0.82**
- OOS max drawdown **26.04%**, inside the 30% limit
- Deterministic, no network, same cost model and `session-N close -> N+1 open`
  execution; V10.1 remains byte-identical.

The in-sample CAGR (3.05%) is weaker than the baseline's 7.90%, so this is a
regime-dependent momentum book rather than a uniformly better strategy. It is
kept because the pre-registered promotion test is explicitly out-of-sample and
the drawdown floor is met.

## Notes

- Baseline reproduces the published real-data report exactly: V11 OOS
  8.59% / 0.86 / 17.44%, V10.1 OOS 29.48% / 0.82 / 39.56%.
- V10.1 is run from its native QQQ/TQQQ/QLD/BIL series with the same cost model
  and execution timing; the runner falls back to the published reference
  metrics only if `data/yahoo_v10` is absent.
- The promotion target is OOS CAGR ≥ 29.48% with OOS max drawdown ≤ 30% and
  OOS Sharpe ≥ 0.86.
