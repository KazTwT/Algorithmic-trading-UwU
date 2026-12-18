# Handoff 2 — one task: kill the remaining drawdown

You are being handed a working, audited backtest and one open problem. You cannot
run code. So the deliverable is **a concrete, implementable mechanism with
parameters**, not a research plan. If you propose "test X", say exactly what X is
computed from, on what data, with what constants, and what you predict it will do
to the four numbers below.

**Read section 4 before you write anything.** The obvious idea in this problem —
cross-sectional dispersion — is already implemented and already works. Proposing
it again is the one thing that wastes this handoff.

---

## 1. The book, in one paragraph

US equities, survivorship-free point-in-time membership, 2.5bp per side, full
final session, no dropped returns. Each rebalance (126 sessions) we rank the
member universe by a composite of 8 momentum/trend signals, take the top 30,
cap any single name at `LEV/30` of equity, and hold. Daily gross exposure is
`MAX_LEV * vote**p`, where `vote` is a 0..1 average of four SMA-trend votes on
SPY (windows 50/100/150/200). `p=1` is the linear baseline. Leverage is applied
to the whole book, financing charged at 5%/yr on the borrowed portion.

## 2. Where we are

| config | CAGR | Sharpe | maxDD | surv(3000) |
|---|---|---|---|---|
| 2.00x linear (p=1) | 40.79% | 1.226 | −32.20% | 72.9% |
| 2.25x linear | 46.04% | 1.230 | −35.73% | 76.0% |
| 2.50x linear | 51.25% | 1.233 | −39.15% | 81.8% |
| 2.50x p=1.5 | 50.01% | 1.245 | −35.99% | 79.6% |
| 2.50x p=2.0 | 48.92% | 1.252 | −34.24% | 79.3% |
| 2.50x p=1.0 + dispersion, fixed z>1.5 | 55.44% | 1.326 | −29.96% | 88.5% |
| **2.50x p=1.0 + dispersion, expanding q0.90** | **57.39%** | **1.368** | **−31.00%** | **90.1%** |

`surv` = fraction of 3000 stationary-block-bootstrap paths that fund 8 × $50k
tuition payments starting 3.75 years out from $100k.

Two things got us here.

**The convex vote→gross map** (`gross = MAX_LEV * vote**p`) fixed the slow
bleeds. Monotone across the whole (leverage × p) grid, so structural not a fluke.
h2 Sharpe 1.068 → 1.096 → 1.118 and h2 maxDD −39.15% → −35.99% → −34.24% for
p=1.5/2.0, so the gain is concentrated in the hard half. LOO all positive.

**The dispersion overlay** fixed the 2025 momentum crash. Signal: cross-sectional
std of 20-day returns across the member universe, z-scored against its own
trailing 252 days. When z exceeds its **expanding 90th percentile** (min 252
obs), gross is multiplied by **0.0** for that day. Triggers 10.6% of days. It is
the first overlay in this project that improves CAGR *and* cuts maxDD at the same
time. h2 Sharpe 1.068 → 1.302, h2 maxDD −39.15% → −27.60%, LOO 45.30–67.56% all
positive, plan pays all 8 payments (final $1.20M, low $502,796), and p10 of the
bootstrap is **$5,113 instead of $0** — the first config where the worst decile
is not a wipeout. The threshold is an expanding quantile, so no in-sample level
is used; the fixed z>1.5 version scores 55.44%/1.326/−29.96%/88.5%, i.e. the
level was never the source of the edge.

## 3. The remaining problem

The 2025 crash is handled: its drawdown falls from −38.67% to −27.03%. What is
left is a **slow bleed the vote sees too late**, and it is now the binding
episode at −31.00%.

Anatomy of the 2025 crash, for context on why the vote cannot see these:

- 2025-02-18: vote 1.00, gross 2.50.
- 2025-02-27, nine sessions later: account **−24.65%**, SPY only **−4.55%**.
  ~5.4x realised beta in a 9-session window, on a book whose full-sample beta to
  SPY is 0.97.
- 2025-03-10: vote finally 0.18, gross 0.45. Damage already done.

The vote is a *price-trend* filter on SPY. A momentum crash is a *correlation*
event: the crowded names we hold de-gross simultaneously while the index barely
moves. Dispersion caught it because dispersion is a correlation statistic. The
remaining −31% is a different animal — a multi-month grind where the vote decays
from 0.82 to 0.18 while the book bleeds, and the convex map only softens it.

**The ask: a mechanism that reduces exposure during a slow, multi-month
momentum bleed, using only data available at the close of the day it acts.** It
must be implementable as a per-day multiplier on gross exposure — the engine
already has that hook (`expo(j)` in `EH.engine`).

## 4. What is already dead — do not propose these

Every one of these was tested on the realised return series and lost. Re-running
them is wasted effort.

- **Cross-sectional dispersion of returns.** DONE, and it is the current best
  config. See section 2. Do not propose dispersion, return spread, or anything
  that is a monotone function of the cross-sectional std of recent returns.
- **Vol targeting.** target_vol 0.99 → 0.25 cuts maxDD −32.20% → −26.06% but
  Sharpe is flat-to-worse (1.226 → 1.198 → 1.205). It is de-levering with extra
  steps.
- **Asymmetric regime** (cut fast, re-add slowly). 40.79% → 40.72% / 40.15% /
  39.86% for step 0.5 / 0.25 / 0.10. The vote series is already smooth; there is
  nothing to bite on.
- **EMA-smoothing the votes.** Actively harmful: 40.79% → 32.06% (span 5),
  30.50% (10), 28.87% (21). The fast reaction *is* the value.
- **22 path-dependent drawdown brakes** (hard brakes −10/−15/−20/−25% → 0x/0.25x/
  0.5x, linear ramps, MA100/MA200 trend brake, 5–10 day confirmation,
  regime-conjunction brake). Every one is strictly dominated by simply running
  less leverage. Best DD-cutter `hard −10% → 0.50x` = 34.01%/1.205/−27.40%/58.5%,
  which loses to plain 1.75x (35.54%/1.223/−28.57%/63.7%) on all four metrics.
  Reason: the drawdowns are short and V-shaped (2025: peak 02-13 → trough 05-14 →
  recovered 09-10, 144 sessions underwater). A brake sells the trough.
- **Beta hedging.** The book's full-sample beta to SPY is only **0.97** — the
  regime overlay already neutralises beta. Static short-SPY hedges all lose CAGR
  and barely move maxDD. Gross-scaled hedges are catastrophic (h=1.50:
  1.59%/0.213/−72.44%). Only the *conditional* hedge (short SPY while vote<0.5)
  wins on CAGR — 51.25% → 65.44% at h=1.25, surv 79.7% → 93.6% — but maxDD only
  moves −39.15% → −37.96%, because the vote fires too late. That is an alpha
  finding, not a DD fix, and it is unaudited.
- **Threshold maps** `clip((vote−lo)/(hi−lo))`. All bad (lo=0.3:
  38.50%/1.041/−34.65%). The smooth power map is the winner.
- **maxDD is linear in leverage**, ~−15.7% per 1x. There is no non-linear DD to
  harvest by re-levering.
- **Three other crash detectors, all tested and all losers.** Trailing 15-day
  realised beta of the book to SPY: triggers 60.6% of days at th=1.5 and destroys
  CAGR (best 43.38%/1.197/−31.99%, −7.9pp). Trailing 10-day book-minus-SPY
  return: best 52.05%/1.247/−36.19%, i.e. no DD improvement. Fast-vote minus
  slow-vote spread: discrete, best 39.38%/1.168/−32.53%, −11.9pp CAGR.

## 5. Constraints on any proposal

- **Data available at decision time only.** No lookahead, no full-sample
  statistics used as thresholds. Prefer expanding or trailing windows.
- **Must be a per-day gross multiplier** (or a change to the vote→gross map).
  The engine sizes positions by weight, so a multiplier on realised returns is
  exact.
- **Must not require shorting individual names** (hard to borrow, and the
  audit trail gets ugly). Short SPY/ETF is acceptable.
- **Must survive the h2-only slice** (2021-07 onward), where the baseline Sharpe
  is 1.065 and maxDD −32.20% at 2.00x. A mechanism that only works in the easy
  half is not a mechanism.
- **State the parameters numerically.** "Use a concentration filter" is not an
  answer. "Compute the Herfindahl of cluster weights in the top 30; if it exceeds
  0.18, scale gross by 0.5" is an answer.

## 6. Candidate directions (my priors, not instructions)

I have not tested these. Ranked by my guess at their odds. All are deliberately
*not* dispersion.

1. **Cluster concentration of the book's weights.** We cap any single name at
   `LEV/30` but nothing caps a *cluster*. If the top 30 all land in two clusters,
   the book is one factor bet wearing 30 hats. Measure: max cluster weight, or
   the Herfindahl of cluster weights, at each rebalance. Cut gross when
   concentration is extreme. This is a weight statistic, not a return statistic,
   so it is orthogonal to dispersion.
2. **Rebalance turnover.** A momentum crash often follows a rebalance that
   rotated most of the book. If >X% of names change at a rebalance, the new book
   is untested and the old book's momentum is being sold into weakness. Scale
   gross down for the first N sessions after a high-turnover rebalance.
3. **Left-tail stretch of the book's own holdings.** Dispersion is the *std*;
   a crash is the *left tail*. Measure the 5th percentile of the holdings' 20-day
   returns minus the median. Same data, different statistic, and it is not a
   monotone function of std.
4. **Book-vol to SPY-vol ratio.** Realised 20-day vol of the book divided by
   realised 20-day vol of SPY. When the ratio spikes, the book is de-grossing
   faster than the index — the signature of a crowded unwind. Cheap, no new data.
5. **Short-lag autocorrelation of the book's returns.** Momentum crashes have
   negative 1–3 day return autocorrelation: down days follow down days. If the
   trailing 60-day lag-1 autocorrelation goes below −0.1, cut gross.
6. **Dollar-volume stress in the holdings.** De-grossing shows up as volume
   spikes in the crowded names. Ratio of the holdings' 5-day mean dollar volume
   to their 60-day mean. High = forced selling.

## 7. Harness, if you want to reason about the code

- `tools/loop/edge_hunt.py:39` — `EH.engine(...)`. The regime block is lines
  85–110: `gross = regime_series[j]`, then `gross *= clip(target_vol/rv, 0.2,
  MAX_LEV)`, then `min(gross, MAX_LEV)`, then optional `expo(j)` multiplier.
  With `target_vol=0.99` the clip saturates, so effective gross = vote × MAX_LEV.
- `tools/loop/crash_lab.py` — the 4-detector sweep that found dispersion.
- `tools/loop/disp_final.py` — the dispersion robustness run (expanding quantile,
  n_boot=3000, halves, LOO, plan).
- `tools/loop/power_map_robust.py` — the convex-map harness (halves, LOO, plan).
- `tools/loop/regime_map_lab.py` — the map sweep + episode anatomy.
- `tools/loop/hedge_lab.py` — the beta-hedge sweep.
- `tools/loop/dd_brake_lab.py` — the 22 overlays.
- `tools/loop/triple_plan.py` — `run_plan` / `required_cagr`, the plan maths.
- `honest_ladder.survival` — the 3000-path bootstrap.
- `V8.sample_returns` — equity curve → daily returns.

## 8. What I will do with your answer

Implement it as an `expo(j)` multiplier on top of the current best config
(2.50x, p=1.0, dispersion overlay at expanding q0.90), and report the same four
numbers plus h1/h2 split and LOO. The bar to beat is
**57.39% / 1.368 / −31.00% / 90.1%**. If it cuts maxDD below −31.00% without
giving up more than ~2pp of CAGR, it goes in. If it does not, I will tell you and
we stop.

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
