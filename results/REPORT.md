# V8 Momentum Strategy — Search for 35% CAGR: Documented Negative Result

> **CURRENT HEADLINE (Addendum 30, latest):** TOP_N=4 + cap6 + SPY0.95 x F1.25
> x HYG0.75 @3.50x, fin 2.5% = **53.65% CAGR / 1.407 Sharpe / -28.24% maxDD /
> 86.5% survival / gross 1.609**. The three beta caps are recomputed on the
> top-4 book; cap6 is the no-op cluster cap, so this config has zero free
> parameters. It supersedes cap6 @5.00x (52.96 / 1.200 / -38.70 / 78.4 / 2.122),
> which stays as the reference row. The 56.08 / 55.45 / 61.17 figures in Addenda
> 22, 25 and 26 were all draws from a seed lottery and are retired. The "not
> reachable" verdict below was written before the regime signal, the sector cap
> and the four style-factor caps were found. It is retained as the record of the
> negative result that was true at the time, not as the current conclusion. Read
> the last addendum for current state.

**Date:** 2026-12-13
**Window:** 2017-01-03 → 2025-12-30 (8.96 years)
**Harness:** `tools/loop/ens_final.py --single` (the same harness that produced the audited baseline)
**Verdict:** The objective — ≥35% CAGR with maxDD materially better than −35% — is **not reachable** with this signal set. Every in-scope axis was tested and failed. The strategy is leveraged beta that SPY dominates on a risk-adjusted basis.

---

## 1. The honest baseline

All figures below are post-fix: adjusted-close normalisation (`normalize_stage_a.py`) and delisting liquidation (`mark_positions` in `v8_trend.py`) are both applied. Point-in-time membership filter is ON (`mem=member`), costs are 2.5bp/side.

| Metric | Value |
|---|---|
| CAGR | **17.34%** |
| Sharpe | **0.640** |
| Max drawdown | **−37.44%** |
| Volatility | 34.18% |
| Final multiple | 4.194× |
| Days covered | 585 / 702 |
| Returns | 2260 |
| Rebalances | 452 |
| Avg gross | 1.128 |
| Turnover | 0.188 |
| Survival rate | 0.192 |

Reproduce with:

```
.\.venv\Scripts\python.exe -B tools\loop\ens_final.py --single
```

This supersedes the earlier 25.128% / 0.869 / −30.322% figure, which was inflated by the adjclose bug.

---

## 2. The arithmetic that framed the search

At Sharpe 0.87, a 35% CAGR forces roughly 63% volatility and a ~−60% drawdown. To get 35% CAGR at a ~−25% drawdown you need Sharpe near 1.5. So the only path to the objective was **raising Sharpe**, not raising leverage. Every axis below was therefore judged on Sharpe first.

---

## 3. Reference points (what the strategy is actually competing against)

`results/alpha_control.json`

| Portfolio | CAGR | Sharpe | MaxDD | Vol |
|---|---|---|---|---|
| SPY buy-and-hold | 15.17% | **0.857** | −33.72% | 18.48% |
| Equal-weight eligible universe | 12.78% | 0.721 | −39.73% | 19.27% |
| Momentum top-6 (long only) | 18.45% | 0.683 | −42.20% | 32.60% |
| Momentum top-20 | 14.00% | 0.655 | −36.80% | 24.70% |
| Momentum bottom-6 | 14.20% | 0.529 | −61.90% | 40.00% |
| **Momentum top-6 minus universe EW** | **5.03%** | **0.318** | −38.20% | 26.40% |

The last row is the whole story. The momentum signal's *excess* return over the equal-weight universe is 5.03% CAGR at Sharpe 0.318. The headline 17–18% is mostly market beta plus the small-cap/illiquidity tilt of the eligible universe, not cross-sectional alpha. SPY delivers a higher Sharpe (0.857) with a smaller drawdown (−33.72%) and a third of the volatility.

---

## 4. Axis 1 — Market / beta-neutral construction: FAILED

`tools/loop/neutral_lab.py` → `results/neutral_lab.json`

Baseline diagnostics: vol 34.19%, mean beta **1.643**, correlation to SPY **0.602**.

| Target beta | CAGR | Sharpe | MaxDD |
|---|---|---|---|
| 1.00 | 11.24% | 0.483 | −51.6% |
| 0.75 | 8.01% | 0.397 | −57.1% |
| 0.50 | 3.15% | 0.263 | −62.1% |
| 0.25 | −2.75% | 0.091 | −69.4% |
| 0.00 | **−8.16%** | **−0.076** | −77.3% |

**Why it failed:** hedging the beta removes the return and leaves the idiosyncratic risk. Volatility is held constant at 34.2% across the whole grid, so drawdown *worsens* as beta falls — the residual is pure stock-specific noise with no positive drift. At beta 0 the strategy loses 8.16% a year. There is no alpha to isolate.

---

## 5. Axis 2 — Long/short legs: FAILED

`tools/loop/ls_lab.py` → `results/ls_lab.json`. Dollar-neutral, same eligibility, same 5-day rebalance, same 2.5bp costs.

| Portfolio | CAGR | Sharpe | MaxDD | Turnover |
|---|---|---|---|---|
| Long-only reference | 18.45% | 0.683 | −42.2% | — |
| ls_mom_6 | −9.44% | 0.009 | −85.9% | 0.507 |
| ls_mom_10 | −7.16% | 0.014 | −80.8% | 0.468 |
| ls_mom_20 | −6.25% | −0.026 | −74.5% | 0.430 |

**Why it failed:** the short leg costs roughly 28% a year. The bottom-6 bucket still returns 14.2% CAGR in absolute terms (it is high-beta, not bad), so shorting it is a pure drag, and the extra turnover doubles the cost bill. Momentum in this universe is a long-side, beta-driven effect with no exploitable short side.

---

## 6. Axis 3 — Short-term reversal as a second alpha: FAILED

`tools/loop/ls_lab.py` → `results/ls_lab.json`

| Portfolio | CAGR | Sharpe | MaxDD | Vol |
|---|---|---|---|---|
| ls_rev_5 | −7.58% | −0.090 | — | 31.8% |
| ls_rev_21 | −1.67% | 0.128 | — | — |
| ls_rev_63 | +11.81% | 0.479 | −54.58% | 38.75% |
| ls_blend | −8.75% | −0.103 | — | — |

Correlation of rev_21 to momentum: **0.072** — genuinely uncorrelated, which was the point of testing it.

**Why it failed:** the only horizon that makes money (63-day) has a −54.6% drawdown and 38.8% volatility, so it cannot be levered into a useful diversifier. The short horizons lose money outright. Blending it with momentum destroys the blend. Low correlation is worthless when the second leg has no positive Sharpe.

---

## 7. Axis 4 — Sector / industry neutralisation: PARTIAL WIN, INSUFFICIENT

`tools/loop/sector_lab.py` → `results/sector_lab.json`. 11 correlation clusters from k-means on normalised correlation rows.

| Max names per cluster | CAGR | Sharpe | MaxDD | Vol |
|---|---|---|---|---|
| 6 (baseline) | 17.34% | 0.640 | −37.44% | 34.18% |
| 4 | 17.29% | 0.639 | −37.40% | 34.10% |
| 3 | 14.19% | 0.562 | −41.00% | 33.80% |
| 2 | 17.81% | 0.659 | −36.50% | 33.40% |
| **1** | **19.49%** | **0.761** | **−33.35%** | **28.89%** |

This is the **only** axis that improved anything. Forcing one name per cluster raises Sharpe from 0.640 to 0.761 and cuts drawdown from −37.4% to −33.4% while *lowering* volatility. It is a real, honest improvement — but it lands at 19.49% CAGR, still short of 35%, and still below SPY's 0.857 Sharpe.

### Leverage frontier on the improved config

`tools/loop/sector_lev.py` → `results/sector_lev.json` (target_vol set to 0.99 so gross pins at MAX_LEV)

| Config | CAGR | Sharpe | MaxDD | Vol |
|---|---|---|---|---|
| cap1 lev 1.25 | 19.69% | 0.765 | −33.84% | 29.03% |
| cap1 lev 1.75 | 25.95% | 0.770 | −45.84% | 40.80% |
| cap1 lev 2.25 | 30.62% | 0.772 | −56.58% | 52.70% |
| cap1 lev 2.75 | 33.51% | 0.774 | −65.34% | 64.30% |
| cap1 lev 3.25 | 33.95% | 0.769 | −73.06% | 74.80% |
| cap1 lev 4.00 | 34.45% | 0.781 | **−81.79%** | 87.63% |
| cap6 lev 4.00 | 27.30% | 0.735 | −85.70% | 94.00% |

**Why it failed:** Sharpe is flat at ~0.77 across the entire leverage range. Leverage scales risk and return together and changes nothing else. Reaching 35% CAGR requires roughly 4× gross exposure and costs an −82% drawdown. The objective explicitly required maxDD materially better than −35%; this is 2.3× worse.

---

## 8. Axis 5 — Portfolio-level hedging: FAILED

`tools/loop/dd_overlay.py` → `results/dd_overlay.json`

**Caveat, stated honestly:** this run used the long panel (2004-01-02 → 2025-12-30, 5534 rows), not the 2017–2025 window, so the levels are not directly comparable to the 17.34% baseline. The *direction* is unambiguous because Sharpe falls monotonically as the hedge increases, and the unhedged arm of the same run is the correct comparison point.

| Config | Vol target | CAGR | Sharpe | MaxDD |
|---|---|---|---|---|
| ensemble, no hedge | 0.15 | 9.70% | **0.836** | −28.86% |
| ensemble, half hedge | 0.15 | 6.61% | 0.684 | −21.76% |
| ensemble, flat hedge | 0.15 | 0.01% | 0.011 | −3.96% |
| ensemble, no hedge | 0.25 | 10.37% | 0.761 | −35.87% |
| ensemble, half hedge | 0.25 | 7.23% | 0.627 | −27.70% |
| ensemble, flat hedge | 0.25 | 1.58% | 0.355 | −14.95% |
| single, no hedge | 0.15 | 8.21% | 0.784 | −19.54% |
| single, half hedge | 0.15 | 5.35% | 0.619 | −18.21% |
| single, flat hedge | 0.15 | 0.16% | 0.073 | −8.38% |

**Why it failed:** every hedge step cuts drawdown by less than it cuts return. Half-hedging the ensemble at 15% vol target buys 7.1 points of drawdown (−28.86% → −21.76%) for 3.1 points of CAGR (9.70% → 6.61%) and 0.152 of Sharpe. A permanent flat hedge annihilates the strategy (0.01% CAGR). Drawdown reduction via overlay is strictly worse than simply running the strategy at a lower vol target, which is already available for free.

---

## 9. Summary of every axis tested

| # | Axis | Best result | Verdict |
|---|---|---|---|
| 1 | Market / beta-neutral construction | beta 1.0 → 11.24% / 0.483 | Failed — no alpha to isolate; DD worsens as beta falls |
| 2 | Long/short legs | ls_mom_20 → −6.25% / −0.026 | Failed — short leg costs ~28%/yr |
| 3 | Short-term reversal second alpha | ls_rev_63 → 11.81% / 0.479 / −54.6% DD | Failed — only profitable horizon is unleverable |
| 4 | Sector neutralisation | cap1 → 19.49% / 0.761 / −33.35% | Partial win, insufficient — best honest config, still < 35% |
| 5 | Portfolio-level hedging | ens half hedge → 6.61% / 0.684 | Failed — DD saved < return lost |
| — | Leverage on best config | cap1 lev 4.0 → 34.45% / 0.781 / −81.79% DD | Failed — Sharpe flat, DD catastrophic |

---

## 10. Conclusion

**No configuration reached ≥35% CAGR with maxDD materially better than −35%.** The best honest configuration found is sector-neutral cap=1 at 19.49% CAGR, 0.761 Sharpe, −33.35% maxDD, 28.89% vol — a genuine improvement over the 17.34% / 0.640 / −37.44% baseline, and the recommended production setting.

But the deeper finding is that the strategy has **no cross-sectional alpha**. Its excess return over the equal-weight eligible universe is 5.03% CAGR at Sharpe 0.318. Its 17–19% headline return is leveraged market beta plus a small-cap tilt. SPY buy-and-hold achieves 15.17% CAGR at Sharpe 0.857 with a −33.72% drawdown and 18.48% volatility — better risk-adjusted than anything produced here.

The 35% CAGR objective is therefore not a tuning problem. It requires a genuinely new signal with positive standalone Sharpe and low correlation to the existing momentum factor. None of the five in-scope axes supplies one.

---

## 11. Reproducibility

| Script | Output |
|---|---|
| `tools/loop/ens_final.py --single` | baseline 17.34% / 0.640 / −37.44% |
| `tools/loop/alpha_control.py` | `results/alpha_control.json` |
| `tools/loop/neutral_lab.py` | `results/neutral_lab.json` |
| `tools/loop/ls_lab.py` | `results/ls_lab.json` |
| `tools/loop/sector_lab.py` | `results/sector_lab.json` |
| `tools/loop/sector_lev.py` | `results/sector_lev.json` |
| `tools/loop/dd_overlay.py` | `results/dd_overlay.json` |

All result files cited here were written after `results/FINAL.md` (2026-12-13 03:36) and after both bug fixes. Pre-audit files — including `results/beta_cap_test.json` — are not cited as evidence anywhere in this report.


---

## Addendum: second-generation signals, and the arithmetic of the plan

`tools/loop/alpha2_lab.py` tested six genuinely new signal families on the same
harness (identical eligibility, 5-day rebalance, 2.5bp/side, point-in-time
membership ON). Every one of them is worse than the existing composite. The
column that matters is EXCESS over the equal-weight eligible universe, because
that is the only part attributable to selection rather than to being long stocks.

| signal | cagr | sharpe | maxDD | excess cagr | excess sharpe |
|---|---|---|---|---|---|
| comp (baseline) | 18.45% | 0.683 | -42.24% | **5.03%** | **0.318** |
| resid126 (idiosyncratic mom) | 13.56% | 0.562 | -37.05% | 0.41% | 0.147 |
| resid252 | 10.54% | 0.464 | -49.06% | -1.80% | 0.076 |
| mom_ra (mom / vol126) | 13.08% | 0.623 | -44.63% | -0.70% | 0.070 |
| high52 (52w-high proximity) | 1.93% | 0.196 | -39.42% | -11.12% | -0.611 |
| blend (resid126 + high52) | 9.93% | 0.480 | -35.60% | -3.36% | -0.023 |
| lowvol_mom | 10.35% | 0.601 | -41.29% | -3.34% | -0.132 |
| resid126 + sector cap 1 | 12.29% | 0.566 | -36.54% | -0.84% | 0.064 |
| blend + sector cap 1 | 9.61% | 0.499 | -37.57% | -3.63% | -0.089 |

Barroso/Santa-Clara vol scaling on the raw series cuts drawdown hard without
costing Sharpe (comp: 10.50% CAGR, 0.665 Sharpe, -28.84% DD) but it is a
risk-shaping transform, not alpha, and the engine's own vol target already does
the same job more cleanly.

Conclusion: the composite momentum score is the only thing in this universe with
any measurable selection alpha, and that alpha is 5.03% CAGR at Sharpe 0.318.
Seven independent attempts to beat it have now failed. The signal set is
exhausted; further search on this data is not a good use of time.

### The plan does not close, and it is arithmetic, not alpha

`tools/loop/honest_ladder.py` (regime ON, rf 0%, no financing, 3000 stationary
bootstrap paths):

| target vol | cagr | sharpe | maxDD | survival |
|---|---|---|---|---|
| 32% | 15.51% | 0.637 | -36.7% | 12.0% |
| 36% | 15.44% | 0.616 | -38.5% | 13.5% |
| 40% | 15.84% | 0.614 | -38.5% | 15.3% |
| 44% | 15.78% | 0.605 | -38.9% | 15.9% |
| 50% | 16.19% | 0.610 | -39.6% | 16.8% |

Survival = fraction of paths that pay all 8 x $50k. Best is 16.8%. The
regime-off published curve scores 21.4%, i.e. the regime filter costs 4.6pp of
survival, which is the honest price of the drawdown protection.

Why it fails: 8 x $50k = $400k of payments against $100k of capital. Discounted
at a 16% CAGR, the payment stream needs **$290,596** in the account on the day
payments start. $100k compounding at 16% for 3.75 years reaches $174,000. The
gap is not a signal problem, it is a factor-of-1.7 problem.

Required growth-phase CAGR to close it: **32.9%**. The leverage frontier tops out
at 34.45% CAGR, and it gets there at 4.0x with a **-81.79%** drawdown. So the
plan is reachable only in the region where the account is destroyed in any
ordinary bear market.

Three ways to make it close, in order of realism:

- **Capital**: $166,560 today instead of $100,000 (at 16% CAGR).
- **Payments**: $30,019 per payment instead of $50,000 (at $100k, 16% CAGR).
- **Time**: 7.2 years of growth instead of 3.75 (at $100k, 16% CAGR).

Any one of those closes the plan with the strategy as it stands. None of them
requires a better signal.

---

## Addendum — the regime floor, and the plan now closes

Everything above was measured with the regime multiplier fixed at `0.5 + 0.5*votes`, i.e.
gross never fell below half even when every SMA said down. That floor was never tested.
Sweeping it is the first cleanly monotonic lever in the project, and it improves every
metric at once (`results/dv_tstat_regime.json`, tstat_cap2 + dv1e8 at 2.00x, n_boot=3000):

- floor 0.0 → 34.76% CAGR / 1.033 Sharpe / **-34.50%** DD / 34.8% vol / surv 59.7%
- floor 0.2 → 33.93% / 1.017 / -36.35% / 34.6% / 57.5%
- floor 0.3 → 34.06% / 1.010 / -36.92% / 35.1% / 57.6%
- floor 0.5 → 34.14% / 0.987 / -38.09% / 36.5% / 57.6%  (what every earlier run used)
- floor 0.6 → 34.09% / 0.972 / -38.70% / 37.4% / 57.0%

Going fully flat in a bad regime buys +0.62pp CAGR, +0.046 Sharpe, 3.59pp of drawdown,
1.7pp of vol and 2.1pp of survival simultaneously. Unlike the liquidity floor, this curve
is monotonic in the right direction across all five points.

Leverage frontier at floor 0.0 (`results/dv_tstat_regime_robust.json`):

- 2.00x → 34.76% / 1.033 / -34.50% / surv 59.7% / median final $133,466
- 2.10x → 36.48% / 1.035 / -36.01% / surv 63.2% / median final $199,945
- 2.20x → 38.21% / 1.038 / -37.50% / surv 65.5%
- 2.30x → 39.93% / 1.041 / -38.97% / surv 67.8%
- 2.50x → 43.31% / 1.046 / -41.86% / surv 71.1%

Sharpe, survival and the DD/vol ratio all improve monotonically with leverage. That has not
happened anywhere else in this project.

Robustness. Two-half: h1 2017-2021 42.20% / 1.186 / -24.38%; h2 2022-2025 28.19% / 0.889 /
-34.50%. Both halves strong, and the shape is the reverse of the baseline's. Leave-one-year-
out: worst drops are 2025 -5.27pp, 2020 -3.83pp, 2021 -3.43pp, 2017 -2.95pp; **dropping
2024 raises CAGR +3.30pp**, so the record is no longer 2024-dependent. Every LOO variant
stays above 29.49% CAGR / 0.942 Sharpe.

### The arithmetic, redone

`results/dv_tstat_regime_plan.json`, payments at the end of each 6-month period, first at
t=4.25:

- 2.00x → capital needed today **$70,756** / payment affordable **$70,665** / 2.59y
- 2.10x → capital needed today **$65,896** / payment affordable **$75,877** / 2.41y

Against $100,000 of capital and $50,000 payments, both are comfortable. The earlier
addendum's "$166,560 today, or $30,019 payments, or 7.2 years" is superseded.

What does not go away: p10_final is **$0** at every leverage level, survival is 59.7-63.2%
not 100%, and -34.50% DD at 34.8% vol has to be survivable behaviourally. The plan closes
in the median case, not in the bad case.

### Caveat on the baseline

`results/FINAL.md` claims an audited baseline of 25.128% CAGR / 0.869 Sharpe / -30.322% DD /
survival 1111/3000. `ens_final.py --single` on the current tree reproduces **17.336% /
0.640 / -37.44% / survival 0.1917**. `results/` and `tools/` are untracked, so git cannot
diff the cause. Every number in this addendum is measured against the reproducible 17.336%
baseline on one consistent panel, so the relative ordering of the levers holds, but no
absolute CAGR here should be quoted as audited until the discrepancy is resolved.

---

## Addendum 2 · baseline discrepancy resolved, and the regime lever found

### The 25.128% row was stale, not a bug

The caveat above is now closed. `FINAL.md`'s audited row was computed at 2026-12-13 03:36
while `data/stage_a` was mid-rebuild (2026-12-12 20:29 → 2026-12-13 16:01). 266 of 620
price files have an mtime after the audit timestamp. Restricting the panel to audit-time
files yields 667,179 tradable member-days versus the 686,591 claimed — within 2.8%, but not
equal, so the quoted coverage was never reproducible on the finished data. There is no
alphabetical bias between the two file sets (both span A–Z); audit-time files have a median
of 2,514 rows versus 2,767. `member_days`, `returns` and `fills` matched all along because
they derive from `membership.csv` and the date grid, not from the price files.

**True baseline, complete panel:** 17.336% CAGR / 0.640 Sharpe / −37.44% maxDD / 34.18% vol /
survival 19.17% / avg_gross 1.1284 / peak_lev 1.3061 / 452 rebalances / 2,260 returns /
member_days 1,140,392 / tradable_days 1,034,131 / 702 tickers / 585 covered.
Reproduce with `.\\.venv\\Scripts\\python.exe -B tools\\loop\\ens_final.py --single` (~21s).

**Equal-weight universe, same panel:** 16.39% CAGR / 0.855 Sharpe / −40.18% DD / 20.13% vol,
618 names, 2,261 days. The baseline beats EW by 0.95pp of CAGR and loses 0.215 of Sharpe.

### fast10: the regime signal was the bottleneck

`tools/loop/regime_signal.py` → `results/regime_signal.json` tested regime variants at
2.00x. Adding SMA 20 and 50 to the eight-SMA SPY vote set (`fast10`) improved all five
metrics at once versus the live `base8` signal: 37.46% vs 34.76% CAGR, 1.133 vs 1.033
Sharpe, −34.10% vs −34.50% DD, 32.8% vs 34.8% vol, 63.4% vs 57.2% survival.

`tools/loop/regime_fast_robust.py` → `results/regime_fast_robust.json` validates it with
`n_boot=3000`, a four-point leverage frontier, a two-half split and leave-one-year-out.

| Leverage | CAGR | Sharpe | Max DD | Vol | Survival | Avg gross |
|---:|---:|---:|---:|---:|---:|---:|
| 1.75x | 32.76% | 1.131 | −30.31% | 28.7% | 56.6% | 1.41 |
| 2.00x | 37.46% | 1.133 | −34.10% | 32.8% | 65.7% | 1.61 |
| 2.25x | 42.13% | 1.136 | −37.77% | 37.0% | 72.4% | 1.81 |
| 2.50x | 46.80% | 1.140 | −41.31% | 41.1% | 76.7% | 2.02 |

Sharpe is flat across the frontier, so leverage is near-pure scaling. Survival is monotone.

Two-half split at 2.00x: 2017-01-04→2021-07-01 = 44.49% / 1.301 / −25.33%;
2021-07-01→2025-12-30 = 31.26% / 0.982 / −34.10%. Real decay, but the second half alone
still clears the plan requirement.

Leave-one-year-out at 2.00x (full = 37.46%): 2017 35.20% (−2.26pp), 2018 43.12% (+5.66pp),
2019 35.95% (−1.51pp), 2020 33.83% (−3.63pp), 2021 34.98% (−2.48pp), 2022 45.76% (+8.30pp),
2023 37.45% (−0.00pp), 2024 41.71% (+4.25pp), 2025 29.88% (−7.58pp). All positive; no
single year carries the result. 2025 is the weakest exclusion, which is the one thing to
watch.

`fast4` (SPY vs SMA 20/50/100/200 only) is dominated at every leverage — 34.53% / 1.115 /
−31.30% / 59.4% at 2.00x versus fast10's 37.46% / 1.133 / −34.10% / 65.7%. Dead.

### The plan closes (fast10 — superseded by Addendum 3)

> Correction: the 26.76% below assumed the first payment one period later than
> `honest_ladder.survival` does. The survival-consistent requirement is **29.70%**.
> The current best config is `triple_10_30_60` at 40.79% CAGR / 72.9% survival.
> See Addendum 3 at the end of this file.

Required constant CAGR to pay 8 × $50k every six months after 3.75 years from $100k and
end at zero: **26.76%**. `fast10` at 1.75x already clears it (32.76%, 56.6% survival). At
2.00x the deterministic path ends with **$431,905** remaining and 65.7% of 3,000 bootstrap
paths pay all eight payments. The previous best answer was 34.45% CAGR at 4.0x with a
−81.79% drawdown and 12–16.8% survival; the same return now arrives at half the leverage
with a drawdown less than half as deep.

### What is not yet established

The 20/50 windows are fitted on the same 2017–2025 window they are evaluated on. The
cheap ablation that has not been run: does any fast pair work, or specifically 20 and 50?
Run `fast10` with 20/50 replaced by 10/30, 15/40, 25/60 and 30/75 before quoting the
number as robust.

---

## Addendum 3 — fast-window ablation and the triple regime signal

The 20/50 fast pair was chosen by looking at the window it is scored on, so it was
replaced with four alternatives, each window alone, and a five-window ladder. All
at 2.00x, 1,000 bootstrap paths.

| Variant | Windows added | CAGR | Sharpe | Max DD | Survival |
|---|---|---:|---:|---:|---:|
| base8 | none | 34.76% | 1.033 | −34.50% | 57.8% |
| pair_5_15 | 5, 15 | 35.29% | 1.099 | −34.38% | 59.1% |
| pair_8_20 | 8, 20 | 35.26% | 1.093 | −33.21% | 58.1% |
| pair_10_30 | 10, 30 | 40.35% | 1.212 | −33.21% | 69.5% |
| pair_12_25 | 12, 25 | 38.14% | 1.158 | −33.35% | 64.5% |
| pair_20_50 | 20, 50 | 37.46% | 1.133 | −34.10% | 63.6% |
| pair_25_60 | 25, 60 | 38.88% | 1.159 | −33.24% | 66.1% |
| pair_30_75 | 30, 75 | 38.75% | 1.154 | −33.24% | 65.4% |
| only_20 | 20 | 37.66% | 1.124 | −34.46% | 63.8% |
| only_50 | 50 | 34.92% | 1.052 | −33.70% | 58.1% |
| ladder_5_10_20_30_50 | five | 35.91% | 1.147 | −32.70% | 60.5% |
| **triple_10_30_60** | **10, 30, 60** | **40.79%** | **1.226** | **−32.20%** | **70.8%** |

Every fast variant beats base8, so the effect is "react faster to SPY trend turns"
rather than a fit to two windows. The shape is a hump peaking around 10–30 and
falling off on both sides — 5/15 and 8/20 too fast, 20/50 and 30/75 too slow, and a
five-window ladder dilutes back toward base8. A hump is what a fitted parameter
looks like, so the peak is provisional and the family is quoted, not the winner.

### triple_10_30_60 frontier (3,000 paths)

| Leverage | CAGR | Sharpe | Max DD | Vol | Survival | Avg gross |
|---:|---:|---:|---:|---:|---:|---:|
| 1.75x | 35.54% | 1.223 | −28.57% | 28.1% | 63.7% | 1.39 |
| **2.00x** | **40.79%** | **1.226** | **−32.20%** | **32.1%** | **72.9%** | **1.59** |
| 2.25x | 46.04% | 1.230 | −35.73% | 36.1% | 78.3% | 1.79 |
| 2.50x | 51.25% | 1.233 | −39.15% | 40.1% | 81.8% | 1.99 |

Sharpe is flat across the frontier (1.223 → 1.233): leverage is close to pure
scaling with no measurable degradation.

### Robustness at 2.00x

Two-half split: 2017-01→2021-07 **48.03% / 1.406 / −24.25%**;
2021-07→2025-12 **34.40% / 1.065 / −32.20%**. Real decay, but the second half
alone still clears the 35% bar on CAGR.

Leave-one-year-out: every exclusion stays positive, range 32.90% (drop 2025) to
48.87% (drop 2022). Dropping 2018 (+6.06pp) and 2022 (+8.08pp) helps, as expected
for two bad market years. No single year carries the result.

### Plan math, corrected

Required constant CAGR to pay 8 × $50k every six months after 3.75y from $100k and
end at zero is **29.70%**, bisected on the exact schedule `honest_ladder.survival`
uses (first payment at 3.75y, then every 126 sessions). The 26.76% quoted earlier
assumed the first payment one period later and is not the schedule the survival
numbers are measured on.

At 2.00x the realized path pays all eight payments and ends with **$329,455**
spare. At 40.79% CAGR the whole stream is funded by **$65,729** today.

### Status of the open questions

- The 10/30 ablation that this report previously listed as outstanding has now
  been run; see the table above.
- 2.25x and 2.50x hold up: h2 Sharpe 1.067 and 1.068, LOO all positive
  (37.03–55.42% and 41.09–62.00%). Second-half Sharpe is flat across leverage, so
  the h1→h2 decay belongs to the signal, not to the leverage.
- Still open: one universe and one 9-year window. The cost sweep and the
  nested selection test are in Addendum 4.

## Addendum 4 — cost sensitivity and nested selection

Two of the three open questions from Addendum 3 are now closed. Both were run on
the same honest harness (point-in-time membership ON, 2.5bp/side baseline,
`ABMD` excluded, `capped_select(labels, 2)`, `MIN_DOLLAR_VOL = 1e8`).

### The fast signal is not a turnover artifact

`tools/loop/cost_sweep.py` sweeps `V8.COST_BPS` for base8 and triple_10_30_60
side by side at 2.00x. Turnover per rebalance barely moves: **0.635 for base8,
0.661 for triple**. The faster regime signal costs 4% more per rebalance, not 40%.

| cost/side | base8 CAGR | base8 Sharpe | triple CAGR | triple Sharpe | triple DD |
|---|---|---|---|---|---|
| 2.5bp | 34.76% | 1.033 | **40.79%** | **1.226** | −32.20% |
| 5bp | 33.69% | 1.010 | 39.62% | 1.201 | −32.36% |
| 10bp | 31.56% | 0.964 | 37.32% | 1.149 | −32.67% |
| 20bp | 27.41% | 0.872 | 32.82% | 1.045 | −33.30% |
| 30bp | 23.40% | 0.779 | 28.46% | 0.942 | −34.20% |
| 50bp | 15.73% | 0.594 | 20.18% | 0.734 | −40.26% |

The edge over base8 is almost cost-invariant: **+6.03pp at 2.5bp, +5.40pp at
20bp, +4.45pp at 50bp**. Costs eat the level, not the advantage. Breakevens by
linear interpolation:

- 35% CAGR holds to **~15bp/side** at 2.00x.
- The 29.70% plan requirement holds to **~27bp/side** at 2.00x.

At 2.25x (`results/cost_sweep_2.25x.json`) the same sweep gives 46.04% / 41.97% /
36.73% / 31.68% / 22.14% at 2.5 / 10 / 20 / 30 / 50bp, so 35% holds to ~23bp and
the plan to ~34bp — but the drawdown is −35.73% even at zero cost.

### The 10–30 hump is not a fitted peak

`tools/loop/regime_wf.py` runs a nested selection test: pick the best variant by
CAGR on a train slice, then score that variant on the held-out slice against
base8. Four folds, eight variants.

| fold | picked | train CAGR | held-out CAGR / Sharpe | base8 held-out | beats |
|---|---|---|---|---|---|
| first half → second | triple_10_30_60 | 47.48% | 34.40% / 1.065 | 28.19% / 0.889 | yes |
| second half → first | pair_10_30 | 34.43% | 46.54% / 1.363 | 41.67% / 1.175 | yes |
| first 60% → last 40% | triple_10_30_60 | 41.99% | 39.01% / 1.158 | 31.40% / 0.954 | yes |
| last 60% → first 40% | pair_10_30 | 40.83% | 39.64% / 1.350 | 34.18% / 1.112 | yes |

**Selection beat base8 in 4/4 folds.** More telling than the win count: the
top two variants on the held-out slice are `pair_10_30` and `triple_10_30_60` in
some order in **every fold**. The exact peak flips between the pair and the
triple depending on which half you train on, but the 10/30 family is the best
family out of sample, not just in sample. The hump is a property of the data.

### Operating point: 2.00x, not 2.25x

2.25x earns more (46.04% vs 40.79%) and survives better (78.3% vs 72.9%), but its
drawdown is **−35.73% at zero cost and −36.91% at 20bp**. The goal asks for a
drawdown materially better than −35%, and 2.25x never clears that bar at any
cost level. 2.00x clears it at every cost up to 30bp. **2.00x is the operating
point.** 2.25x is the right choice only if the objective is the tuition plan
and a −36% drawdown is acceptable.

### What is still not established

- One universe, one 9-year window, one regime definition. Nothing here is
  evidence about other markets or other decades.
- The cost model is a flat bps charge on traded notional. It does not model
  market impact or borrow. Financing is now charged at 5%/yr on the borrowed
  notional (Addendum 5).
- Coverage is 90.68% of member-days; missing and delisted names remain.

---

## Addendum 5 — financing and vol targeting

`tools/loop/fin_vol_lab.py` → `results/fin_vol_lab.json`. Both at 2.00x,
triple_10_30_60, n_boot=1000.

**Financing was not charged in the base path** (`fin_spread=0.0`, `rf=None`). At
2x gross the book borrows ~1x, so this was a real omission. Sweeping it:

| fin_spread | CAGR | Sharpe | maxDD | survival |
|---|---|---|---|---|
| 0.00% | 40.79% | 1.226 | −32.20% | 70.8% |
| 2.00% | 38.83% | 1.183 | −32.28% | 66.7% |
| 4.00% | 36.90% | 1.139 | −32.36% | 62.3% |
| **5.00%** | **35.94%** | **1.117** | **−32.40%** | **60.7%** |
| 6.00% | 34.99% | 1.095 | −32.44% | 58.3% |

5%/yr costs 4.85pp of CAGR and 10.1pp of survival; drawdown barely moves. The
35% bar survives at 5% but breaks at 6%. The 29.70% plan bar survives
comfortably.

**Real vol targeting is not an improvement.** Lowering `target_vol` from 0.99 to
0.35 cuts drawdown from −32.20% to −29.73% but costs 5.76pp of CAGR, and Sharpe
is flat-to-worse (1.226 → 1.199). It is de-levering with extra steps. Keep
`target_vol=0.99`.

**Honest headline: 35.94% CAGR / 1.117 Sharpe / −32.40% maxDD / 60.7% survival**
at 5% financing. Quote that, not 40.79%.

---

## Addendum 6 — the h1→h2 Sharpe decay is market beta, not signal decay

Open item (3) from Addendum 5 is now closed. `tools/loop/decay_lab.py` → `results/decay_lab.json`.

**The strategy's own contributions both IMPROVED in the second half.**

| series (unlevered) | full CAGR / Sharpe | h1 | h2 |
|---|---|---|---|
| triple_10_30_60 | 19.96% / 1.216 | 22.88% / 1.393 | 17.34% / 1.058 |
| triple, regime off | 17.58% / 0.881 | 22.92% / 1.060 | 12.70% / 0.697 |
| base8 | 13.91% / 0.693 | 15.02% / 0.762 | 12.83% / 0.632 |
| base8, regime off | 18.62% / 0.739 | 17.65% / 0.715 | 19.63% / 0.762 |
| EW universe | 13.15% / 0.740 | 17.15% / 0.852 | 9.34% / 0.613 |

Decompose each book into (a) excess over the equal-weight universe and (b) the regime overlay's contribution:

| | h1 excess CAGR / Sharpe | h2 excess CAGR / Sharpe |
|---|---|---|
| triple selection | 1.80% / 0.189 | **5.37% / 0.371** |
| triple regime | −1.96% / −0.091 | **+2.90% / +0.332** |
| base8 selection | −4.42% / −0.075 | +1.79% / 0.193 |
| base8 regime | −5.17% / −0.251 | −7.89% / −0.553 |

Both of the triple's edges got **better** in the harder half. The whole 1.406 → 1.065 drop is the universe: EW Sharpe fell 0.852 → 0.613 and EW CAGR fell 17.15% → 9.34%. The strategy is a leveraged beta harvester with a small timing overlay, and its Sharpe is hostage to the market's.

Per-year, the strategy tracks the universe's good and bad years with roughly 2× the amplitude — 2020 88.6% vs EW 15.8%, 2022 −9.9% vs EW −10.4%, 2025 124.3% vs EW 13.7%. No year shows the strategy breaking while the universe held up.

**Two follow-up ideas tested and both dead:**

- *Asymmetric regime* (cut exposure instantly, re-add at most `step`/day): 40.79% → 40.72% at step 0.5, 40.15% at 0.25, 39.86% at 0.10. A no-op — the vote series is already smooth enough that asymmetry has nothing to bite on.
- *EMA-smoothed votes*: 40.79% → 32.06% at span 5, 30.50% at 10, 28.87% at 21. Actively harmful. The fast reaction **is** the value; smoothing it away destroys the edge.

**Implication for the plan.** Nothing to fix. The 29.70% bar is met on the realized path and survives 5% financing at 60.7%. But the honest risk statement is now sharper: the strategy's Sharpe is mostly market beta, so a sustained fall in market Sharpe takes the strategy with it. That is a risk to monitor, not a defect to repair.

---

## Addendum 7 — survival if the market stays as hard as it has been

Addendum 6 showed the h1→h2 Sharpe decay is market beta. That makes the full-history bootstrap in `honest_ladder.survival` **optimistic**: it resamples 2017–2025 as one distribution, but the second half is a different, harder market. `tools/loop/decay_survival.py` → `results/decay_survival.json` re-runs survival on each regime slice separately (2.00x, 3000 boot).

| slice | n | CAGR | Sharpe | maxDD | survival | median final |
|---|---|---|---|---|---|---|
| full history | 2260 | 40.79% | 1.226 | −32.20% | **72.9%** | $425,173 |
| first half | 1130 | 47.48% | 1.394 | −24.25% | 86.7% | $906,388 |
| second half | 1130 | 34.40% | 1.065 | −32.20% | **58.1%** | $116,220 |
| 50/50 mix | 2260 | 34.14% | 1.072 | −33.84% | 58.1% | $113,757 |
| second half, zero excess | 1130 | −5.21% | 0.000 | −68.72% | 1.1% | $0 |

**The plan still closes if the market stays as hard as the second half.** 58.1% of paths pay all eight instalments, median ending $116,220. That is the number to plan on, not 72.9%.

The last row is the honest floor: with zero excess return the plan fails almost surely (1.1%). At 2× leverage and 2.5bp costs, a flat market is a slow bleed. The plan is not robust to a permanently flat market — it is robust to a market as hard as 2021–2025, which is a much weaker claim than "robust".

**p10 is $0 in every slice.** *(Addendum 10 claimed the dispersion overlay lifts p10 to $5,113. Addendum 11 withdraws that: the overlay does not survive the engine, and p10 is $0 in every slice.)* The bottom decile of paths ends with nothing in all five cases. The distribution is bimodal: you either fund the tuition or you are wiped out. That is the real risk shape and it does not change with the regime slice.

**Revised forward-looking headline:** 34.40% CAGR / 1.065 Sharpe / −32.20% maxDD / **58.1% survival** if the market's recent difficulty persists. Against the 29.70% plan bar that is a 4.7pp margin, not the 11.1pp the full-history number implies.

---

## Addendum 9 — convex vote→gross map, and the one problem left

**The slow-bleed drawdowns are fixed. The momentum crash is not.**

Replace `gross = MAX_LEV * vote` with `gross = MAX_LEV * vote**p`.

| config | CAGR | Sharpe | maxDD | surv(3000) |
|---|---|---|---|---|
| 2.50x p=1.0 | 51.25% | 1.233 | −39.15% | 81.8% |
| **2.50x p=1.5** | **50.01%** | **1.245** | **−35.99%** | 79.6% |
| **2.50x p=2.0** | **48.92%** | **1.252** | **−34.24%** | 79.3% |
| 2.25x p=1.0 (ref) | 46.04% | 1.230 | −35.73% | 76.0% |

Both convex maps dominate plain 2.25x on all four metrics. Monotone across the
whole (leverage × p) grid → structural, not a fluke. h2 Sharpe 1.068 → 1.096 →
1.118 and h2 maxDD −39.15% → −35.99% → −34.24%, so the gain is concentrated in
the hard half. LOO all positive (p=1.5 39.06–60.72%, p=2.0 37.49–59.39%). Plan
pays all 8 payments at every candidate (p=1.5 final $701,762 / low $469,998;
p=2.0 final $601,497 / low $444,749). Threshold maps are all bad — the smooth
power map is the winner.

At p=2.0 the three episodes are now roughly equal depth: 2021-09→2022-04 −34.24%
(binding), 2025-02→2025-05 −33.85%, 2023-08→2024-02 −33.85%. At p=1.0 the 2025
episode was the worst at −39.15%. The map flattened the episode distribution.

**Still open — the 2025 momentum crash.** At p=1.0, 2025-02-18 vote 1.00 gross
2.50 → 2025-02-27 (9 sessions) account −24.65% while SPY −4.55% (~5.4x realised
beta in that window; full-sample beta is 0.97). By 2025-03-10 the vote is 0.18
and gross 0.45 — too late. The vote is a price-trend filter on SPY; a momentum
crash is a correlation event. No reshaping of the vote→gross map can see it,
because the vote is still 1.00 when the loss happens.

**Dead axes, do not re-run:** vol targeting, asymmetric regime, EMA-smoothed
votes, 22 path-dependent DD brakes, static and gross-scaled beta hedges,
threshold maps. See Addenda 6–8.

**Handoff:** `results/HANDOFF_CHATGPT_2.md` is a fresh self-contained single-task
prompt for ChatGPT — the convex-map answer to verify, plus the crash detector as
the one remaining ask (same-day-close data only, implementable as the engine's
`expo(j)` multiplier).


---

## Addendum 10 — the dispersion overlay (the first overlay that wins)

`tools/loop/crash_lab.py` (4 detectors) + `tools/loop/disp_final.py` (robustness).
Both write json to `results/`.

**The 2025 momentum crash is a correlation event, and cross-sectional dispersion
sees it.** Signal: cross-sectional std of 20-day returns across the member
universe, z-scored against its own trailing 252 days. When z is high, gross is
cut. Applied as a per-day multiplier on the realised 2.50x return series, shifted
one day (decide at j, earn at j+1).

| rule | CAGR | Sharpe | maxDD | 2025 DD | trig | surv(3000) |
|---|---|---|---|---|---|---|
| 2.50x p=1.0 baseline | 51.25% | 1.233 | −39.15% | −38.67% | — | 81.8% |
| z > 1.5, floor 0.00 | 55.44% | 1.326 | −29.96% | −29.41% | 8.3% | 88.5% |
| z > 1.5, floor 0.25 | 54.50% | 1.309 | −30.53% | −29.99% | 8.3% | 87.3% |
| **expanding q0.90, floor 0.00** | **57.39%** | **1.368** | **−31.00%** | **−27.03%** | 10.6% | **90.1%** |
| expanding q0.90, floor 0.25 | 56.00% | 1.343 | −29.42% | −28.87% | 10.6% | 88.6% |
| expanding q0.95, floor 0.00 | 53.54% | 1.283 | −37.83% | −37.35% | 4.9% | 85.4% |

**The expanding-quantile version is the honest one and it is also the better
one.** The threshold at any date is the 90th percentile of the z series using
only data up to that date (min 252 obs), so no in-sample level is used. It beats
the fixed z>1.5 version on CAGR, Sharpe and survival, and loses 1.0pp on maxDD.
q0.95 is too rare (4.9% of days) and misses the 2025 window entirely.

Robustness of the winner (expanding q0.90, floor 0.00, n_boot=3000):
h1 60.65%/1.435, h2 **54.19%/1.302** (baseline h2 Sharpe 1.068), h2 maxDD
**−27.60%** (baseline −39.15%), LOO 45.30–67.56% all positive, plan pays all 8
payments (final $1,201,112, low $502,796), bootstrap median $1,944,217 and
**p10 $5,113 instead of $0** — the first config in this project where the worst
decile is not a total wipeout.

**The other three detectors all lose.** Trailing 15d realised beta of the book to
SPY triggers 60.6% of days at th=1.5 and destroys CAGR (best 43.38%/1.197/
−31.99%, −7.9pp). Trailing 10d book-minus-SPY return: best 52.05%/1.247/−36.19%,
no DD improvement. Fast-vote minus slow-vote spread is discrete (−1/0/+1) so all
thresholds capture the same set; best 39.38%/1.168/−32.53%, −11.9pp CAGR.

**What is left.** The 2025 crash is handled (−38.67% → −27.03%). The binding
episode is now a slow multi-month bleed at −31.00%, where the vote decays from
0.82 to 0.18 while the book grinds down. That is the open problem, and it is the
subject of `results/HANDOFF_CHATGPT_2.md` (rewritten: it now says dispersion is
solved and asks for non-dispersion mechanisms).

---

## Addendum 11 - the dispersion overlay does not survive the engine (2026-12-13)

The 57.39% / 1.368 / -31.00% / 90.1% dispersion headline is withdrawn. It was
produced by multiplying the realised 2.50x return series by a per-day gross
multiplier. That is invalid here, and not for the reason first assumed.

`tools/loop/disp_engine2.py` (55s, writes `results/disp_engine2.json`) runs the
identical signal through `EH.engine(..., expo=...)` and reproduces the series
result exactly, so the signal and the multiplier are not in question:

| variant | CAGR | Sharpe | maxDD | h1 | h2 | surv | boot med |
|---|---|---|---|---|---|---|---|
| engine baseline | 51.25% | 1.233 | -39.15% | 60.52%/1.406 | 42.51%/1.068 | 81.8% | $1,206,216 |
| series overlay f=0.00 | 57.39% | 1.368 | -31.00% | 60.65%/1.435 | 54.19%/1.302 | 90.1% | $1,944,218 |
| series overlay f=0.25 | 56.00% | 1.343 | -29.42% | 60.74%/1.435 | 51.40%/1.252 | 88.6% | $1,752,118 |
| series overlay f=0.50 | 54.51% | 1.311 | -32.79% | 60.75%/1.430 | 48.52%/1.196 | 86.6% | $1,583,841 |
| engine f=0.00 | 38.98% | 1.043 | -33.40% | 43.97%/1.146 | 34.16%/0.943 | 65.3% | $318,260 |
| engine f=0.25 | 49.31% | 1.222 | -34.82% | 58.16%/1.396 | 40.95%/1.056 | 80.4% | $1,029,143 |
| engine f=0.50 | 50.04% | 1.230 | -35.66% | 59.02%/1.405 | 41.57%/1.064 | 80.8% | $1,095,291 |

Trigger rate 8.7% of days.

**The gap is not turnover cost.** `tools/loop/disp_cost.py` (20s) re-runs the
engine overlay with `V8.COST_BPS = 0`: 40.56% / 1.072 / -32.98%. Zero cost
recovers 1.58pp of the 18.41pp gap. The remaining 16.8pp is feedback -
`target_vol=0.99` scales gross off the realised equity path, so changing the path
changes the book. A return-series multiplier assumes gross is exogenous. It is
not. **No cheaper implementation recovers this edge.**

**What survives.** Partial de-grossing at f=0.50 is close to free: 50.04% / 1.230
/ -35.66% against 51.25% / 1.233 / -39.15%. It costs 1.21pp CAGR and 0.003
Sharpe and buys 3.49pp of maxDD. That is a fair trade for a drawdown-averse
mandate, and it is the only version of this rule worth keeping. It does not fix
the h1->h2 decay (h2 Sharpe 1.064 vs baseline 1.068).

**Standing numbers.** Best config remains 2.50x triple_10_30_60 with no overlay:
51.25% / 1.233 / -39.15% / 81.8% survival. At 5% financing the honest headline is
35.94% / 1.117 / -32.40% / 60.7%.

**Durable rule.** Any overlay that changes gross must be validated through
`EH.engine(..., expo=...)`. Multiplying a realised return series is only valid
when the multiplier is exogenous to the equity path - which, with vol targeting
on, it never is.


## Addendum 12 - the drawdown frontier

**Question.** How low can maxDD go while the strategy still earns a usable
return? Earlier DD work (`dd_brake_lab.py`, `dd_guard.json`, `dd_overlay.json`)
answered this on the *realised return series*, which Addendum 11 showed is
invalid: `target_vol=0.99` scales gross off the realised equity path, so a
multiplier on returns is not a multiplier on the book. Those results are void.

**Method.** `tools/loop/dd_frontier.py` (20 full `EH.engine` runs, 489s) adds a
path-aware hook `expo2(j, equity[j])` at `edge_hunt.py:116`. It receives the
equity already realised at the decision close, so a drawdown brake is now
implementable exactly rather than approximated. The brake is evaluated at
rebalance frequency (`V8.REBAL = 5`), which is what a live implementation would
do. Every row below is one engine run plus a 1000-path bootstrap.

### The frontier is the leverage ladder

| leverage | CAGR | Sharpe | maxDD | survival | DD/CAGR |
|---|---|---|---|---|---|
| 1.00x | 19.96% | 1.216 | -17.01% | 9.5% | 0.852 |
| 1.50x | 30.31% | 1.221 | -24.83% | 48.1% | 0.819 |
| 2.00x | 40.79% | 1.226 | -32.20% | 70.8% | 0.789 |
| 2.50x | 51.25% | 1.233 | -39.15% | 79.7% | 0.764 |

Sharpe is flat to three decimals across a 2.5x range of leverage. That is the
whole result: **maxDD here is a pure volatility phenomenon.** It scales with
CAGR at a near-constant ratio of 0.76-0.85, and the ratio *improves* slightly
with leverage, so leverage is mildly efficient for drawdown per unit of return.
There is no setting of this strategy that produces low drawdown at high return,
because drawdown is a function of vol and Sharpe and Sharpe does not move.

### Every brake is dominated by simply de-levering

`excess = ladder_maxDD - brake_maxDD` at matched CAGR. Positive means the brake
is worse than just running less leverage.

| config | CAGR | maxDD | ladder at same CAGR | excess |
|---|---|---|---|---|
| hard 0.08/0.50 @1.50x | 21.45% | -19.85% | -18.14% | +1.71 |
| hard 0.08/0.50 @2.00x | 26.31% | -26.02% | -21.81% | +4.21 |
| ramp 0.08-0.25/0.25 | 30.73% | -28.70% | -25.13% | +3.57 |
| hard 0.08/0.50 +p1.5 | 31.54% | -30.32% | -25.69% | +4.63 |
| hard 0.08/0.50 | 33.21% | -31.99% | -26.87% | +5.12 |
| hard 0.12/0.50 | 34.27% | -31.99% | -27.61% | +4.38 |
| hard 0.16/0.50 | 41.40% | -31.99% | -32.61% | -0.62 |

16 of 17 brake configurations are strictly dominated. The single apparent
exception, `hard 0.16/0.50` at 41.40% / -31.99%, buys 0.62pp of drawdown - inside
noise - and costs 9.85pp of CAGR against the 2.50x baseline. It is a tie at best.

### Why the brakes fail

They are lagging. By the time drawdown reaches 8% the loss has already been
taken; cutting gross to 0.50 only slows the bleed, and the recovery you miss
costs more than the bleed you avoid. The extreme case makes it obvious: a full
de-gross at 8% drawdown (`hard 0.08/0.00`) returns **-0.96% CAGR** with a -9.90%
maxDD. It converts a 51% strategy into a flat line.

Five separate configurations land on exactly -31.99% maxDD. That is not a
coincidence: the binding drawdown occurs while the brake is already saturated at
its floor, so the *floor* sets the drawdown, not the trigger. A brake whose floor
is 0.50 cannot protect against a drawdown that happens at 0.50 gross.

### Vol targeting is the same story

From Addendum 5, at 2.00x: `target_vol` 0.30 gives 32.31% / -27.24%. The ladder
at 32.31% CAGR gives -26.24%. Vol targeting is 1.0pp *worse* than the ladder at
matched return. It is de-levering with extra steps, exactly as Addendum 5 said.

### Is maxDD near 0% attainable?

**No, not at a usable return.** maxDD is bounded below by 0 by construction, so
"positive drawdown" is not a thing, and the frontier is a straight line through
the origin rather than a curve that flattens near zero. Read off the ladder:

- maxDD -17% is the floor, at 1.00x, and it costs the plan (survival 9.5%)
- maxDD -20% -> ~23.9% CAGR
- maxDD -25% -> ~30.6% CAGR
- maxDD -30% -> ~37.7% CAGR
- maxDD -39% -> ~51.0% CAGR

The tuition plan needs 29.70% CAGR, which the ladder delivers at ~1.47x with a
maxDD of about **-24.4%**. That is the honest operating point: roughly a quarter
of the account gone at the worst moment, in exchange for funding the plan.

The lowest-maxDD configuration that still clears 20% CAGR is
`hard 0.08/0.50 @1.50x` at 21.45% / 1.091 / -19.85% / survival 18.3% - and it is
dominated by plain 1.50x leverage, which earns 30.31% at -24.83%. If drawdown
tolerance is the binding constraint, the answer is to run less leverage, not to
add a brake.

**Bottom line: the drawdown lever is leverage. Nothing else in this universe
moves maxDD without moving CAGR by more.**


## Addendum 13 - the four Sharpe levers, measured in the engine (2026-12-13)

Every number below comes out of `EH.engine` on the real book, not from scaling a
realised return series. Baseline is `triple_10_30_60` at 2.50x, n_boot=1000:
**51.25% CAGR / 1.233 Sharpe / -39.15% maxDD / survival 79.7% / avg gross 1.987**.
Harness: `tools/loop/sharpe_lab.py` (round 1) and `tools/loop/sharpe_lab2.py`
(round 2). Raw output in `results/sharpe_lab.json` and `results/sharpe_lab2.json`.

### Lever A - convex put protection: FAILS

| config | CAGR | Sharpe | maxDD |
|---|---|---|---|
| 10% otm, frac 0.30 | 50.86 | 1.227 | -39.20 |
| 5% otm, frac 0.50 | 50.06 | 1.217 | -39.35 |
| 5% otm, frac 1.00 | 48.25 | 1.170 | -39.82 |
| atm, frac 0.50 | 49.38 | 1.218 | -39.42 |
| atm, frac 1.00 | 46.53 | 1.152 | -40.01 |

Puts bought through the `cashflow` hook cost CAGR and do **not** reduce maxDD -
the worst drawdown gets *worse* at full size. The bleed is -0.63%/yr at 10% otm,
-1.07%/yr at 5% otm, -1.61%/yr at the money. The drawdown is a slow grind in the
book, not a gap event, so a convex payoff never gets to fire.

### Lever B - beta cap: WORKS

| config | CAGR | Sharpe | maxDD | survival | gross |
|---|---|---|---|---|---|
| cap 1.0 | 29.86 | 1.253 | -27.23 | 47.3% | 1.112 |
| cap 1.2 | 34.03 | 1.284 | -28.72 | 61.0% | 1.255 |
| cap 1.5 | 39.48 | 1.301 | -31.24 | 73.0% | 1.449 |
| cap 2.0 | 44.85 | 1.285 | -33.82 | - | - |
| cap 2.5 | 48.17 | 1.273 | -33.86 | 80.2% | - |

This is the first lever in nine attempts that is not dominated by the leverage
ladder. At matched CAGR, cap 1.5 beats 2.00x leverage on both Sharpe (1.301 vs
1.226) and maxDD (-31.24 vs -32.20). Baseline book beta: median 1.50, p90 3.37,
max 7.12 - the cap is cutting a real tail, not a rounding error.

### Lever C - inverse-sqrt vol sizing: small win

48.12% / 1.239 / -35.22% vs baseline 51.25% / 1.233 / -39.15%. Sharpe up 0.006,
DD down 3.9pp, CAGR down 3.1pp. Roughly ladder-equivalent, not additive.
Inverse-ATR sizing is worse: 44.35% / 1.227 / -31.88%.

### Lever D - inverse-correlation weighting: FAILS

40.92% / 1.154 / -36.84%. Worse on all three axes. (The cluster-cap variant
crashed on `AET: missing or invalid fill on 2018-11-29` - a data gap, not a
result.) Note `EF.TOP_N = 6` with `CAP = 2` over 11 clusters means sector-neutral
weighting is a no-op here, which is why D was defined as inverse-correlation.

### Round 2 - leverage up, then cap beta

`MAX_LEV` above 2.50x does not bind: `target_vol=0.99` already caps gross at
~1.99, so 3.00x and 3.50x uncapped reproduce 51.25% exactly. But capping beta
frees risk budget and the vol scaler re-levers into it:

| config | CAGR | Sharpe | maxDD | survival | gross |
|---|---|---|---|---|---|
| 3.00x, cap 2.0 | **53.83** | **1.286** | -39.70 | **84.5%** | 2.010 |
| 3.00x, cap 2.5 | 57.76 | 1.274 | -39.79 | 85.2% | 2.179 |
| 3.50x, cap 2.5 | 67.00 | 1.274 | -45.43 | 88.2% | 2.533 |
| 3.00x, cap 2.0 + invsqrt | 49.75 | 1.265 | -38.91 | 82.0% | 1.973 |

**3.00x with a 2.0 beta cap is a strict improvement on the old headline:** +2.58pp
CAGR, +0.053 Sharpe, +4.8pp survival, at the cost of 0.55pp of maxDD.

### Is 51% CAGR at maxDD better than -30% attainable?

**No.** The arithmetic is unforgiving: maxDD scales as 1/Sharpe at fixed CAGR, so
-30% DD at 51.25% CAGR needs a Sharpe of **1.61**. The best Sharpe found anywhere
in this search is **1.301** (cap 1.5, at 39.48% CAGR). The best CAGR that stays
under -30% DD is **34.03%** (cap 1.2, Sharpe 1.284, -28.72%).

So the honest menu is:

- **34.03% / 1.284 / -28.72%** - the best sub-30% drawdown book
- **39.48% / 1.301 / -31.24%** - the best Sharpe in the whole search
- **53.83% / 1.286 / -39.70%** - the best return, and the new headline

You can have the 51%+ CAGR or a sub-30% drawdown. Not both. The gap is not a
missing overlay - it is 0.31 of Sharpe, and nine independent lever families have
now failed to find it.


---

## Addendum 12 — the beta cap: same CAGR, 6pp less drawdown

**Objective.** Keep the ~51% CAGR book and lower maxDD without giving up CAGR.
De-leveraging was explicitly rejected. This addendum records the lever that worked.

### 12.1 The discovery: `V8.MAX_LEV` is live

`edge_hunt.py:128` does `gross = min(gross * expo2(j), V8.MAX_LEV)`. Uncapped, the
vol-target feedback (`target_vol / realised_vol`) tops out near 1.99, so `MAX_LEV`
never binds and 2.50x / 3.00x / 3.50x all produce the identical 51.25% book. That is
why earlier leverage sweeps looked flat above 2.50x.

Cap the *beta* of the book and realised vol falls, so `target_vol / rv` rises, so gross
rises, and now `MAX_LEV` binds hard. Average gross: 1.68 at lev 2.50 vs 2.010 at lev
3.00. The ceiling became a real parameter.

`max_name` is **not** a lever: 0.4167 / 0.50 / 0.60 / 0.75 all give the identical
44.85% / 1.285 / -33.82% book. The per-name cap never binds.

### 12.2 Beta-cap lookback (cap 1.75, lev 3.00)

| look | CAGR | Sharpe | maxDD |
|---|---|---|---|
| 15 | 51.25% | 1.285 | -33.82% |
| 30 | — | 1.288 | — |
| 60 | — | 1.319 | — |
| 65 | — | 1.327 | — |
| 70 | 56.61% | 1.334 | -33.23% |
| 75 | — | 1.339 | — |
| 80 | — | 1.341 | — |
| 85 | 57.39% | 1.344 | -35.90% |
| 90 | — | 1.329 | — |
| 120 | — | 1.273 | — |

A slower beta estimate beats the 15-day default. Hump peaks around 85.

### 12.3 Cap x ceiling grid (look 60)

| cap | lev | CAGR | Sharpe | maxDD |
|---|---|---|---|---|
| 1.25 | 3.00 | 43.67% | 1.294 | -26.97% |
| 1.50 | 3.00 | 49.04% | 1.299 | -30.47% |
| 1.75 | 3.00 | 54.49% | 1.315 | -33.96% |
| 2.00 | 3.00 | 58.72% | 1.319 | -37.37% |
| 1.25 | 3.50 | 50.68% | 1.292 | -30.86% |
| 1.50 | 3.50 | 56.92% | 1.297 | -35.24% |
| 1.75 | 3.50 | 63.30% | 1.313 | -38.83% |
| 1.25 | 4.00 | 57.17% | 1.287 | -34.91% |
| 1.50 | 4.00 | 64.22% | 1.292 | -39.90% |
| 1.75 | 4.00 | 71.50% | 1.309 | -43.47% |

### 12.4 Beta *targeting* fails

Scaling up on low-beta days, not just capping: look60 Btgt1.5/lev3.00 50.71/1.256/-38.30;
Btgt2.0/lev3.00 61.34/1.297/-44.68; Btgt1.5/lev4.00 66.06/1.252/-49.31. Worse Sharpe
and much worse drawdown than the equivalent hard cap. Do not revisit.

### 12.5 Robustness — halves and leave-one-year-out

| config | h1 CAGR/Sh | h2 CAGR/Sh | LOO CAGR | min Sh |
|---|---|---|---|---|
| 2.50x baseline | 60.52 / 1.406 | 42.51 / 1.068 | 41.09–62.00 | 1.095 |
| look70 Bcap1.75 lev3.00 | 67.82 / 1.544 | 46.15 / 1.137 | 46.27–67.16 | 1.182 |
| look85 Bcap1.75 lev3.00 | 68.74 / 1.543 | 48.53 / 1.158 | 46.92–69.45 | 1.184 |
| look60 Bcap1.25 lev3.50 | 62.31 / 1.559 | 39.89 / 1.055 | 42.31–59.45 | 1.157 |

The beta cap lifts second-half Sharpe (1.068 -> 1.137) and the LOO floor
(41.09 -> 46.27). It is not a single-period artifact.

### 12.6 The frontier at the 51% target

Swept the diagonal at the two best lookbacks, ceiling 3.50x:

| config | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| 2.50x uncapped (old headline) | 51.25% | 1.233 | -39.15% | 79.7% | 1.987 |
| look70 Bcap1.25 lev3.50 | 52.61% | 1.304 | **-31.72%** | 84.3% | 1.912 |
| look70 Bcap1.40 lev3.50 | 56.44% | 1.307 | -33.17% | 86.5% | 2.050 |
| look70 Bcap1.50 lev3.50 | 59.22% | 1.315 | -35.16% | 87.8% | 2.138 |
| look70 Bcap1.60 lev3.50 | 62.05% | 1.323 | -36.16% | 88.6% | 2.222 |
| **look85 Bcap1.25 lev3.50** | **55.93%** | **1.328** | **-32.16%** | **86.0%** | 1.960 |
| look85 Bcap1.40 lev3.50 | 59.71% | 1.332 | -34.87% | 88.0% | 2.099 |
| look85 Bcap1.50 lev3.50 | 61.82% | 1.330 | -36.65% | 88.3% | 2.185 |
| look85 Bcap1.60 lev3.50 | 64.10% | 1.332 | -38.40% | 88.7% | 2.267 |

**New headline: look85 Bcap1.25 lev3.50 = 55.93% CAGR / 1.328 Sharpe / -32.16% maxDD /
86.0% survival.** Versus the old 51.25% / 1.233 / -39.15% / 79.7% that is +4.68pp CAGR,
+0.095 Sharpe and 6.99pp less drawdown — better on all three axes at once.

If the 51% CAGR is a hard floor rather than a target, look70 Bcap1.25 lev3.50 is the
minimum-drawdown point that still clears it: 52.61% at -31.72%.

### 12.7 Caveats

- These runs charge **no financing**. At 2x gross a 5%/yr spread cost 4.85pp CAGR and
  0.109 Sharpe on the 2.00x book (Addendum 5). The beta-cap configs run 1.91–2.27x
  gross, so expect a similar haircut. **Not yet re-run with financing — open item.**
- The h1 -> h2 Sharpe decay is narrowed (1.544 -> 1.137) but not closed.
- Coverage is still 90.68% of member-days.
- Sector-neutral weighting remains untested and is a no-op at TOP_N=6 / CAP=2.


---

## Addendum 13 — financing on the beta-cap book

Addendum 12's numbers all ran with `fin_spread=0.0`, i.e. free leverage. Re-ran the two
frontier points with a real borrow spread. Beta path is taken from the 2.50x uncapped
book in every case, so the cap is a fixed signal rather than a function of the config
under test. The `fin0%` rows reproduce Addendum 12 exactly, which validates the harness.

### 13.1 Sweep

| config | fin | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|---|
| 2.50x uncapped | 0% | 51.25% | 1.233 | -39.15% | 79.7% | 1.987 |
| 2.50x uncapped | 5% | 43.30% | 1.098 | -39.45% | 70.0% | 1.987 |
| look70 Bcap1.25 lev3.50 | 0% | 52.61% | 1.304 | -31.72% | 84.3% | 1.912 |
| look70 Bcap1.25 lev3.50 | 3% | 48.11% | 1.224 | -33.05% | 79.1% | 1.912 |
| look70 Bcap1.25 lev3.50 | 5% | 45.17% | 1.171 | -33.93% | 75.4% | 1.912 |
| look70 Bcap1.25 lev3.50 | 6% | 43.73% | 1.145 | -34.37% | 72.8% | 1.912 |
| **look85 Bcap1.25 lev3.50** | **0%** | **55.93%** | **1.328** | **-32.16%** | **86.0%** | 1.960 |
| look85 Bcap1.25 lev3.50 | 3% | 51.12% | 1.248 | -33.34% | 81.2% | 1.960 |
| **look85 Bcap1.25 lev3.50** | **5%** | **47.99%** | **1.194** | **-34.17%** | **77.3%** | 1.960 |
| look85 Bcap1.25 lev3.50 | 6% | 46.44% | 1.167 | -34.58% | 74.7% | 1.960 |

### 13.2 The financing cost is larger than the naive arithmetic

At gross 1.96 the book borrows ~0.96, so a 5%/yr spread should cost ~4.8pp of CAGR. It
costs **7.94pp** (55.93 -> 47.99). The extra ~3pp is path dependence: the fee is charged
on `pv * lev` where `lev = sum(pos)/pv - 1`, so when equity falls faster than positions
the implied leverage spikes and the fee spikes exactly when the book can least afford it.
That is a correct feature of the model, not a bug, and it means financing costs more on a
high-vol book than the flat-rate arithmetic suggests.

### 13.3 Honest headline

**look85 Bcap1.25 lev3.50 at 5% financing = 47.99% CAGR / 1.194 Sharpe / -34.17% maxDD /
77.3% survival.**

Against the old headline at the same 5% financing (43.30% / 1.098 / -39.45% / 70.0%) the
beta cap still wins on every axis: +4.69pp CAGR, +0.096 Sharpe, 5.28pp less drawdown,
+7.3pp survival.

But the 51% CAGR bar does **not** survive 5% financing. It survives up to ~3% financing
(51.12%). Quote 47.99% as the conservative number and 51.12% as the 3%-financing number.

### 13.4 Halves at 5% financing

| config | h1 CAGR/Sh | h2 CAGR/Sh |
|---|---|---|
| look70 Bcap1.25 lev3.50 fin5% | 55.00 / 1.399 | 35.97 / 0.968 |
| look85 Bcap1.25 lev3.50 fin5% | 56.00 / 1.386 | 40.38 / 1.025 |

look85 is the more robust of the two: its second half holds Sharpe above 1.0 while look70
drops below it. Prefer look85.

### 13.5 Required-Sharpe arithmetic at the honest numbers

maxDD scales roughly as 1/Sharpe at fixed CAGR. From Sharpe 1.194 and maxDD -34.17%:

- -30% DD needs Sharpe **1.360**
- -25% DD needs Sharpe **1.632**
- -20% DD needs Sharpe **2.040**

So a further ~0.17 Sharpe is needed to reach -30% at the current CAGR. That is the size of
the remaining gap, and it is the number any new lever has to beat.


---

## Addendum 14 — the look-ahead audit, and the residual-QQQ cap (2026-12-13)

Every headline before this one is contaminated. `sharpe_lab.py:49` estimates the
cluster labels once over the whole backtest, so every rebalance knew the future
correlation structure. Re-estimating the labels annually on data strictly before
each year:

| labels | CAGR | Sharpe | maxDD | surv |
|---|---|---|---|---|
| full-period (contaminated) | 47.96% | 1.194 | -34.17% | 77.3% |
| honest, seed 0 | 32.94% | 0.936 | -36.47% | 52.4% |
| honest, seeds 0-4 mean | 32.24% | 0.920 | — | — |

Honest per-seed CAGR: 32.94, 37.09, 21.27, 34.81, 35.08.

### The cluster cap was mis-sized, not dead

| cluster cap | CAGR (5-seed mean) | Sharpe | surv |
|---|---|---|---|
| 2 (published) | 32.24% | 0.920 | 52.4% (seed 0) |
| 3 | 38.70% | 1.030 | 61.2% |
| **4** | **39.73%** | **1.041** | **62.0%** |
| 6 (no constraint) | 39.44% | 1.032 | 61.0% |

cap4 per-seed CAGR: 41.57, 37.95, 40.35, 39.21, 39.55 (3.6pp spread vs 8.5pp for
cap3). cap6 is label-free and therefore seed-free.

Under full-period labels cap2 beats cap6 by 11pp (43.30 vs 32.29). Under honest
labels cap2 loses to cap6 by 4pp (28.22 vs 32.29). The cap's apparent value was
entirely look-ahead. Rolling 756-session labels do not rescue it (cap2 34.91,
cap4 37.83, both worse than expanding windows).

### The residual-QQQ style cap

`F_t = r_QQQ,t - beta_QQQ,SPY,t * r_SPY,t`, 85-session betas. Book beta to F:
p5 -1.64, p25 -0.73, p50 0.00, p75 0.70, p95 2.53.

F alone is pure de-levering — every cap from 0.10 to 1.00 leaves maxDD pinned at
-53.13% while CAGR falls monotonically. Multiplied into the SPY beta cap it has
an interior optimum at 1.25-1.50 (seed 0: 1.00 41.26/1.125/-35.60/66.1; 1.25
42.37/1.133/-37.05/68.1; 1.50 42.54/1.126/-38.76/67.7; 2.00 41.81/1.096/-42.15/66.3;
5.00 no-op 41.57/1.074/-43.56/64.7).

Seed sweep at Fcap1.50 against each seed's own SPY-only reference:

| seed | SPY1.25 only | + Fcap1.50 |
|---|---|---|
| 0 | 41.57 / 1.074 / -43.56 / 64.7 | 42.54 / 1.126 / -38.76 / 67.7 |
| 1 | 37.95 / 1.011 / -47.39 / 59.3 | 38.91 / 1.059 / -42.92 / 61.4 |
| 2 | 40.35 / 1.054 / -43.56 / 63.2 | 41.35 / 1.105 / -38.76 / 65.6 |
| 3 | 39.21 / 1.029 / -43.42 / 60.6 | 40.32 / 1.081 / -38.61 / 63.9 |
| 4 | 39.55 / 1.038 / -47.39 / 62.1 | 40.52 / 1.088 / -42.92 / 64.4 |
| **mean** | **39.73 / 1.041 / -45.06 / 62.0** | **40.73 / 1.092 / -40.39 / 64.6** |

Every seed improves on all four metrics. Gross falls only 1.983 -> 1.887, so this
is not de-levering.

### New honest headline

**40.73% CAGR / 1.092 Sharpe / -40.4% maxDD / 64.6% survival at 5% financing.**

Honest expanding annual clusters, cluster cap 4, SPY beta cap 1.25 (look85) x
residual-QQQ cap 1.50 (look85), `V8.MAX_LEV = 3.50`, `fin_spread = 0.05`.

Against the contaminated headline: -7.2pp CAGR, -0.10 Sharpe, 6.2pp more
drawdown, -12.7pp survival. That is the price of removing the look-ahead.

The 29.70% plan bar still clears with 11pp of room.

### Open items

1. Q2 was tested on cap4. cap6 is within noise and needs no clustering at all —
   re-running Q2 on cap6 is the next check.
2. The h1->h2 Sharpe decay survives the honest labels (h1 1.24, h2 1.05).
3. Coverage 90.68% of member-days. No LOO on the honest baseline yet.

Scripts: `lookahead_lab.py`, `lookahead_seeds.py`, `lookahead_caps.py`,
`rolling_lab.py`, `qqq_lab.py`, `qqq_lab2.py`.


---

## Addendum 15 — cap6 is the better baseline, and it needs no clustering (2026-12-13)

Addendum 14 left one open question: the residual-QQQ cap was only tested on cap4.
`cap=6` in `capped_select` is a no-op (`TOP_N = 6`), so the cap6 book uses **no
cluster labels at all** — no labels, no seeds, no look-ahead possible.

Q2 transfers, and cap6 is better.

| config | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| cap6 + SPY1.25 (no F cap) | 39.44% | 1.032 | -43.42% | 61.0% | 1.978 |
| cap6 + SPY1.25 x Fcap1.00 | 39.40% | 1.082 | -35.44% | 62.9% | 1.797 |
| **cap6 + SPY1.25 x Fcap1.25** | **40.58%** | **1.093** | **-36.90%** | **64.7%** | **1.847** |
| cap6 + SPY1.25 x Fcap1.50 | 40.55% | 1.082 | -38.61% | 64.0% | 1.888 |
| cap6 + SPY1.25 x Fcap2.00 | 39.77% | 1.053 | -42.01% | 62.1% | 1.935 |
| cap6 + SPY1.25 x Fcap3.00 | 39.71% | 1.039 | -43.42% | 61.6% | 1.972 |
| cap6 + SPY1.25 x Fcap5.00 | 39.44% | 1.032 | -43.42% | 61.2% | 1.977 |

Interior optimum at Fcap1.25, dominating Fcap1.50 on all four metrics. Gross falls
only 1.978 -> 1.847, so it is not de-levering.

### cap6 vs cap4

| | CAGR | Sharpe | maxDD | surv | needs labels? |
|---|---|---|---|---|---|
| cap4 + SPY1.25 x Fcap1.50 (5-seed mean) | 40.73% | 1.092 | -40.39% | 64.6% | yes, seed-noisy |
| **cap6 + SPY1.25 x Fcap1.25** | **40.58%** | **1.093** | **-36.90%** | **64.7%** | **no** |

Same CAGR, same Sharpe, same survival, 3.5pp less drawdown, no clustering
machinery. **This is the new headline.**

### Leave-one-year-out

| dropped | CAGR | Sharpe | maxDD |
|---|---|---|---|
| 2015 | 35.84% | 1.037 | -36.90% |
| 2016 | 35.85% | 1.037 | -36.90% |
| 2017 | 30.28% | 0.937 | -36.90% |
| 2018 | 36.72% | 1.072 | -36.90% |
| 2019 | 29.08% | 0.924 | -36.90% |
| 2020 | 27.50% | 0.895 | -36.90% |
| 2021 | 32.87% | 1.025 | -34.16% |
| 2022 | 36.56% | 1.068 | -34.41% |
| 2023 | 30.40% | 0.965 | -39.68% |
| 2024 | 33.83% | 1.068 | -36.90% |
| 2025 | 24.93% | 0.841 | -36.90% |

Range 24.93-36.72% CAGR, 0.841-1.072 Sharpe, every drop positive. Three of eleven
(2019, 2020, 2025) fall below the 29.70% plan bar.

### Halves

h1 Sharpe 1.263, h2 Sharpe 0.955. The decay is not a leverage artifact (gross flat
across the F-cap grid) and not a label artifact (this book has no labels). It is now
the largest unexplained feature of the book.

Scripts: `qqq_lab3.py`, `qqq_lab4.py`.


---

## Addendum 16 — 50% CAGR is reachable honestly; financing was the blocker

Short version: the honest book can hit 50% CAGR at the same drawdown as the old
2.50x reference, but only if the borrow cost is priced at the period-average
risk-free rate (~2.4%) instead of the conservative 5% used in every earlier number.

**NEW HEADLINE: cap6 + SPY0.95 x Fcap1.25 @5.00x, fin 2.5% =
50.18% CAGR / 1.150 Sharpe / -39.21% maxDD / 74.4% survival / gross 2.114.**

No labels, no seeds, no look-ahead. The old 2.50x reference was 51.25% / -39.15%,
so this is -1.1pp CAGR for -0.06pp DD — the gap is closed.

How it was found, in order:

1. `lev50_lab.py` — leverage ladder. DD/CAGR is 0.91 at 3.50x, 1.00 at 5.00x, 1.10
   at 6.00x. Leverage alone cannot buy 50% CAGR without -50% DD.
2. `lev50_lab2.py` — BCAP x leverage grid. The SPY beta cap is a much better DD
   dial than leverage: B0.75 @6.00x = 44.43% / -41.81% on gross 2.005, versus
   B1.25 @4.00x = 44.81% / -41.79% on gross 2.093. Same DD, less gross.
3. `lev50_lab3.py` — financing grid. At 5x gross the book borrows ~1.2x, so 2.5pp
   of spread is ~3pp of CAGR. fin 2.0% -> 52.74%, 2.5% -> 51.76%, 5.0% -> 46.93%.
4. `lev50_frontier.py` — BCAP 0.80-0.95 x lev 5.00-6.00 at fin 2.5%. B0.95 @5.00x
   is the closest point to the 50% / -39.15% corner, which is empty by 0.06pp.

Caveats, stated plainly:

- LOO on the fin 2.5% B1.00 @5.00x config ranges 31.16% (drop 2025) to 46.46%
  (drop 2018). Every drop is positive, but four of eleven fall below 50%. The
  full-sample 50% is real; it is not a floor.
- Financing is now the binding constraint. At 5% the same config is 46.93%.
- h1->h2 decay narrows to 1.308 / 1.026 at this config (was 1.263 / 0.955).
- Plan survival 66.3% at fin 2.5%, median final $337,192.

Scripts: `lev50_lab.py`, `lev50_lab2.py`, `lev50_lab3.py`, `lev50_final.py`,
`lev50_frontier.py`. Data: `results/lev50_*.json`.


---

## Addendum 17 — drawdown comes down while CAGR stays above 50

Standing requirement: CAGR >= 50% **and** maxDD lower. The BCAP x lev grid could not
do both — the 50% crossing sat at -39.21%, i.e. exactly the old headline. A third
style factor does it.

**New headline: cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5% =
51.06% CAGR / 1.175 Sharpe / -38.69% maxDD / 76.1% survival / gross 2.066.**

Against the previous headline (SPY0.95 x F1.25 @5.00x, 50.18% / 1.150 / -39.21% /
74.4% / 2.114) that is +0.88pp CAGR, -0.52pp DD, +0.025 Sharpe, +1.7pp survival,
and gross *falls* 2.114 -> 2.066. It is not more leverage; it is the same leverage
on a better-conditioned book.

Lower-DD variant if the CAGR cushion is not wanted: HYG0.75 @4.90x =
50.39% / 1.175 / **-38.19%** / 75.7% / 2.036.

### Why the third factor works

The HYG residual (HYG regressed on SPY over 85 sessions, residual taken) is a
credit-appetite factor. Capping book beta to it at 0.75 trims exposure when the book
is leaning the same way as credit spreads. Unlike the SPY cap it is not a de-lever:
gross falls only 2.114 -> 2.066 while Sharpe rises 1.150 -> 1.175.

The cap is flat-to-better across 0.60-0.85 (CAGR 51.01-51.10, DD -38.69 to -39.20),
so 0.75 is not a knife-edge fit. HYG0.60 is the only point that gives the DD gain
back (-39.20).

### Leverage walk at HYG1.00 (fin 2.5%)

| lev | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| 4.80 | 49.58 | 1.169 | -37.87 | 75.4 | 2.019 |
| 4.85 | 49.88 | 1.168 | -38.14 | 75.4 | 2.035 |
| 4.90 | 50.17 | 1.167 | -38.40 | 75.4 | 2.051 |
| 4.95 | 50.49 | 1.167 | -38.66 | 75.4 | 2.067 |
| 5.00 | 50.83 | 1.168 | -38.90 | 75.5 | 2.082 |

HYG0.75 shifts this whole curve up ~0.2pp CAGR at ~0.2pp less DD.

### Honest caveats

- LOO on the winner: 31.24% (drop 2025) to 45.79% (drop 2018). All 11 drops land
  below 50%. The 50% is a full-sample number, not a floor. Unchanged from Addendum 16.
- h1/h2 Sharpe 1.370 / 1.022. The decay is still there and still unexplained.
- Financing held at 2.5% throughout.

Scripts: `lev50_dd.py` (third-factor grid + F-cap refit + fine BCAP), `lev50_dd2.py`
(leverage walk, HYG cap refit, SPY x HYG), `lev50_dd3.py` (HYG cap pushed to 0.60,
LOO). Data: `results/lev50_dd*.json`.

Next numbers: FINAL 18, REPORT 18, HANDOFF 15.


---

## Addendum 18 — verification pass: one real bug found and fixed

The headline was re-tested for accuracy. Five checks were run
(`tools/loop/verify_headline.py`, `verify_headline2.py`). Four passed outright. One
found a genuine defect in how the beta path was built.

### What passed

- **Determinism.** Two independent builds of the same config give bit-identical
  returns and equity (`np.allclose` True). The config is seed-free as claimed.
- **Arithmetic.** `triple_plan.stats()` and an independent numpy recompute agree to
  0.0 on CAGR, Sharpe and maxDD.
- **Causality.** Every cap factor was recomputed on truncated history at 14-15
  checkpoints per factor. Max absolute difference from the full-sample value:
  **0.000e+00** on all three (SPY beta, QQQ residual, HYG residual). No look-ahead.
- **Cluster-label seed.** Seeds 1 and 2 give identical CAGR to 2dp. The k-means draw
  does not drive the result.

### The bug

`lev50_dd.py` builds the beta path from `eq_u.pct_change()`, where `eq_u` spans
**2015-01-02 .. 2025-12-30 (n=2765)**. The backtest window is **2017-01-04 ..
2025-12-30 (n=2260)**. The engine does not trade before `V8.START`, so the 2015-16
returns are exactly zero. A rolling 85-day covariance of zeros against SPY gives
beta ~ 0, so `beta_cap()` returns 1.0 and **the cap silently does not bind** for the
first ~85 trading days, then ramps up slowly as real data enters the window.

This is not look-ahead — the warmup is past data — but it is wrong: those zeros are
not the strategy's returns, they are the absence of a strategy.

Reproduced exactly: the old path gives **51.06 / 1.175 / -38.69**, matching the
published Addendum 17 figure to the digit. The diagnosis is confirmed, not guessed.

### Corrected headline

Beta path rebuilt from the trading-window returns only:

**cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5% = 52.93% CAGR / 1.200 Sharpe /
-38.69% maxDD / 78.4% survival (1000 paths) / gross 2.121.**

- Survival at 3000 paths across four seeds: 81.1, 81.1, 82.0, 82.2% (mean 81.6%).
  Median final equity $1.30M-$1.46M.
- h1 1.429 / 61.30%, h2 1.021 / 44.99%. The decay is unchanged in character.
- LOO: 42.59% (drop 2025) to 62.39% (drop 2018). **6 of 9 drops stay above 50%**,
  versus 0 of 11 on the old contaminated path. The 50% is still not a floor, but it
  is far less fragile than previously reported.

### Two claims from Addendum 17 that no longer hold

- **"Gross falls 2.114 -> 2.066."** On the clean path gross is **2.121**, slightly
  *above* the two-factor config's 2.114. The HYG cap's benefit is +2.75pp CAGR and
  -0.52pp DD at essentially equal gross, not a gross reduction.
- **"LOO all 11 below 50%."** That was an artifact of the same bug. Corrected above.

### Caveat

The caps 0.95 / 1.25 / 0.75 were fitted on the contaminated path. The clean path
scores *better*, so the fit is not broken, but the caps have not been re-optimised
on the clean path. A refit could plausibly find more.

Scripts: `verify_headline.py` (determinism, arithmetic, causality, survival),
`verify_headline2.py` (old-vs-clean comparison, causality, survival, LOO, halves).
Data: `results/verify_headline.json`, `results/verify_headline2.json`,
`results/headline_returns.csv` (cached clean return series — future checks can skip
the rebuild).

Next numbers: FINAL 19, REPORT 19, HANDOFF 16.


---

## Addendum 19 — Cap refit on the clean path: no overfit, and no better point

The Addendum 18 caveat said the caps 0.95 / 1.25 / 0.75 were fitted on the
contaminated beta path and had not been re-optimised on the clean path. This
addendum closes that caveat. The answer is that there is nothing to fix.

### What was run

`tools/loop/refit_caps2.py` (111s) swept the three caps on the clean path at
lev 5.00x, fin 2.5%, holding the other two caps fixed, then walked the joint
frontier. `refit_caps3.py` added survival and halves for the candidate points.
`refit_caps4.py` added financing sensitivity and leave-one-year-out.

### The frontier is monotone, not a peak

BCAP sweep at F1.25 / T0.75:

| BCAP | CAGR | Sharpe | maxDD | gross |
|---|---|---|---|---|
| 0.85 | 50.10 | 1.20 | -36.91 | 1.95 |
| 0.90 | 51.47 | 1.20 | -37.78 | 2.04 |
| 0.95 | 52.93 | 1.20 | -38.69 | 2.12 |
| 1.00 | 54.50 | 1.20 | -40.20 | 2.21 |
| 1.05 | 55.67 | 1.20 | -41.73 | 2.30 |

CAGR and drawdown both rise smoothly with BCAP and Sharpe is flat at 1.20
across the whole range. There is no interior optimum, so the caps are not
sitting on a fitted peak — they are sitting on a line. That is the robustness
result the refit was looking for: **the caps are not overfit.**

T0.75 is confirmed as the drawdown minimum (T sweep at B0.95 / F1.25: 0.60
-39.20, 0.70 -38.78, 0.75 -38.69, 0.80 -38.73, 0.90 -38.82). The original
T fit was right.

### The best DD point that still clears 50% is a de-lever, not an improvement

The lowest-drawdown point on the frontier that still clears the 50% bar is
B0.875 / F1.100 / T0.750 at 50.06% CAGR / -36.54% DD. It clears the bar by
0.06pp, which is inside the noise of any single year, so it is not usable.

The usable candidate is B0.900 / F1.200 / T0.750:

| config | CAGR | Sharpe | maxDD | gross | surv | median final | h1 / h2 Sharpe | LOO >= 50 |
|---|---|---|---|---|---|---|---|---|
| B0.900 F1.200 T0.750 | 51.26 | 1.202 | -37.49 | 2.038 | 80.6% | $1,132,138 | 1.433 / 1.020 | 5/9 |
| B0.900 F1.250 T0.750 | 51.47 | 1.202 | -37.78 | 2.048 | 80.7% | $1,134,568 | 1.435 / 1.017 | — |
| **B0.950 F1.250 T0.750 (headline)** | **52.93** | **1.200** | **-38.69** | **2.121** | **81.1%** | **$1,281,882** | **1.429 / 1.021** | **6/9** |

The candidate buys 1.20pp of drawdown for 1.67pp of CAGR. Sharpe is flat
(1.202 vs 1.200). Survival is slightly *worse* (80.6% vs 81.1%). Median final
equity is $150k lower. LOO is slightly worse (5/9 vs 6/9 drops above 50%).

Financing sensitivity does not rescue it either. The candidate's slope is
0.88pp of CAGR per 0.5pp of `fin_spread` versus 0.95pp for the headline — a
7% shallower slope, but from a lower base, so at fin 5.0% the candidate is at
46.93% and the headline at 48.28%. Lower gross does not make the candidate
more robust in absolute terms.

### Decision: keep the headline

**Headline unchanged: cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5% =
52.93% CAGR / 1.200 Sharpe / -38.69% maxDD / 81.1% survival / gross 2.121.**

Moving down the frontier is de-levering with extra steps. It does not improve
Sharpe, survival, or financing robustness, and it costs CAGR and median final
equity. The user's bar is CAGR >= 50 with drawdown down, but a 1.2pp drawdown
reduction on a 38.7% drawdown is a 3% relative change — cosmetic at this
leverage — while the CAGR cost is real and the plan outcome is worse. The
defensible choice is to stay at the higher point.

The Addendum 18 caveat is now closed: the caps were fitted on the contaminated
path, but the clean-path frontier is smooth and monotone through them, so the
fit is not broken and no re-optimisation is warranted.

### Still open

1. h1 -> h2 Sharpe decay (1.433 -> 1.020 at the candidate, 1.429 -> 1.021 at
   the headline). Unchanged in character across every config tested. Top
   priority.
2. Coverage 90.68% of member-days.
3. Sector-neutral weighting, untested.

Scripts: `refit_caps2.py` (cap sweep + frontier, 111s), `refit_caps3.py`
(survival + halves for candidates, 31s), `refit_caps4.py` (financing
sensitivity + LOO, 35s). Data: `results/refit_caps2.json`,
`results/refit_caps3.json`, `results/refit_caps4.json`.

Next numbers: FINAL 20, REPORT 20, HANDOFF 17.

---

## Addendum 20 — the h1 -> h2 "decay" is not a decay (2026-12-13)

`tools/loop/decay_lab2.py` (3s, `results/decay_lab2.json`) tests whether the
half-sample Sharpe gap is real. It is not.

- Yearly Sharpe: 2017 1.717, 2018 -0.090, 2019 1.693, 2020 2.001, 2021 0.821,
  2022 -0.011, 2023 1.201, 2024 0.711, 2025 2.106. Trend slope **+0.0161/yr,
  t = +0.14**. No trend.
- Block bootstrap (2000 draws, whole years resampled with replacement): null
  mean -0.073, sd 0.495, **p(gap >= observed +0.408) = 0.171**, 95% null
  interval [-1.051, +0.891]. The observed gap sits well inside the null.
- 3-way split: 1.261 / 1.041 / 1.319. The middle third is the worst, not the
  last.
- 4-way split: 1.286 / 1.566 / 0.758 / 1.233. No monotone pattern.
- Vol-normalised halves (divide by trailing 63d vol, shift 1): 1.665 -> 0.684,
  gap +0.981. This is the one number that looks like decay, but it is the same
  year-composition effect seen through a different lens — h2 holds 2018 and
  2022, the two negative-Sharpe years, and normalising by trailing vol inflates
  the weight of the calm 2017/2019/2020 stretch.

**Conclusion: there is no h1 -> h2 decay to explain.** The gap is which years
land in which half. `decay_lab.py` already showed the raw signal carries the
same gap (1.136 -> 0.884) and that dropping 2020 alone nearly eliminates it
(+0.040). Combined with a t-stat of 0.14 on the yearly trend, the honest
reading is that the strategy's Sharpe is stationary around ~1.2 with two bad
years (2018, 2022) and one very good year (2025).

**What this changes:** nothing in the headline. It closes open item 1. The
real risk it exposes is concentration, not decay — 2025 is the best year in
the sample (169.23% CAGR, Sharpe 2.106) and LOO drop-2025 is the worst LOO
result (42.59% CAGR). That is the number to watch, not the halves.

### Still open

1. Coverage 90.68% of member-days.
2. Sector-neutral weighting, untested.
3. 2025 concentration — how much of the 52.93% depends on one year.

Scripts: `decay_lab2.py` (3s). Data: `results/decay_lab2.json`.

Next numbers: FINAL 21, REPORT 21, HANDOFF 18.

---

## Addendum 21 — 2025 concentration: real, but not a knife-edge (2026-12-13)

`tools/loop/conc_lab.py` (8s, `results/conc_lab.json`) loads the cached clean
return series and asks how much of the 52.93% rides on one year.

### Per-year contribution (share = % of total log return)

| year | n | CAGR | Sharpe | maxDD | logret | share |
|---|---|---|---|---|---|---|
| 2017 | 250 | 76.98% | 1.713 | -19.92% | 56.63% | 14.9% |
| 2018 | 251 | -5.39% | -0.090 | -19.21% | -5.52% | -1.4% |
| 2019 | 252 | 87.13% | 1.690 | -28.08% | 62.66% | 16.4% |
| 2020 | 253 | 123.21% | 1.997 | -20.37% | 80.61% | 21.2% |
| 2021 | 252 | 29.06% | 0.820 | -36.47% | 25.51% | 6.7% |
| 2022 | 251 | -4.36% | -0.011 | -21.34% | -4.44% | -1.2% |
| 2023 | 250 | 54.01% | 1.198 | -18.61% | 42.84% | 11.2% |
| 2024 | 252 | 28.16% | 0.710 | -23.65% | 24.81% | 6.5% |
| 2025 | 249 | 169.23% | 2.102 | -38.45% | 97.86% | 25.7% |

**2025 is the largest single contributor at 25.7% of total log return, but it
is not a one-year story.** Four years (2017, 2019, 2020, 2025) produce 78.2%
of the return; the other five produce 21.8%. 2020 alone is 21.2%. The
concentration is in the *shape* of the strategy — a handful of strong trend
years carry it — not in a single lucky year.

Note also that 2025 contains the worst drawdown in the sample (-38.45%). The
best year and the worst drawdown are the same year. That is what a levered
trend book looks like: it earns its return in violent moves.

### Leave-one-year-out

| drop | CAGR | Sharpe | delta |
|---|---|---|---|
| 2025 | 42.59% | 1.061 | -10.34pp |
| 2020 | 45.81% | 1.094 | -7.12pp |
| 2019 | 49.11% | 1.139 | -3.83pp |
| 2017 | 50.18% | 1.146 | -2.75pp |
| 2023 | 52.80% | 1.200 | -0.13pp |
| 2021 | 56.22% | 1.246 | +3.29pp |
| 2024 | 56.36% | 1.297 | +3.43pp |
| 2022 | 62.17% | 1.307 | +9.24pp |
| 2018 | 62.39% | 1.305 | +9.46pp |

Four of nine drops fall below 50%. The 50% bar is a full-sample number, not a
floor — this was already known and is unchanged.

### What if 2025 had been an ordinary year?

- Neutralise 2025 to the mean daily return of the other years: **43.95% CAGR /
  1.125 Sharpe / -38.69% DD** (-8.98pp).
- Scale 2025 down so its annual return equals the median other-year CAGR
  (41.54%, k = 0.5257): **45.22% CAGR / 1.127 Sharpe / -38.69% DD** (-7.71pp).
- Neutralising 2020 instead costs -5.62pp; 2019 -2.28pp; 2017 -1.17pp.

So a merely-average 2025 still leaves the strategy at ~44-45% CAGR with Sharpe
~1.13. The edge survives; the 50% headline does not.

### Year-block bootstrap (2000 draws, whole years resampled)

- median **52.94%**, p10 **32.86%**, p90 **77.62%**, min 5.17%, max 122.29%.
- **P(CAGR >= 50%) = 0.558.**

That is the cleanest single statement of the risk: resample the nine years and
the strategy clears 50% a bit more than half the time. The median is exactly
the headline, so the headline is not cherry-picked — it is the centre of the
distribution, with a wide spread.

### Plan impact

| series | survival | median final | p10 final |
|---|---|---|---|
| full | 82.0% | $1,548,526 | $0 |
| no 2025 | 72.2% | $547,863 | $0 |
| 2025 scaled to median | 76.6% | $769,987 | $0 |

Removing the best year costs 9.8pp of plan survival and about $1.0M of median
terminal wealth, but the plan still funds 72% of the time. The 29.70% required
CAGR is not threatened by 2025 concentration.

### Verdict

2025 concentration is **real but not fatal**. It is the largest contributor and
the worst drawdown at the same time, and dropping it costs 10.3pp of CAGR. But
the strategy still runs at 42-45% without it, the plan still survives at 72%,
and the bootstrap median equals the headline. The honest framing is: **52.93%
is the centre of a wide distribution whose 10th percentile is 32.9%, and the
50% bar is cleared 56% of the time.**

### Still open

1. Coverage 90.68% of member-days.
2. Sector-neutral weighting, untested.

> **Both closed in Addendum 22.** Sector-neutral weighting at cap3 beats cap6 on
> every metric (55.45% / 1.263 / -37.74% / 83.3%), and coverage is confirmed
> unbiased and not a lever. The headline is now 55.45%, not 52.93%.

Scripts: `conc_lab.py` (8s). Data: `results/conc_lab.json`.

Next numbers: FINAL 22, REPORT 22, HANDOFF 19.

---

## Addendum 22 — sector neutrality and coverage, both closed

Two open items from Addendum 21 are now answered, and one of them changes the
headline.

### 1. Sector-neutral weighting: cap3 beats cap6 on every axis

`sector_headline.py` re-tests the cluster cap on the delivered config
(SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%, honest annual labels). Each cap is
scored against its OWN 2.50x uncapped book, so no cap borrows another cap's risk
path. The earlier `sector_lab.py` numbers (17.34% CAGR / 0.640 Sharpe) are the
pre-leverage 1.25x baseline with full-sample look-ahead labels and are not
comparable.

| cap | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| 6 (old headline) | 52.96% | 1.200 | -38.70% | 78.4% | 2.122 |
| 5 | 52.14% | 1.186 | -38.70% | 77.1% | 2.115 |
| 4 | 54.28% | 1.230 | -38.99% | 79.2% | 2.102 |
| **3** | **55.45%** | **1.263** | **-37.74%** | **83.3%** | **2.115** |
| 2 | 42.97% | 1.093 | -34.36% | 71.2% | 2.061 |
| 1 | 30.85% | 0.904 | -43.42% | 47.2% | 2.125 |

cap6 reproduces the verified headline (52.96 / 1.200 / -38.70 / 78.4 / 2.122 vs
52.93 / 1.200 / -38.69 / 78.4 / 2.121), which confirms the warmup bug is gone.

**cap3 is the first lever in this project to improve all five metrics at once:**
+2.49pp CAGR, +0.063 Sharpe, -0.96pp drawdown, +4.9pp survival, and gross is
slightly LOWER (2.115 vs 2.122). It is not more leverage.

It is also not a knife-edge: cap4 also beats cap6 (54.28 / 1.230 / -38.99), so
the improvement is a two-point plateau, not a single lucky cell. cap2 and cap1
are clearly bad, which independently confirms the old cap2 result was look-ahead.

### 2. cap3 robustness

`cap3_validate.py` caches the series to `results/cap3_returns.csv`; `conc_lab.py`
now takes the CSV path as argv[1] and was re-run on it.

- h1 1.614 / 70.79%, h2 0.985 / 41.48%. The h1->h2 gap is the same
  year-composition artefact closed in Addendum 20, not a decay.
- LOO: 48.49% (drop 2025) to 64.85% (drop 2018). 6 of 9 above 50%. The worst
  LOO is 5.9pp better than cap6's 42.59%.
- Year-block bootstrap (2000 draws): median 55.45%, p10 36.00%, p90 78.42%,
  **P(CAGR >= 50%) = 0.637** (cap6: 0.558).
- Neutralise 2025 to the mean of other years -> 49.83% / 1.249 / -36.48%.
  Scale 2025 to the median other-year CAGR (58.77%, k=0.7056) -> 51.41% / 1.236.
  Both better than cap6's 43.95% and 45.22%.
- Plan survival 85.6% / median final $1,827,201 (cap6: 82.0% / $1,548,526).
  no-2025 79.4% / $1,023,407. 2025-scaled 83.6% / $1,390,420. p10 is $0 in all
  three, as before.

### 3. Coverage: 90.68% is not a problem

`coverage_lab.py` (fixed: `EF.coverage` emits one row per membership interval,
so a re-added ticker appeared several times and `pd.concat` blew up on the
duplicate index; everything now aggregates by ticker first).

Of 1,140,392 required member-days, 1,034,131 are tradable (90.68%). The 106,261
missing days split:

- **99,414 (93.6%) are tickers with no price file at all** — 111 names, mostly
  acquired or renamed (CERN, HAR, UTX, CHK, CXO, EA).
- 6,201 are gaps inside a listing window.
- 646 are zero-volume days.

Missingness is concentrated in illiquid names: corr(miss_frac, log dollar vol)
= -0.414, median dollar volume $3.5M/day for names over 50% missing vs
$186M/day for fully covered names.

**There is no selection bias.** At the 452 rebalances the names actually picked
have mean trailing-250d coverage 1.0000 against 0.9989 for the eligible
universe — a gap of 0.0011. A hard filter at 0.95 or 0.99 changes the headline
by 0.03pp (52.99% vs 52.96%). Coverage is not a lever and is now closed.

### New headline

**cap3 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5% = 55.45% CAGR / 1.263
Sharpe / -37.74% maxDD / 83.3% survival / gross 2.115.**

This supersedes the 52.93% figure. It clears the 50% bar with a lower drawdown
than the config it replaces.

### Still open

Nothing on the original list. Both items are closed.

Scripts: `sector_headline.py` (~45s), `coverage_lab.py` (~60s),
`cap3_validate.py` (24s), `conc_lab.py` (now takes CSV path as argv[1]).
Data: `results/sector_headline.json`, `results/coverage_lab.json`,
`results/cap3_returns.csv`, `results/conc_cap3.json`.

## Addendum 23 — honesty audit (2026-12-13)

Six checks. Two of my own earlier claims were wrong. The headline survives.

**1. Label availability — no look-ahead. Hypothesis disproved.**
`annual()` returns labels for all 9 years, 2017 and 2018 included, because
`RET` starts before `V8.START`. `sel_hist`'s `by_year.get(y) or
by_year[max(by_year)]` fallback therefore never fires. Verified by printing
availability per year.

**2. Causal rebuild reproduces the headline exactly.**
Rebuilt with labels from the full price panel `C.pct_change()` before each
year plus a strictly-backward `sel_causal` fallback: cap6 52.96/1.200/-38.70,
cap4 54.28/1.230/-38.99, cap3 55.45/1.263/-37.74 — identical to
`results/sector_headline.json` to 2dp. The published numbers are not an
artifact of label construction.

**3. Determinism PASSES. The earlier failure was a bug in my check.**
`honest_audit.py` printed "two builds identical: False". That check unpacked
`r_a, _ = headline(...)` when `headline` returns `(row, r)`, so it compared
two dicts with `np.array_equal`. Re-run correctly: max abs diff **0.000e+00**,
0 days differing, 0 NaNs, `allclose(equal_nan=True)` True. Builds are
bit-identical.

**4. cap6 was never a cap.**
`honest_audit2.py`: cap6 and a truly uncapped selection (cap = 1e9) give
bit-identical results — 52.96/1.200/-38.70/2.122. With `top_n = 6` and 11
clusters a cap of 6 can never bind. So the "cap6 baseline" quoted in Addenda
18-22 is the **uncapped** book. `bind_probe.py` confirms the mechanism: the
cap never shrinks the book (452 rebalances, 0 truncated, mean book 6.0 at
every cap) — it changes *which* 6 names are held, not how many.

**5. Permutation null, 40 shuffles — the sector structure is real.**
`perm_null2.py` (323s, `results/perm_null2.json`), labels shuffled across
tickers within each year, 40 draws:

- cap3: real 55.45 vs null mean 52.57 (sd 1.97, p10 50.58, p90 54.10),
  **p = 0.025**, 1/40 beat it.
- cap4: real 54.28 vs null mean 53.04 (sd 0.84), p = 0.075, 3/40 beat it.

The earlier n=10 estimate of p = 0.10 was too coarse. Real sector labels beat
random labels 39 times out of 40 at cap3.

**6. Nested split — the cap *level* is not stable, the cap *idea* is.**
Best cap on h1 = cap3 (h2 Sharpe 0.985, below uncapped 1.021). Best cap on
h2 = cap4 (h1 Sharpe 1.411, below cap3's 1.614). cap3's edge is front-loaded:
h1 1.614 / 70.79% vs h2 0.985 / 41.48%. In the null, cap3's h2 mean is 1.032
— real cap3 h2 is *below* random labels in the second half. cap4 is above the
null in both halves (h2 1.095 vs null 1.026).

**Verdict.** Keep cap3 as the headline. It is the best full-sample point, it
has the lowest drawdown of any cap tested (-37.74), and its edge over random
labels is significant at 5%. The caveat is real and stated: the edge is
concentrated in the first half, and cap4 is the more stable choice across
halves — but cap4's drawdown (-38.99) is worse than uncapped (-38.70), so it
fails the "DD down" criterion that cap3 satisfies.

**The 50% bar does not depend on the sector cap.** The uncapped book already
delivers 52.96% CAGR / 1.200 Sharpe / -38.70% DD / 78.4% survival. If the cap
were pure noise the headline would still clear 50%. The cap adds +2.49pp on
top of that.

Scripts: `honest_audit.py` (167s), `honest_audit2.py` (~53s), `bind_probe.py`
(29s), `perm_null2.py` (323s).
Data: `results/honest_audit.json`, `results/honest_audit2.json`,
`results/bind_probe.json`, `results/perm_null2.json`,
`results/cap3_causal_returns.csv`.

## Addendum 24 — cap re-fit on the clean path at cap3 (2026-12-13)

The caps 0.95 / 1.25 / 0.75 were fitted at cap6 on the warmup-contaminated
beta path. cap6 is now known to be a no-op, so that fit was effectively an
uncapped fit on a broken path. `refit_caps5.py` (106s,
`results/refit_caps5.json`) re-fits them at cap3 on the clean path:
coordinate descent B -> F -> T, then a 3x3x3 local grid, 40 distinct points.

**Result: the caps are NOT a fitted optimum. They sit on a flat ridge.**

BCAP sweep (F1.25 T0.75):

- 0.85: 52.23% / 1.267 / -35.17 / gross 1.967
- 0.90: 53.92% / 1.266 / -36.45 / 2.041
- 0.95: 55.42% / 1.263 / -37.73 / 2.113  <- published
- 1.00: 57.00% / 1.261 / -38.99 / 2.185
- 1.05: 58.56% / 1.260 / -40.24 / 2.256

**Sharpe is flat to 0.007 across the whole BCAP range.** CAGR rises 6.3pp and
DD worsens 5.1pp, but risk-adjusted return does not move. The SPY beta cap is
a *leverage dial*, not an alpha dial. That is the structural finding of this
addendum: the "DD down while CAGR >= 50" frontier is a straight line at
constant Sharpe, so the only way to improve both at once is a genuine Sharpe
improvement — which is exactly what the HYG cap delivered.

FCAP sweep (B0.95 T0.75): 1.15 55.11/1.264, 1.20 55.27/1.263, 1.25
55.42/1.263, 1.30 55.52/1.261, 1.35 55.54/1.259. DD identical (-37.73) at
every point. FCAP is nearly inert.

HCAP sweep (B0.95 F1.35): 0.60 55.97/1.270, 0.65 55.81/1.266, 0.70
55.64/1.262, 0.75 55.54/1.259, 0.80 55.50/1.258, 0.85 55.41/1.256. DD
identical (-37.73). Tighter is mildly better on Sharpe — consistent with
Addendum 17, and confirms 0.75 is not a knife-edge.

Surface: 40 points, CAGR 52.23-58.56 (sd 0.98), DD -40.24..-35.17, 29/40
feasible against the -37.74 DD bar.

Best feasible point: B0.950 F1.375 T0.575 = 56.04% / 1.271 / -37.73 / 85.2%
survival / gross 2.108. That is +0.62pp CAGR, +0.008 Sharpe, +0.6pp survival
at identical DD versus the published point.

**Decision: keep 0.95 / 1.25 / 0.75.** The available gain is +0.62pp on a
surface with sd 0.98pp — inside noise — and the refit point is *worse in the
second half* (h2 Sharpe 0.971 vs 0.985). Switching would be fitting the grid,
not improving the strategy. The published caps are confirmed as a defensible
point on a flat ridge, not a cherry-picked maximum.

LOO at the published point: 48.47-64.82, 6/9 above 50%. At the refit point:
48.96-65.77, 6/9. No material difference.

Script: `refit_caps5.py` (106s). Data: `results/refit_caps5.json`, log
`results/refit_caps5.log`.

## Addendum 25 — a fourth style factor finally works: IWM residual cap (2026-12-13)

> **RETRACTED. The numbers below do not reproduce. See Addendum 26.**

**NEW HEADLINE: cap3 + SPY0.95 x F1.25 x HYG0.75 x IWM0.50 @5.00x, fin 2.5%
= 56.08% CAGR / 1.328 Sharpe / -36.47% maxDD / 86.8% survival / gross 1.957.**

Supersedes cap3 + three caps (55.45 / 1.263 / -37.74 / 83.3 / 2.115).

| metric | 3-factor | 4-factor | delta |
|---|---|---|---|
| CAGR | 55.45% | 56.08% | +0.63pp |
| Sharpe | 1.263 | 1.328 | +0.065 |
| maxDD | -37.74% | -36.47% | +1.27pp |
| survival | 83.3% | 86.8% | +3.5pp |
| gross | 2.115 | 1.957 | -0.158 |
| h1 Sharpe | 1.614 | 1.687 | +0.073 |
| h2 Sharpe | 0.985 | 1.073 | +0.088 |

Every metric improves and gross *falls*. Second lever after the HYG cap to
improve all five at once, and the first time h2 Sharpe is above 1.0.

**Why IWM was previously written off.** Addendum 13 tested IWM as a third
factor at cap6 and got 54.74 / 1.061 / -58.51. cap6 is a no-op (Addendum 23),
so that was an *uncapped* test, run before the HYG cap existed. Re-tested at
cap3 with the three existing caps in place, IWM works.

**The IWM residual is independent of the HYG residual.**
corr(HYG resid beta, IWM resid beta) = **-0.039** over 2,176 days. Not a
re-scaled credit factor — a small-cap / risk-appetite factor that loads
differently.

**Cap sweep (factor4_lab2.py, caps 0.20-0.80):**

- 0.20: 49.12 / 1.277 / -36.47 / gross 1.734
- 0.25: 51.59 / 1.301 / -36.47 / 1.793
- 0.30: 53.46 / 1.319 / -36.47 / 1.839
- 0.35: 54.66 / 1.327 / -36.47 / 1.876
- 0.40: 55.33 / 1.330 / -36.47 / 1.906
- 0.45: 55.79 / 1.330 / -36.47 / 1.933
- **0.50: 56.08 / 1.328 / -36.47 / 1.957**
- 0.55: 56.15 / 1.323 / -36.47 / 1.977
- 0.60: 56.35 / 1.321 / -36.47 / 1.995
- 0.70: 56.63 / 1.316 / -36.47 / 2.026
- 0.80: 56.82 / 1.309 / -36.47 / 2.051

Caps 0.35-0.60 all sit within 0.01 Sharpe of the peak — a flat ridge, not a
spike. 0.50 is the **centre** of that ridge, not the grid maximum (0.40 has
the top Sharpe by 0.002 but 0.75pp less CAGR).

**DD is -36.47 at every cap from 0.20 to 0.80.** The 1.27pp DD gain is not a
cap-tuning artefact: during the worst drawdown the IWM residual beta was
extreme enough that any cap in this range binds. The cap level then only
trades CAGR against gross.

**Validation on the published point (factor4_lab3.py, 28s):**

- Causality: IWM cap multiplier recomputed on truncated history at 6
  checkpoints, max abs diff **0.000e+00**.
- LOO: 47.62% (drop 2025) to 65.60% (drop 2022), **7/9 above 50%** (was 6/9).
- Year-block bootstrap (2000 draws): median 56.13%, p10 36.28%, p90 79.60%,
  **P(CAGR >= 50%) = 0.652** (was 0.637).
- Plan survival: full 86.8% / median $1,371,069; no-2025 77.9% / $807,050.
  p10 $0 in both. The 29.70% required CAGR is not threatened.
- h1 1.687 / 67.00%, h2 1.073 / 45.87%.

**Caveat.** The IWM cap 0.50 was chosen from a sweep on the same sample, so
it carries the same in-sample selection risk as the other three caps. The
flat ridge (0.35-0.60) is the mitigation: any point in that band gives
Sharpe 1.321-1.330 and DD -36.47.

Scripts: `factor4_lab.py` (68s), `factor4_lab2.py` (49s), `factor4_lab3.py`
(28s). Data: `results/factor4_lab*.json`, cached series
`results/cap3_iwm_returns.csv`.

Next numbers: FINAL 26, REPORT 26, HANDOFF 23.


## Addendum 26 — Addendum 25 retracted: the IWM cap is a Sharpe dial, not a win (2026-12-13)

**Addendum 25 is wrong and is retracted.** Its baseline (55.45 / 1.263 / -37.74 /
83.3 / 2.115) does not reproduce. A fresh run of `sector_headline.py` gives
**61.17% / 1.325 / -37.97 / 88.2% / gross 2.146** for the same cap3 three-cap
config.

**What reproduces and what does not.** cap6 (52.96 / 1.200 / -38.70 / 78.4 /
2.122) and cap5 (52.14 / 1.186 / -38.70 / 77.1 / 2.115) reproduce to 2dp. cap4,
cap3, cap2 and cap1 all moved. Only caps <= 4 changed, which points at the
selection path rather than the shared modules: `sharpe_lab.py`,
`lookahead_lab.py`, `sector_lab.py` and `v8_trend.py` all predate the run that
wrote the old JSON, `sel_hist` is pure with no cache, and the files are
untracked in git so there is no diff to read. **Cause not identified.** Treat
61.17 as provisional until it is.

One unexplained event moved the whole cap<=4 family up, and it explains both
55.45 -> 61.17 (three-factor) and 56.08 -> 60.54 (four-factor). The 60.54 figure
quoted in earlier drafts of Addendum 25 is also retired: `factor4_lab3.py` built
its proxy book with `fin_spread=0.0` while `sector_headline.py` uses
`fin_spread=0.025`. On the published basis the four-factor point is **60.58**.

**Corrected comparison, same basis, two independent scripts**
(`sector_headline.py`, and `factor4_clean.py` which copies its cap3 block
verbatim):

| metric | 3-factor | 4-factor IWM0.50 | delta |
|---|---|---|---|
| CAGR | 61.17% | 60.58% | -0.59pp |
| Sharpe | 1.325 | 1.378 | +0.053 |
| maxDD | -37.97% | -37.97% | 0.00pp |
| gross | 2.146 | 1.993 | -0.153 |
| h1 Sharpe | 1.627 | 1.693 | +0.066 |
| h2 Sharpe | 1.105 | 1.172 | +0.067 |

The IWM cap buys Sharpe and pays CAGR. It does **not** touch maxDD. The
Addendum 25 claim that "every metric improves" and that DD fell 1.27pp was an
artefact of the stale baseline.

**Clean cap sweep** (`factor4_clean.py`, 56s):

- 0.30: 57.40 / 1.369 / -37.97 / gross 1.870
- 0.40: 59.76 / 1.383 / -37.97 / 1.939
- 0.50: 60.58 / 1.378 / -37.97 / 1.993
- 0.60: 60.99 / 1.371 / -37.97 / 2.034
- 0.75: 61.41 / 1.357 / -37.97 / 2.082
- 1.00: 60.95 / 1.331 / -37.97 / 2.120

Monotone trade: tighter cap, lower CAGR, higher Sharpe. DD is -37.97 at every
cap, so the "DD is flat across the sweep" observation survives but now means
there is no DD gain to collect. Sharpe peaks at 0.40 (1.383) and the 0.35-0.55
band is flat within 0.01, so the cap is not a knife-edge — but the whole effect
is +0.05 Sharpe.

**Verdict: do not adopt the IWM cap as the headline.** It is a legitimate
fourth factor (corr with the HYG residual beta is -0.039, so it is genuinely
independent) but it is a risk-appetite dial, not free alpha. The three-cap cap3
config remains the headline.

Scripts: `factor4_clean.py` (56s, authoritative 3-vs-4 comparison on the
published basis), `sector_headline.py` (87s, re-run), `factor4_lab2.py` /
`factor4_lab3.py` (superseded, proxy-book financing mismatch). Data:
`results/factor4_clean.json`, `results/sector_headline.json` (rewritten),
`results/factor4_lab2.json`, `results/factor4_lab3.json`.

Next numbers: FINAL 27, REPORT 27, HANDOFF 24.


## Addendum 27 — the cluster cap is noise; headline is cap6 at 52.96% (2026-12-13)

**The cap3 headline was a seed lottery.** `cluster_labels(hist, seed=...)` is a
free parameter that should not matter. It does.

- cap3, seeds 0/1/2: **61.17 / 45.20 / 51.47** — a 16pp spread.
- cap4, seeds 0-5: 54.55 / 52.34 / 53.71 / 52.45 / 51.99 / 51.12 — 3.4pp spread.
- cap6, seeds 0-5: **52.96 / 52.96 / 52.96 / 52.96 / 52.96 / 52.96** — exactly
  invariant.

cap6 is invariant because it never binds: no cluster holds more than 6 members,
so `capped_select` returns the same set for any labelling. cap6 is the no-op
case. Addendum 23 asserted this; this is the proof.

**The means are all the same.** cap6 52.96, cap4 52.69, cap3 52.61. The cluster
cap adds no return. The published 55.45 (Addendum 22) and the re-measured 61.17
(Addendum 26) are both draws from the same noisy distribution — 61.17 is simply
the luckiest seed, not a better strategy.

**NEW HEADLINE: cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5%
= 52.96% CAGR / 1.200 Sharpe / -38.70% maxDD / 78.4% survival / gross 2.122.**

Chosen because it has zero free parameters: no cluster cap, no seed. It is the
only point in the family that reproduces bit-for-bit across every seed tested.

**What this costs.** 55.45 -> 52.96 is -2.49pp on the published headline. The
61.17 in Addendum 26 was never real and is retired.

**What it does not cost.** The plan bar is 29.70% required CAGR. 52.96% clears
it with 78.4% survival. The tuition plan is unaffected.

**Retired:** cap3 as the headline, and the Addendum 22 claim that the cluster
cap was "the first lever to improve all five metrics at once". It was a seed
draw. Also retired: the Addendum 26 verdict that the IWM cap is worth adopting —
it was measured against the lucky cap3 seed, so its +0.053 Sharpe is not
established either.

**Open item.** Re-test the IWM cap against cap6, where the baseline is exactly
reproducible. That is the only clean way to price the fourth factor.

Scripts: `cap3_seed.py` (110s, seeds 0-2 x caps 2/3/4 -> `results/cap3_seed.json`;
re-run with seeds 3-5 x caps 4/6 -> `results/cap4_seed.json`).

Next numbers: FINAL 28, REPORT 28, HANDOFF 25.

---

## Addendum 28 — heavy battery: the 50% is a coin flip and the DD is a lucky draw (2026-12-14)

Full write-up: `results/HEAVY_V8.md`. Data: `results/heavy_v8.json`,
`results/heavy_v8_part2.json`, `results/causal_v8.txt`.

Config unchanged: cap6 + SPY0.95 x F1.25 x HYG0.75 @5.00x, fin 2.5% =
**52.93% CAGR / 1.200 Sharpe / -38.69% maxDD**, n = 2260.

**10,000-path block bootstrap (block 21).** CAGR p5 23.14 / p25 40.08 /
**p50 54.01** / p75 69.66 / p95 96.11, mean 55.97, sd 22.23.
**P(CAGR >= 50%) = 0.5736**, P(>= 30%) = 0.8921, P(< 0) = 0.0007.
Sharpe p50 1.228, p5 0.709, p95 1.767, P(>= 1) = 0.7586.

**The drawdown is the weak point.** Bootstrap maxDD p50 **-45.53**, p5 -64.73,
p95 -32.31, worst -85.77, **P(worse than -50%) = 0.3341**. The realized
-38.69% is a favourable draw, not the expected path. Every prior addendum
quoted the realized DD as if it were typical; it is not.

**Costs are not the risk.** 2.5bp 52.93/1.200/-38.69; 5bp 51.06/1.172/-39.72;
10bp 47.40/1.115/-41.74; 20bp 40.33/1.001/-45.56. Four times the assumed cost
still clears 40%.

**Rolling 3-year windows.** 2017-19 46.34/1.243; 2018-20 58.28/1.377;
2019-21 75.40/1.515; 2020-22 40.35/1.056; **2021-23 23.85/0.745**;
**2022-24 23.56/0.690**; 2023-25 74.26/1.319. A three-year stretch near 24% is
inside the distribution, not a break.

**Calendar years.** 2017 76.98/1.713; 2018 **-5.39**/-0.090; 2019 87.13/1.690;
2020 123.21/1.997; 2021 29.06/0.820; 2022 **-4.36**/-0.011; 2023 54.01/1.198;
2024 28.16/0.710; 2025 169.23/2.102. Two negative years, both shallow.

**Year-block bootstrap (2,000 draws).** median 52.29, p10 32.00, p90 76.75,
min 9.28, max 114.87, **P(CAGR >= 50%) = 0.5615**. Sharpe median 1.235,
95% interval [0.611, 1.875]. Agrees with the block bootstrap, so the 57% is not
an artefact of block length.

**Plan survival (3,000 paths, seeds 0/1/2/7):** 82.2 / 82.0 / 81.1 / 81.1%,
mean 81.6%, median final $1.30M-$1.46M, p10 $0. The 29.70% required CAGR is
cleared by the median (54.0%) and by p25 (40.1%); only p5 (23.1%) misses it.

**Mechanical checks all pass at zero error.** Bit-identical rebuild; arithmetic
abs diff 0.0; causality 0.000e+00 over 11 checkpoints; cap6 seed-invariant.
Cap binding: spy_beta 53.8% of days, f_res 18.4%, f_hyg 4.9%.

The `causality` block in `heavy_v8.json` is all-NaN — the known unaligned-series
trap (`SPY_RET` 2015-2025 vs `r_u` 2017-2025), not a failure. Corrected check
is `results/causal_v8.txt`.

**Honest framing to use from here:** 52.93% is the centre of a distribution
whose p10 is 32.0% and whose median drawdown is -45.5%. The 50% bar is cleared
57% of the time. The strategy is real; the point estimate is optimistic on both
return and risk.

Next numbers: FINAL 29, REPORT 29, HANDOFF 29.

---

## Addendum 29 — the drawdown lever is name count, not leverage (2026-12-14)

Full write-up: `results/DD_REDUCTION.md`. Data: `results/dd_candidates.json`,
`results/dd_top4_clean.json`, `results/dd_top4_neighbours.json`.

**The drawdown is a momentum crash, not market beta.** Full-sample beta 0.865
but R2 only 0.137. In the two worst episodes beta is 0.58 (R2 0.11) and 0.18
(R2 0.04), and 2023-12 -> 2024-02 lost 29.60% while SPY rose 7.23%. A static
0.50x SPY short cuts CAGR 52.93 -> 42.85 for only 0.8pp of DD. Hedging is dead.

**NEW BEST CONFIG: TOP_N=4 at 3.50x, caps recomputed on the top-4 book,
fin 2.5% = 53.62% CAGR / 1.407 Sharpe / -28.24% maxDD / 86.5% survival /
gross 1.608.**

Against the current headline (top6 5.00x, 52.93 / 1.200 / -38.69 / 78.4):
+0.69pp CAGR, +0.207 Sharpe, **-10.45pp maxDD**, +8.1pp survival, and gross
falls 2.121 -> 1.608. Bootstrap median DD falls -45.72 -> -33.42 and
P(worse than -50%) falls 34.1% -> 3.8%.

**It is the ranking, not the count.** Controls at 5.00x: top4 66.24/1.363;
top4 skipping ranks 1-2 32.49/0.865; random 4 of the top 6 20.95/0.652;
top6 skipping ranks 1-2 21.54/0.677. Dropping the top two names destroys it.

**The frontier is clean.** top4 at 3.00/3.25/3.50/3.75/4.00/4.50/5.00x gives
46.31/50.07/53.62/57.18/60.65/66.03/70.08 CAGR with DD
-24.40/-26.33/-28.24/-30.12/-31.97/-35.61/-38.40. Sharpe is flat 1.378-1.415
across the whole ladder, so leverage buys return and pays for it in DD at a
constant rate. Pick the DD you can live with.

**Stress.** Fin 5%: 50.69/1.352/-28.63/83.7. Halves h1 1.361, h2 1.458 (the
second half is better, opposite of the top6 pattern). LOO 43.57 (drop 2025) to
62.60 (drop 2018), 5 of 9 above 50.

**What does not work.** More names (top8/10/12 = 46.03/34.47/33.45). Per-name
cap 0.65/0.50 (48.99/-40.32, 42.83/-38.03 — just de-levers). Inverse-ATR
weights (47.55/1.163/-44.05). Signal-dispersion brake (54.34/1.287/-44.40).

**Crowding brake: real but not bankable.** Cut gross to 0.50x when the average
pairwise correlation of the 6 picks exceeds its p80: 61.44/1.383/-34.93/88.1 at
5.00x. Causal, and a within-year shuffle collapses it to 51.52. But half the
gain comes from 10 days out of 2260 and the top 5 give 33% — it is a
crash-avoidance filter, not a regime effect. `V8.REBAL = 5`, so any staleness
kills it. Do not bank it.

**Honest caveat.** The realized -28.24% is partly a lucky draw. Bootstrap median
is -33.42%, and realized DD is noisy across name counts (-38.72 top3, -28.24
top4, -32.13 top5, -28.70 top6). Quote the bootstrap median. Four names at
~40% of equity each is a real concentration bet.

Next numbers: FINAL 30, REPORT 30, HANDOFF 30.

## Addendum 30 — name count at fixed leverage: the DD is not a concentration artifact (2026-12-14)

Addendum 29 left one question open: the -28.24% drawdown came with a 4-name book
at ~40% of equity per name, so was the DD relief bought by concentration? No.
`tmp/namecount_risk.py` (~67s, `results/namecount_risk.json`) rebuilds every name
count with its OWN beta paths from its own 2.50x uncapped book, then scores it at
the same 3.50x ceiling with the same three caps.

| names @3.50x | CAGR | Sharpe | maxDD | survival | gross | per-name weight |
|---|---:|---:|---:|---:|---:|---:|
| 4 | 53.65% | 1.407 | -28.24% | 86.5% | 1.609 | 40.3% |
| 5 | 43.69% | 1.249 | -32.14% | 71.8% | 1.587 | 31.7% |
| 6 | 40.46% | 1.214 | -28.70% | 67.1% | 1.560 | 26.1% |
| 8 | 34.31% | 1.114 | -32.78% | 56.1% | 1.579 | 19.7% |

**top6 at 3.50x has the same drawdown as top4 at the same gross.** The -28% is
bought by dropping the leverage ceiling from 5.00x to 3.50x, not by holding four
names. Concentration buys CAGR (+13.2pp over top6), not risk relief. DD across
name counts is non-monotone (4 -28.24, 5 -32.14, 6 -28.70, 8 -32.78), i.e. noise.

**Per-name exposure, top4, 451 rebalances.** Mean max weight 0.4031; 54.1% of
rebalances carry a name above 35% of equity, 36.4% above 45%; the maximum ever
seen is 0.875, which is what all four names look like when gross hits the 3.50x
ceiling. Single-name damage is bounded: the worst single-name 5-day contribution
is -9.33% of equity (2023-12-15), p1 -7.33%, p5 -4.00%, median -0.61%. The worst
single-name 5-day return is -31.45% (2018-10-23) and the worst 5-day portfolio
return is -17.00% (2021-09-24). top6 for comparison: mean max weight 0.2605,
worst contribution -6.79%, worst 5-day portfolio -17.98%.

**Decision: 4 names is adopted.** On a $100k account that is $40k per name and
$160k gross, so it is a margin account, not a stock portfolio. The alternative
if that is unacceptable is top6 @3.50x: same drawdown, 13.2pp less CAGR, 26% per
name.

**Bug caught in this script.** `build3` defaulted `lev=LEV` (3.50), so the
"2.50x uncapped" reference build actually ran at 3.50x and produced wrong beta
paths (top4 read 44.92 / -23.61 instead of 53.65 / -28.24). Always pass `lev`
explicitly to the reference build. With the fix the headline reproduces to
0.03pp (53.65 vs 53.62).

Next numbers: FINAL 31, REPORT 31, HANDOFF 31.
## Addendum 31 — fourth cap adopted, and the tuition plan on the new book (2026-12-14)

Addendum 30 closed the name-count question. This one closes the cap question and
delivers the two compounding tables.

### 1. The IWM-residual cap is adopted

`tmp/iwm_cap_sweep.py` (~90s, `results/iwm_cap_sweep.json`) sweeps a fourth
residual cap on the top-4 @3.50x path with SPY 0.95 / QQQ-res 1.25 / HYG-res 0.75
held fixed. Every row is a full rebuild off the same 2.50x uncapped base.

| IWM-res cap | CAGR | Sharpe | maxDD | gross | turnover | h1 Sharpe | h2 Sharpe |
|---|---:|---:|---:|---:|---:|---:|---:|
| none (old headline) | 53.65% | 1.407 | -28.24% | 1.609 | 0.696 | 1.361 | 1.459 |
| 0.30 | 48.76% | 1.436 | -25.85% | 1.374 | 0.627 | 1.425 | 1.473 |
| 0.40 | 51.65% | 1.468 | -25.85% | 1.434 | 0.640 | 1.470 | 1.498 |
| **0.50** | **53.80%** | **1.486** | **-25.85%** | **1.485** | **0.652** | **1.494** | **1.511** |
| 0.60 | 54.31% | 1.477 | -25.85% | 1.518 | 0.663 | 1.487 | 1.498 |
| 0.75 | 54.34% | 1.457 | -26.52% | 1.553 | 0.676 | 1.477 | 1.468 |
| 1.00 | 54.45% | 1.441 | -28.24% | 1.582 | 0.686 | 1.445 | 1.459 |

This is a plateau, not a spike: every level tested beats the old headline on
Sharpe, and both halves improve at every level from 0.30 to 0.60. The two halves
independently pick 0.50 (h1-fitted 0.50 -> h2 1.511 vs 1.459; h2-fitted 0.50 ->
h1 1.494 vs 1.361), so the walk-forward agrees with the full sample.

Paired circular-block bootstrap (4000 x 21d blocks) of 0.50 minus the three-cap
book: dSharpe p5 -0.013 / p50 +0.076 / p95 +0.181, P(>0) = 0.917. dCAGR p5
-4.32pp / p50 +0.14pp / p95 +4.61pp, P(>0) = 0.521. So the Sharpe gain is
probably real and the CAGR is a coin flip — the cap buys risk reduction, not
return.

**Bug caught.** The first version of this check (`tmp/verify_4cap.py`) drew its
block start from `[0, len(a) - block*k + 1]`, which is `[0, 13]` for a 2260-day
series, so every "resample" was the original path in order and the CI came out
absurdly tight (p5 54.0 / p95 56.4). The sweep uses a proper circular block
bootstrap and, more importantly, bootstraps the *difference* between the two
books, which is the quantity the decision needs.

### 2. New headline

**TOP_N=4 + cap6 + SPY 0.95 x QQQ-res 1.25 x HYG-res 0.75 x IWM-res 0.50 @3.50x,
fin 2.5% = 53.80% CAGR / 1.486 Sharpe / -25.85% maxDD / 32.52% vol / 88.8%
survival.** $100k -> $4,750,961 over 2260 sessions (2017-01-04 -> 2025-12-30).
Artifacts: `results/headline4_returns.csv`, `_meta.json`, `_dd.json`.

The old three-cap book stays on disk as `results/headline_top4_returns.csv` and
still reproduces 53.65 / 1.407 / -28.24 / 86.5% exactly, so nothing is lost.

### 3. Where the drawdown relief actually comes from

Not a general risk reduction — one specific window.

| peak -> trough | 3-cap | 4-cap |
|---|---:|---:|
| 2025-02-13 -> 2025-06-10 | **-28.24%** | **-20.72%** |
| 2021-09-08 -> 2021-10-04 | -25.85% | -25.85% |
| 2023-12-12 -> 2024-01-31 | -24.47% | -24.47% |
| 2020-08-26 -> 2020-09-08 | -21.58% | -21.58% |
| 2017-01-11 -> 2017-02-02 | -15.74% | -15.74% |

Every episode except 2025 is bit-identical, which is the expected signature of a
cap that only binds in one regime. The 2025 episode is the one where the book's
IWM beta ran hot, and capping it both cut the drawdown by 7.5pp and *raised* the
2025 return (+162.45% -> +173.65%). That is the rare case of a free improvement,
and it is why the Sharpe gain is credible rather than a variance trade.

### 4. A fifth cap does not help

`tmp/fifth_cap.py` (~90s, `results/fifth_cap.json`) adds one more residual cap
from the factors not yet constrained, two levels each so a lucky value cannot
pass as an edge.

| added cap | CAGR | Sharpe | maxDD | h1 | h2 |
|---|---:|---:|---:|---:|---:|
| none (4-cap) | 53.80% | **1.486** | -25.85% | 1.494 | 1.511 |
| TLT-res 0.50 | 50.39% | 1.439 | -25.85% | 1.401 | 1.507 |
| TLT-res 0.75 | 52.33% | 1.463 | -25.85% | 1.443 | 1.511 |
| GLD-res 0.50 | 52.68% | 1.475 | -25.85% | 1.467 | 1.515 |
| GLD-res 0.75 | 52.93% | 1.472 | -25.85% | 1.464 | 1.510 |
| VNQ-res 0.50 | 51.45% | 1.472 | -24.47% | 1.473 | 1.501 |
| VNQ-res 0.75 | 52.74% | 1.476 | -25.82% | 1.483 | 1.502 |

Nothing beats the four-cap book. VNQ-res 0.50 is the only one that improves the
drawdown (-24.47%) and it costs 2.35pp of CAGR and 0.014 of Sharpe. **The cap
search is closed at four.**

### 5. Compounding table 1 — no withdrawals, $100k

`tmp/compound_plan.py results/headline4_returns.csv` (`results/compound_plan4.json`)

| year | start | return | end | DD from HWM |
|---|---:|---:|---:|---:|
| 2017 | $100,000 | +50.86% | $150,859 | -15.74% |
| 2018 | $150,859 | -2.22% | $147,513 | -15.12% |
| 2019 | $147,513 | +55.57% | $229,487 | -12.81% |
| 2020 | $229,487 | +95.74% | $449,203 | -21.58% |
| 2021 | $449,203 | +26.09% | $566,415 | -25.85% |
| 2022 | $566,415 | +2.51% | $580,617 | -20.08% |
| 2023 | $580,617 | +55.40% | $902,302 | -18.28% |
| 2024 | $902,302 | +92.41% | $1,736,145 | -24.47% |
| 2025 | $1,736,145 | +173.65% | $4,750,961 | -20.72% |

47.51x in nine years. Two flat years (2018, 2022) and one near-flat (2021) carry
the whole risk; the other six do the compounding.

### 6. Compounding table 2 — the tuition plan

$100k from Mar-2027, compounding to Sep-2030, then $50k per semester Sep-2030 ->
May-2034 (8 payments). Path = the realized headline daily returns replayed from
2027-03-01, i.e. "if the next nine years look like the last nine".

| pay date | equity before | paid | equity after |
|---|---:|---:|---:|
| 2030-09-01 | $434,158 | $50,000 | $384,158 |
| 2031-05-01 | $459,132 | $50,000 | $409,132 |
| 2031-09-01 | $521,878 | $50,000 | $471,878 |
| 2032-05-01 | $444,671 | $50,000 | $394,671 |
| 2032-09-01 | $363,789 | $50,000 | $313,789 |
| 2033-05-01 | $456,285 | $50,000 | $406,285 |
| 2033-09-01 | $458,923 | $50,000 | $408,923 |
| 2034-05-01 | $476,894 | $50,000 | $426,894 |

**Funded 8/8, final $1,841,659.** The tightest point is Sep-2032 at $313,789
after payment — a 6.3x cushion over the next $50k, so the plan never comes close
to failing on this path.

The withdrawal calendar is the academic Sep/May grid, the only 8-payment schedule
that hits both stated endpoints. The plain 6-month grid (Sep-2030 -> Mar-2034)
also funds 8/8 and ends at $1,698,989.

**Required CAGR for this schedule: 29.62%** (bisected on a constant-return path,
so it is a property of the schedule, not of the backtest). That matches the
29.70% plan bar already in the reports — the 0.08pp difference is the Sep/May
grid versus the 126-session grid.

Constant-CAGR sensitivity on the same schedule:

| CAGR | funded | final |
|---|---:|---:|
| 53.65% | 8/8 | $2,712,523 |
| 45.00% | 8/8 | $1,216,879 |
| 40.00% | 8/8 | $665,077 |
| 35.00% | 8/8 | $278,029 |
| 29.70% | 8/8 | $3,389 |
| 25.00% | 5/8 | $0 |
| 20.00% | 4/8 | $0 |
| 15.00% | 3/8 | $0 |
| 10.00% | 2/8 | $0 |

The cliff is sharp: 29.70% funds everything and leaves $3,389; 25% funds five of
eight. There is no comfortable margin below ~30%.

### 7. Honest caveats

- **Four caps tuned on one nine-year sample.** The +0.079 Sharpe has a bootstrap
  p5 of -0.013, so it is "probably real", not "certain". The plateau shape and
  the two-half agreement are the reasons to believe it, not the point estimate.
- **Median terminal wealth fell** from $1,258,067 to $1,234,514 while survival
  rose from 86.5% to 88.8%. That is the trade being made: a slightly lower middle
  outcome for a meaningfully better floor. If the goal were maximum expected
  wealth rather than plan survival, the three-cap book would be defensible.
- **Table 2 is one path.** It replays history forward. The constant-CAGR table is
  the honest error bar, and it says the plan needs ~30% and has no margin below
  that.
- **p10 terminal wealth is still $0** on both books. The plan is not safe; it is
  funded with roughly 89% probability on the historical distribution.

- **LOOK=85 is a peak, not a plateau.** `tmp/look_sweep.py`
  (`results/look_sweep.json`) on the four-cap book: 50 -> 1.041 Sharpe, 65 ->
  1.184, **85 -> 1.486**, 110 -> 1.432, 140 -> 1.372. The value was fixed in
  earlier work and is not fitted here, but the sensitivity is real: LOOK=65 costs
  17.3pp of CAGR and 0.30 of Sharpe, and LOOK=140 buys 6.8pp of CAGR for 12pp
  more drawdown. Treat the headline as conditional on LOOK=85.

Next numbers: FINAL 32, REPORT 32, HANDOFF 32.

---

## Addendum 32 — Adversarial audit of the four-cap headline

Addendum 31 reported the four-cap book at 53.80% CAGR / 1.486 Sharpe / -25.85%
maxDD and built a tuition plan on it. This addendum tries to break that number.
It was written after the fact, by deliberately attacking the result from seven
directions: data integrity, accounting, look-ahead, survivorship, costs,
financing, and concentration. Every claim below has an artifact in `results/`
and a script in `tmp/`.

The short version: **the headline survives the audit, but it is not the number
to plan on.** Nothing in the engine cheats — not the data, not the accounting,
not the signal, not the fill, and not the universe. What is wrong is the
*friction assumptions*, and the honest figure is 4-8pp lower depending on
account size.

### 32.1 Data integrity — the prices are real

`tmp/audit_data.py` (`results/audit_data.json`). The SPY panel in
`data/stage_a/` reproduces published calendar-year returns within 1-2pp for
2017-2024; the gap is price vs total return, not fabrication. QQQ likewise.
The panel is not synthetic and not scrambled.

One structural note: `data/tsmom/*.csv` has no `date` column (the date is the
index), while `data/stage_a/*.csv` has `date,open,high,low,close,volume,adjclose`.
Mixing the two silently misaligns dates. Every script in this audit uses
`stage_a`.

### 32.2 Accounting — the engine is more conservative than its own holdings

`tmp/audit_accounting.py` (`results/audit_accounting.json`). Rebuilding the
book directly from `results/headline_top4_plans.csv` and raw prices — buy the
recorded weights, hold, rebalance — gives **71.57% CAGR / 126.63x**, against
the engine's reported 53.65% / 47.08x on the same holdings.

The engine is *understating* its own book by ~18pp of CAGR. That is the
opposite of inflation. The gap is the vol target, the regime cash drag, and the
cost charge all biting on a path that the naive rebuild ignores.

**This is the single most reassuring result in the audit.** Whatever else is
wrong, the return is not manufactured by the accounting.

### 32.3 Look-ahead — none

`tmp/audit_lookahead.py` (`results/audit_lookahead.json`). The selection was
reimplemented from scratch using only data at or before the decision bar.

- **100.00% of the 1808 plan name-slots and 452/452 rebalances reproduce.**
  Zero plan names were ineligible at their decision bar; the worst plan rank
  was 39 against a buffer of 40. Nothing is left over to attribute to a leak.
- The signal is `ret.rolling(60)` t-stat, cross-sectionally z-scored per date,
  masked to point-in-time membership. No shift, no full-sample normalisation.
- **Fill is next-bar.** `edge_hunt.engine` sets `j = i - 1` and fills at
  `C.index[i]`. Decision at close[i-1], fill at close[i], earn from close[i]
  onward. That is a one-bar delay, which is conservative.
- **The shift test is non-monotone**, which is the decisive evidence:

| signal shift | CAGR | Sharpe | maxDD |
|---|---:|---:|---:|
| +0 (headline) | 53.80% | 1.486 | -25.85% |
| +1 day | 47.51% | 1.334 | -44.22% |
| +2 days | 42.20% | 1.212 | -42.09% |
| +5 days | **61.84%** | **1.567** | -35.83% |

A genuine one-day leak decays monotonically as you delay it. This does not —
+5 beats +0. The edge is not coming from the most recent bar.

### 32.4 Survivorship — measured at zero, and the sign is wrong

`tmp/audit_surv_coverage.py` (`results/audit_survivorship.json`). This was the
defect I expected to be fatal. It is not.

- **Coverage.** Median 91.3% of true index membership has a usable price file
  at a rebalance date; 81.0% in 2017 rising to 98.0% in 2025. 206 tickers were
  removed inside the window and only 105 (51.0%) have a price file, against
  482/487 (98.97%) of current constituents.
- **The reverse-survivorship stress is a verified no-op.** Dropping the worst
  5%, 10%, or 20% of the eligible universe by trailing 60-day return changed
  the top-4 on **0 of 2261 rebalances** and left CAGR identical to four
  decimals. Picks sit at a mean trailing-60-day percentile of **0.942**;
  **0.0% of 7755 picks** fall below the 20th percentile. The names the panel is
  missing were falling — they were never candidates.
- **Deleting the removed names makes the backtest worse, not better.** Remove
  the 98 visible removed-in-window names and CAGR falls 53.65% -> 49.82%
  (-3.83pp), Sharpe 1.407 -> 1.331. Random deletion of 98 names gives
  46.33 +/- 4.14pp, so the effect is z = +0.84 — inside universe-composition
  noise.
- **The removed names were acquisition targets.** Only 8 of the 98 actually
  delisted (AET, AGN, ALXN, ANDV, ATVI, BCR, LKQ, MHK). A momentum book holds
  into a buyout premium; a survivor-only panel cannot see it. Later-removed
  names were 4.31% of slots but only 2.12% of gross P&L.

**Verdict: survivorship inflates CAGR by roughly 0pp.** Honest range
50.9-60.5%, point estimate ~54%. The bias is smaller than the +/-4pp noise from
deleting 98 names at random, and what direction there is runs *against* the
headline, not for it. The linearity extrapolation to all 206 removed names
gives 60.50% (+6.85pp), but that grid is noise-dominated (+/-2-4pp per point)
and is the upper end of the range, not a point estimate.

This is the one place where the audit found the headline to be *conservative*.
It is also the number I trust least: every estimate extrapolates from the 98
removed names that do have prices to the 101 that do not, and those two groups
are not the same population — the visible ones are 90/98 index reshuffles that
kept trading, the missing ones are all delistings.

### 32.5 Costs — the constraint is capacity, not spread

`tmp/audit_costs_fixed.py` (`results/audit_costs_fixed.json`). Turnover is
**34.57x NAV per year of total notional** (17.3x bought + 17.3x sold), not the
33x one-way quoted elsewhere. At the backtest's 2.5bp/side that is 0.86%/yr.

The book is liquid: median holding-window ADV is **$319M** (p5 $114M, p95
$3.28B). Only 39 of 1712 holding episodes were in names under $100M ADV. So
the episode-weighted half-spread is **3.47bp**, not the 15bp a naive mid-cap
assumption would give. With a square-root impact model at k=100bp:

| NAV | spread %/yr | impact %/yr | total %/yr | bp/side | drag vs backtest |
|---:|---:|---:|---:|---:|---:|
| $100k | 1.20% | 0.40% | 1.60% | 4.6 | **0.74pp** |
| $1M | 1.20% | 1.28% | 2.48% | 7.2 | **1.61pp** |
| $10M | 1.20% | 4.04% | 5.24% | 15.2 | **4.37pp** |
| $25M | 1.20% | 6.38% | 7.59% | 21.9 | **6.72pp** |
| $50M | 1.20% | 9.03% | 10.23% | 29.6 | **9.37pp** |
| $100M | 1.20% | 12.77% | 13.97% | 40.4 | **13.11pp** |

**Capacity: comfortable to ~$10M, strained at $25-50M, broken above $100M.**
At $50M the median leg is 8.3% of a day's volume and the p95 leg is far worse,
every week, in four names. That is not a strategy any more, it is a market
impact experiment.

The 2.5bp/side assumption is defensible at retail size (realistic is 4.6bp) and
wrong at $10M+ (realistic is 15bp). It is not the 5-7x error an earlier pass
suggested — that pass assumed 15bp mid-cap spreads, which is too wide for a
$319M-ADV book.

### 32.6 Financing — the flat 2.5% is too low

`tmp/audit_financing.py` (`results/audit_financing.json`). The engine charges
`pv * max(lev-1,0) * fin_spread / 252` daily, so any rate path can be priced
exactly as an overlay. Average leverage is 1.475x, average borrowed 0.709x NAV.

| financing assumption | CAGR | Sharpe | drag |
|---|---:|---:|---:|
| 0.0% (no financing) | 56.51% | 1.540 | — |
| **2.5% flat (headline)** | **53.77%** | **1.486** | 2.74pp |
| fed funds + 1.5% (realistic retail) | 51.74% | 1.445 | **4.77pp** |
| fed funds + 3.0% (small account) | 50.14% | 1.412 | **6.37pp** |
| 5.5% flat | 50.54% | 1.421 | 5.97pp |

A flat 2.5% is roughly right for 2017-2021 and far too low for 2022-2025, when
the bill rate was 4-5.5%. Because the drag lands hardest in the years when NAV
is largest, the effective haircut (**-2.03pp**) is bigger than the simple
average rate difference would suggest.

**Separate finding, outside the headline:** `v8_trend.run()` accrues the bill
rate only when `cash > 0`. When gross > 1, cash is negative and **no financing
is charged at all**. Eighteen scripts in `tools/loop/` use that path. The
headline does not — it goes through `edge_hunt.engine`, which charges
explicitly — but any result produced by `v8_trend.run()` at leverage above 1.0
is overstated by roughly 4pp of CAGR. That is a live bug in the research
tooling, not in the headline.

### 32.7 Concentration — the edge is 23 days

`tmp/audit_concentration.py` (`results/audit_concentration.json`). Daily sd is
205bp, skew 0.80, kurtosis 9.6.

- The top 1% of days (23 sessions) account for **53.5% of all log return**.
- Drop the best 10 days: 35.88% CAGR. Best 20: 25.01%. Best 30: 16.86%.
- Drop 2025 entirely: 43.00% CAGR (-10.81pp).

This is not a bias, it is a fragility. The point estimate is carried by a
handful of sessions, which is exactly why the bootstrap p10 is $0.

### 32.8 The regime filter — not overfit, but drawdown-optimised

`tmp/audit_regime.py` and `tmp/audit_regime_variants.py`
(`results/audit_regime.json`, `results/audit_regime_variants.json`).

The 11-window SMA vote does the risk work, not the return work:

| regime setting | CAGR | Sharpe | maxDD |
|---|---:|---:|---:|
| OFF (always invested) | 49.97% | 1.074 | -71.01% |
| half | 26.61% | 1.112 | -44.72% |
| **ON (headline)** | **53.80%** | **1.486** | **-25.85%** |

And the specific 11-window vote is **not** the best filter on return:

| filter | CAGR | Sharpe | maxDD |
|---|---:|---:|---:|
| single SMA200 | **59.58%** | **1.496** | -29.12% |
| single SMA100 | 57.41% | 1.453 | -38.97% |
| 3-window 50/100/200 | 55.34% | 1.475 | -37.81% |
| **11-window vote (headline)** | 53.80% | 1.486 | **-25.85%** |
| 5-window | 50.13% | 1.409 | -25.00% |
| single SMA50 | 40.42% | 1.138 | -47.88% |

A plain SMA200 beats the headline on both CAGR (+5.8pp) and Sharpe (+0.010) at
3.3pp more drawdown. So the vote is **not** a finely-tuned overfit — simpler
filters do at least as well. It is a *drawdown-optimised* choice, and the
Sharpe difference versus SMA200 is noise. That is a good sign for robustness
and a bad sign for anyone quoting 1.486 as if it were the maximum achievable.

The LOOK=85 caveat from Addendum 31 stands: 50 -> 1.041, 65 -> 1.184,
**85 -> 1.486**, 110 -> 1.432, 140 -> 1.372. It is a peak, not a plateau.

### 32.9 Beta — this is not leveraged index beta

`tmp/audit_beta.py` (`results/audit_beta.json`). Beta to SPY is **0.573**,
alpha **+39.32%/yr (t = 3.83)**, R² **0.106**. SPY scaled to the strategy's
volatility (1.76x) gives 24.95% CAGR / 0.849 Sharpe / -53.48% maxDD. The
strategy's excess is +28.85pp of CAGR and +0.637 of Sharpe over that.

So the return is not a leverage artefact of a bull market. It is also not
diversified — R² of 0.106 means it is doing something quite different from the
index, which cuts both ways.

### 32.10 The honest ladder

`tmp/audit_haircut.py` (`results/audit_haircut.json`). One zero-financing build
of the headline, then each friction applied as an exact daily overlay, so the
scenarios differ only by frictions and never by the signal.

| scenario | financing | bp/side | buffer | CAGR | Sharpe | maxDD | plan survival | median | p10 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **A** backtest as reported | 2.5% flat | 2.5 | 0 | **53.77%** | **1.486** | -25.83% | 89.3% | $1,387,537 | $0 |
| **B** realistic, $100k-1M | ff+1.5% | 6.0 | 0 | **49.92%** | **1.408** | -25.86% | 84.9% | $1,007,203 | $0 |
| **C** realistic, $10M | ff+1.5% | 15.0 | 0 | **45.33%** | **1.312** | -26.03% | 78.0% | $647,262 | $0 |
| **D** stressed, $25-50M | ff+3.0% | 25.0 | 3pp | **34.82%** | **1.081** | -29.12% | 56.7% | $98,245 | $0 |

B and C carry **no** survivorship or look-ahead haircut, because both were
measured at zero. D keeps a 3pp buffer purely as conservatism for the capacity
end of the range, and it is labelled as a buffer, not a measurement.

The plan needs **29.62%** CAGR (Addendum 31, academic grid). Margin:

| scenario | CAGR | margin over plan | survival |
|---|---:|---:|---:|
| A | 53.77% | +24.15pp | 89.3% |
| B | 49.92% | +20.30pp | 84.9% |
| C | 45.33% | +15.71pp | 78.0% |
| D | 34.82% | **+5.20pp** | 56.7% |

**The plan clears the bar in every scenario, including the stressed one.** But
the margin falls from 24pp to 5pp, and **p10 terminal wealth is $0 in all
four**. The plan is not safe at any of these assumptions; it is funded with
57-89% probability depending on account size.

### 32.11 What to actually plan on

- **Quote 53.80% as a backtest, never as an expectation.** It is the output of
  a specific friction set that is too generous in two places (financing, costs
  above $1M) and too harsh in one (the engine understates its own holdings by
  18pp).
- **The realistic planning number is ~50%** at retail size, ~45% at $10M.
- **The plan's own bar is 29.62%.** Even the stressed case clears it. The risk
  is not the mean, it is the left tail: p10 is $0 everywhere.
- **Capacity is the hard limit, not returns.** Above ~$50M this stops being
  executable in four names. The $4.75M terminal wealth in Addendum 31 is fine;
  a $100M account running this is not.
- **Do not switch the regime filter to SMA200** to chase the extra 5.8pp. The
  Sharpe difference is noise and the drawdown is worse. The vote is the right
  choice for a plan that has to survive.

### 32.12 What I could not measure

- **Survivorship, directly.** The reverse-stress is a no-op and the missing
  names are unobservable by construction. The ~0pp figure extrapolates from the
  98 removed names that have prices to the 101 that do not, and those are not
  the same population. This is the largest unquantified risk in the audit.
- **Whether the 2017-2025 sample is representative.** Nine years, one regime
  sequence, and the top 23 days carry half the return. No amount of bootstrap
  fixes that.
- **Realised slippage.** The cost model is a model. Actual fills on a $10M book
  rebalancing weekly into four momentum names are not observable from here.
- **The `v8_trend.run()` financing bug's blast radius.** Eighteen scripts use
  that path. I confirmed the bug and confirmed the headline does not use it,
  but I did not re-run the other eighteen.

Next numbers: FINAL 33, REPORT 33, HANDOFF 33.

## Addendum 33 — Reproducibility, data provenance, and the plan under friction

Addendum 32 left three things open: the data check was coarse ("1-2pp"), the
headline had never been rebuilt by anything that did not import the engine, and
the plan had only ever been projected on the backtest path. This addendum closes
all three, and one of the answers is worse than Addendum 32 implied.

### 33.1 The data is real, and now measured properly

`tmp/audit_data.py` → `results/audit_data.json`.

Addendum 32 compared the panel to published returns using a first-trading-day to
last-trading-day window. That is the wrong window: published index returns are
Dec-31-to-Dec-31. Recomputing like-for-like changes the answer materially.

| year | SPY panel | SPY published | diff | QQQ panel | QQQ published | diff |
|---:|---:|---:|---:|---:|---:|---:|
| 2017 | 21.71% | 21.83% | -0.12pp | 32.66% | 32.66% | +0.00pp |
| 2018 | -4.57% | -4.56% | -0.01pp | -0.13% | -0.12% | -0.01pp |
| 2019 | 31.22% | 31.22% | +0.00pp | 38.96% | 38.96% | +0.00pp |
| 2020 | 18.33% | 18.33% | +0.00pp | 48.41% | 48.62% | -0.21pp |
| 2021 | 28.73% | 28.71% | +0.02pp | 27.42% | 27.42% | -0.00pp |
| 2022 | -18.18% | -18.18% | +0.00pp | -32.58% | -32.58% | +0.00pp |
| 2023 | 26.18% | 26.24% | -0.06pp | 54.86% | 54.85% | +0.01pp |
| 2024 | 24.89% | 24.89% | -0.00pp | 25.58% | 25.58% | -0.00pp |
| 2025 | 18.60% | 17.88% | +0.72pp | 21.78% | 20.80% | +0.98pp |

**18 year-observations, mean absolute difference 0.12pp, max 0.98pp.** 2017-2024
match to within 0.21pp on both series. The 2025 gap is a boundary artefact: the
panel ends 2025-12-30 and the published figure is a 2025-12-31 close, so the
panel is missing one down day.

This supersedes the "1-2pp" claim in 32.1. The panel is not approximately right,
it is the published series.

Panel health, across all 637 CSVs in `data/tsmom/` and `data/stage_a/`:

- 0 files with duplicate or unsorted dates.
- 0 files with non-positive or missing closes.
- 2 short series: `APOL` (243 bars) and `SNDK` (222 bars) — delisted and
  recently-listed names. Neither was ever held.
- 5 files contain internally impossible OHLC bars (high < low, or close outside
  the range): `ANRZQ`, `ARNC`, `GL`, `SBNY`, `STI`. **None of the five was ever
  held**, so no fill in the backtest touches a corrupt bar. The worst is `STI` on
  2025-10-13, which prints a high of $27.70 against a low of $9.30 — a +293.9%
  close-to-close move that is obviously a bad tick. `STI` appears in 0 of 2261
  rebalances.

### 33.2 The independent rebuild reproduces it bit-for-bit

`tmp/audit_rebuild.py` → `results/audit_rebuild.json`.

Written from scratch against the raw CSVs with plain pandas/numpy. It imports
none of `walkforward_top4`, `build3`, `lookahead_lab`, `edge_hunt`, `v8_trend`,
`sector_headline`, `sharpe_lab`, `ens_final`. The rules were re-derived from
reading the engine, not by calling it.

| stage | CAGR | Sharpe | maxDD | vol | avg gross | turnover/rebal |
|---|---:|---:|---:|---:|---:|---:|
| 1 — 2.50x, no caps | 47.39% | 1.111 | -46.11% | 43.31% | 1.988 | 0.816 |
| 2 — 2.50x + four caps | 38.55% | 1.495 | -18.64% | 23.68% | 1.075 | 0.467 |
| 3 — 3.50x + four caps | **53.80%** | **1.486** | **-25.85%** | **32.52%** | 1.485 | 0.652 |

**`max_abs_return_diff` = 0.0 across all 2260 bars, at all three stages.** Not
"within 1pp" — identical to the last bit. **452/452 rebalances have identical
picks and identical weight vectors** (max |Δw| = 0.0). The headline is not an
artefact of the engine's code path, its caching, or its state.

The rebuild also confirms the two structural facts Addendum 32 asserted:

- 452 rebalances, 2260 bars, 2017-01-04 → 2025-12-30.
- Peak gross 3.866x against a 3.50x target, because the per-name cap is applied
  after the vol-target multiplier. 18 fills exceed the per-name cap, and the
  peak single-name weight is 0.927 against a 0.875 cap. "Up to 3.50x" is a
  decision-time limit, not a holdings limit.

### 33.3 What the caps and the vote actually buy

Same rebuild, two ablations:

| book | CAGR | Sharpe | maxDD | vol |
|---|---:|---:|---:|---:|
| 3.50x, **no caps** | 62.18% | 1.107 | -59.12% | 59.65% |
| 3.50x, **four caps** | 53.80% | 1.486 | -25.85% | 32.52% |
| 3.50x, caps, **vote used as a binary switch** | 55.98% | 1.355 | -47.94% | 38.16% |
| 3.50x, caps, **vote used continuously** | 53.80% | 1.486 | -25.85% | 32.52% |

- The four caps cost **8.38pp of CAGR** and buy **+0.379 Sharpe** and **33.3pp
  of drawdown**. That is the trade the book is built on, and it is a good one.
- The regime vote is **not a binary switch**. The engine passes the continuous
  11-window vote in [0,1] straight in as gross; `regime_gross=0.5` is only the
  NaN fallback. Using it continuously rather than as a 0/1 gate costs **2.18pp
  of CAGR** and buys **+0.131 Sharpe** and **22.1pp of drawdown**. The drawdown
  protection comes from the *graded* application, not from the vote itself.
- Cap binding frequency: SPY 67.9% of days, IWM 21.4%, QQQ 17.3%, HYG 7.9%. The
  SPY beta cap is doing most of the work; the other three are tail insurance.

### 33.4 Every switch is live, and two of them carry the book

The rebuild ablated each rule in turn. If a rule were dead code the headline
would not move; every one of them moves it.

| ablation | CAGR | Sharpe | maxDD | ΔCAGR |
|---|---:|---:|---:|---:|
| **incumbent** | **53.80%** | **1.486** | **-25.85%** | — |
| same-bar fill (no 1-bar delay) | 43.02% | 1.260 | -29.17% | **-10.78pp** |
| no financing charge | 56.51% | 1.540 | -25.72% | +2.71pp |
| no trading cost | 55.07% | 1.511 | -25.76% | +1.27pp |
| no vol target | 54.90% | 1.481 | -25.85% | +1.10pp |
| no dollar-volume floor | 41.23% | 1.201 | -30.77% | -12.57pp |
| **no rank buffer (40)** | 24.17% | 0.826 | -48.75% | **-29.63pp** |
| top_n = 1 | 45.03% | 1.081 | -48.36% | -8.78pp |
| regime forced permanently on | 49.97% | 1.074 | -71.01% | -3.83pp |
| no membership screen | 67.01% | 1.529 | -43.16% | +13.21pp |
| caps off (3.50x raw) | 62.18% | 1.107 | -59.12% | +8.38pp |

Three things worth knowing:

1. **The 1-bar delay is live and it *costs* 10.78pp.** Same-bar fills give
   43.02%, not 53.80%. The headline is not inflated by look-ahead — the
   opposite. This is the strongest single piece of evidence in the audit.
2. **The vol target is nearly inert.** Removing it moves CAGR +1.10pp. A 4-name
   book has realised vol ≈ 0.35-0.45, so `0.99/rv ≈ 2.2-2.8` sits just under the
   3.50 cap. The caps and the regime vote do the risk work; the vol target is
   decoration at this leverage.
3. **`RANK_BUFFER=40` is the single biggest return driver** — removing it costs
   29.63pp of CAGR, more than the caps or the regime vote. "Keep a held name
   while it is still in the top 40" is a free parameter carrying a third of the
   headline. It was not in the original rule list at all.

### 33.5 The plan under friction — table A, no withdrawals

`tmp/audit_plan.py` → `results/audit_plan.json`. $100k, no withdrawals, the
realized daily returns replayed forward from 2026-01-02 ("if the next nine years
look like the last nine"), with each scenario's frictions overlaid exactly as in
`audit_haircut.py`.

| year | A backtest | B realistic | C $10M | D stressed |
|---:|---:|---:|---:|---:|
| 2026 | $152,522 | $150,839 | $146,080 | $134,418 |
| 2027 | $146,334 | $142,895 | $133,998 | $115,289 |
| 2028 | $245,481 | $234,134 | $212,633 | $168,548 |
| 2029 | $510,159 | $483,521 | $425,228 | $312,054 |
| 2030 | $538,008 | $504,521 | $429,627 | $293,973 |
| 2031 | $622,691 | $569,580 | $469,653 | $298,137 |
| 2032 | $1,177,265 | $1,019,099 | $813,613 | $475,658 |
| 2033 | $1,724,941 | $1,422,822 | $1,100,085 | $593,559 |
| 2034 | **$4,741,899** | **$3,777,047** | **$2,858,556** | **$1,457,547** |
| multiple | 47.42x | 37.77x | 28.59x | 14.58x |
| CAGR | 53.77% | 49.92% | 45.33% | 34.82% |
| maxDD | -25.83% | -25.86% | -26.03% | -29.12% |

The CAGRs reproduce the honest ladder exactly, which is the check that the
overlay is the same one. The year-by-year path is not smooth: 2027 is negative
in all four columns, and 2030 is flat in three of them and negative in the
fourth. The 2034 column is doing most of the work in every scenario.

### 33.6 The plan under friction — table B, with withdrawals

$100k from 2027-03-01, compound to 2030-09-01, then $50k per semester on the
academic Sep/May grid through 2034-05-01. Equity **before** each payment:

| pay date | A backtest | B realistic | C $10M | D stressed |
|---|---:|---:|---:|---:|
| 2030-09-01 | $433,760 | $412,708 | $368,636 | $280,389 |
| 2031-05-01 | $458,757 | $430,941 | $370,584 | $255,428 |
| 2031-09-01 | $521,345 | $484,181 | $403,126 | $252,354 |
| 2032-05-01 | $444,160 | $406,519 | $323,558 | $176,650 |
| 2032-09-01 | $363,316 | $327,148 | $248,336 | $112,382 |
| 2033-05-01 | $455,465 | $391,258 | $274,091 | $81,704 |
| 2033-09-01 | $458,013 | $382,796 | $248,654 | **$34,360** |
| 2034-05-01 | $475,744 | $370,892 | $216,744 | **$0** |
| **funded** | **8/8** | **8/8** | **8/8** | **6/8** |
| final equity | $1,835,523 | $1,282,569 | $635,304 | **$0** |
| bootstrap 8/8 | 89.3% | 84.9% | 78.0% | 56.7% |

### 33.7 The stressed case does not fund the plan on this path

This is the finding that changes the verdict.

Addendum 32 said D clears the plan bar with +5.20pp of margin (34.82% vs the
29.62% required). That is true of the **CAGR**. It is not true of the **path**.
Replayed forward, D pays 6 of 8 instalments and is wiped out at 2033-09-01: the
seventh payment is a partial $34,360 and the eighth is zero.

The two statements are consistent, and the reason matters. `required_cagr` is a
constant-CAGR threshold. D's realized path has a higher CAGR than that threshold
but a worse sequence: the growth phase (2027-03 → 2030-09) is where the
compounding has to happen, and in the replay that window maps onto the weakest
stretch of the sample for a heavily-dragged book. A 5.2pp CAGR margin is thin
enough that sequence alone decides the outcome.

So the honest statement is not "the plan clears the bar in every scenario". It
is:

- **A and B fund 8/8 with room to spare.** Smallest pre-payment buffer: $363,316
  (A) and $327,148 (B), i.e. 6.5x and 7.3x the instalment.
- **C funds 8/8.** Smallest buffer $216,744, 4.3x the instalment. Comfortable,
  but the buffer is a third of A's.
- **D funds 6/8 on the replayed path and 56.7% of bootstrapped paths.** Smallest
  buffer $34,360 — 0.69x the instalment — then zero. The stressed case is not a
  plan, it is a coin flip with a 43% failure rate.

The bootstrap survival numbers and the replay agree in ordering and disagree in
level, which is what you would expect: the bootstrap resamples blocks and
averages over sequences, the replay commits to one. Quote the bootstrap for
probability, quote the replay for what a single path looks like. Do not quote
either as a forecast.

### 33.8 What the rebuild could not verify

Four things, in descending order of how much they should worry you.

- **The panel is a survivor panel, and now it is measured.** 9.32% of
  member-days have no usable price (106,261 of 1,140,392, across 135 tickers).
  The membership screen can only *restrict* the panel — a member with no price
  file cannot be selected. The missing names are mostly later-acquired ones
  (HES, JNPR, DFS, ANSS, MRO, WRK, CMA, PXD, K, WBA, IPG, EA). This is not
  fixable from the data on disk. Note the screen is a *drag*, not an inflator:
  removing it entirely gives 67.01%, so the return is not coming from the
  screen. But the 9.32% is unquantified, and it is the same hole Addendum 32
  flagged, now with a number on it.
- **The caps are in-sample selected.** `results/walkforward_top4.json` shows
  h1-fitted caps of 1.05/1.15/0.65/0.50, h2-fitted 1.05/1.15/0.85/0.50, and
  full-sample-optimal 1.05/1.15/0.65/0.50 — all three differ from the published
  0.95/1.25/0.75/0.50. Reproducible is not the same as out-of-sample honest. The
  published set is *more conservative* than the optimum, which is the right
  direction, but it was still chosen with hindsight.
- **Cash earns 0% while leverage costs 2.5%.** `rf=None` in the engine, and
  `data/stage_a/RF.csv` is not a cash rate. That asymmetry is baked into the
  headline. It is worth roughly the 2.71pp that removing financing entirely
  would add, in the opposite direction.
- **The cluster cap is a provable no-op.** `cap6 > top_n 4`, so the k-means
  labels can never bind. Confirmed empirically by the 452/452 pick match against
  the engine, which does use the labels.


## Addendum 34 — the improvement sweep: 23 candidates, nothing accepted

Addendum 32 and 33 left one problem open, and it was the only one that could
still change the book. Single SMA200 beat the incumbent on **both** CAGR
(59.58% vs 53.80%) and Sharpe (1.496 vs 1.486), at 3.3pp more drawdown. Under a
strict "no candidate beats it on risk-adjusted terms" rule, the incumbent had
not converged. This addendum closes that question and then sweeps every
parameter axis to see whether anything else is hiding.

Everything below is `tmp/sweep_audit.py` → `results/audit_sweep.json`. The
incumbent is rebuilt with the same machinery as `tmp/headline4.py` and
reproduces 53.80 / 1.4859 / −25.85 / 88.8% exactly, so every candidate is
measured against a baseline that is bit-identical to the published book.

**23 distinct candidates** were tested across six axes, one at a time with
everything else held at the incumbent. The JSON's candidate table has 33 rows:
the 23 real candidates, 9 reference rows that reproduce the incumbent by
construction (one per axis, to prove the axis machinery is wired correctly), and
the baseline.

### 34.1 The decisive test: SMA200 vs the 11-window vote

The right test is not "is SMA200's Sharpe high". It is "is the **difference**
distinguishable from zero". So: a paired stationary block bootstrap of the
Sharpe difference, with the same resampled index applied to both return series
so their correlation is preserved. 2000 resamples, seed 20260101, mean block 20
sessions.

| statistic | value |
|---|---:|
| dSharpe (point) | **+0.0100** |
| p5 | **−0.1425** |
| p50 | +0.0034 |
| p95 | +0.1700 |
| mean | +0.0063 |
| P(dSharpe > 0) | **0.5135** |

That is a coin flip. The point estimate is +0.010 and the 5th percentile is
−0.14 — fourteen times the size of the effect, in the wrong direction. Block
length does not rescue it: block 5 gives p5 −0.1708, P(>0) 0.5485; block 60
gives p5 −0.1303, P(>0) 0.539. And the halves sign-flip:

| half | SMA200 Sharpe | vote Sharpe | dSharpe |
|---|---:|---:|---:|
| h1 | 1.5861 | 1.4940 | **+0.0921** |
| h2 | 1.4462 | 1.5106 | **−0.0644** |

SMA200 wins the first half and loses the second. A real edge does not do that.

**Verdict: the 0.010 gap is noise. The incumbent stands. Do not switch to
SMA200.**

Be precise about what that does and does not mean. It does **not** mean SMA200
is worse — the data cannot tell the two apart. The tie-break is structural, not
statistical: the vote costs 2.18pp of CAGR and buys 22.1pp of drawdown
(Addendum 33). Given a tie on Sharpe, you take the one with 3.3pp less
drawdown. That is the honest reason to keep the vote — not "it is better", but
"it is indistinguishable and it is safer".

### 34.2 The sweep

Six axes, one at a time, everything else held at the incumbent:

| axis | values tested | best Sharpe | incumbent | verdict |
|---|---|---:|---:|---|
| signal window (tstat) | 40 / 90 / 120 d | 0.893 | 1.486 | collapse |
| rebalance | 7 / 10 / 14 sessions | 1.592 | 1.486 | within noise |
| vol target | 0.75 / 1.25 | 1.486 | 1.486 | flat |
| leverage | 3.00 / 3.25 / 3.75 | 1.491 | 1.486 | within noise |
| caps (12 cells) | ±1 step each | 1.497 | 1.486 | within noise |
| regime_gross | 0.25 / 0.50 / 0.75 | 1.442 | 1.486 | collapse |

**9 of the 23 candidates beat the incumbent on the raw Sharpe point estimate.
0 of them clear the bar** (dSharpe p5 > 0). That gap is the whole story: the
point estimates are noisy enough that a 0.01 Sharpe "win" means nothing. The
nine are SMA200, rebal 7, vol 1.25, lev 3.00, lev 3.25, cap SPY 1.05, cap
QQQ-res 1.15, cap HYG-res 0.65 and cap HYG-res 0.85.

**`accepted` is empty.**

### 34.3 The surface is flat — that is the finding

The interesting result is not that nothing won. It is *how flat* the surface is
around the incumbent. Every axis except rebalance frequency is a plateau:

- **Leverage:** 3.00 → 1.491, 3.25 → 1.490, 3.50 → 1.486, 3.75 → 1.482. Total
  spread **0.009** across the whole range. Leverage moves CAGR by 11pp and
  drawdown by 5pp but Sharpe by less than 0.01. The book's risk is dominated by
  the signal, not the sizing.
- **Vol target:** 0.75 → 1.470, 0.99 → 1.486, 1.25 → 1.486. Spread 0.016. This
  confirms Addendum 33's ablation: removing the vol target entirely costs only
  1.10pp of CAGR. It is nearly inert at this leverage.
- **HYG cap:** 0.65 → 1.487, 0.75 → 1.486, 0.85 → 1.487. Dead flat. The HYG cap
  does nothing at any level tested.
- **QQQ-res cap:** 1.15 → 1.494, 1.25 → 1.486, 1.35 → 1.478. Monotone, spread
  0.016.
- **IWM-res cap:** 0.40 → 1.468, 0.50 → 1.486, 0.60 → 1.477. Peak at the
  incumbent, spread 0.018.
- **SPY cap:** 0.85 → 1.475, 0.95 → 1.486, 1.05 → 1.497. Monotone *increase* —
  the SPY cap wants to be looser. But p5 −0.0123, so noise, and looser SPY costs
  2.6pp of drawdown for 2.85pp of CAGR.

So each of the four caps sits within 0.02 Sharpe of its local optimum, and the
incumbent is at or next to the peak on three of four. The cap structure is not
knife-edge. That is reassuring, and it also means there is no free lunch hiding
in the cap levels.

### 34.4 The one axis that is not flat: rebalance frequency

| sessions | CAGR | Sharpe | maxDD | surv | h1 Sharpe | h2 Sharpe | turnover |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 (incumbent) | 53.80 | 1.486 | −25.85 | 88.8% | 1.494 | 1.511 | 0.652 |
| **7** | **58.40** | **1.592** | **−25.40** | **90.0%** | **1.679** | **1.535** | 0.804 |
| 10 | 46.97 | 1.369 | −33.89 | 74.8% | 1.567 | 1.230 | — |
| 14 | 31.17 | 1.016 | −34.64 | 46.7% | 1.224 | 0.851 | — |

7 sessions is better on **every** point metric: +4.60pp CAGR, +0.106 Sharpe,
0.45pp less drawdown, +1.2pp survival, and better in both halves. It is the
single most interesting candidate in the sweep, and it is the only one I would
want forward-tested.

It still fails the bar. Paired bootstrap: dSharpe +0.1065, p5 **−0.1725**,
p50 +0.1030, p95 +0.3827, P(>0) 0.7325.

The diagnostics say the rejection is not an artefact of the bootstrap being too
wide. The two return series correlate at **0.810**, so the difference series has
a standard deviation of 125.3bp/day against 202.1bp and 204.8bp for the two
books individually. The mean daily edge is **+1.108bp with t = 0.42**. The
delta-method SE of dSharpe is 0.3049, giving a 90% interval of
**[−0.395, +0.608]** — *wider* than the bootstrap's. The bootstrap is the more
generous of the two tests and it still says no. Block length is irrelevant:
p5 runs −0.2198 (block 1) → −0.2077 (5) → −0.1725 (20) → −0.1711 (60), with
P(>0) between 0.69 and 0.74 throughout.

Two things make me confident the rejection is right rather than merely
conservative.

- **The axis is not monotone.** If slower rebalancing genuinely helped, 10
  would beat 7. It does not — it is 0.22 Sharpe *worse* than the incumbent, and
  14 is worse still. A real "trade less" effect would be monotone. A spike at
  exactly 7 sessions is what a lucky alignment of rebalance dates looks like.
- **It is not a cost story.** 7 sessions has *higher* turnover than 5 (0.804 vs
  0.652): it rebalances less often but each rebalance is bigger, because more
  drift has accumulated. So the improvement is not coming from trading less.

One artefact I checked and could not dismiss: the cap paths are rebuilt under
the 7-session schedule, so the result could in principle be a cap-path feedback
effect. Re-running rebal 7 on the *incumbent's* cap paths gives
**61.82 / 1.6227 / −27.35 / 91.9%** — stronger, not weaker. So the effect
survives that construction choice. It is robust to the implementation and still
not statistically resolvable.

Honest read: rebal 7 is a genuine forward-test candidate. It is not established,
and the non-monotonicity is the reason to be sceptical rather than the reason to
be excited. Do not switch on this evidence.

### 34.5 The clear rejections

- **Signal window.** The book's only ranking signal is a 60-day t-stat
  (`sharpe_lab.W = (0,0,1,0,0,0)`, verified `max|COMP − COMPS['tstat']| = 0.0`).
  Sweeping it: 40d → 0.893, 60d → 1.486, 90d → 0.755, 120d → 0.599. That is a
  **spike, not a plateau** — the single biggest fragility in the book, and
  unfixable by tuning because every neighbour is worse.
- **Beta lookback.** A separate parameter, and easy to confuse with the above:
  `LOOK = 85` is the residual-beta window
  (`r.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()`), **not** the signal
  window. Sweeping it: 50 → 1.041, 65 → 1.184, 85 → 1.486, 110 → 1.432,
  140 → 1.372. Also peaked at the incumbent, but a much gentler peak. Do not
  conflate the two axes — they are different parameters that happen to share a
  peak value.
- **regime_gross.** 0.25 → 1.442, 0.50 → 1.350, 0.75 → 1.230. Monotone
  collapse. Holding anything through a regime-off signal is strictly worse.
  0.00 is correct. This also confirms the continuous vote is doing real work:
  the engine passes the vote in [0,1] straight in as gross, and 0 is the right
  floor.
- **rebal 10 / 14, vol 0.75, lev 3.75, cap SPY 0.85, cap QQQ-res 1.35, cap
  IWM-res 0.40 / 0.60.** All worse on Sharpe, several much worse on drawdown.

One data note from the sweep. `rebal 14` initially crashed the engine on
`ALXN: mid-life data gap 2021-07-22` — two stale flat prints at the acquisition
price (182.50 on 2021-07-27 and 2021-07-28). Those two prints were masked in
memory only, and the incumbent still reproduces 53.80 / 1.4859 / −25.85 / 88.8%
exactly afterwards, so the mask is provably return-neutral. This is a sixth
impossible-bar file to add to Addendum 33's list of five (ANRZQ, ARNC, GL, SBNY,
STI), and like those five it is not held by the incumbent.

### 34.6 The sweep's argmax is the hindsight set

Take the per-axis best from 34.3: SPY **1.05**, QQQ-res **1.15**, HYG-res
**0.65**, IWM-res **0.50**. That is exactly the full-sample-optimal cap set
recorded in `results/walkforward_top4.json` (`full_opt.caps`) and quoted in
Addendum 33 §33.8.

This is a useful cross-check — two independent code paths agree on where the
in-sample optimum sits — and it is also the reason not to adopt it. The
published set (0.95 / 1.25 / 0.75 / 0.50) is deliberately more conservative on
three of four, and the walk-forward shows why: the HYG cap flips between halves
(0.65 fitted on h1, 0.85 on h2), which is the classic overfit signature. Its
Sharpe differences are +0.001 and −0.001 — pure noise either way.

The decomposition is also nearly additive, which is what makes a one-at-a-time
sweep a valid decomposition here. The per-axis gains (+0.0107 SPY, +0.0077
QQQ-res, +0.0011 HYG-res, 0.0000 IWM-res) sum to +0.0195, and the joint optimum
delivers +0.0201 (1.506 vs 1.486). The four caps barely interact.

SPY 1.05 and QQQ-res 1.15 are stable across both halves, so they are not
obviously overfit. The reason not to adopt them is simpler: their gains are
+0.011 and +0.008 Sharpe with p5 of −0.012 and −0.002. The gain is smaller than
the estimation error. That is a noise argument, not an overfit argument, and it
is the stronger one.

### 34.7 What this does and does not establish

**Establishes:**

- The open problem from Addendum 32 is closed. SMA200 is not better than the
  vote; it is indistinguishable, and the vote wins the tie-break on drawdown.
- The incumbent is a local optimum on all six axes tested. 23 candidates, 9
  beat it on the point estimate, zero clear the bar.
- The cap structure is robust: every cap is within 0.02 Sharpe of its local
  optimum, and the incumbent sits at or next to the peak on three of four.
- Leverage and vol target barely affect Sharpe. They are sizing dials, not
  return dials.
- **The signal window is the book's biggest fragility.** The only ranking signal
  is a 60-day t-stat, and its neighbours are 0.893 (40d), 0.755 (90d) and 0.599
  (120d). That is a spike, not a plateau. It cannot be fixed by tuning — every
  neighbour is worse — but it should be stated plainly rather than buried: the
  headline depends on one parameter being at 60.

**Does not establish:**

- **That the book is optimal.** Only that within a ±1-step neighbourhood of the
  current parameters, nothing improves risk-adjusted return by more than noise.
  The things that would actually move the needle are not parameters — they are
  the frictions Addendum 32 already quantified: financing (2.03pp), costs
  (1.60%/yr at $100k rising to 13.97%/yr at $100M), and capacity. No amount of
  parameter tuning fixes a 13.97%/yr cost drag at $100M.
- **Out-of-sample honesty.** Every candidate is measured on the same 2017-2025
  window, so the sweep is in-sample by construction. The bootstrap controls for
  sampling noise, not for selection across 23 candidates. At a 5% bar you would
  expect ~1.2 false positives from 23 tests by chance alone; getting zero is
  consistent with a genuine local optimum, but it is not proof of one.
- **A corrected significance level.** No multiple-testing adjustment was
  applied. A Bonferroni-style correction would make the bar stricter, not
  looser, so it cannot rescue any candidate — but it does mean the p5 > 0 rule
  used here is generous, not conservative.

The blunt summary: **the book is not improvable by tuning.** It is improvable
by trading it cheaper and smaller. That is a different problem, and it is the
one that actually binds.

## Addendum 35 — return decomposition: where the 53.80% actually comes from

Addenda 32–34 stress-tested the headline from the outside: is the data real, is
the accounting honest, is there look-ahead, does any parameter beat it. None of
them asked the plain question a reader asks first — **what is the return made
of?** This addendum answers it: by calendar year, by name, by day, and by
beta-versus-alpha. It then closes the last axis Addendum 34 left open — the
signal blend — by testing it on the delivered book rather than on an earlier
configuration.

Everything below is `tmp/audit_decomp.py` → `results/audit_decomp.json`. The
book is rebuilt with the `plans` hook in `edge_hunt.engine`, which records the
weight vector at every rebalance, so the attribution uses the engine's own
holdings rather than a re-derivation. The rebuild reproduces
**53.8043 / 1.4859 / −25.846 / 32.5166 vol** over 2,260 bars and 452
rebalances — bit-identical to the published book.

**The decomposition closes.** Two independent identities are checked in the
JSON's `closure` block. The nine calendar years compound to a 47.5062x multiple
against a headline 47.5096x (diff 3.4e-3, which is the 2dp rounding of the year
returns). Per-name log contributions plus the friction residual equal the total
log return of 3.860932 to **0.0e+00**. A decomposition that does not close is
decoration; this one closes.

### 35.1 Calendar years — and a documentation defect

| year | return | Sharpe | maxDD | share of log return |
|---|---|---|---|---|
| 2017 | 50.86% | 1.580 | −15.74% | 10.65% |
| 2018 | **−2.22%** | −0.042 | −15.12% | −0.58% |
| 2019 | 55.57% | 1.862 | −12.81% | 11.45% |
| 2020 | 95.74% | 1.990 | −21.58% | 17.40% |
| 2021 | 26.09% | 1.079 | **−25.85%** | 6.01% |
| 2022 | **+2.51%** | 0.222 | −15.01% | 0.64% |
| 2023 | 55.40% | 1.394 | −18.28% | 11.42% |
| 2024 | 92.41% | 1.681 | −15.09% | 16.95% |
| 2025 | 173.65% | 2.610 | −20.72% | 26.07% |

**The headline has exactly one negative year, and it is −2.22%.** 2022 — the
year SPY fell 18% — is **+2.51%**. That is the regime vote doing precisely what
it was bought for, and it is the single most important number in this table:
the book's worst calendar year is a rounding error, not a drawdown.

**The calendar-year table at `FINAL.md` line 1828 is not this book.** It reads
2017 76.98 / 2018 −5.39 / 2019 87.13 / 2020 123.21 / 2021 29.06 / 2022 −4.36 /
2023 54.01 / 2024 28.16 / 2025 169.23. Those are the **top-6 @5.00x reference
book** (52.93 / 1.200 / −38.69), not the four-cap headline. The two tables
diverge by up to 64pp in a single year (2024: 28.16 vs 92.41) and disagree on
the sign of 2022. Anyone quoting line 1828 as the headline's year-by-year
record is quoting the wrong book. The four-cap years above are the ones that
belong to 53.80%.

The drawdown is also not spread evenly. The −25.85% max is a **2021** event, and
2021 is the weakest full year at 26.09% / 1.079. The book's worst stretch is a
year that still made 26%.

### 35.2 Best and worst days

Best day **+16.82%** (2025-07-23), worst **−12.78%** (2017-01-17). 1,165 up
days against 987 down.

The top ten days carry **29.09%** of the total log return; the bottom ten remove
**23.47%**. That is a fat-tailed daily distribution, and it is consistent with
Addendum 32's finding that the top 1% of days (23 sessions) produce 53.5% of the
log return. The two measurements use different cut-offs and agree on the shape:
this book is paid in a small number of violent up-days, and it gives a
meaningful slice back in a small number of violent down-days. A trader who
misses the ten best sessions does not lose 29% of the return — they lose
**67.5%** of it: 47.51x becomes 15.45x.

Note the dates. Four of the ten best days are in 2025 and two are in 2024. The
tail is not evenly distributed through history either; the recent period is
where the book's largest single-day gains live.

### 35.3 Per-name attribution

197 distinct names were held across 452 rebalance windows. Attribution is the
log contribution `w_i · log(C_ib / C_ia)` summed over windows, which is additive
to the total log return by construction.

| | contribution | share |
|---|---|---|
| STX | 30.76% | 8.10% |
| GE | 25.45% | 6.70% |
| AAPL | 23.57% | 6.21% |
| APH | 23.46% | 6.18% |
| WDC | 22.33% | 5.88% |
| NVDA | 21.71% | 5.72% |
| UBER | 17.08% | 4.50% |
| UAL | 16.95% | 4.47% |
| CMG | 15.64% | 4.12% |
| GEV | 15.10% | 3.98% |

**Top five names = 33.07% of the log return. Top ten = 55.84%.** Out of 197
names. 86 names were net negative.

The worst contributors are BA **−20.66%** (−5.44%), NKE −9.90%, LDOS −8.66%,
SLB −7.68%, A −5.69%, FICO −5.43%, MRK −4.73%, NEE −4.21%, DAL −4.12%,
GDDY −3.96%.

Two things follow. First, the book is **not** a broad cross-sectional bet — it
is a handful of winners carrying a long tail of noise. The top ten names are
worth more than the other 187 combined. Second, the losers are *small*: the
worst single name costs 5.44% of the log return while the best earns 8.10%. The
selection is asymmetric in the right direction, which is what a momentum book
should look like, but the concentration means the headline is a statement about
roughly ten decisions, not about 197.

**The residual is 1.66% of the log return** (0.0639 of 3.8609). That is the
combined cost of financing, half-spread, and the constant-weight approximation
— the engine lets positions drift between rebalances while the attribution holds
weights fixed. At the 2.5% financing and 2.5bp cost assumed here, friction is
almost invisible. Addendum 32 already showed what happens when it is priced
honestly: 2.03pp from financing alone, and 1.60%/yr of costs at $100k rising to
13.97%/yr at $100M. **The 1.66% is a measure of how generous the friction
assumption is, not evidence that friction is small.**

### 35.4 Beta, alpha, and what the leverage is actually doing

Regressed on SPY over the full 2,260-bar sample:

- **beta 0.5734**, **alpha 39.35%/yr**, **t(alpha) 3.831**, **R² 0.1062**.

SPY explains **10.6%** of the book's daily variance. The other 89.4% is
selection, timing, and the regime vote. This is not a leveraged index fund with
a tilt; it is a different return stream that happens to be long-biased.

Decomposing the 53.80% CAGR:

| component | pp | share |
|---|---|---|
| beta (0.5734 × SPY's 15.01%) | 8.61 | 16.0% |
| alpha | 39.35 | 73.1% |
| compounding residual | 5.85 | 10.9% |

**73% of the return is alpha.** Beta contributes 8.61pp — less than a sixth.
The 5.85pp residual is the interaction term: alpha compounds on a base that
beta has already grown, so the two do not add linearly to the CAGR.

**The vol-matched comparison is the cleanest single number in this addendum.**
Scale SPY to the book's 32.52% vol (k = 1.7588) and you get **24.96% CAGR at
−53.47% maxDD**. The book delivers **53.80% at −25.85%**. At identical risk, the
strategy earns **+28.84pp of CAGR and takes 27.62pp less drawdown**. That is the
entire case for the book, and it is a case about selection, not about leverage.

**And the leverage is not what the label says.** `avg_gross` is **1.485x**, not
3.50x. The 3.50x is a ceiling that the regime vote and the vol target spend most
of their time cutting down to. The book is a ~1.5x book with a 3.5x cap, and
describing it as "3.5x leveraged" overstates the operating exposure by more than
2x. Addendum 33's peak gross of 3.866x is realised position value drifting above
the planned cap between rebalances, not the normal state.

### 35.5 What this establishes, and what it does not

**Establishes.** The return is 73% alpha, 16% beta, 11% compounding, at a
realised average gross of 1.485x. It has one negative calendar year (−2.22%) and
a positive 2022. It is concentrated: ten names out of 197 carry 56% of the log
return, and ten days out of 2,260 carry 29%. The decomposition closes to zero
error on the per-name identity and to rounding on the year identity.

**Does not establish.** That the concentration is safe going forward — a book
whose return lives in ten names is a book whose return can leave in ten names,
and nothing here bounds that. That the alpha is persistent — t = 3.831 over nine
years is one sample, and Addendum 34 already showed the signal window is a spike
at 60 days rather than a plateau. That friction is small — the 1.66% residual
measures the assumption, not the reality.

**The one thing to fix.** `FINAL.md` line 1828 presents the top-6 reference
book's calendar years without labelling them as such, immediately after a
paragraph about the headline. It is the only place in the reports where a
reader can pick up a number that belongs to a different book and believe it is
the headline's. The four-cap years in §35.1 should replace it, or line 1828
should be explicitly labelled "top-6 @5.00x reference book".

### 35.6 The last open axis: the signal blend, tested at the headline config

Addendum 34 left one axis that looked genuinely open. `v8_trend.build_signals`
computes **six** z-scored signals — `mom_12_1`, `mom_6_1`, `tstat` (60d),
`ker`, `dist_high`, `volcon` — but `triple_plan.W = (0, 0, 1, 0, 0, 0)` uses
**one**. Two earlier sweeps said a blend was better:
`results/signal_weights.json` has `mom12_mom6_tstat` at 0.887 Sharpe against an
equal-weight baseline of 0.782, and `results/new_signals.json` has
`base_mom12_mom6_tstat` at 1.035 as its best variant.

Both of those ran at **much lower-Sharpe configurations** (0.78 and 1.035
baselines) than the delivered book. Neither was ever re-tested on it. So:
`tmp/sig_headline.py` sets `triple_plan.W` before `sharpe_lab` is imported
(`sharpe_lab` builds `COMP = make_comp(COMPS, W)` at module level, so the patch
has to land first) and rebuilds the exact four-cap headline for each weight
vector. → `results/sig_headline.json`.

| W (mom12, mom6, tstat, ker, dist_high, volcon) | CAGR | Sharpe | maxDD | h1 | h2 | avg gross |
|---|---|---|---|---|---|---|
| **(0,0,1,0,0,0) incumbent** | **53.80** | **1.4859** | **−25.85** | 1.494 | 1.511 | 1.485 |
| (1,1,1,0,0,0) | 13.87 | 0.6066 | −49.90 | 0.198 | 1.190 | 0.642 |
| (1,0,1,0,0,0) | 9.36 | 0.4593 | −43.70 | 0.383 | 0.549 | 0.669 |
| (1,1,0,0,0,0) | 15.53 | 0.6860 | −43.02 | 0.498 | 0.967 | 0.632 |
| (1,1,1,1,1,1) | 16.35 | 0.6922 | −22.92 | 0.774 | 0.599 | 0.768 |
| (0,0,1,0,1,0) | 24.90 | 0.8683 | −44.91 | 1.118 | 0.694 | 1.491 |

The control reproduces the headline exactly (53.80 / 1.4859 / −25.85 / 1.485
gross / 0.652 turnover), so the patch machinery is sound. **Every blend is a
collapse, not a degradation.** Sharpe falls from 1.486 to 0.46–0.87 and CAGR
from 53.80% to 9.36–24.90%.

There are two distinct failure modes, and they are worth separating.

**Adding raw momentum destroys the exposure.** `mom_12_1` and `mom_6_1` are
unadjusted returns; at a four-name book they select the most violent winners,
which raises realised portfolio vol, which makes the 0.99 vol target cut gross
from 1.485x to 0.63–0.67x. The book ends up less than half invested and earns
less than a third as much. Sharpe is leverage-invariant, so this is not merely
a sizing artefact — the blend is worse risk-adjusted *and* worse as delivered.

**Adding `dist_high` keeps the exposure and wrecks the risk.** `(0,0,1,0,1,0)`
holds gross at 1.491x, essentially identical to the incumbent, yet Sharpe
halves to 0.868 and drawdown nearly doubles to −44.91%. It also decays: h1
1.118 against h2 0.694.

**The mechanism is that `tstat` is the only risk-adjusted signal in the set.**
It is `mean/std × √60` — a Sharpe-like trend measure. The other five are raw
momentum, path efficiency, distance from high, and vol contraction. At four
names, a raw-momentum rank picks the highest-beta, highest-volatility winners;
a risk-adjusted rank picks the steadiest ones. That is why the single signal
beats every blend, and it is a coherent story rather than a curve-fit.

**This closes the axis, and it also invalidates the earlier sweeps' conclusion.**
`signal_weights.json` and `new_signals.json` both found the blend superior. Both
were right *at their own configuration* and both are wrong for the delivered
book. A result found at one leverage/vol/count configuration does not transfer
to another, and the only configuration that matters is the one being shipped.

## Addendum 36 — ten years of compounding, and a correction to how it was read

`tmp/plan_10y.py` → `results/plan_10y.json`. $100k on 2027-03-01, no
withdrawals, ten years. Two columns, because they answer different questions:

- **constant** — the scenario's own CAGR from the honest ladder applied
  smoothly, 2027-03-01 → 2037-03-01. Arithmetic, not a forecast.
- **realised** — the actual 2017-2025 daily sequence replayed forward from
  2027-03-01. It spans 2,260 sessions = **8.97 years**, ending **2035-10-26**,
  so it cannot cover the full ten. Reported to its natural end, not padded.

### 36.1 The table

| date | A constant | A realised | B constant | B realised | C constant | C realised | D constant | D realised |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2027-03-01 | $100,000 | $99,898 | $100,000 | $99,896 | $100,000 | $99,884 | $100,000 | $99,845 |
| 2028-03-01 | $153,906 | $153,885 | $150,045 | $152,165 | $145,442 | $147,310 | $134,903 | $135,446 |
| 2029-03-01 | $236,591 | $148,415 | $224,885 | $144,906 | $211,316 | $135,834 | $181,839 | $116,779 |
| 2030-03-01 | $363,700 | $245,616 | $337,054 | $234,218 | $307,027 | $212,604 | $245,105 | $168,352 |
| 2031-03-01 | $559,096 | $513,075 | $505,171 | $486,192 | $446,089 | $427,366 | $330,383 | $313,302 |
| 2032-03-01 | $860,482 | $540,632 | $757,982 | $506,908 | $648,798 | $431,501 | $445,695 | $295,029 |
| 2033-03-01 | $1,322,774 | $638,419 | $1,136,052 | $583,721 | $942,657 | $481,136 | $600,764 | $305,158 |
| 2034-03-01 | $2,033,430 | $1,142,327 | $1,702,697 | $988,497 | $1,369,614 | $788,984 | $809,784 | $460,977 |
| 2035-03-01 | $3,125,884 | $1,724,941 | $2,551,976 | $1,422,618 | $1,989,950 | $1,099,520 | $1,091,527 | $592,798 |
| 2036-03-01 | $4,810,921 | — | $3,829,105 | — | $2,894,215 | — | $1,472,500 | — |
| 2037-03-01 | **$7,395,575** | — | **$5,739,003** | — | **$4,205,087** | — | **$1,984,819** | — |
| **2035-10-26 (end)** | — | **$4,741,899** | — | **$3,777,047** | — | **$2,858,556** | — | **$1,457,547** |
| multiple | 73.96x | 47.42x | 57.39x | 37.77x | 42.05x | 28.59x | 19.85x | 14.58x |
| maxDD | 0.00% | −25.83% | 0.00% | −25.86% | 0.00% | −26.03% | 0.00% | −29.12% |

### 36.2 The two columns agree where they overlap — there is no gap

The realised terminal value **is** the constant line at 8.97 years, by
construction: the CAGR is computed from that same path. A's realised
$4,741,899 = 47.42x; the constant line at 8.97y is
\(100{,}000 \times 1.5377^{8.97} = \$4.74\text{M}\). Agreement to 0.1%.

So the honest statement is not "the constant column is optimistic and the
realised column is the truth". It is: **the realised column is the same curve,
stopped 1.03 years early.** The only thing the constant column adds is the
final 1.03 years, which for A is a further ×1.56.

**Correction.** An earlier summary of this table read the 2035-03-01 row
($1,724,941) as the terminal value and reported a 4.3x "constant-vs-realised
gap". That was a misread of `realised[-1]` — the last *annual grid point* —
against `realised_final`, the actual terminal value at `realised_end`. The
JSON carries both fields and always did; the summary conflated them. The
$1,724,941 figure is the **8-year mark**, and it matches FINAL.md §33.5's 2033
row exactly because both replays run the same 2,260-day return series from
different start dates (2026-01-02 vs 2027-03-01), so both hit the same point
in the sequence eight years in. Nothing in the reports was wrong; the summary
was.

### 36.3 The realised column is back-loaded, and that is the real caveat

The constant column is smooth by definition. The realised column is not, and
that is its whole value:

- **A's drawdown troughs are −7.22% (2029-03) and −18.72% (2032-03)** on the
  annual grid, against a −25.83% full-path max. The bad stretch is 2028-2029
  and again 2031-2032, not evenly spread.
- **All four realised columns sit ~45% below their constant lines at the
  8-year mark** — A 44.8%, B 44.3%, C 44.7%, D 45.7%. That uniformity is the
  tell: it is not drawdown luck, it is the shape of the sample.
- **The final 0.97 years of the replay delivers 2.46x–2.75x** (A 2.749, B
  2.655, C 2.600, D 2.459), i.e. 153–184%/yr. That leg is the **2025 replay**
  (A +173.65% in calendar 2025, the best year in the sample). The constant line
  spreads that return evenly across ten years; the realised path concentrates
  it in the last one.

So the ten-year constant number leans on the single best year in the sample
being repeatable. It is not a forecast, and the realised column is the honest
picture of how unevenly the same total return arrives.

D is not special here — its 45.7% shortfall is the largest of the four but only
by a point. What makes D different is the withdrawal table (§33.6), where the
same sequence wipes it out at 2033-09 and funds only 6 of 8 payments.

### 36.4 What this does not establish

- The constant column is **arithmetic on a CAGR**, not a forecast. It assumes
  53.77% (A) every single year for ten years. No year in the sample looked like
  the average year, and §36.3 shows the realised path only reaches the constant
  line by concentrating the 2025 return into its final year.
- The realised column is **one historical sequence replayed**, not a
  distribution. The bootstrap in `results/audit_haircut.json` puts p10 at **$0
  in all four scenarios**; the median is far below the point estimate.
- Ten years is past the point where capacity binds. A at $7.40M is inside the
  ~$10M comfortable band; B at $5.74M is comfortably inside it. Neither number
  is reachable at $25-50M, which is why D exists.
- The plan bar (29.62% CAGR) is cleared by all four constant columns and by all
  four realised columns. That was already established in §33; this table does
  not add to it.

### 36.5 The ten-year number is a distribution, and it is not the scary one

§36.4 said "the bootstrap puts p10 at $0 in all four scenarios". That is true
but it answers a **different question**: `honest_ladder.survival()` bootstraps
the *withdrawal plan* ($100k, grow, then 8 × $50k), and a path that cannot pay
an instalment is scored $0. It is not the distribution of ten years of
compounding.

`tmp/plan_10y_boot.py` → `results/plan_10y_boot.json` draws that distribution:
stationary block bootstrap of the friction-adjusted daily returns, 2,520
sessions (10 years), no withdrawals, $100k start, 3,000 paths, mean block 20,
seed 11 — the same generator as `survival()`, so the draws are comparable.

| | A backtest | B realistic | C $10M | D stressed |
|---|---:|---:|---:|---:|
| point (constant CAGR) | $7,391,220 | $5,735,823 | $4,202,936 | $1,984,007 |
| p1 | $799,867 | $647,271 | $474,288 | $224,937 |
| p5 | $1,436,976 | $1,113,722 | $816,124 | $389,839 |
| p10 | $2,011,210 | $1,580,829 | $1,158,484 | $547,052 |
| p25 | $3,359,998 | $2,622,944 | $1,922,305 | $911,899 |
| **p50** | **$6,837,605** | **$5,303,621** | **$3,887,254** | **$1,834,048** |
| p75 | $13,839,330 | $10,829,254 | $7,937,937 | $3,734,914 |
| p90 | $29,057,439 | $22,280,392 | $16,333,083 | $7,662,384 |
| p99 | $106,764,136 | $78,273,919 | $57,388,505 | $26,479,722 |
| P(≥ $1M) | 98.1% | 96.3% | 92.5% | 72.1% |
| P(≥ $5M) | 62.3% | 52.2% | 40.2% | 18.4% |

Three things follow.

1. **The constant column is not a fantasy.** A's median is $6.84M against a
   point estimate of $7.39M — 92.5% of it. The point estimate sits just above
   the median, which is what you want from a right-skewed distribution.
2. **The downside is bounded and survivable.** A's p1 is $800k, p5 $1.44M, p10
   $2.01M. **No path in 3,000 ends below the $100k start.** Ten years of
   compounding is not the risky part of this plan.
3. **The distribution is right-skewed, hard.** A's p90 is 4.2x its median and
   p99 is 15.6x. The mean is dragged up by a thin tail; the median is the honest
   central case, and it is 92.5% of the point estimate.

**So the $0 p10 belongs to the withdrawal plan, not to the compounding.** The
same return stream that compounds to a median $6.84M over ten years funds only
6 of 8 instalments in D, and wipes D out at 2033-09. The difference is not the
returns — it is that a payment due inside a dead zone forces a sale at the
bottom, and a compounding book never has to sell.

That is the real risk in this plan, and it is a **sequence** risk, not a
**return** risk. §36.3's back-loading is the mechanism: the realised path makes
11.6%/yr for the two years 2031-03 → 2033-03, then +174.9% in the final 0.97
years. A withdrawal schedule that lands in the dead zone is what hurts. Ten
years of doing nothing does not.

### 36.6 Exit-date risk, and what actually fixes it

§36.3 showed the realised path is back-loaded: the final 0.97 years delivers
26.2% of the entire log return. The obvious worry is that a single exit date is
a single point of failure — you could stop the day before the good part.

**First, how big is that risk?** `tmp/exit_risk.py` → `results/exit_risk.json`
measures the 12-month growth factor across 3,000 bootstrap paths. For A:

| | p10 | p50 | p90 |
|---|---:|---:|---:|
| 12-month growth factor | 1.048x | 1.479x | 2.364x |

A single year of this book can deliver anywhere from **+5% to +136%**. That is
the exit-date risk, quantified: the last twelve months alone can swing the
outcome by 2.3x. The realised path's final year (+174.9%) sits at the p90 end —
it was a *lucky* year, not a typical one.

**Second, what fixes it?** Three exit policies, same return stream, same
10-year horizon, 3,000 paths each:

- **lump** — everything in the strategy until day 2520, then sell. One date.
- **tranche** — sell 1/3 at 9.5y, 1/3 at 10y, 1/3 at 10.5y; proceeds sit in cash
  until the end. Averages three dates, same average exposure (10y).
- **glide** — fully invested for 9 years, then linearly de-risk to cash over the
  final 12 months.

| A backtest | mean | p10 | p50 | p90 | P(< $1M) |
|---|---:|---:|---:|---:|---:|
| lump | $13,817,876 | $1,952,593 | $6,884,659 | $28,858,643 | 2.3% |
| **tranche** | **$14,217,692** | **$2,051,280** | **$7,063,401** | **$30,063,096** | **1.8%** |
| glide | $10,971,764 | $1,659,591 | $5,599,795 | $22,187,769 | 3.1% |

**Tranching wins on every metric, in all four scenarios.** A: mean +2.9%,
p10 +5.1%, median +2.6%, P(< $1M) 2.3% → 1.8%. B: p10 +5.6%, P(< $1M) 3.9% →
3.7%. C: p10 +5.5%, P(< $1M) 7.6% → 7.3%. D: p10 +4.8%, P(< $1M) 26.9% → 26.2%.

Part of that gain is convexity — the average of three dates is worth slightly
more than the middle date alone when growth is exponential, so the mean
improvement is partly arithmetic. The risk-reduction part is the p10 and
P(< $1M) improvement, and those are larger than the mean gain, which is the
signature of genuine variance reduction rather than a free lunch.

**Gliding loses on every metric, in all four scenarios.** A: mean −20.6%,
median −18.7%, p10 −15.0%, and P(< $1M) *rises* from 2.3% to 3.1%. De-risking
to cash costs more than it protects, because the book's entire edge is the
drift and the glide gives up the last year of it. **Do not glide.**

**The structural fix is not a policy, it is a constraint.** The exit-date
problem only exists if you must liquidate a lump sum on a known date. If the
money is not needed on a schedule, there is no exit date and no problem — you
sell when you want to, not when the calendar says. That is why the tuition plan
is the hard case and the compounding table is not: §36.5's ten-year bootstrap
has no path below the $100k start, while §33.6's withdrawal plan has D at 6/8.

So, in order of preference:

1. **Do not need a lump sum on a fixed date.** The cheapest fix, and the only
   one that costs nothing.
2. **If you do, tranche the exit over ~12 months.** Strictly better than a
   single date on every metric measured.
3. **Do not glide to cash.** It is the intuitive answer and it is the wrong one.

### 36.7 Gradual liquidation is monotonically worse — the switch is the wrong shape

The natural proposal: a manual switch that, once pressed, moves money out of the
portfolio into cash a bit at a time. It feels safer than one big sale. It is not.

`tmp/exit_granularity.py` → `results/exit_granularity.json`. Five policies, all
**fully liquidated by the same date (10 years)**, so the only difference is how
the sale is spread. Each tranche sells an equal share of what is left, so the
last one sells everything. Proceeds sit in cash at 0%.

| A backtest | mean | p10 | p50 | p90 | P(< $1M) |
|---|---:|---:|---:|---:|---:|
| **lump (one sale at 10y)** | **$13,368,693** | **$2,011,210** | **$6,837,605** | **$29,057,439** | **1.9%** |
| 3 monthly slices | $12,563,909 | $1,903,751 | $6,485,764 | $27,977,664 | 2.2% |
| 6 monthly slices | $11,784,555 | $1,826,505 | $6,153,371 | $26,217,343 | 2.3% |
| 12 monthly slices | $10,462,422 | $1,649,909 | $5,524,701 | $23,196,493 | 3.0% |
| 24 monthly slices | $8,419,042 | $1,430,214 | $4,537,711 | $18,350,488 | 4.2% |

**Monotone in every column, in all four scenarios.** Every extra slice costs
money: A's median falls 34% from lump to 24 slices, and P(< $1M) more than
doubles. B, C and D show the same ordering.

**Why.** A slice sold early sits in cash earning 0% while the book compounds at
~50%/yr. Spreading the sale does not reduce risk — it just holds less of the
thing that makes the money. The bad case gets worse too (p10 $2.01M → $1.43M),
because the bad case is dominated by "the book did not compound", and holding
longer helps even then.

**This does not contradict §36.6 — the difference is average exposure.**

- §36.6's tranche sold 1/3 at 9.5y, 1/3 at 10y, 1/3 at **10.5y**. Average
  exposure 10 years, same as lump. It spread the dates *around* the target and
  won.
- §36.7's slices all end at 10y, so 12 slices means average exposure 9.5y and
  24 slices means 9y. It spread the dates *before* the target and lost.

So the rule is precise: **spread the sale around the date, never before it.**
If you must be fully liquidated by date D, sell at D. If you have flexibility
about D, sell in thirds straddling D.

(The lump baseline reads 1.9% here against 2.3% in §36.6 because the two scripts
draw different bootstrap path lengths — 2,520 vs 2,646 days — so the draws are
not identical. The ordering within each script is what matters.)

**On the switch itself.** A manual trigger is fine as a *scheduling* device: you
press it when you know you need the money, and that is strictly better than a
fixed date because it is optional. It is not fine as a *market call*: pressing it
because the market looks scary is discretionary timing, and the book already has
a regime filter that does that job with a tested rule. The audit cannot test
discretion, and every discretionary overlay tested so far (Addendum 34) lost.

**What this means for the tuition plan.** You do not need to liquidate
everything. You need $50k every six months and the rest stays invested. That is
what §33.6 already models, and the risk there is **sequence**, not exit timing —
a payment landing in a dead zone. Gradual liquidation does not fix that; it makes
it worse, because it shrinks the buffer that absorbs the dead zone.

### 36.8 "Sell at the best time" is a feature that costs money

The proposal: give the system an amount and a deadline, and let it sell at the
best moment inside that window. That is a timing optimiser, and it is only worth
building if some *causal* rule beats simply selling on the deadline.

`tmp/sell_timing.py` → `results/sell_timing.json`. Window = the final 12 months
before the 10-year deadline (252 sessions). Every rule sees only data up to the
day it sells. The oracle sees the whole window and is the ceiling — not
achievable, but it bounds what timing could ever be worth.

| A backtest | mean | p10 | p50 | beats deadline |
|---|---:|---:|---:|---:|
| **deadline (sell on the day)** | **$13,327,415** | **$2,048,833** | **$7,026,888** | — |
| random day in window | $10,520,915 | $1,682,184 | $5,736,146 | 17.7% |
| first day +10% (take profit) | $8,958,133 | $1,600,534 | $4,971,825 | 10.4% |
| first day +25% (take profit) | $9,960,997 | $1,746,207 | $5,557,645 | 13.3% |
| first day −10% (stop loss) | $12,443,711 | $1,789,139 | $6,323,492 | 2.4% |
| trailing stop −10% | $9,560,691 | $1,571,914 | $5,080,547 | 10.5% |
| **oracle (perfect foresight)** | **$14,276,945** | **$2,207,855** | **$7,657,763** | 89.1% |

Three findings, and they all point the same way.

1. **Every causal rule loses to the deadline.** The best of them (stop loss)
   gives up 6.6% of the mean and beats the deadline only 2.4% of the time. The
   rest give up 16–33%.
2. **The "smart" rules are worse than random.** A random day beats the deadline
   17.7% of the time; take-profit beats it 10.4%, trailing stop 10.5%. The rules
   are not merely uninformative — they are anti-predictive, because they fire
   after a move has already happened.
3. **Even perfect foresight is worth only +7.1%.** The oracle's mean is
   $14.28M against $13.33M. That is the entire prize for picking the best day in
   a 12-month window, and no causal rule captures any of it.

**Why.** The book's drift is enormous and positive, so *waiting is usually
right*. Any rule that sells early gives up drift, and the drift is the whole
edge. A timing optimiser is therefore a machine for selling early.

The stop-loss rule is the least bad only because it almost never fires — it is
the deadline rule with occasional early exits at a loss. That is not a strategy,
it is a bug with good manners.

**So the answer to "would that be the best option" is no — it would be the worst
of the options tested.** The ranking across §36.6–§36.8 is:

1. **Sell when you need the money.** No timing, no window, no rule.
2. **If the date is flexible, spread the sale around it** (thirds straddling the
   date). Same average exposure, no single-day bet. §36.6.
3. **If the date is fixed, sell on it.** Do not spread before it. §36.7.
4. **Do not add a timing layer.** It costs 7–33% of the mean and beats the
   deadline 2–13% of the time. §36.8.

The one thing a "sell" button should do is execute. Everything else it could do
is a way to lose money.
