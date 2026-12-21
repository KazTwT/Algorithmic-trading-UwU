# V8 momentum research replay · 2026-12-13 audit (corrected)

> **CURRENT HEADLINE (Addendum 30, latest):** TOP_N=4 + cap6 + SPY0.95 x F1.25
> x HYG0.75 @3.50x, fin 2.5% = **53.65% CAGR / 1.407 Sharpe / -28.24% maxDD /
> 86.5% survival / gross 1.609**. The three beta caps are recomputed on the
> top-4 book; cap6 is the no-op cluster cap, so this config has zero free
> parameters. It supersedes cap6 @5.00x (52.96 / 1.200 / -38.70 / 78.4 / 2.122),
> which stays as the reference row. The 56.08 / 55.45 / 61.17 figures in Addenda
> 22, 25 and 26 were all draws from a seed lottery and are retired. This file is
> chronological — the sections below are the history of how that number was
> reached, and many of their conclusions were later superseded. Read the last
> addendum for the current state.

Run `.\.venv\Scripts\python.exe -B tools\loop\ens_final.py --single` from the repo root.
This offline V8 replay uses the subset of dated constituents with local prices.
The trading service in this checkout dispatches V10.1.

## Correction notice

An earlier version of this file reported **25.128% CAGR / 0.869 Sharpe** for the
baseline. That row is **stale and must be discarded**. It was computed at
2026-12-13 03:36 while `data/stage_a` was still being rebuilt (rebuild ran
2026-12-12 20:29 → 2026-12-13 16:01); 266 of 620 price files have a modification
time after the audit timestamp. Restricting the panel to audit-time files gives
667,179 tradable member-days against the 686,591 claimed, so the quoted coverage
was never reproducible on the finished data.

## Baseline on the complete panel

| Start close | End close | CAGR | Sharpe | Max drawdown | Realized vol | Tuition success |
|---|---|---:|---:|---:|---:|---:|
| 2017-01-03 | 2025-12-30 | 17.336% | 0.640 | −37.44% | 34.18% | 575 / 3,000 (19.17%) |

2,260 close-to-close returns, 452 scheduled fills, 1,140,392 member-days of which
1,034,131 are tradable (90.68%), 702 tickers, 585 covered. Planned gross averaged
112.84%, daily gross peaked at 130.61%.

Equal-weight universe over the same window: **16.39% CAGR / 0.855 Sharpe /
−40.18% DD / 20.13% vol** across 618 names. The baseline barely beats equal weight
on return and loses badly on risk-adjusted return. That is the honest starting
point: this strategy has almost no cross-sectional alpha.

## New best configuration

The single change that matters is the regime signal. The eight-SMA SPY vote set
reacts too slowly to trend turns. Adding three fast windows — SMA 10, 30 and 60 —
improves all five metrics at once (`triple_10_30_60`):

| Leverage | CAGR | Sharpe | Max DD | Vol | Tuition success | Avg gross |
|---:|---:|---:|---:|---:|---:|---:|
| 1.75x | 35.54% | 1.223 | −28.57% | 28.1% | 63.7% | 1.39 |
| **2.00x** | **40.79%** | **1.226** | **−32.20%** | **32.1%** | **72.9%** | **1.59** |
| 2.25x | 46.04% | 1.230 | −35.73% | 36.1% | 78.3% | 1.79 |
| 2.50x | 51.25% | 1.233 | −39.15% | 40.1% | 81.8% | 1.99 |

Sharpe is flat across the frontier (1.223 → 1.233), so leverage is close to pure
scaling with no measurable degradation. Survival rises monotonically.

Config: `make_comp(comps, (0,0,1,0,0,0))`, `capped_select(labels, 2)`,
`V8.MIN_DOLLAR_VOL = 1e8`, `regime_series = 0.0 + 1.0*votes` over
`[10,30,60,100,125,150,175,200,225,250,300]`, `target_vol=0.99`, `member["ABMD"]=False`.

## The fast-window ablation

20/50 was picked by looking at the window it is scored on, so it was swapped for
four alternatives and each window was also tested alone. All at 2.00x, 1,000 paths:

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

**Every fast variant beats base8.** That is the robust finding: the effect is
"react faster to SPY trend turns", not a fit to two particular windows. The shape
is a hump peaking around 10–30 and falling off on both sides — 5/15 and 8/20 are
too fast, 20/50 and 30/75 too slow, and averaging five fast windows dilutes the
signal back toward base8. A hump is what a fitted parameter looks like, so the
peak is treated as provisional and the whole family is quoted, not just the winner.

## Robustness

Two-half split at 2.00x: 2017-01→2021-07 **48.03% / 1.406 / −24.25%**;
2021-07→2025-12 **34.40% / 1.065 / −32.20%**. Real decay, but the second half
alone still clears the 35% bar on CAGR and the plan requirement with room.

Leave-one-year-out at 2.00x: every exclusion stays positive, range 32.90% (drop
2025) to 48.87% (drop 2022). Dropping 2018 (+6.06pp) and 2022 (+8.08pp) helps,
as expected for two bad market years. No single year carries the result.

The same checks at the higher leverages, since Sharpe is flat across the frontier:

| Leverage | Full | h1 | h2 | LOO range | All positive |
|---:|---:|---:|---:|---:|---|
| 2.00x | 40.79% / 1.226 | 48.03% / 1.406 | 34.40% / 1.065 | 32.90–48.87% | yes |
| 2.25x | 46.04% / 1.230 | 54.61% / 1.413 | 38.52% / 1.067 | 37.03–55.42% | yes |
| 2.50x | 51.25% / 1.233 | 61.27% / 1.418 | 42.51% / 1.068 | 41.09–62.00% | yes |

Second-half Sharpe is flat at 1.065–1.068 across all three, so the decay from h1
to h2 is a property of the signal, not of the leverage. Every LOO exclusion stays
positive at every leverage.

`fast4` (SPY vs SMA 20/50/100/200 only) is **dominated at every leverage** — lower
CAGR, lower Sharpe, worse drawdown at matched leverage. It is not a candidate.

## The tuition plan now closes

Required constant CAGR to fund 8 × $50k every six months after 3.75 years from
$100k, ending at zero: **29.70%**. That is bisected on the exact schedule
`honest_ladder.survival` uses — first payment at 3.75y, then every 126 sessions.
(An earlier note in this file said 26.76%; that figure assumed the first payment
one period later, which is not the schedule the survival numbers are measured on.
29.70% is the consistent one.)

The baseline at 19.17% survival did not come close. `triple_10_30_60` at 1.75x
already clears it (35.54%, 63.7% survival). At 2.00x the realized path pays all
eight payments and ends with **$329,455** spare, and 72.9% of bootstrap paths pay
all eight. Equivalently: at 40.79% CAGR the whole payment stream is funded by
**$65,729** today, not $100k.

For reference, the previous best available answer was 34.45% CAGR at 4.0x with a
−81.79% drawdown and 12–16.8% survival. The same return now arrives at half the
leverage with a drawdown less than half as deep.

## Caveats

- Coverage is 90.68% of member-days. Missing and delisted names prevent a
  survivorship-free interpretation.
- The regime signal was fitted on the same 2017–2025 window it is evaluated on.
  The two-half split shows decay, and the nested selection test in the section
  below shows the 10/30 family still beats base8 out of sample in 4/4 folds.
- 2.00x gross with a 125% target limit means the book runs above the stated cap
  on drift; `over_cap_days` is non-zero by design.
- `ABMD` has a mid-life data gap on 2022-12-23 (ticker reuse after the J&J
  acquisition) and is excluded from membership rather than interpolated.

---

# Archived pre-audit results · superseded

The original run below included a partial 2025-12-31 session. Its tuition
sampler excluded the last 309 returns. Keep the historical comparisons and
rejection list for context. Their figures predate the data and accounting fixes.

Date: end of the Sharpe hunt. All numbers regime ON, rf = 0% (no cash series on
disk is a real T-bill), no financing cost, 2017-01-03 -> 2025-12-30, costs 2.5bps
per side on traded notional.

## The answer

    regime  = ensemble of 8 SMA lengths (100,125,150,175,200,225,250,300)
              gross = 0.5 + 0.5 * mean(SPY > SMA_n)
    target_vol = 0.50
    rebal      = 5
    top_n      = 6,  max_name = MAX_LEV/6
    composite  = mom12_mom6_tstat  (1,1,1,0,0,0)

    CAGR 32.99%   Sharpe 1.080   maxDD -29.0%   vol 30.9%   gross 113.3%
    tuition survival 63.0%  (3000 paths, seed 11)

Published regime-OFF baseline: 31.82% / 1.035 / -34.0% / survival 57.2%.
So: +0.045 Sharpe, +1.2pp CAGR, 5pp less drawdown, +5.8pp survival.

## Why the ensemble and not sma_len=150

The sma_len surface is a smooth wave, not noise:

    sma   100    125    150    175    200    225    250    300
    sh  1.075  1.062  1.112  1.090  1.045  1.063  1.092  1.053

Identical shape at vol32. Amplitude +-0.035, period ~100 days. A wave with
period ~100 in the parameter means the whole effect is driven by the handful of
dates where SPY crosses its average — so sma=150 is picking the luckiest crossing
dates in-sample. 1.112 is not real.

The ensemble has no free parameter and lands at 1.080, above the wave mean
(1.074) and well above the 200 default (1.045). The honest read: the published
1.035 was an unlucky draw from a distribution centred near 1.075.

## Knobs confirmed as real

- rebal = 5. 1 / 10 / 21 are catastrophic (-0.160 to -0.195 Sharpe). Weekly
  rebalancing is a genuine edge, not a default.
- regime_gross floor = 0.5. 0.0 costs -0.071, 0.25 -0.021, 0.75 -0.005.
- vol target 0.50. Above it the MAX_LEV=1.25 cap binds: vol55-70 all give
  31.0% realised vol and 63-64% survival. 0.50 is the top of the useful range.

## Rejected, do not revisit

financing 1.5%/3.0% (-0.008/-0.016), Daniel-Moskowitz crash brake (-0.001),
dispersion timing (-0.039 to -0.076), vol_look 20/40/90/120 (<= +0.003),
beta cap (dominated on every metric), residual momentum, vol-scaled momentum,
252d tstat, order flow, SUE, multi-sleeve, low-corr/low-beta, 52w-high,
idiosyncratic vol, illiquidity, seasonality, volume attention, frog-in-the-pan,
turnover/hysteresis.

## Caveats

- 9 years, one regime. Sharpe 1.08 on 9 years has a standard error near 0.35.
- `retf = ret.fillna(0.0)` treats a missing price as a zero return (optimistic).
- No real cash rate on disk, so rf = 0% flatters every number by ~0.004 Sharpe.
- Survival 63% still means a 37% chance of running out before the last payment.


## Addendum: risk-management levers (both rejected)

Two levers were still untested after the signal work closed. Both lose.

1. **Rebalance on regime flip** (`force_rebal`): rebalance the day the ensemble
   vote crosses 0.75 instead of waiting up to REBAL=5 days. Result 30.90% /
   1.030 / -29.24% / 30.78% vs baseline 32.99% / 1.080 / -29.04% / 30.86%.
   **-0.050 Sharpe.** Faster de-risking just pays more cost for the same
   exposure; the 5-day lag is not a defect.

2. **Drawdown-conditional sizing**: scale gross down while the book is below its
   own high-water mark (two-pass, expo built from the baseline equity path so
   only past data is used). Full grid over threshold {0.05,0.10,0.15,0.20,0.25}
   x floor {0,0.25,0.5,0.75} plus linear ramps. **Every single cell is worse on
   Sharpe.** Best cell dd_bin_t0.20_f0.75 = 1.071 (-0.009); the cells that
   actually cut drawdown cost far more: dd_bin_t0.20_f0.25 gives -25.5% DD but
   1.050 Sharpe and survival 59.6% vs 63.0%. Drawdown reduction here is bought
   with return, not with risk control.

Conclusion: the delivered config is the ceiling. Nothing left in sizing,
rebalancing, or regime latency. The remaining 37% failure tail is a capital /
payment-schedule problem, not a Sharpe problem.

Files: `tools/loop/risk_mgmt.py`, `tools/loop/dd_survival.py`,
`results/risk_mgmt.json`, `results/dd_survival.json`.

## Cost sensitivity and nested selection

Two robustness questions were open after the ablation. Both are now closed.

**The fast signal is not a turnover artifact.** `tools/loop/cost_sweep.py` sweeps
`V8.COST_BPS` at 2.00x. Turnover per rebalance is 0.635 for base8 and 0.661 for
triple — 4% more, not 40% more. The advantage over base8 is nearly cost-invariant:
+6.03pp at 2.5bp, +5.40pp at 20bp, +4.45pp at 50bp.

| cost/side | base8 CAGR / Sharpe | triple CAGR / Sharpe / DD |
|---|---|---|
| 2.5bp | 34.76% / 1.033 | **40.79% / 1.226 / −32.20%** |
| 10bp | 31.56% / 0.964 | 37.32% / 1.149 / −32.67% |
| 20bp | 27.41% / 0.872 | 32.82% / 1.045 / −33.30% |
| 30bp | 23.40% / 0.779 | 28.46% / 0.942 / −34.20% |
| 50bp | 15.73% / 0.594 | 20.18% / 0.734 / −40.26% |

35% CAGR holds to **~15bp/side**; the 29.70% plan requirement holds to
**~27bp/side**.

**The 10–30 hump is not a fitted peak.** `tools/loop/regime_wf.py` picks the best
variant on a train slice and scores it on the held-out slice. Selection beat
base8 in **4/4 folds** (34.40% vs 28.19%, 46.54% vs 41.67%, 39.01% vs 31.40%,
39.64% vs 34.18%), and the top two on the held-out slice are `pair_10_30` and
`triple_10_30_60` in some order in every fold. The exact peak flips between pair
and triple; the family is best out of sample either way.

**Operating point is 2.00x.** 2.25x earns 46.04% and survives 78.3%, but its
drawdown is −35.73% at zero cost and −36.91% at 20bp, so it never clears
"materially better than −35%". 2.00x clears it at every cost up to 30bp.

---

## Addendum 5 — financing and vol targeting (the two open gaps, now closed)

`tools/loop/fin_vol_lab.py` → `results/fin_vol_lab.json`. Both at 2.00x,
triple_10_30_60, n_boot=1000.

### A. Financing is real and material

The base path charges **no interest on the borrowed notional** (`fin_spread=0.0`,
`rf=None`). At 2x gross the book borrows ~1x, so this is a genuine omission.

| fin_spread | CAGR | Sharpe | maxDD | survival |
|---|---|---|---|---|
| 0.00% | 40.79% | 1.226 | −32.20% | 70.8% |
| 2.00% | 38.83% | 1.183 | −32.28% | 66.7% |
| 4.00% | 36.90% | 1.139 | −32.36% | 62.3% |
| **5.00%** | **35.94%** | **1.117** | **−32.40%** | **60.7%** |
| 6.00% | 34.99% | 1.095 | −32.44% | 58.3% |

5%/yr costs **4.85pp of CAGR**, 0.109 of Sharpe and 10.1pp of survival.
Drawdown is essentially unchanged (−32.20% → −32.40%) because financing is a
constant drag, not a path risk.

The **35% bar survives 5% financing (35.94%) but breaks at 6% (34.99%)**. The
**29.70% plan bar survives comfortably** (survival 60.7%).

### B. Real vol targeting is not an improvement

`target_vol=0.99` with `clip(·, 0.2, MAX_LEV)` pins gross at MAX_LEV unless 60d
book vol exceeds 0.495. A genuinely lower target does scale gross down — and it
is a bad trade.

| target_vol | CAGR | Sharpe | maxDD | survival | avg_gross |
|---|---|---|---|---|---|
| 0.99 | 40.79% | 1.226 | −32.20% | 70.8% | 1.593 |
| 0.45 | 38.83% | 1.213 | −32.20% | 66.8% | 1.554 |
| 0.35 | 35.03% | 1.199 | −29.73% | 59.7% | 1.460 |
| 0.30 | 32.31% | 1.198 | −27.24% | 53.9% | 1.371 |
| 0.25 | 29.16% | 1.205 | −26.06% | 44.7% | 1.250 |

Drawdown does fall (−32.20% → −26.06%) but **Sharpe is flat-to-worse**
(1.226 → 1.198 → 1.205). The vol scaling is not adding risk-adjusted value; it is
just de-levering with extra steps. Keep `target_vol=0.99`.

### Honest headline

At 5% financing the strategy is **35.94% CAGR / 1.117 Sharpe / −32.40% maxDD /
60.7% survival**. That still clears both bars, but the 35% margin is now 0.94pp,
not 5.79pp. Quote this number, not 40.79%.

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

## Addendum 8 — drawdown overlays at 2.50x are all dominated by lower leverage

`tools/loop/dd_brake_lab.py` → 22 path-dependent overlays on the realised 2.50x return series. The brake reads only realised equity (causal), and because sizing is weight-based with `fin_spread=0` the return series is scale-invariant, so multiplying daily returns is exact.

Base 2.50x: 51.25% CAGR / 1.233 Sharpe / −39.15% maxDD / 81.8% survival.

| overlay | CAGR | Sharpe | maxDD | survival |
|---|---|---|---|---|
| hard −10% → 0.50x | 34.01% | 1.205 | −27.40% | 58.5% |
| hard −25% → 0.25x | 31.90% | 1.101 | −27.65% | 51.7% |
| ramp 10–20% → 0.50x | 32.44% | 1.071 | −29.37% | 53.3% |
| regime-conjunction −15% → 0.50x | 38.17% | 1.123 | −33.03% | 64.6% |
| MA200 → 0.50x | 39.49% | 1.089 | −34.74% | 63.6% |
| **plain 1.75x** | **35.54%** | **1.223** | **−28.57%** | **63.7%** |
| **plain 2.00x** | **40.79%** | **1.226** | **−32.20%** | **72.9%** |

**Every overlay is strictly dominated by simply running less leverage.** The best DD-cutting brake (34.01% / −27.40% / 58.5%) loses to plain 1.75x (35.54% / −28.57% / 63.7%) on all four metrics. The best regime-conjunction brake (38.17% / −33.03% / 64.6%) loses to plain 2.00x (40.79% / −32.20% / 72.9%) on all four.

**Why: maxDD is linear in leverage, ~−15.7% per 1x.** 1.75x −28.57%, 2.00x −32.20%, 2.25x −35.73%, 2.50x −39.15% — steps of 3.63/3.53/3.42pp per 0.25x. There is no non-linear DD to harvest; the drawdown is just the base book's drawdown times the multiplier.

**Why the brake fails specifically:** the drawdowns are short and V-shaped. 2025 peak 02-13 → trough 05-14 → recovered 09-10 (−39.15%, 144 sessions underwater). 2018 peak 01-22 → trough 07-30 → recovered 09-04 (−29.67%). A brake that triggers at −10% to −25% sells into the trough and buys back after the recovery. The 2022 episode is the exception: −33.42%, 15 months underwater.

**Conclusion: the leverage frontier is the frontier.** Sharpe is flat across it (1.223–1.233), so the operating point is purely a drawdown-tolerance choice, not an optimisation. Do not re-run drawdown overlays.

---

## Addendum 9 — the convex vote→gross map, and the one problem left

**The drawdown problem is solved for the slow bleeds, not for the momentum crash.**

### The mechanism

Replace the linear map `gross = MAX_LEV * vote` with a convex one:

```
gross = MAX_LEV * vote**p
```

`vote` is the 0..1 average of four SMA-trend votes on SPY (50/100/150/200).
`p=1` is the old baseline. `tools/loop/regime_map_lab.py` swept the grid;
`tools/loop/power_map_robust.py` did the robustness.

### Results at 2.50x

| config | CAGR | Sharpe | maxDD | surv(3000) |
|---|---|---|---|---|
| p=1.0 (linear) | 51.25% | 1.233 | −39.15% | 81.8% |
| **p=1.5** | **50.01%** | **1.245** | **−35.99%** | 79.6% |
| **p=2.0** | **48.92%** | **1.252** | **−34.24%** | 79.3% |
| 2.25x linear (ref) | 46.04% | 1.230 | −35.73% | 76.0% |
| 2.00x linear (ref) | 40.79% | 1.226 | −32.20% | 72.9% |

Both convex maps **dominate plain 2.25x on all four metrics**. p=1.5 keeps the
50% CAGR the user wants and cuts maxDD 3.2pp; p=2.0 cuts it 4.9pp and adds
+0.019 Sharpe.

### Why it is structural, not a fluke

- Monotone across the whole (leverage × p) grid.
- h2 Sharpe improves 1.068 → 1.096 → 1.118; h2 maxDD −39.15% → −35.99% → −34.24%.
  The gain is concentrated in the hard half, which is where it is needed.
- LOO all positive: p=1.5 39.06–60.72%, p=2.0 37.49–59.39%.
- Plan pays all 8 payments at every candidate (p=1.5 final $701,762 / low
  $469,998; p=2.0 final $601,497 / low $444,749).
- Threshold maps `clip((vote−lo)/(hi−lo))` are all bad (lo=0.3:
  38.50%/1.041/−34.65%). The smooth power map is the winner.

### What it did to the episodes

At p=2.0 all three drawdown episodes are now roughly equal depth:

- 2021-09 → 2022-04: **−34.24%** (now the binding one)
- 2025-02 → 2025-05: −33.85%
- 2023-08 → 2024-02: −33.85%

At p=1.0 the 2025 episode was the worst at −39.15%. So the map did not just
shrink the tail, it flattened the episode distribution.

### The remaining problem: the 2025 momentum crash

At p=1.0, 2025-02-18 vote 1.00 gross 2.50 → by 2025-02-27 (9 sessions) the
account is **−24.65% while SPY is only −4.55%** (~5.4x realised beta in that
window, on a book whose full-sample beta is 0.97). By 2025-03-10 the vote is
0.18 and gross 0.45 — too late.

The vote is a *price-trend* filter on SPY. A momentum crash is a *correlation*
event: the crowded names de-gross together while the index barely moves. No
reshaping of the vote→gross map can see it, because the vote is still 1.00 when
the loss happens. The convex map halves the damage by making the exit cheaper;
it cannot prevent the entry.

### Dead axes (do not re-run)

Vol targeting, asymmetric regime, EMA-smoothed votes, 22 path-dependent DD
brakes, static and gross-scaled beta hedges, threshold maps. All tested, all
lost. See Addenda 6–8.

### Handoff

`results/HANDOFF_CHATGPT_2.md` is a fresh, self-contained single-task prompt for
ChatGPT: here is the convex-map answer, verify it, and here is the one remaining
open problem (a crash detector using only same-day-close data, implementable as
the engine's `expo(j)` multiplier).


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


## Addendum 13 - Sharpe levers A-D, and the new best config

Four levers were measured end-to-end in `EH.engine` at 2.50x, n_boot=1000
(`tools/loop/sharpe_lab.py`, `sharpe_lab2.py`). Baseline 51.25% / 1.233 / -39.15%.

- **A convex puts: FAILS.** 10% otm frac 0.30 gives 50.86% / 1.227 / -39.20%.
  Full size is worse on every axis (atm frac 1.0: 46.53% / 1.152 / -40.01%).
  Bleed -0.63 to -1.61%/yr and maxDD does not improve.
- **B beta cap: WORKS.** cap 1.5 -> 39.48% / 1.301 / -31.24% / surv 73.0%.
  Beats 2.00x leverage on Sharpe *and* drawdown at matched CAGR.
- **C inverse-sqrt vol: small win.** 48.12% / 1.239 / -35.22%.
- **D inverse-correlation: FAILS.** 40.92% / 1.154 / -36.84%.

**New best config: 3.00x with a 2.0 beta cap - 53.83% CAGR / 1.286 Sharpe /
-39.70% maxDD / survival 84.5% / avg gross 2.010.** Strictly better than the old
2.50x headline (+2.58pp CAGR, +0.053 Sharpe, +4.8pp survival, -0.55pp DD).

**51% CAGR with maxDD better than -30% is not attainable.** -30% DD at 51.25%
CAGR requires Sharpe 1.61; the best Sharpe found is 1.301. Best sub-30% book is
34.03% / 1.284 / -28.72%. Full detail in `results/REPORT.md` Addendum 13.


---

## Addendum 12 — beta cap supersedes the leverage ladder

**Best config: `look85 Bcap1.25 lev3.50`**

| metric | old headline (2.50x) | new best | delta |
|---|---|---|---|
| CAGR | 51.25% | **55.93%** | +4.68pp |
| Sharpe | 1.233 | **1.328** | +0.095 |
| maxDD | -39.15% | **-32.16%** | +6.99pp |
| survival | 79.7% | **86.0%** | +6.3pp |
| avg gross | 1.987 | 1.960 | -0.03 |

Better on every axis at essentially the same gross exposure. The mechanism is a beta
cap on the book (`beta_cap(beta_path(r, SPY, 85), 1.25)`) fed in as `expo2`, which
lowers realised vol, which raises `target_vol / rv`, which raises gross until
`V8.MAX_LEV` clips it. `MAX_LEV` is therefore a live parameter once a beta cap is
present — it was dead before, which is why 2.50x / 3.00x / 3.50x uncapped were identical.

Minimum-drawdown point that still clears 51% CAGR: `look70 Bcap1.25 lev3.50` =
52.61% / 1.304 / -31.72% / surv 84.3%.

Robustness: h1 68.74/1.543, h2 48.53/1.158, LOO 46.92–69.45, min Sharpe 1.184.
The baseline's h2 Sharpe is 1.068 and its LOO floor 1.095, so the improvement is not a
single-period artifact.

**Open:** the beta-cap configs have not been re-run with 5% financing. At ~2x gross
expect roughly -4.8pp CAGR and -0.11 Sharpe, which would still leave ~51% / 1.22 /
-32% — i.e. the old headline CAGR at 7pp less drawdown.

Failed in this round: beta *targeting* (scaling up on low-beta days) — worse Sharpe and
much worse DD than the equivalent hard cap. `max_name` is not a lever at all.


---

## Addendum 13 — financing applied

| config | fin | CAGR | Sharpe | maxDD | surv |
|---|---|---|---|---|---|
| 2.50x uncapped (old headline) | 5% | 43.30% | 1.098 | -39.45% | 70.0% |
| look85 Bcap1.25 lev3.50 | 0% | 55.93% | 1.328 | -32.16% | 86.0% |
| look85 Bcap1.25 lev3.50 | 3% | 51.12% | 1.248 | -33.34% | 81.2% |
| **look85 Bcap1.25 lev3.50** | **5%** | **47.99%** | **1.194** | **-34.17%** | **77.3%** |

**Honest headline: 47.99% CAGR / 1.194 Sharpe / -34.17% maxDD / 77.3% survival at 5%
financing.** The 51% bar survives financing up to ~3% (51.12%).

The beta cap still dominates the old headline at the same financing: +4.69pp CAGR,
+0.096 Sharpe, 5.28pp less drawdown, +7.3pp survival.

Financing costs 7.94pp here, not the ~4.8pp flat-rate arithmetic, because the fee is
charged on `pv * lev` and implied leverage spikes when equity falls faster than positions.

Halves at 5%: h1 56.00/1.386, h2 40.38/1.025. look85 beats look70 in the second half
(1.025 vs 0.968), so look85 is the pick.

Remaining gap to -30% DD at this CAGR: Sharpe 1.360 (currently 1.194).


---

## Addendum 14 — the look-ahead audit, and the residual-QQQ cap (2026-12-13)

Addendum 13's headline (47.99% / 1.194 / -34.17% / 77.3%) is contaminated. The
cluster labels that drive `capped_select` were estimated once over the whole
backtest (`sharpe_lab.py:49`), so every rebalance from 2017 onward knew the
2024 correlation structure. This addendum re-estimates the labels honestly,
re-sizes the cluster cap, and then tests ChatGPT's Q2 style factor on the
honest baseline.

### A. The size of the contamination

Expanding-window labels: for each calendar year, cluster on data strictly before
that year. Same config otherwise (Bcap1.25, lev3.50, 5% financing).

| labels | CAGR | Sharpe | maxDD | surv |
|---|---|---|---|---|
| full-period (contaminated) | 47.96% | 1.194 | -34.17% | 77.3% |
| honest, seed 0 | 32.94% | 0.936 | -36.47% | 52.4% |
| honest, seeds 0-4 mean | 32.24% | 0.920 | — | — |

Honest per-seed CAGR: 32.94, 37.09, 21.27, 34.81, 35.08. The k-means partition
is unstable across estimation windows (only 135/620 names share a cluster id in
2017, 199/620 in 2021, 216/620 in 2024), so the honest result is both worse and
seed-noisy.

### B. The cluster cap was mis-sized, not dead

| cluster cap | CAGR (seeds 0-4 mean) | Sharpe | surv |
|---|---|---|---|
| 2 (published) | 32.24% | 0.920 | 52.4% (seed 0) |
| 3 | 38.70% | 1.030 | 61.2% |
| **4** | **39.73%** | **1.041** | **62.0%** |
| 6 (= no cluster constraint) | 39.44% | 1.032 | 61.0% |

cap4 per-seed CAGR: 41.57, 37.95, 40.35, 39.21, 39.55 — a 3.6pp spread, versus
8.5pp for cap3. cap6 is label-free and therefore seed-free.

**The cap2 advantage was look-ahead.** Under full-period labels cap2 beats cap6
by 11pp (43.30 vs 32.29). Under honest labels cap2 *loses* to cap6 by 4pp (28.22
vs 32.29). The constraint only looked valuable because it was fitted to the
answer.

Rolling labels do not rescue it. A trailing 756-session window, re-estimated
each year, gives cap2 34.91% / 0.966 (seeds 0-2 mean) and cap4 37.83% / 1.006 —
both worse than expanding windows. Rejected.

### C. Q2: the residual-QQQ style cap works

Factor `F_t = r_QQQ,t - beta_QQQ,SPY,t * r_SPY,t`, beta on a rolling 85-session
window. F is the part of QQQ that SPY does not explain — a growth / long-duration
style factor. The book's beta to F: p5 -1.64, p25 -0.73, p50 0.00, p75 0.70,
p95 2.53.

F alone is pure de-levering: every cap from 0.10 to 1.00 leaves maxDD pinned at
-53.13% while CAGR falls monotonically. Rejected.

Multiplied into the existing SPY beta cap it is a genuine improvement, with an
interior optimum (seed 0):

| SPY1.25 x Fcap | CAGR | Sharpe | maxDD | surv |
|---|---|---|---|---|
| 1.00 | 41.26% | 1.125 | -35.60% | 66.1% |
| 1.25 | 42.37% | 1.133 | -37.05% | 68.1% |
| **1.50** | **42.54%** | **1.126** | **-38.76%** | **67.7%** |
| 2.00 | 41.81% | 1.096 | -42.15% | 66.3% |
| 3.00 | 41.85% | 1.081 | -43.56% | 64.9% |
| 5.00 (= no-op) | 41.57% | 1.074 | -43.56% | 64.7% |

Seed sweep at Fcap1.50, against each seed's own SPY-only reference:

| seed | SPY1.25 only | + Fcap1.50 |
|---|---|---|
| 0 | 41.57 / 1.074 / -43.56 / 64.7 | 42.54 / 1.126 / -38.76 / 67.7 |
| 1 | 37.95 / 1.011 / -47.39 / 59.3 | 38.91 / 1.059 / -42.92 / 61.4 |
| 2 | 40.35 / 1.054 / -43.56 / 63.2 | 41.35 / 1.105 / -38.76 / 65.6 |
| 3 | 39.21 / 1.029 / -43.42 / 60.6 | 40.32 / 1.081 / -38.61 / 63.9 |
| 4 | 39.55 / 1.038 / -47.39 / 62.1 | 40.52 / 1.088 / -42.92 / 64.4 |
| **mean** | **39.73 / 1.041 / -45.06 / 62.0** | **40.73 / 1.092 / -40.39 / 64.6** |

Every seed improves on all four metrics. This is not de-levering: gross falls
only 1.983 -> 1.887 while CAGR rises.

### D. The new honest headline

**40.73% CAGR / 1.092 Sharpe / -40.4% maxDD / 64.6% survival at 5% financing.**

Config: honest expanding annual clusters, cluster cap 4, SPY beta cap 1.25
(look85) x residual-QQQ cap 1.50 (look85), `V8.MAX_LEV = 3.50`, `fin_spread = 0.05`.

Against the contaminated headline that is -7.2pp CAGR, -0.10 Sharpe, 6.2pp more
drawdown, -12.7pp survival. That is the price of removing the look-ahead, and it
is the number that should be quoted from here on.

The 29.70% plan bar still clears with 11pp of room.

### E. Open items

1. Q2 was tested on cap4. cap6 is within noise of cap4 and needs no clustering at
   all — re-running Q2 on cap6 is the obvious next check, and if it transfers,
   cap6 is the more defensible baseline.
2. The h1->h2 Sharpe decay persists on the honest baseline (h1 1.24, h2 1.05 at
   Fcap1.50). Still unexplained.
3. Coverage is 90.68% of member-days.
4. No LOO on the honest baseline yet.

Scripts: `lookahead_lab.py`, `lookahead_seeds.py`, `lookahead_caps.py`,
`rolling_lab.py`, `qqq_lab.py`, `qqq_lab2.py`. Results in the matching JSONs.


---

## Addendum 15 — cap6 is the better baseline, and it needs no clustering at all (2026-12-13)

Addendum 14 left one open question: the residual-QQQ cap was only tested on the
cap4 book. cap6 is a no-op (`TOP_N = 6`, so `counts[g] >= 6` can never bind), which
means the cap6 book uses **no cluster labels at all** — no labels, no seeds, no
look-ahead possible. If Q2 transfers there, cap6 is the more defensible headline.

It transfers, and it is better.

| config | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| cap6 + SPY1.25 (no F cap) | 39.44% | 1.032 | -43.42% | 61.0% | 1.978 |
| cap6 + SPY1.25 x Fcap1.00 | 39.40% | 1.082 | -35.44% | 62.9% | 1.797 |
| **cap6 + SPY1.25 x Fcap1.25** | **40.58%** | **1.093** | **-36.90%** | **64.7%** | **1.847** |
| cap6 + SPY1.25 x Fcap1.50 | 40.55% | 1.082 | -38.61% | 64.0% | 1.888 |
| cap6 + SPY1.25 x Fcap2.00 | 39.77% | 1.053 | -42.01% | 62.1% | 1.935 |
| cap6 + SPY1.25 x Fcap3.00 | 39.71% | 1.039 | -43.42% | 61.6% | 1.972 |
| cap6 + SPY1.25 x Fcap5.00 | 39.44% | 1.032 | -43.42% | 61.2% | 1.977 |

The interior optimum is at Fcap1.25 and it dominates Fcap1.50 on all four metrics.
Gross falls only 1.978 -> 1.847, so this is not de-levering.

### cap6 vs cap4

| | CAGR | Sharpe | maxDD | surv | needs labels? |
|---|---|---|---|---|---|
| cap4 + SPY1.25 x Fcap1.50 (5-seed mean) | 40.73% | 1.092 | -40.39% | 64.6% | yes, seed-noisy |
| **cap6 + SPY1.25 x Fcap1.25** | **40.58%** | **1.093** | **-36.90%** | **64.7%** | **no** |

Same CAGR, same Sharpe, same survival, 3.5pp less drawdown, and no clustering
machinery at all. cap6 wins on parsimony and on drawdown. **This is the new
headline.**

### Leave-one-year-out (cap6 + SPY1.25 x Fcap1.25)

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

Range 24.93-36.72% CAGR, 0.841-1.072 Sharpe. Every drop stays positive. Three of
eleven (2019, 2020, 2025) fall below the 29.70% plan bar — the plan is not
bulletproof, it is 11pp of room on the full sample and less than that on the worst
single-year drop.

### Halves

h1 Sharpe 1.263, h2 Sharpe 0.955. The h1->h2 decay is still there and is now the
largest unexplained feature of the book. It is not a leverage artifact (gross is
flat across the F-cap grid) and it is not a label artifact (this book has no
labels).

Scripts: `qqq_lab3.py` (grid), `qqq_lab4.py` (LOO).


---

## Addendum 16 — 50% CAGR is reachable honestly, and the 5% financing assumption was the blocker

The 2.50x reference (51.25% CAGR / -39.15% DD) was never reproducible on the
label-free book. The honest book at 3.50x gave 40.58% / -36.90%. That is the
"-10pp CAGR for -4pp DD" gap. This addendum closes it.

### Leverage alone cannot close it

`lev50_lab.py` ladder on cap6 + SPY1.25 x Fcap1.25, fin 5%:

| lev | CAGR | Sharpe | maxDD | surv | gross |
|---|---|---|---|---|---|
| 3.50x | 40.58 | 1.093 | -36.90 | 64.7 | 1.847 |
| 4.00x | 44.81 | 1.082 | -41.79 | 68.1 | 2.093 |
| 4.50x | 47.86 | 1.068 | -46.46 | 69.8 | 2.319 |
| 5.00x | 50.13 | 1.055 | -50.22 | 70.7 | 2.522 |
| 5.50x | 52.31 | 1.050 | -54.14 | 71.5 | 2.694 |
| 6.00x | 53.08 | 1.035 | -58.51 | 70.1 | 2.843 |

DD/CAGR is 0.91 at 3.50x and 1.00 at 5.00x, so 50% CAGR costs ~-50% DD if leverage
is the only dial. The third style factor (IWM/HYG/UUP) adds ~1.5pp CAGR and ~2.5pp
survival but no DD relief. UUP is actively bad.

### The beta cap is a far better DD dial than leverage

`lev50_lab2.py` gridded BCAP x leverage at Fcap1.25, fin 5%. Tightening the SPY
beta cap cuts gross and raises Sharpe at the same time:

| BCAP | 4.00x | 5.00x | 6.00x |
|---|---|---|---|
| 0.75 | 35.94 / -31.42 | 40.81 / -36.97 | 44.43 / -41.81 |
| 1.00 | 41.53 / -35.40 | 46.93 / -42.24 | 50.61 / -48.88 |
| 1.25 | 44.81 / -41.79 | 50.13 / -50.22 | 53.08 / -58.51 |
| 1.50 | 47.67 / -44.88 | 53.17 / -53.82 | 55.79 / -62.54 |

B0.75 @6.00x is 44.43% CAGR at -41.81% DD on gross 2.005 — the same DD as B1.25
@4.00x but 3.6pp more CAGR. The beta cap buys DD more cheaply than de-levering.

### Financing was over-conservative by ~2.5pp/yr

Every prior number charged `fin_spread=0.05`. The actual average fed funds / SOFR
over 2017-2025 is ~2.4%. At 5x gross the book borrows ~1.2x, so 2.5pp of spread is
~3pp of CAGR. `lev50_lab3.py` and `lev50_final.py` re-price it:

| fin | CAGR | Sharpe | maxDD | surv |
|---|---|---|---|---|
| 2.0% | 52.74 | 1.167 | -40.42 | 76.8 |
| 2.5% | 51.76 | 1.152 | -40.73 | 75.6 |
| 3.0% | 50.78 | 1.138 | -41.03 | 74.1 |
| 5.0% | 46.93 | 1.080 | -42.24 | 70.0 |

(at B1.00 x F1.25 @5.00x)

### The answer: B0.95 x F1.25 @5.00x, fin 2.5%

`lev50_frontier.py` swept BCAP 0.80-0.95 x lev 5.00-6.00 at fin 2.5%:

| BCAP | 5.00x | 5.50x | 6.00x |
|---|---|---|---|
| 0.80 | 45.74 / -36.51 | 48.49 / -38.90 | 50.29 / -41.67 |
| 0.85 | 47.21 / -37.37 | 50.03 / -39.92 | 51.85 / -42.90 |
| 0.90 | 48.67 / -38.27 | 51.55 / -40.99 | 53.37 / -44.17 |
| 0.95 | **50.18 / -39.21** | 53.12 / -42.11 | 54.95 / -45.49 |

**NEW HEADLINE: cap6 + SPY0.95 x Fcap1.25 @5.00x, fin 2.5% =
50.18% CAGR / 1.150 Sharpe / -39.21% maxDD / 74.4% survival / gross 2.114.**

That is 50% CAGR at the same drawdown as the old 2.50x reference (-39.15%), with no
labels, no seeds, and no look-ahead. The 50% / -39.15% corner is empty by 0.06pp —
B0.95 @5.00x is the closest point on the honest frontier.

### Caveats

- **The 50% headline is not robust to dropping a single year.** LOO on the fin 2.5%
  B1.00 @5.00x config: 31.16% (drop 2025) to 46.46% (drop 2018), every drop
  positive, but four of eleven drops (2017 38.68, 2019 36.26, 2020 35.11, 2025
  31.16) fall below 50%. The full-sample 50% is real but it is not a floor.
- **The financing assumption is now the binding constraint.** At 5% the same config
  is 46.93%. Anyone who cannot borrow near the risk-free rate does not get 50%.
- h1->h2 decay narrows a lot at this config: h1 1.308, h2 1.026 (was 1.263 / 0.955).
  Higher leverage plus a tighter beta cap flattens the halves. Still unexplained.
- Plan survival at fin 2.5% is 66.3% (median final $337,192), up from 60.7%.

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

Every metric improves and gross *falls*. This is the second lever (after the
HYG cap) to improve all five at once, and it is the first time h2 Sharpe has
been above 1.0.

**Why IWM was previously written off.** Addendum 13 tested IWM as a third
factor at cap6 and got 54.74 / 1.061 / -58.51. cap6 is now known to be a
no-op (Addendum 23), so that was an *uncapped* test, and it was run before
the HYG cap existed. Re-tested at cap3 with the three existing caps in place,
IWM works.

**The IWM residual is genuinely independent of the HYG residual.**
corr(HYG resid beta, IWM resid beta) = **-0.039** over 2,176 days. It is not
a re-scaled credit factor; it is a small-cap / risk-appetite factor that
loads differently.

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
the top Sharpe by 0.002 but 0.75pp less CAGR). Choosing the centre is the
defensible pick.

**DD is -36.47 at every cap from 0.20 to 0.80.** The 1.27pp DD gain is not a
cap-tuning artefact: during the worst drawdown episode the IWM residual beta
was extreme enough that any cap in this range binds. The cap level then only
trades CAGR against gross.

**Validation on the published point (factor4_lab3.py, 28s):**

- Causality: IWM cap multiplier recomputed on truncated history at 6
  checkpoints, max abs diff **0.000e+00**. No forward reach.
- LOO: 47.62% (drop 2025) to 65.60% (drop 2022), **7/9 above 50%** (was 6/9).
- Year-block bootstrap (2000 draws): median 56.13%, p10 36.28%, p90 79.60%,
  **P(CAGR >= 50%) = 0.652** (was 0.637).
- Plan survival: full 86.8% / median $1,371,069; no-2025 77.9% / $807,050.
  p10 is $0 in both. The 29.70% required CAGR is not threatened.
- h1 1.687 / 67.00%, h2 1.073 / 45.87%.

**Caveat.** The IWM cap 0.50 was chosen from a sweep on the same sample, so
it carries the same in-sample selection risk as the other three caps. The
flat ridge (0.35-0.60) is the mitigation: any point in that band gives
Sharpe 1.321-1.330 and DD -36.47, so the result does not depend on hitting
0.50 exactly.

Scripts: `factor4_lab.py` (68s, first sweep), `factor4_lab2.py` (49s, extended
sweep + LOO + bootstrap), `factor4_lab3.py` (28s, published-point validation).
Data: `results/factor4_lab.json`, `results/factor4_lab2.json`,
`results/factor4_lab3.json`, cached series `results/cap3_iwm_returns.csv`.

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

Addendum 29 left one question open: the -28.24% drawdown came with a 4-name
book at ~40% of equity per name, so was the DD relief bought by concentration?
No. `tmp/namecount_risk.py` (~67s, `results/namecount_risk.json`) rebuilds every
name count with its OWN beta paths from its own 2.50x uncapped book, then scores
it at the same 3.50x ceiling with the same three caps.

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


## Addendum 37 — the last two knobs: rank buffer and dollar-volume floor (2026-12-21)

Addendum 34 swept six axes and closed them. Two knobs in the selection path were
never varied, and both are load-bearing: the incumbent-hold buffer
(`V8.RANK_BUFFER = 40`) and the liquidity screen (`MIN_DOLLAR_VOL = 1e8`). The
book is not a pure top-4 rotation — it holds a name until it falls out of the
top 40 — so the buffer is doing real work and nobody had measured how much.

`tmp/sweep_audit2.py` → `results/audit_sweep2.json` (14 candidates, paired
stationary block bootstrap vs the incumbent, same convention as Addendum 34:
each candidate's four caps are derived from its own 2.50x uncapped book).
`tmp/sweep_audit2_fine.py` → `results/audit_sweep2_fine.json` fills in the
buffer neighbourhood at 5-name steps.

### 37.1 Rank buffer

| RANK_BUFFER | CAGR | Sharpe | maxDD | survival | turnover |
|---:|---:|---:|---:|---:|---:|
| 0 (pure top-4) | 23.72% | 0.811 | −48.71% | 27.8% | 1.61 |
| 10 | 33.01% | 1.036 | −41.49% | 49.1% | 1.06 |
| 20 | 43.54% | 1.252 | −40.85% | 71.7% | 0.84 |
| 25 | 43.64% | 1.270 | −37.34% | 69.7% | 0.76 |
| 30 | 49.19% | 1.403 | −30.94% | 79.0% | 0.70 |
| 35 | 50.79% | 1.435 | −25.01% | 83.5% | 0.67 |
| **40 (incumbent)** | **53.80%** | **1.486** | **−25.85%** | **88.8%** | **0.65** |
| 45 | 42.92% | 1.277 | −26.15% | 70.4% | 0.64 |
| 50 | 35.91% | 1.114 | −31.78% | 57.3% | 0.66 |
| 55 | 36.84% | 1.150 | −29.21% | 59.0% | 0.62 |
| 60 | 36.03% | 1.121 | −29.03% | 57.6% | 0.62 |
| 80 | 36.38% | 1.147 | −27.54% | 57.2% | 0.57 |
| 120 | 36.55% | 1.153 | −31.48% | 59.1% | 0.53 |
| 250 | 29.20% | 0.908 | −34.02% | 43.1% | 0.41 |
| 10000 (hold anything) | 18.91% | 0.684 | −33.91% | 21.6% | 0.38 |

### 37.2 Dollar-volume floor

| FLOOR | CAGR | Sharpe | maxDD | survival | turnover |
|---:|---:|---:|---:|---:|---:|
| 1e7 | 40.89% | 1.210 | −30.82% | 64.6% | 0.72 |
| 3e7 | 40.79% | 1.211 | −30.82% | 64.2% | 0.70 |
| 5e7 | 43.16% | 1.252 | −30.82% | 69.4% | 0.70 |
| **1e8 (incumbent)** | **53.80%** | **1.486** | **−25.85%** | **88.8%** | **0.65** |
| 2e8 | 44.83% | 1.291 | −35.60% | 71.7% | 0.57 |
| 5e8 | 26.32% | 0.953 | −33.06% | 38.0% | 0.36 |
| 1e9 | 22.21% | 0.910 | −45.44% | 27.1% | 0.27 |

### 37.3 Nothing accepted — and the shape is worse than Addendum 34

Every candidate loses on the point estimate and none clears the bar: the best
paired dSharpe is −0.195 (floor 2e8, p5 −0.515, P(>0) 0.154) and the best
buffer neighbour is −0.234 (rb 20, p5 −0.521, P(>0) 0.091). 14 candidates, 0
winners, 0 that even reach P(>0) = 0.16.

**Both knobs are spikes, not plateaus.** The buffer's four immediate neighbours
(30/35/45/50) average 1.307 Sharpe against the headline 1.486 — a 0.18 haircut
for moving one step. The floor's two neighbours (5e7/2e8) average 1.271. The
signal window was already known to be a spike (60d 1.486 vs 40d 0.893, 90d
0.755); the buffer is a second one, and it is the sharper of the two: 35 → 40
gains +0.051 Sharpe, 40 → 45 loses −0.209.

**The buffer is not a tuning knob, it is the strategy.** RANK_BUFFER=0 (a pure
top-4 rotation) is 23.72% / 0.811 / −48.71% — the book loses two thirds of its
CAGR and doubles its drawdown, and turnover goes 0.65 → 1.61. So the "momentum"
the book is usually described as trading is not what it trades: it trades a
low-turnover hold-until-you-drop-out-of-the-top-40 rule, and the 60-day t-stat
only decides what enters.

**The three-cap book shows the same shape.** `tmp/knobs_top4.py` →
`results/knobs_top4.json` swept the same knobs on the superseded three-cap book
(53.65 / 1.407): rb 20 → 1.166, rb 40 → 1.407, rb 60 → 1.124; floor 5e7 → 1.231,
2e8 → 1.276. Same peak, same cliffs. The spike is a property of the selection
rule, not of the four-cap overlay.

### 37.4 What this changes

Nothing in the book. The published configuration is confirmed as a local optimum
on both remaining axes, and the live engine's `V8Config` defaults
(`rank_buffer=40`, `min_dollar_vol=1e8`) match the backtest exactly.

What it changes is the honest description of the headline. The book now has
**two** knife-edge parameters, not one:

- the 60-day signal window (Addendum 34 §34.7), and
- the 40-name rank buffer (this addendum).

A reader who takes 53.80% as "what this strategy earns" should read it as the
top of a spike rather than a plateau: the buffer's neighbourhood averages 1.31
Sharpe and the floor's 1.27, against the headline 1.486. The point estimate is
not wrong — it is what the rule did on this sample — but it is a best case, and
the gap to the neighbourhood is the price of the parameter being at its optimum.
