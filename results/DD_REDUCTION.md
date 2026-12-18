# Lowering the drawdown — V8 headline (2026-12-14)

Question: the headline runs at -38.69% maxDD. What actually brings it down?

Answer: **fewer names, not less leverage.** `TOP_N=4` at 3.50x gives
**53.62% CAGR / 1.407 Sharpe / -28.24% maxDD / 86.5% survival** — the same
return as the current headline with 10.5pp less drawdown, at lower gross
(1.608 vs 2.121) and lower leverage (3.50x vs 5.00x).

Data: `results/dd_candidates.json`, `results/dd_top4_clean.json`,
`results/dd_top4_neighbours.json`, `results/dd_levers*.json`.
Scripts: `tmp/dd_diag.py`, `tmp/dd_levers{,2,3,4,5,6,7,8,9}.py`.

---

## 1. Where the drawdown comes from

The drawdown is **not market beta**. Full-sample beta is 0.865 but R² is only
0.137, and in the two worst episodes beta collapses:

| peak -> trough | depth | sessions | SPY over window | beta | R² |
|---|---|---|---|---|---|
| 2021-09-08 -> 2023-02-24 | -38.69% | 443 | -7.29% | 0.58 | 0.11 |
| 2025-02-13 -> 2025-05-14 | -38.45% | 114 | -0.96% | 0.18 | 0.04 |
| 2023-12-12 -> 2024-02-13 | -29.60% | 211 | **+7.23%** | 2.55 | 0.18 |
| 2019-07-18 -> 2019-10-02 | -28.08% | 83 | -2.55% | 0.85 | 0.13 |

The book lost 30% in 2023-24 while SPY rose 7%. This is a momentum crash, not a
market drawdown. Consequence: **hedging SPY does not work.** A static short of
0.50x equity cuts CAGR from 52.93% to 42.85% and only takes DD from -38.69% to
-37.89%. A drawdown-conditional hedge is worse once the same-day look-ahead is
removed.

## 2. The lever that works: name count

The book holds `TOP_N` names, so at 5x each name is `5/TOP_N` of equity. At
`TOP_N=6` that is 83% per name. Cutting to 4 names concentrates the book into
the names where the composite score is strongest.

At 3.50x, with the caps recomputed on each book:

| names | CAGR | Sharpe | maxDD | boot p50 | boot p5 | P(<-50) | surv | gross |
|---|---|---|---|---|---|---|---|---|
| top3 | 55.55 | 1.364 | -38.72 | -37.29 | -54.95 | 10.8% | 85.9 | 1.575 |
| **top4** | **53.62** | **1.407** | **-28.24** | **-33.42** | **-48.63** | **3.8%** | **86.5** | 1.608 |
| top5 | 43.68 | 1.249 | -32.13 | -34.04 | -50.09 | 5.1% | 71.8 | 1.587 |
| top6 | 40.44 | 1.214 | -28.70 | -34.46 | -50.81 | 5.9% | 67.1 | 1.559 |

**This is not a "fewer names" effect — the ranking carries the alpha.** Controls
at 5.00x:

| variant | CAGR | Sharpe | maxDD |
|---|---|---|---|
| top4 (ranks 1-4) | 66.24 | 1.363 | -37.67 |
| top4 skipping ranks 1-2 (ranks 3-6) | 32.49 | 0.865 | -49.16 |
| random 4 of the top 6 | 20.95 | 0.652 | -60.53 |
| top6 skipping ranks 1-2 (ranks 3-8) | 21.54 | 0.677 | -70.71 |

Dropping the top two names destroys the strategy. The top of the ranking is
where the return lives.

## 3. The frontier

`TOP_N=4`, caps recomputed on the top-4 book, fin 2.5%:

| lev | CAGR | Sharpe | maxDD | boot p50 | boot p5 | P(<-50) | surv | gross |
|---|---|---|---|---|---|---|---|---|
| 3.00x | 46.31 | 1.415 | -24.40 | -29.15 | -42.93 | 0.8% | 80.9 | 1.388 |
| 3.25x | 50.07 | 1.412 | -26.33 | -31.28 | -45.71 | 2.0% | 84.6 | 1.499 |
| **3.50x** | **53.62** | **1.407** | **-28.24** | **-33.42** | **-48.63** | **3.8%** | **86.5** | 1.608 |
| 3.75x | 57.18 | 1.403 | -30.12 | -35.45 | -51.33 | 6.2% | 88.5 | 1.717 |
| 4.00x | 60.65 | 1.399 | -31.97 | -37.49 | -53.84 | 9.0% | 89.5 | 1.823 |
| 4.50x | 66.03 | 1.390 | -35.61 | -41.10 | -58.30 | 17.1% | 91.1 | 2.008 |
| 5.00x | 70.08 | 1.378 | -38.40 | -44.54 | -62.67 | 28.2% | 91.7 | 2.169 |

Sharpe is flat 1.378-1.415 across the whole ladder. Drawdown scales linearly
with leverage. This is a clean frontier, not a fitted point.

**Against the current headline (top6, 5.00x, 52.93% / 1.200 / -38.69%):**

| | CAGR | Sharpe | maxDD | boot p50 | P(<-50) | surv |
|---|---|---|---|---|---|---|
| top6 5.00x | 52.93 | 1.200 | -38.69 | -45.72 | 34.1% | 78.4 |
| top4 3.50x | 53.62 | 1.407 | -28.24 | -33.42 | 3.8% | 86.5 |

Same return, 10.5pp less realized drawdown, 12.3pp less median bootstrap
drawdown, and the chance of a worse-than-50% drawdown falls from 34% to 4%.

## 4. Stress

- Financing 5%: top4 3.50x = 50.69% / 1.352 / -28.63% / 83.7% survival.
  Still clears 50%.
- Halves: h1 1.361, h2 1.458 — the second half is *better*, the opposite of the
  top6 decay pattern.
- LOO at 3.50x: 43.57% (drop 2025) to 62.60% (drop 2018). 5 of 9 above 50%.

## 5. What does not work

| lever | result |
|---|---|
| more names (top8/10/12) | 46.03 / 34.47 / 33.45 — destroys the signal |
| per-name cap 0.65 / 0.50 | 48.99/-40.32, 42.83/-38.03 — just de-levers, DD not better |
| inverse-ATR weights | 47.55 / 1.163 / -44.05 — worse on every metric |
| signal-dispersion brake | 54.34 / 1.287 / -44.40 — DD gets worse |
| static SPY short 0.50x | 42.85 / 1.080 / -37.89 — 10pp CAGR for 0.8pp DD |
| drawdown-conditional SPY short | fails once same-day look-ahead is removed |

## 6. The crowding brake — real but not bankable

Cutting gross to 0.50x when the average pairwise correlation of the 6 picks
exceeds its 80th percentile gives 61.44% / 1.383 / -34.93% / 88.1% survival at
5.00x. It is causal (it reads only returns through `j-1`) and the placebo
(shuffling the signal within each year) collapses it to 51.52%.

But **half the gain comes from 10 days out of 2260**, and the top 5 days give
33%. It is a crash-avoidance filter that catches a handful of -13% to -18%
days, not a persistent regime effect. `V8.REBAL = 5`, so the signal is only
refreshed every 5 sessions and any staleness kills it. Do not bank it.

---

## Verdict

1. **The drawdown is a momentum crash, not market beta.** SPY hedging is
   useless; the 2023-24 episode lost 30% while SPY rose 7%.
2. **Name count is the lever.** `TOP_N=4` beats `TOP_N=6` on CAGR, Sharpe,
   drawdown and survival at every leverage tested.
3. **Recommended: top4 at 3.50x — 53.62% CAGR / 1.407 Sharpe / -28.24% maxDD /
   86.5% survival.** Same return as today's headline, 10.5pp less drawdown.
4. **Honest caveat:** the realized -28.24% is partly a lucky draw. The bootstrap
   median is -33.4%, and the realized DD is noisy across name counts
   (-38.72 at top3, -28.24 at top4, -32.13 at top5, -28.70 at top6). Quote the
   bootstrap median, not the point.
5. **Concentration risk is real.** Four names at ~40% of equity each. The
   controls show the alpha is in the top 2-4 names, so this is a bet on the
   ranking staying informative.
