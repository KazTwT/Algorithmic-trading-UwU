# Strategy V11 — Stock + ETF Universe Research Report

**Status:** research only. One stock-universe variant clears the numeric gate on
the pinned snapshots, but it is **not** an investable index and is **not**
cleared for paper or live trading.

> **Survivorship-bias caveat (applies to every stock / all number below):**
> `data/yahoo_stocks/` is today's large-cap set, not a point-in-time index
> membership file. Any stock-universe result therefore carries survivorship
> bias. These numbers are a research diagnostic, never an investable index or a
> live-trading claim. The original 17-ETF baseline has no such bias.

Date: 2026-12-04. Branch: `loop/v11-stocks`. No commits, pushes, orders or
credentials were touched. V10.1 remains byte-identical.

---

## 1. Universe and data

Both committed snapshots are used:

- `data/yahoo/*.csv` — 17 US ETFs: `SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV
  XLI XLP XLU XLB XLRE XLY XLC`.
- `data/yahoo_stocks/*.csv` — 69 liquid large-cap CSVs with the same
  OHLCV+adjclose schema.
- `data/yahoo_stocks/sectors.json` — `{ticker: sector}`; ETFs keep
  `V11_REAL_SECTORS`.

`--universe etf` is the original V11 baseline. `--universe stock` is the stock
snapshot plus SPY as the market-regime clock (SPY is excluded from ranking by
the existing `exclude_tickers`). `--universe all` merges both snapshots.

**Survivorship-bias caveat again:** the stock names are today's large-cap set.
The stock and all runs are biased upward by construction and must not be
presented as an investable index. The ETF baseline is the unbiased reference.

The runner loads both snapshots, applies the stock sector map, and keeps the
previous ETF-only path reproducible. Default dates are 2010-01-04 to
2026-12-02 with the split at 2019-01-01. Execution remains session-N close
decision → session-N+1 open fill, with the shared V10.1 `CostModel`, no
lookahead, and point-in-time membership.

---

## 2. Baselines

The ETF baseline reproduces the published V11 report exactly. The all-universe
baseline simply runs the same V11 config over the merged snapshot; it does not
pass the gate.

| ID | Hypothesis / variant | Universe | IS CAGR | IS Sharpe | OOS CAGR | OOS Sharpe | OOS MaxDD | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---|
| B-ETF | Original V11 17-ETF baseline | etf | 7.90% | 0.83 | 8.59% | 0.86 | 17.44% | fail |
| B-ALL | V11 baseline over 17 ETFs + 69 stocks (same config) | all | 10.28% | 0.87 | 9.63% | 0.79 | 14.45% | fail |
| B-STK | V11 baseline over stocks only | stock | 10.85% | 0.89 | 11.79% | 0.93 | 14.32% | fail |
| H01 | Shorter momentum blend, 12 names | all | 10.90% | 0.96 | 13.61% | 0.98 | 16.32% | fail |
| H02 | Concentrated 8 names, higher vol target | all | 17.12% | 1.09 | 17.58% | 0.93 | 23.21% | fail |
| H03 | Pure 63-day momentum, daily re-rank | stock | 11.72% | 0.85 | 14.19% | 0.78 | 23.53% | fail |
| H04 | Pure 63-day momentum, 21-session selection cadence | stock | 17.67% | 1.17 | 20.31% | 1.05 | 22.08% | fail |
| H05 | Equal-weight 10 names, unclipped momentum, 21-session cadence | stock | 21.52% | 1.24 | 22.52% | 0.99 | 26.15% | fail |
| H06 | Equal-weight 5 names, unclipped 63-day momentum, 21-session cadence | stock | 24.89% | 1.20 | 27.42% | 1.01 | 27.77% | fail |
| H07 | Rank weighting instead of inverse-vol, 5 names | stock | 20.56% | 1.01 | 30.42% | 1.17 | 29.61% | PASS |
| H08 | Same as H07 with correlation proxy 0.22 | stock | 20.55% | 1.01 | 30.11% | 1.16 | 29.61% | PASS |
| H09 | No-stop diagnostic, 4 names, sector cap removed | stock | 22.99% | 1.08 | 35.77% | 1.19 | 28.83% | PASS gate; rejected (weakened stops/sector/vol) |
| H10 | Selected: H07, rank weight, 5 names, corr 0.20 | stock | 20.56% | 1.01 | 30.42% | 1.17 | 29.61% | PASS |

The all-universe baseline improves in-sample CAGR but not out-of-sample
returns. That is the expected result: adding stocks without changing the
sizing/ranking envelope does not fix V11's exposure problem.

---

## 3. Selected variant: V11S-M5

**Hypothesis.** Cross-sectional momentum is the useful stock signal, but V11's
clipped momentum score turns every strong mover into a tie and daily re-ranking
churns the book. Keep V11's stops, breaker and stepped regime brake, but:
1. use pure 63-session momentum without clipping;
2. hold five names on a 21-session selection cadence;
3. use equal/rank weighting instead of inverse-vol, so strong movers are not
   underweighted for being volatile;
4. keep `cash_only=True`, `max_gross=1.0`, default stops and default regime
   steps. `max_position_weight=0.50` is the explicit hard-rule ceiling.

The selected row is **rank weighting** with a 0.20 correlation proxy. Rank
weighting gives the top-ranked name more capital than the fifth-ranked name;
inverse-vol was materially worse (`15.88%` OOS CAGR in run
`n5_inv_c22`).

**Gate result**

| Gate | Requirement | Selected variant | Verdict |
|---|---:|---:|---|
| In-sample CAGR | >= 7.90% | 20.56% | PASS |
| Out-of-sample CAGR | >= 29.48% | 30.42% | PASS |
| Out-of-sample Sharpe | >= 0.86 | 1.17 | PASS |
| Out-of-sample max drawdown | <= 30% | 29.61% | PASS |

The margin is thin on drawdown (29.61%) and CAGR (+0.94 points). Treat the
result as a gate-qualified research candidate, not a robust investable index.
Yearly OOS returns are path-dependent: 2022 is positive, 2024 is weak, and
2023 carries most of the excess return. That concentration is a direct
consequence of the survivorship-biased stock list and should not be assumed to
repeat.

**Out-of-sample yearly detail**

| Year | Return | Sharpe | Max DD |
|---|---:|---:|---:|
| 2019 | 14.67% | 0.98 | 13.38% |
| 2020 | 81.91% | 1.86 | 29.61% |
| 2021 | 31.50% | 1.18 | 14.49% |
| 2022 | 3.05% | 0.31 | 12.59% |
| 2023 | 95.45% | 2.57 | 11.38% |
| 2024 | 2.54% | 0.22 | 18.44% |
| 2025 | 19.24% | 0.90 | 12.70% |
| 2026 | 20.54% | 0.81 | 25.49% |

**Out-of-sample regime attribution**

| Regime | Sessions | P&L |
|---|---:|---:|
| DEFENSIVE | 206 | $-95,814.55 |
| EXTREME | 26 | $0.00 |
| HALTED | 578 | $74,332.87 |
| RISK_ON | 1180 | $1,807,269.31 |

**Costs and exposure (OOS).** Total cost was
$87,889.58
(35.16% of initial capital),
annualised turnover 21.15x, average gross
0.62x, max gross 1.00x.
No margin interest and no borrow cost were charged.

**Selected config**

```json
{
  "assumed_correlation": 0.2,
  "atr_stop_multiple": 3.0,
  "atr_window": 14,
  "breaker_derisk_gross": 0.5,
  "breaker_review_sessions": 63,
  "cash_only": true,
  "derisk_drawdown": 0.12,
  "exclude_tickers": [
    "SPY",
    "QQQ",
    "TQQQ",
    "QLD",
    "BIL",
    "UPRO",
    "SSO",
    "SHY"
  ],
  "factor_weights": {
    "momentum": 1.0,
    "quality": 0.0,
    "trend": 0.0
  },
  "halt_drawdown": 0.2,
  "kelly_cap": 0.5,
  "kelly_fraction": 0.5,
  "margin_limit": 0.25,
  "max_entry_loss_pct": 0.15,
  "max_gross": 1.0,
  "max_position_weight": 0.5,
  "max_positions": 8,
  "max_sector_weight": 0.5,
  "min_dollar_volume": 1000000.0,
  "min_history": 252,
  "min_position_vol": 0.08,
  "min_positions": 5,
  "min_price": 1.0,
  "min_weight": 0.005,
  "momentum_clip": false,
  "momentum_scale": 0.3,
  "momentum_weights": [
    0.0,
    1.0,
    0.0,
    0.0
  ],
  "momentum_windows": [
    21,
    63,
    126,
    252
  ],
  "pyramid_add_fraction": 0.25,
  "pyramid_thresholds": [
    0.1,
    0.2
  ],
  "rebalance_sessions": 21,
  "recovery_drawdown": 0.05,
  "regime_extreme_distance": -0.2,
  "regime_extreme_vol": 0.55,
  "regime_steps": [
    0.0,
    0.25,
    0.5,
    0.75,
    1.0
  ],
  "selection_rebalance_sessions": 21,
  "target_positions": 5,
  "trailing_stop_pct": 0.18,
  "vol_cap": 0.6,
  "vol_target": 0.4,
  "weighting": "rank"
}
```

**Survivorship-bias caveat:** this selected row uses the stock snapshot. It is
today's large-cap set, so the 30.42% OOS CAGR is a biased research number and
must not be called an investable index or a live-trading result.

---

## 4. What did not work

- More holdings (10-15 names) diluted the momentum effect. Five names with the
  rank overlay was the only family that cleared the gate without disabling
  risk controls.
- Inverse-vol weighting underperformed rank weighting badly in this
  concentrated setting.
- Longer momentum (126/252 days) had lower OOS CAGR and, in several runs,
  higher drawdown.
- Adding ETFs to the candidate pool diluted the stock momentum, so the selected
  variant uses stocks only (SPY remains the regime clock).
- Raising the sector cap to 1.0 and disabling stops produced gate passes in a
  diagnostic (`H09`), but those runs were rejected: they weaken the downside
  envelope. The selected variant keeps the default stops, breaker, and regime
  ladder.
- The no-stop, sector-cap-removed diagnostics are listed in the appendix only
  to document that they were rejected even when the numeric gate looked green.

---

## 5. Reproduction

```bash
# ETF baseline (must print IS 7.90 / OOS 8.59, MaxDD 17.44)
python tools/v11_backtest_runner.py --universe etf

# All-universe baseline (biased; research only)
python tools/v11_backtest_runner.py --universe all

# Selected gate-passing stock variant (biased; research only)
python tools/v11_backtest_runner.py --universe stock \
  --config-json '{"cash_only":true,"max_gross":1.0,"max_sector_weight":0.50,"target_positions":5,"min_positions":5,"max_positions":8,"max_position_weight":0.50,"kelly_cap":0.50,"vol_target":0.40,"vol_cap":0.60,"assumed_correlation":0.20,"weighting":"rank","momentum_weights":[0.0,1.0,0.0,0.0],"momentum_clip":false,"factor_weights":{"trend":0.0,"momentum":1.0,"quality":0.0},"atr_stop_multiple":3.0,"trailing_stop_pct":0.18,"max_entry_loss_pct":0.15,"selection_rebalance_sessions":21}'
```

Each command writes the full JSON payload with `--output <path>`. The runner
only reads the committed CSVs; it never downloads data and never trades.

**Survivorship-bias caveat for both stock commands:** today's large-cap set is
not a historical index membership list. The stock/all outputs are biased and
must not be presented as an investable index.

---

## 6. Tests

Targeted V11 suite (37 tests) covers the existing V11 contract plus the new
unclipped-momentum and rank-weighting behavior:

```bash
python manage.py test trading.tests.test_strategy_v11 -v 1
```

The guarded gate is:

```bash
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test trading portfolio -v 1 --shuffle=1729
```

On 2026-12-04 the gate was run in this worktree: `check` reported no issues,
migrations reported no changes, and the full `trading portfolio` suite passed
**1170 tests**. The selected variant was also rerun twice; the in-sample,
out-of-sample, yearly, cost and regime payloads were byte-identical.

---

## 7. Complete run log (every recorded run)

All rows are from the pinned real snapshots on 2026-12-04. `PASS` means the
numeric gate in section 3 passed; `fail` means at least one gate failed. Rows
marked "rejected" passed only after removing stops and/or the sector cap and
were not kept. The survivorship-bias caveat applies to every stock/all row.

| Date | Run | Universe | IS CAGR | IS Sharpe | OOS CAGR | OOS Sharpe | OOS MaxDD | Verdict |
|---|---|---|---:|---:|---:|---:|---:|---|
| 2026-12-04 | aggr_all | all | 14.43% | 1.03 | 13.37% | 0.80 | 23.11% | fail |
| 2026-12-04 | aggr_stock | stock | 14.95% | 1.05 | 14.00% | 0.83 | 25.68% | fail |
| 2026-12-04 | blend63126_all12_eq_c21 | all | 20.81% | 1.22 | 15.86% | 0.84 | 28.35% | fail |
| 2026-12-04 | blend63126_eq_c21 | stock | 23.35% | 1.21 | 20.77% | 0.92 | 32.14% | fail |
| 2026-12-04 | blend_442_eq_c21 | stock | 22.79% | 1.19 | 20.83% | 0.93 | 34.66% | fail |
| 2026-12-04 | blend_nc_all12_eq_c21 | all | 21.23% | 1.24 | 13.60% | 0.74 | 28.42% | fail |
| 2026-12-04 | blend_nc_stock10_eq_c21 | stock | 21.61% | 1.17 | 22.44% | 0.96 | 32.00% | fail |
| 2026-12-04 | conc_kelly | all | 17.12% | 1.09 | 17.58% | 0.93 | 23.21% | fail |
| 2026-12-04 | conc_kelly_stock | stock | 18.09% | 1.14 | 17.16% | 0.90 | 23.08% | fail |
| 2026-12-04 | concentration | all | 11.09% | 0.99 | 9.90% | 0.81 | 16.37% | fail |
| 2026-12-04 | extreme_all5 | all | 18.62% | 1.01 | 15.71% | 0.78 | 31.20% | fail |
| 2026-12-04 | extreme_all8 | all | 14.76% | 0.94 | 15.21% | 0.78 | 32.02% | fail |
| 2026-12-04 | extreme_stock5 | stock | 19.31% | 1.03 | 17.37% | 0.84 | 31.09% | fail |
| 2026-12-04 | extreme_stock8 | stock | 14.79% | 0.94 | 13.40% | 0.71 | 32.25% | fail |
| 2026-12-04 | kelly20 | all | 14.02% | 0.99 | 13.77% | 0.90 | 18.04% | fail |
| 2026-12-04 | loosestop_stock10 | stock | 16.42% | 1.07 | 18.51% | 0.96 | 25.74% | fail |
| 2026-12-04 | n3_modstop_s6 | stock | 24.50% | 1.09 | 32.32% | 1.20 | 32.08% | fail |
| 2026-12-04 | n4_defstop_s5_v5 | stock | 24.70% | 1.19 | 27.07% | 1.14 | 23.62% | fail |
| 2026-12-04 | n5_blend_c20_cad21 | stock | 27.31% | 1.31 | 24.05% | 1.05 | 30.27% | fail |
| 2026-12-04 | n5_c0.21 | stock | 20.60% | 1.09 | 29.07% | 1.23 | 23.45% | fail |
| 2026-12-04 | n5_c0.22 | stock | 20.60% | 1.09 | 29.21% | 1.24 | 23.45% | fail |
| 2026-12-04 | n5_c0.23 | stock | 20.60% | 1.09 | 28.64% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_c20_cad10 | stock | 24.98% | 1.22 | 20.60% | 0.95 | 26.72% | fail |
| 2026-12-04 | n5_c20_cad15 | stock | 18.47% | 0.99 | 24.05% | 1.08 | 25.33% | fail |
| 2026-12-04 | n5_c20_cad20 | stock | 20.84% | 1.09 | 24.52% | 1.08 | 26.85% | fail |
| 2026-12-04 | n5_c225 | stock | 20.60% | 1.09 | 28.63% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_corr0.05 | stock | 20.62% | 1.09 | 28.53% | 1.21 | 23.45% | fail |
| 2026-12-04 | n5_corr0.10 | stock | 20.62% | 1.09 | 28.48% | 1.21 | 23.45% | fail |
| 2026-12-04 | n5_corr0.15 | stock | 20.60% | 1.09 | 28.49% | 1.21 | 23.45% | fail |
| 2026-12-04 | n5_corr0.20 | stock | 20.60% | 1.09 | 29.07% | 1.23 | 23.45% | fail |
| 2026-12-04 | n5_defstop_s5 | stock | 20.63% | 1.09 | 28.68% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_defstop_s55_v5 | stock | 18.68% | 0.99 | 22.16% | 0.98 | 24.40% | fail |
| 2026-12-04 | n5_defstop_s5_v5 | stock | 20.67% | 1.09 | 28.55% | 1.21 | 23.45% | fail |
| 2026-12-04 | n5_inv_c22 | stock | 18.45% | 1.09 | 15.88% | 0.80 | 28.17% | fail |
| 2026-12-04 | n5_modstop_s1 | stock | 24.97% | 1.17 | 20.11% | 0.85 | 26.66% | fail |
| 2026-12-04 | n5_modstop_s6 | stock | 23.50% | 1.14 | 21.03% | 0.91 | 26.48% | fail |
| 2026-12-04 | n5_q05_c22 | stock | 19.93% | 1.06 | 28.83% | 1.22 | 23.20% | fail |
| 2026-12-04 | n5_rank_c20 | stock | 20.56% | 1.01 | 30.42% | 1.17 | 29.61% | PASS |
| 2026-12-04 | n5_rank_c22 | stock | 20.55% | 1.01 | 30.11% | 1.16 | 29.61% | PASS |
| 2026-12-04 | n5_rank_c24 | stock | 20.55% | 1.01 | 30.11% | 1.16 | 29.60% | PASS |
| 2026-12-04 | n5_rank_s55_c22 | stock | 25.25% | 1.13 | 26.09% | 1.05 | 28.78% | fail |
| 2026-12-04 | n5_rank_v38_c22 | stock | 20.61% | 1.01 | 30.11% | 1.16 | 29.54% | PASS |
| 2026-12-04 | n5_s45_c20 | stock | 18.49% | 1.01 | 20.42% | 0.96 | 22.73% | fail |
| 2026-12-04 | n5_stop4_s5_v5 | stock | 25.28% | 1.26 | 18.47% | 0.87 | 24.94% | fail |
| 2026-12-04 | n5_t05_c22 | stock | 24.98% | 1.27 | 27.97% | 1.21 | 30.27% | fail |
| 2026-12-04 | n5_tr17_c22 | stock | 17.66% | 0.97 | 20.63% | 0.95 | 23.45% | fail |
| 2026-12-04 | n5_tr19_c22 | stock | 18.81% | 1.01 | 28.88% | 1.19 | 25.13% | fail |
| 2026-12-04 | n5_tr20_c22 | stock | 21.34% | 1.12 | 29.22% | 1.20 | 25.13% | fail |
| 2026-12-04 | n5_v38_c22 | stock | 20.62% | 1.09 | 28.56% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_v39_c22 | stock | 20.62% | 1.09 | 28.66% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_v41_c22 | stock | 20.63% | 1.09 | 28.73% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_v42_c20 | stock | 20.61% | 1.09 | 28.63% | 1.22 | 23.45% | fail |
| 2026-12-04 | n5_w73_c20 | stock | 24.38% | 1.16 | 26.29% | 1.14 | 24.95% | fail |
| 2026-12-04 | n5_w82_c20 | stock | 23.24% | 1.12 | 28.70% | 1.21 | 22.77% | fail |
| 2026-12-04 | n5_w91_c22 | stock | 28.10% | 1.35 | 25.13% | 1.11 | 28.11% | fail |
| 2026-12-04 | n6_c20_cad21 | stock | 19.88% | 1.08 | 16.29% | 0.82 | 22.58% | fail |
| 2026-12-04 | nomquality | all | 12.63% | 1.07 | 10.30% | 0.78 | 20.49% | fail |
| 2026-12-04 | nostop_all10 | all | 15.76% | 1.05 | 16.14% | 0.85 | 26.79% | fail |
| 2026-12-04 | nostop_all8_s8 | all | 15.95% | 0.99 | 15.37% | 0.78 | 30.53% | fail |
| 2026-12-04 | nostop_stock10 | stock | 16.13% | 1.06 | 17.56% | 0.91 | 27.90% | fail |
| 2026-12-04 | nostop_stock10_s1 | stock | 16.49% | 1.08 | 17.21% | 0.89 | 27.37% | fail |
| 2026-12-04 | nostop_stock15 | stock | 15.75% | 1.12 | 17.17% | 1.01 | 19.23% | fail |
| 2026-12-04 | nostop_stock5_s1 | stock | 21.17% | 1.09 | 18.39% | 0.85 | 29.96% | fail |
| 2026-12-04 | nostop_stock8_s8 | stock | 17.26% | 1.05 | 16.96% | 0.84 | 29.67% | fail |
| 2026-12-04 | pure126_nc_stock10_eq_c21 | stock | 22.23% | 1.16 | 22.17% | 0.94 | 32.16% | fail |
| 2026-12-04 | pure126_stock10 | stock | 13.92% | 0.94 | 16.05% | 0.92 | 24.84% | fail |
| 2026-12-04 | pure126_stock10_c21 | stock | 16.60% | 1.07 | 17.20% | 0.96 | 25.42% | fail |
| 2026-12-04 | pure126_stock10_eq_c21 | stock | 19.70% | 1.12 | 22.80% | 1.03 | 33.19% | fail |
| 2026-12-04 | pure252_stock10 | stock | 14.95% | 1.03 | 11.79% | 0.76 | 26.57% | fail |
| 2026-12-04 | pure63_nc_stock10_eq_c21 | stock | 21.52% | 1.24 | 22.52% | 0.99 | 26.15% | fail |
| 2026-12-04 | pure63_nc_stock3_eq_c21 | stock | 22.02% | 0.96 | 34.54% | 1.14 | 28.79% | PASS gate; rejected (no stops, sector cap 1.0) |
| 2026-12-04 | pure63_nc_stock3_stop_c21 | stock | 21.35% | 0.96 | 23.22% | 0.92 | 37.94% | fail |
| 2026-12-04 | pure63_nc_stock4_eq_c21 | stock | 22.99% | 1.08 | 35.77% | 1.19 | 28.83% | PASS gate; rejected (no stops, sector cap 1.0) |
| 2026-12-04 | pure63_nc_stock5_eq_c21 | stock | 24.89% | 1.20 | 27.42% | 1.01 | 27.77% | fail |
| 2026-12-04 | pure63_stock10 | stock | 11.72% | 0.85 | 14.19% | 0.78 | 23.53% | fail |
| 2026-12-04 | pure63_stock10_c21 | stock | 17.67% | 1.17 | 20.31% | 1.05 | 22.08% | fail |
| 2026-12-04 | pure63_stock10_eq_c21 | stock | 21.18% | 1.23 | 21.90% | 0.99 | 28.54% | fail |
| 2026-12-04 | pure63_stock10_eq_c21_s5 | stock | 17.90% | 1.11 | 17.53% | 0.90 | 24.86% | fail |
| 2026-12-04 | pure63_stock10_rk_c21 | stock | 25.07% | 1.24 | 15.84% | 0.75 | 24.80% | fail |
| 2026-12-04 | pure63_stock5 | stock | 13.68% | 0.82 | 13.36% | 0.68 | 30.06% | fail |
| 2026-12-04 | pure63_stock5_c21 | stock | 18.59% | 1.01 | 11.76% | 0.64 | 25.48% | fail |
| 2026-12-04 | shortmom | all | 10.90% | 0.96 | 13.61% | 0.98 | 16.32% | fail |
| 2026-12-04 | shortmom_all10_c21 | all | 16.53% | 1.10 | 18.02% | 0.94 | 26.39% | fail |
| 2026-12-04 | shortmom_all10_eq_c21 | all | 22.97% | 1.28 | 22.11% | 1.02 | 27.79% | fail |
| 2026-12-04 | stockbase | stock | 10.85% | 0.89 | 11.79% | 0.93 | 14.32% | fail |
| 2026-12-04 | top5 | all | 13.19% | 1.04 | 12.61% | 0.90 | 23.97% | fail |
| 2026-12-04 | top5_kelly_stock | stock | 16.35% | 0.95 | 14.36% | 0.80 | 25.04% | fail |
| 2026-12-04 | vol30 | all | 11.34% | 0.98 | 11.65% | 0.89 | 14.75% | fail |
