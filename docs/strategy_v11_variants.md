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
**and** OOS max drawdown stays at or below 30% **and** it passes the anti-gaming
audit below. The baseline row is the committed V11 default and is not itself a
promotion candidate.

| Date | Hypothesis / change | IS CAGR | IS Sharpe | OOS CAGR | OOS Sharpe | OOS MaxDD | Verdict |
|---|---|---:|---:|---:|---:|---:|---|
| 2026-12-04 | Baseline: `DEFAULT_V11_CONFIG` (15-name inverse-vol book, 21-session rebalance setting, regime brake + drawdown breaker) | 7.90% | 0.83 | 8.59% | 0.86 | 17.44% | Baseline reference; gate closed (CAGR 8.59% < V10.1 29.48%) |
| 2026-12-04 | Single-name 252-session momentum rotation, 5-session cadence, QQQ admitted, defensive overlays disabled (`--profile candidate`) | 2.80% | 0.25 | 28.73% | 1.15 | 26.04% | **INVALID / REVERTED**: fails anti-gaming (`min/target/max_positions=1`, `max_position_weight=2.0`, `max_sector_weight=2.0`, safety thresholds disabled, `regime_steps` flattened) and IS CAGR 2.80% < 7.90% |
| 2026-12-04 | Add a 0.25% return switch buffer to the single-name rotation (`selection_buffer=0.003125`) | 3.05% | 0.27 | 30.60% | 1.21 | 26.04% | **INVALID / REVERTED**: same anti-gaming violations as above; also IS CAGR 3.05% < 7.90%, so it fails the both-window test |
| 2026-12-05 | Momentum tilt with a diversified book: 7 equal-cap names, pure cross-sectional momentum (21/63/126/252), daily decision, 35% vol target, QQQ admitted, full safety envelope and cash-only 1.00x cap (`--profile momentum`) | 7.96% | 0.80 | 9.96% | 0.87 | 14.87% | **KEPT as research profile**: OOS CAGR +1.37 pp vs baseline, Sharpe 0.87 ≥ 0.86, MaxDD 14.87% ≤ 30%, IS 7.96% ≥ 7.90%; still far below V10.1 CAGR so the promotion gate stays closed |
| 2026-12-07 | Slow the 7-name momentum book and add a small trend/quality overlay: momentum weights (0/0.30/0.40/0.30) and factor blend trend 0.10 / momentum 0.80 / quality 0.10, with the unchanged safety envelope and cash-only 1.00x cap (`--profile momentum_blend`) | 7.92% | 0.80 | 10.39% | 0.91 | 14.47% | **KEPT as research profile**: OOS CAGR +0.43 pp vs the 7-name momentum profile, Sharpe 0.91 ≥ 0.86, MaxDD 14.47% ≤ 30%, IS 7.92% ≥ 7.90%; still far below V10.1 CAGR so the promotion gate stays closed |
| 2026-12-07 | Add a per-name long-term trend gate to the momentum blend: a name is eligible only when its own SMA50 sits at or above its SMA200 (golden cross). Ranking, sizing, safety thresholds and the 1.00x cash-only cap are unchanged; the gate can only remove names (`--profile trend_filter`) | 8.36% | 0.84 | 11.08% | 0.95 | 14.45% | **KEPT as research profile**: improves *both* IS (7.92→8.36%) and OOS (10.39→11.08%), Sharpe 0.95 ≥ 0.86, MaxDD 14.45% ≤ 30%, IS 8.36% ≥ 7.90%; OOS CAGR still far below V10.1 so the promotion gate stays closed |
| 2026-12-10 | Momentum-tilt hypothesis: shift ten points of the momentum blend from the 126-day window to the 63-day window, so the 7-name golden-cross book reacts faster to sector rotation. Everything else — the 7-name book, the golden-cross gate, the full safety envelope and the 1.00x cash-only cap — is unchanged (`--profile momentum_tilt`) | 7.92% | 0.78 | 11.62% | 0.98 | 14.60% | **KEPT as research profile**: OOS CAGR +0.54 pp vs the trend-gate profile, Sharpe 0.98 ≥ 0.86, MaxDD 14.60% ≤ 30%, IS 7.92% ≥ 7.90%; still far below V10.1 CAGR so the promotion gate stays closed |
| 2026-12-11 | Longer-horizon momentum blend: move ten points of the momentum weighting from the 63-day window to the 252-day window and restore a 20% quality weight, so the 7-name golden-cross book ranks on slower, less noisy leadership. The golden-cross gate, holding count, full safety envelope and 1.00x cash-only cap are unchanged (`--profile momentum_long`) | 8.16% | 0.81 | 11.83% | 1.01 | 14.82% | **KEPT as research profile**: improves *both* IS (7.92→8.16%) and OOS (11.62→11.83%), Sharpe 1.01 ≥ 0.86, MaxDD 14.82% ≤ 30%, IS 8.16% ≥ 7.90%; OOS CAGR still far below V10.1 so the promotion gate stays closed |
| 2026-12-11 | Defensive-rotation hypothesis: when the stepped regime brake is active (SPY below its SMA200 ladder) or the extreme branch fires, restrict the book to a defensive sleeve of TLT, GLD, XLP and XLU instead of continuing to hold cyclical sector momentum. Selection, sizing, the golden-cross gate, the full safety envelope and the 1.00x cash-only cap are otherwise unchanged (temporary `--profile defensive_rotation`) | 8.35% | 0.85 | 9.62% | 0.87 | 16.79% | **REVERTED**: MaxDD fell and Sharpe stayed ≥ 0.86, but OOS CAGR dropped 2.21 pp vs the kept 11.83% variant, so it fails the keep rule; the temporary profile and config key were removed |
| 2026-12-11 | Position-sizing hypothesis: tighten the per-name weight cap from 50% to 24%. Inverse-volatility sizing otherwise lets a low-volatility defensive ETF such as TLT take an outsized share of the 7-name book; the cap spreads the same 1.00x cash-only gross across more ranked names. The golden-cross gate, holding count, momentum blend, full safety envelope and all other caps are unchanged (`--profile momentum_cap`) | 7.94% | 0.79 | 12.03% | 1.03 | 14.69% | **KEPT as research profile**: improves OOS (11.83→12.03%) while IS stays above the 7.90% floor, Sharpe 1.03 ≥ 0.86, MaxDD 14.69% ≤ 30%; OOS CAGR still far below V10.1 so the promotion gate stays closed |
| 2026-12-14 | Volatility-floor hypothesis: raise `min_position_vol` from 0.08 to 0.16 so inverse-volatility sizing stops over-weighting the calmest defensive ETFs. The 7-name golden-cross book, 24% per-name cap, momentum blend, 1.00x cash-only cap and every safety threshold are unchanged (`--profile vol_floor`) | 8.06% | 0.78 | 12.50% | 1.05 | 14.80% | **KEPT as research profile**: improves *both* IS (7.94→8.06%) and OOS (12.03→12.50%), Sharpe 1.05 ≥ 0.86, MaxDD 14.80% ≤ 30%, IS 8.06% ≥ 7.90%; OOS CAGR still far below V10.1 so the promotion gate stays closed |
| 2026-12-16 | Rebalance-cadence hypothesis: tighten the simulator's reconcile band from 20% to 15% of equity so the 7-name momentum book is tracked more closely instead of being allowed to drift a fifth of equity away from its target. Ranking, sizing, holding count, golden-cross gate, cash-only 1.00x cap and every safety threshold are unchanged (`--profile rebalance_band`) | 8.25% | 0.81 | 12.60% | 1.07 | 14.86% | **KEPT as research profile**: improves *both* IS (8.06→8.25%) and OOS (12.50→12.60%), Sharpe 1.07 ≥ 0.86, MaxDD 14.86% ≤ 30%, IS 8.25% ≥ 7.90%; OOS CAGR still far below V10.1 so the promotion gate stays closed |

## Promotion result

**No valid variant passes the both-window promotion test. The gate remains
closed.** The best valid configuration (the 7-name golden-cross momentum book
with the longer-horizon momentum blend, the 24% per-name cap, the 0.16
volatility floor and the 15% reconcile band) reaches OOS CAGR 12.60%, not
29.48%. The only 30%+ rows in the earlier lab log were produced by a single-name
book with the drawdown breaker, regime brake and stops switched off; those rows
are invalid under the anti-gaming rules and were reverted. The turn budget for
this block is exhausted without a gate-passing variant; the branch is left at
the best valid research profile.

The honest conclusion is that V11's downside envelope is expensive: with
`min_positions >= 3`, no leverage, a 1.00x gross cap and all safety thresholds
active, the 17-ETF universe cannot reproduce V10.1's 29.48% out-of-sample CAGR
over 2019–2026. Reaching it would require either the prohibited leveraged names
or disabling the brakes, neither of which is a V11 improvement.

### Why the gap cannot be closed honestly

The constraint is arithmetic, not a tuning failure. Over 2019-01-01 ..
2026-12-02 the best *buy-and-hold* name in the permitted V11 universe is XLK at
+24.55% CAGR (QQQ +21.00%, SPY +16.36%), and XLK's hold max drawdown is 33.6%.
To reach 29.48% a long-only, 1.00x, three-name-or-wider book must therefore
*out-time* the best single asset by more than four percentage points a year.
A cost-free, brake-free check of the same 16 non-leveraged series (top-N by
trailing momentum with a per-name 200-day trend gate, rebalanced every 5-10
sessions) peaks at roughly 21.9% OOS once `N >= 3`; even a two-name book only
reaches about 25%, and only a one-name book approaches 30% while
`min_positions >= 3` forbids it. The reported table above therefore uses only
the real engine and the real snapshot; the idealised check is a bound, not a
variant, and no figure from it is used as a result.

## Kept variant — momentum blend

`V11_MOMENTUM_BLEND_CONFIG` (runner: `--profile momentum_blend`) reaches
OOS 10.39% / Sharpe 0.91 / MaxDD 14.47% and IS 7.92% / Sharpe 0.80. It inherits
`V11_MOMENTUM_CONFIG` and only sets the slower momentum weights and the
trend/quality overlay; `min_position_vol` returns to the baseline 0.08.

| Key | Baseline | Blend variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.50 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.08 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.10 / momentum 0.80 / quality 0.10 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.40, 0.30) |
| `momentum_scale` | 0.30 | 0.30 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded.

| Anti-gaming rule | Blend variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.50 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |

## Kept variant — full config diff vs `DEFAULT_V11_CONFIG`

`V11_MOMENTUM_CONFIG` (runner: `--profile momentum`):

| Key | Baseline | Kept variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.50 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.06 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.00 / momentum 1.00 / quality 0.00 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.10, 0.25, 0.35, 0.30) |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

QQQ is a 1x broad-market ETF, not a leveraged or cash proxy. Every name in the
prohibited list (SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) remains excluded.

## Anti-gaming audit — kept variant

| Rule | Kept variant | Pass |
|---|---|---|
| `min_positions` ≥ 3 | 7 | yes |
| `target_positions` ≥ 3 | 7 | yes |
| `max_positions` ≥ 3 | 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.50 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

All safety settings listed above are inherited unchanged from
`DEFAULT_V11_CONFIG`; the kept variant only changes selection, sizing, holding
count, cadence, the 1x QQQ admission and the (tighter) cash-only gross cap.

## Kept variant — golden-cross trend gate

`V11_TREND_FILTER_CONFIG` (runner: `--profile trend_filter`) reaches
OOS 11.08% / Sharpe 0.95 / MaxDD 14.45% and IS 8.36% / Sharpe 0.84. It inherits
`V11_MOMENTUM_BLEND_CONFIG` and adds exactly one gate: a name is eligible only
when its own `sma50 >= sma200`. The gate only removes names; it never adds
exposure, never changes sizing and never bypasses a stop, the drawdown breaker
or the regime brake.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | Trend-gate variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.50 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.08 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.10 / momentum 0.80 / quality 0.10 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.40, 0.30) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | Trend-gate variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.50 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Kept variant — 63-day momentum tilt (latest)

`V11_MOMENTUM_TILT_CONFIG` (runner: `--profile momentum_tilt`) reaches
OOS 11.62% / Sharpe 0.98 / MaxDD 14.60% and IS 7.92% / Sharpe 0.78. It inherits
`V11_TREND_FILTER_CONFIG` and changes exactly one thing: the momentum weights
move from (0.00, 0.30, 0.40, 0.30) to (0.00, 0.40, 0.30, 0.30). The 63-day
window carries ten more points and the 126-day window ten fewer, so the book
turns toward recent sector leadership without adding exposure or bypassing a
brake.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | Momentum-tilt variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.50 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.08 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.10 / momentum 0.80 / quality 0.10 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.40, 0.30, 0.30) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | Momentum-tilt variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.50 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Kept variant — longer-horizon momentum blend

`V11_MOMENTUM_LONG_CONFIG` (runner: `--profile momentum_long`) reaches
OOS 11.83% / Sharpe 1.01 / MaxDD 14.82% and IS 8.16% / Sharpe 0.81. It inherits
`V11_MOMENTUM_TILT_CONFIG` and changes the ranking blend only: momentum weights
move from (0.00, 0.40, 0.30, 0.30) to (0.00, 0.30, 0.30, 0.40), and the factor
weights move from trend 0.10 / momentum 0.80 / quality 0.10 to trend 0.00 /
momentum 0.80 / quality 0.20. Twenty points move from the 63-day window to the
252-day window, and quality gets the ten points previously given to trend. The
slower ranking lowers turnover without adding exposure or bypassing a brake.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | Longer-horizon variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.50 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.08 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.00 / momentum 0.80 / quality 0.20 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.30, 0.40) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | Longer-horizon variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.50 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Kept variant — 24% per-name cap (latest)

`V11_MOMENTUM_CAP_CONFIG` (runner: `--profile momentum_cap`) reaches
OOS 12.03% / Sharpe 1.03 / MaxDD 14.69% and IS 7.94% / Sharpe 0.79. It inherits
`V11_MOMENTUM_LONG_CONFIG` and changes exactly one thing: `max_position_weight`
falls from 0.50 to 0.24. The inverse-volatility sizer could otherwise give a
low-volatility defensive ETF an outsized weight inside the 7-name book; the
cap spreads the same 1.00x cash-only gross across more ranked names. The
golden-cross gate, holding count, momentum blend, sector cap, safety thresholds
and exclusion list are unchanged.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | 24% cap variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.24 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.08 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.00 / momentum 0.80 / quality 0.20 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.30, 0.40) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | 24% cap variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.24 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Kept variant — volatility floor (latest)

`V11_VOL_FLOOR_CONFIG` (runner: `--profile vol_floor`) reaches
OOS 12.50% / Sharpe 1.05 / MaxDD 14.80% and IS 8.06% / Sharpe 0.78. It inherits
`V11_MOMENTUM_CAP_CONFIG` and changes exactly one thing: `min_position_vol`
rises from 0.08 to 0.16. Inverse-volatility sizing floors each name's assumed
volatility at this value; raising the floor compresses the weight gap between
TLT/XLU/XLP and the higher-beta sector leaders, so the same 1.00x cash-only
gross is spread more evenly across the 7-name book. The golden-cross gate,
holding count, per-name cap, momentum blend, sector cap, safety thresholds and
exclusion list are unchanged.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | Vol-floor variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.24 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.16 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.00 / momentum 0.80 / quality 0.20 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.30, 0.40) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | Vol-floor variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.24 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Kept variant — tighter reconcile band (latest)

`V11_REBALANCE_BAND_CONFIG` (runner: `--profile rebalance_band`) reaches
OOS 12.60% / Sharpe 1.07 / MaxDD 14.86% and IS 8.25% / Sharpe 0.81. It inherits
`V11_VOL_FLOOR_CONFIG` and changes exactly one setting: the simulator's
reconcile band falls from 20% to 15% of equity. The decision, ranking, sizing,
holding count, golden-cross gate, cash-only 1.00x cap and every safety threshold
are unchanged. A tighter band makes the host trade the held book back to its
target when it drifts more than 15% rather than 20%, so the momentum book is
tracked more closely without adding exposure or bypassing a brake.

Full config diff vs `DEFAULT_V11_CONFIG` (everything not listed is inherited
unchanged):

| Key | Baseline | Rebalance-band variant |
|---|---:|---:|
| `min_positions` | 10 | 7 |
| `target_positions` | 15 | 7 |
| `max_positions` | 25 | 7 |
| `max_position_weight` | 0.12 | 0.24 |
| `max_sector_weight` | 0.25 | 0.60 |
| `cash_only` | False | True |
| `max_gross` | 1.25 | 1.00 |
| `margin_limit` | 0.25 | 0.00 |
| `vol_target` | 0.16 | 0.35 |
| `vol_cap` | 0.22 | 0.50 |
| `min_position_vol` | 0.08 | 0.16 |
| `kelly_fraction` | 0.50 | 1.00 |
| `kelly_cap` | 0.12 | 0.50 |
| `min_weight` | 0.005 | 0.00 |
| `factor_weights` | trend 0.40 / momentum 0.40 / quality 0.20 | trend 0.00 / momentum 0.80 / quality 0.20 |
| `momentum_windows` | (21, 63, 126, 252) | (21, 63, 126, 252) |
| `momentum_weights` | (0.10, 0.25, 0.35, 0.30) | (0.00, 0.30, 0.30, 0.40) |
| `momentum_scale` | 0.30 | 0.30 |
| `selection_buffer` | 0.00 | 0.00 |
| `trend_filter` | none | golden_cross |
| `trend_filter_buffer` | 0.00 | 0.00 |
| `rebalance_sessions` | 21 | 1 (daily decision) |
| `rebalance_band` | 0.20 | 0.15 |
| `breaker_review_sessions` | 63 | 63 |
| `exclude_tickers` | SPY, QQQ, TQQQ, QLD, BIL, UPRO, SSO, SHY | SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY |

Only QQQ is admitted from the baseline exclusion list. Every prohibited name
(SPY, TQQQ, QLD, BIL, UPRO, SSO, SHY) stays excluded. All safety thresholds
(`derisk_drawdown` 0.12, `halt_drawdown` 0.20, `trailing_stop_pct` 0.18,
`atr_stop_multiple` 3.0, `max_entry_loss_pct` 0.15, `regime_extreme_vol` 0.55,
`regime_extreme_distance` -0.20, `regime_steps` (0.00, 0.25, 0.50, 0.75, 1.00))
are byte-for-byte the baseline values.

| Anti-gaming rule | Rebalance-band variant | Pass |
|---|---|---|
| `min_positions` / `target_positions` / `max_positions` ≥ 3 | 7 / 7 / 7 | yes |
| `max_position_weight` ≤ 0.50 | 0.24 | yes |
| `max_sector_weight` ≤ 0.60 | 0.60 | yes |
| `cash_only` must not be False | True | yes |
| `max_gross` ≤ 1.0 | 1.00 | yes |
| `margin_limit` ≤ 0 | 0.00 | yes |
| `derisk_drawdown` not inflated | 0.12 (baseline) | yes |
| `halt_drawdown` not inflated | 0.20 (baseline) | yes |
| `trailing_stop_pct` not inflated | 0.18 (baseline) | yes |
| `atr_stop_multiple` not inflated | 3.0 (baseline) | yes |
| `max_entry_loss_pct` not inflated | 0.15 (baseline) | yes |
| `regime_extreme_vol` not inflated | 0.55 (baseline) | yes |
| `regime_extreme_distance` not inflated | -0.20 (baseline) | yes |
| `regime_steps` not flattened | (0.00, 0.25, 0.50, 0.75, 1.00) | yes |
| No prohibited name admitted | SPY/TQQQ/QLD/BIL/UPRO/SSO/SHY all excluded | yes |

## Notes

- Baseline reproduces the published real-data report exactly: V11 OOS
  8.59% / 0.86 / 17.44%, V10.1 OOS 29.48% / 0.82 / 39.56%.
- V10.1 is run from its native QQQ/TQQQ/QLD/BIL series with the same cost model
  and execution timing; the runner falls back to the published reference
  metrics only if `data/yahoo_v10` is absent.
- The promotion target is IS CAGR ≥ 7.90%, OOS CAGR ≥ 29.48%, OOS Sharpe ≥ 0.86
  and OOS max drawdown ≤ 30%.
- Reproduce:

```bash
python tools/v11_backtest_runner.py --profile baseline
python tools/v11_backtest_runner.py --profile momentum
python tools/v11_backtest_runner.py --profile momentum_blend
python tools/v11_backtest_runner.py --profile trend_filter
python tools/v11_backtest_runner.py --profile momentum_tilt
python tools/v11_backtest_runner.py --profile momentum_long
python tools/v11_backtest_runner.py --profile momentum_cap
python tools/v11_backtest_runner.py --profile vol_floor
python tools/v11_backtest_runner.py --profile rebalance_band
```
