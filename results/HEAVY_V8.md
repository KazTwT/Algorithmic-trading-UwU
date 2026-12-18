# Heavy test battery — V8 headline (2026-12-14)

Config: **cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%**
Window: 2017-01-04 .. 2025-12-30, n = 2260 sessions.
Base: **52.93% CAGR / 1.200 Sharpe / -38.69% maxDD**.

Data: `results/heavy_v8.json` (part 1), `results/heavy_v8_part2.json` (part 2),
`results/causal_v8.txt` (causality + cap binding).
Scripts: `tmp/heavy_v8.py`, `tmp/heavy_v8_part2.py`, `tmp/causal_v8.py`.

---

## 1. Block bootstrap, 10,000 paths (block = 21 sessions)

| stat | p5 | p25 | p50 | p75 | p95 | mean | sd |
|---|---|---|---|---|---|---|---|
| CAGR % | 23.14 | 40.08 | **54.01** | 69.66 | 96.11 | 55.97 | 22.23 |
| Sharpe | 0.709 | — | **1.228** | — | 1.767 | 1.230 | — |
| maxDD % | -64.73 | — | **-45.53** | — | -32.31 | — | — |

- P(CAGR >= 50%) = **0.5736**. P(CAGR >= 30%) = 0.8921. P(CAGR < 0) = 0.0007.
- P(Sharpe >= 1) = 0.7586.
- P(maxDD worse than -50%) = **0.3341**. Worst path: -85.77%.

## 2. Cost sensitivity (`V8.COST_BPS`, one-way bps)

| bps | CAGR % | Sharpe | maxDD % |
|---|---|---|---|
| 2.5 (base) | 52.93 | 1.200 | -38.69 |
| 5.0 | 51.06 | 1.172 | -39.72 |
| 10.0 | 47.40 | 1.115 | -41.74 |
| 20.0 | 40.33 | 1.001 | -45.56 |

## 3. Rolling 3-year windows

| window | CAGR % | Sharpe | maxDD % |
|---|---|---|---|
| 2017-2019 | 46.34 | 1.243 | -28.08 |
| 2018-2020 | 58.28 | 1.377 | -28.08 |
| 2019-2021 | 75.40 | 1.515 | -36.47 |
| 2020-2022 | 40.35 | 1.056 | -36.47 |
| 2021-2023 | **23.85** | **0.745** | -38.69 |
| 2022-2024 | 23.56 | 0.690 | -29.60 |
| 2023-2025 | 74.26 | 1.319 | -38.45 |

## 4. Calendar years

| year | CAGR % | Sharpe | maxDD % |
|---|---|---|---|
| 2017 | 76.98 | 1.713 | -19.92 |
| 2018 | **-5.39** | -0.090 | -19.21 |
| 2019 | 87.13 | 1.690 | -28.08 |
| 2020 | 123.21 | 1.997 | -20.37 |
| 2021 | 29.06 | 0.820 | -36.47 |
| 2022 | **-4.36** | -0.011 | -21.34 |
| 2023 | 54.01 | 1.198 | -18.61 |
| 2024 | 28.16 | 0.710 | -23.65 |
| 2025 | 169.23 | 2.102 | -38.45 |

## 5. Halves and leave-one-year-out

- h1 2017-01-04..2021-06-30: 61.30% / 1.429 / -28.08
- h2 2021-07-01..2025-12-30: 44.99% / 1.021 / -38.69
- LOO CAGR range: **42.59%** (drop 2025) to **62.39%** (drop 2018). 6 of 9 above 50%.
  Drop 2020 45.81, drop 2019 49.11, drop 2017 50.18, drop 2023 52.80,
  drop 2021 56.22, drop 2024 56.36, drop 2022 62.17.

## 6. Year-block bootstrap (2,000 draws, whole years resampled)

- CAGR: median 52.29, p10 32.00, p90 76.75, min 9.28, max 114.87.
- P(CAGR >= 50%) = **0.5615**.
- Sharpe: median 1.235, 95% interval [0.611, 1.875].

## 7. Plan survival (3,000 paths, 4 seeds)

| seed | survival % | median final | p10 |
|---|---|---|---|
| 0 | 82.2 | $1,350,507 | $0 |
| 1 | 82.0 | $1,456,311 | $0 |
| 2 | 81.1 | $1,404,485 | $0 |
| 7 | 81.1 | $1,301,737 | $0 |

Mean 81.6%. Required CAGR for the 8-payment tuition stream is 29.70%; the p10
CAGR of 23.14 is the only place that bar is threatened.

## 8. Financing and leverage ladders

| fin % | CAGR % | Sharpe | maxDD % |
|---|---|---|---|
| 0.0 | 57.72 | 1.272 | -38.31 |
| 1.0 | 55.79 | 1.243 | -38.37 |
| 2.0 | 53.88 | 1.214 | -38.42 |
| 2.5 | 52.93 | 1.200 | -38.69 |
| 3.0 | 51.99 | 1.185 | -38.99 |
| 4.0 | 50.12 | 1.157 | -39.58 |
| 5.0 | 48.28 | 1.128 | -40.16 |

| lev | CAGR % | Sharpe | maxDD % |
|---|---|---|---|
| 3.50 | 40.44 | 1.214 | -28.70 |
| 4.00 | 45.51 | 1.211 | -32.43 |
| 4.50 | 49.56 | 1.205 | -36.06 |
| 5.00 | 52.93 | 1.200 | -38.69 |
| 5.50 | 56.31 | 1.206 | -41.63 |
| 6.00 | 58.57 | 1.204 | -44.91 |

Sharpe is flat 1.200-1.214 across the whole leverage ladder: leverage buys CAGR
and pays for it in drawdown, it does not change risk-adjusted return.

## 9. Mechanical checks

- Determinism: two independent builds give bit-identical returns and equity.
- Arithmetic: `triple_plan.stats` vs independent numpy, abs diff 0.0 on CAGR,
  Sharpe and maxDD.
- Causality: all three cap inputs recomputed on truncated history at 11
  checkpoints, max |truncated - full| = **0.000e+00**.
- Cluster seed: cap6 identical for seeds 0/1/2 (it never binds).
- Cap binding frequency: spy_beta 53.8% of days (mean 0.720, min 0.267);
  f_res 18.4% (mean 0.934); f_hyg 4.9% (mean 0.980, min 0.270).
- Window: 2017-01-03 and 2017-01-04 labels both give 52.9302%.

Note: the `causality` block inside `heavy_v8.json` is all-NaN. That is the known
unaligned-series trap (`SPY_RET` spans 2015-2025, `r_u` spans 2017-2025), not a
failure. The corrected check is `results/causal_v8.txt`.

---

## Verdict

1. **The 50% bar is a coin flip, not a floor.** P(CAGR >= 50%) = 57.4% on 10k
   block paths and 56.2% on year-block resampling. Median 54.0%. Quote the
   distribution, not the point.
2. **The realized -38.69% drawdown is a lucky draw.** Bootstrap median DD is
   -45.5%, p5 is -64.7%, worst is -85.8%, and there is a 33% chance of worse
   than -50%. This is the largest honesty gap in the headline.
3. **Costs are not the risk.** 4x the assumed cost (10bp one-way) still gives
   47.4% CAGR / 1.115 Sharpe.
4. **A 3-year stretch at ~24% is normal.** 2021-2023 is the worst rolling window
   at 23.85% / 0.745, and 2022-2024 is 23.56% / 0.690. Neither is a break.
5. **Only two negative years, both shallow:** 2018 -5.4%, 2022 -4.4%.
6. **Nothing mechanical is wrong.** Determinism, arithmetic, causality and seed
   invariance all pass at zero error.
