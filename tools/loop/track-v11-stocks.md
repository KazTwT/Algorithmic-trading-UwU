# T-V11D: beat V10.1 year by year

## Baseline

V11S-M5R (on this branch, `docs/strategy_v11_m5.md`): trend-gated 5-name
63-session momentum, rank weighting, 21-session cadence, ATR 2.5x, max 4 names
per sector, cash-only, `max_gross=1.0`.

OOS: CAGR 30.53%, Sharpe 1.20, MaxDD 26.47%. Per year vs V10.1:

| Year | M5R | V10.1 | Beat? |
|---|---:|---:|---|
| 2019 | 21.46% | 38.63% | no |
| 2020 | 103.45% | 54.30% | YES |
| 2021 | 27.41% | 66.78% | no |
| 2022 | 1.11% | -22.11% | YES |
| 2023 | 55.61% | 100.18% | no |
| 2024 | 12.46% | 56.90% | no |
| 2025 | 20.33% | 1.47% | YES |
| 2026 | 22.34% | -14.05% | YES |

## Objective

Maximise the **number of OOS calendar years in which V11 beats V10.1**, then
maximise CAGR, subject to:

- OOS max drawdown **<= 30%** (hard),
- no OOS calendar year worse than **-10%**,
- IS CAGR >= 7.90%,
- OOS Sharpe >= 1.00,
- both OOS halves positive.

Report a year-by-year table (V11, V10.1, beat/lose) for every kept variant.

## What is allowed for this track (changes from the previous rules)

- `max_gross` up to **1.25** (the engine's documented default), with
  `margin_limit` <= 0.25. `cash_only` may be False only when gross > 1.0.
- **Regime-scaled leverage**: e.g. 1.25x in RISK_ON, 1.0x neutral, 0.75x
  DEFENSIVE, 0.0-0.25x in EXTREME. This is the main hypothesis for closing the
  melt-up years.
- Breadth 4-8 names; rank-weight shape; 63/84/105/126 momentum and blends;
  12-minus-1; volatility-adjusted rank; cadence 10/21/30; sector caps.
- Everything else stays at documented defaults: stops, breaker, `regime_steps`.

## Still forbidden (non-negotiable)

- `max_gross` above 1.25 for any promotable variant. A 1.5x/2x run may appear
  only as a **labelled diagnostic** and is never promotable.
- Disabling or inflating broker/stops/breaker thresholds; flattened regime
  ladder; `min_positions` < 3; `max_position_weight` > 0.50; leveraged ETFs
  (TQQQ/QLD/UPRO/SSO/SHY) as holdings; any V10.1, execution, broker or settings
  edit; any order; any credential access.
- No synthetic data. Survivorship bias must be stated in every report.

## Deliverable

Update `docs/strategy_v11_m5.md` (append a "Year-by-year dominance" section and
the new variant table) with:

- each variant's config, IS/OOS CAGR, Sharpe, MaxDD,
- the year-by-year beat/lose table,
- the count of years beaten, and the honest statement that beating 3x-beta
  years (2013/2017/2023/2024) may be impossible under the 1.25x cap.

Reply `DONE` when the best variant under these rules is found, or when turns are
exhausted.
