# Handoff brief — long-only US equity momentum book, drawdown reduction

You are being asked to review a live systematic trading research project and propose
levers that have not yet been tried. Everything below is measured, not hypothetical.
Please read the whole brief before answering, and answer the three questions at the end.

---

## 1. The strategy

Long-only US equities, daily bars, 2017-01-03 to present. No shorting, no options
currently in the book.

**Universe.** ~620 US names from a point-in-time membership file, so delisted names are
included and survivorship bias is handled. Median dollar volume filter $5m/day.

**Selection.** A composite momentum score per name, built from several lookbacks
(10/30/60/100/125/150/175/200/225/250/300 day windows) with a vote/weight scheme.
`TOP_N = 6` names held. Names are grouped into 11 correlation clusters by k-means on the
correlation matrix, and a per-cluster cap of 2 names is applied, so the book is
3 clusters x 2 names. A rank buffer keeps existing positions until they fall out of the
buffer, which cuts turnover.

**Weighting.** Inverse-ATR within the selected names, normalised to sum to 1.

**Regime.** A trend filter on the index (SMA-based) scales gross exposure down in
downtrends.

**Vol targeting.** `gross = min(gross * target_vol / realised_vol, MAX_LEV)` with
`target_vol = 0.99`. Realised vol is trailing.

**Costs.** 2.5 bps per side, 5-day rebalance.

**Leverage.** Gross exposure is levered. `MAX_LEV` is the hard ceiling on gross.

---

## 2. Current measured results

All figures are full-period, annualised, with 5% financing charged on the borrowed
portion (fee = `pv * (gross - 1) * 0.05 / 252` daily).

| config | CAGR | Sharpe | maxDD | survival |
|---|---|---|---|---|
| old headline: 2.50x, no beta cap | 43.30% | 1.098 | -39.45% | 70.0% |
| **current best: look85 beta cap 1.25, MAX_LEV 3.50** | **47.99%** | **1.194** | **-34.17%** | **77.3%** |

Same config with zero financing, for reference: 55.93% / 1.328 / -32.16% / 86.0%.

"survival" = fraction of 3000 bootstrap paths that fund a fixed 8-payment tuition
schedule. It is a path-shape metric, not just a return metric.

**Robustness of the current best** (zero financing, halves and leave-one-year-out):
h1 68.74 / 1.543, h2 48.53 / 1.158, LOO CAGR range 46.92–69.45, minimum LOO Sharpe 1.184.
The old headline's h2 Sharpe is 1.068 and its LOO floor 1.095, so the improvement is not
a single-period artifact.

---

## 3. The objective

**Keep CAGR at or above ~51% and reduce maxDD as far as possible.** De-leveraging is
explicitly rejected — the user wants the high CAGR and wants the drawdown cut, not the
risk/return point moved down the ladder.

Required-Sharpe arithmetic, since maxDD scales roughly as 1/Sharpe at fixed CAGR. From
Sharpe 1.194 and maxDD -34.17%:

- -30% DD needs Sharpe **1.360**
- -25% DD needs Sharpe **1.632**
- -20% DD needs Sharpe **2.040**

So roughly **+0.17 Sharpe** is needed to reach -30% at the current CAGR. That is the size
of the remaining gap.

---

## 4. What has already been tried and failed

Please do not propose these. Each was measured on the real engine, not estimated.

1. **Convex put protection.** 10% OTM at 0.30/0.50/1.00 notional fraction, 5% OTM, ATM.
   Every variant is worse: 50.86/1.227/-39.20 down to 46.53/1.152/-40.01. Drawdown gets
   *worse* at full notional. Put bleed is -0.63%/yr at 10% OTM, -1.61%/yr ATM. The
   drawdown is a slow grind, not a gap event, so convexity never fires.
2. **Linear SPY short overlay.** Static, scaled and conditional, hedge ratio 0.25–1.50,
   cost 1.6%/yr. Fails.
3. **Drawdown brakes.** 17 configurations (hard stop, soft scaling, re-entry rules).
   16 of 17 are strictly dominated by simply running less leverage. Brakes lag.
4. **Real vol targeting.** target_vol 0.99 down to 0.25: CAGR 40.79% -> 29.16% with
   Sharpe flat-to-worse (1.226 -> 1.205). It is de-levering with extra steps.
5. **Inverse-correlation weighting.** 40.92/1.154/-36.84. Fails.
6. **Inverse-sqrt vol weighting.** Small win: 48.12/1.239/-35.22.
7. **Beta targeting** (scaling *up* on low-beta days rather than capping). Worse Sharpe
   and much worse DD than the equivalent hard cap: 61.34/1.297/-44.68 at Btgt2.0.
8. **Six alternative signal families** (residual momentum, 52-week-high proximity, and
   four others) tested against the composite on excess-over-universe return. All fail.
   Best alternative 0.41% CAGR vs the composite's 5.03%. Composite momentum is the only
   selection alpha in this universe and it is small.
9. **Per-name position cap.** 0.4167 / 0.50 / 0.60 / 0.75 all give an identical book. The
   cap never binds.
10. **Sector-neutral weighting.** A no-op at TOP_N=6 with a 2-per-cluster cap.

---

## 5. What worked, and why

The one lever that produced a genuine improvement was **capping the beta of the book**.

`beta_path(returns, SPY, look)` gives a trailing beta of the equity curve to SPY.
`beta_cap(beta, cap)` returns a scalar exposure multiplier `min(1, cap / beta)` which is
applied as an extra multiplier on gross.

The mechanism is a feedback loop, and it is worth understanding because it is the only
thing that has moved the frontier:

- Capping beta lowers realised vol.
- Lower realised vol raises `target_vol / realised_vol`.
- Higher ratio raises gross.
- Gross is then clipped at `MAX_LEV`.

So `MAX_LEV` is a **live** parameter only when a beta cap is present. Uncapped, the
vol-target ratio tops out near 1.99 and `MAX_LEV` never binds — which is why 2.50x, 3.00x
and 3.50x uncapped all produced the identical book. With the cap, average gross is 1.96
and the ceiling binds.

Lookback sweep at cap 1.75 / MAX_LEV 3.00 (Sharpe): 15 -> 1.285, 60 -> 1.319, 70 -> 1.334,
85 -> 1.344, 120 -> 1.273. A slow beta estimate beats the 15-day default.

Cap x ceiling grid (look 60): cap 1.25/lev 3.00 43.67/1.294/-26.97; cap 1.50/lev 3.00
49.04/1.299/-30.47; cap 1.75/lev 3.00 54.49/1.315/-33.96; cap 2.00/lev 3.00
58.72/1.319/-37.37; cap 1.25/lev 3.50 50.68/1.292/-30.86; cap 1.75/lev 3.50
63.30/1.313/-38.83; cap 1.25/lev 4.00 57.17/1.287/-34.91.

---

## 6. Known caveats

- Second-half Sharpe decays relative to first half (1.386 -> 1.025 at 5% financing). The
  beta cap narrows the decay but does not close it. Cause not yet explained.
- Financing costs 7.94pp of CAGR, not the ~4.8pp flat-rate arithmetic, because the fee is
  charged on `pv * (gross - 1)` and implied leverage spikes when equity falls faster than
  positions. This is a real path effect.
- Universe coverage is 90.68% of member-days.
- The book is 6 names. Concentration is high by construction.

---

## 7. Questions

**Q1.** Given that the drawdown is a slow grind rather than a gap event, and that convex
puts, linear shorts, drawdown brakes and vol targeting have all failed, what class of
overlay is left that could cut maxDD without cutting CAGR? Be specific about the
mechanism, not the label.

**Q2.** The beta cap works through a vol-target feedback loop. Is there a second-order
version of that idea worth testing — for example capping beta to a *basket* rather than
to SPY alone, or capping the beta of the *incremental* position rather than the whole
book? If so, what exactly should be measured to know whether it worked?

**Q3.** The second-half Sharpe decay (1.386 -> 1.025) is unexplained. Is that more likely
to be (a) genuine alpha decay in the momentum signal, (b) a regime change in the
beta/vol relationship the cap depends on, or (c) an artifact of a 6-name book with a
short sample? What diagnostic would distinguish these three, using only daily returns and
the existing position history?

Please answer concretely and rank your suggestions by expected value per unit of
implementation effort.
