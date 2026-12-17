# Strategy V12-N — cross-asset book, no crypto

**Status:** research only. Not live, not paper-eligible, no orders placed.
This track does not touch V10.1, the execution path, the broker adapter or the
live settings. It is a real-data study of whether commodities, credit, TIPS and
international equities can raise the defensible CAGR of the existing trend
book without increasing drawdown.

**Branch:** `loop/v12-nocrypto`. **Data:** `data/yahoo_all`, 29 real US-listed
ETFs, 2010-01-04 → 2026-12-17. No crypto, no leveraged ETFs, no synthetic
series, no back-filled tickers.

---

## 0. Answer first

| Question | Answer |
|---|---|
| Best **cross-asset** CAGR at 1.0x | **13.19%** (equity trend + commodities risk parity) |
| Drawdown it requires | **15.18%** historical OOS max drawdown; **24.45%** 95th-percentile Monte Carlo |
| Best cross-asset CAGR at the 1.25x policy ceiling | **13.58%** |
| Drawdown at 1.25x | **19.76%** historical; **32.13%** MC 95th-percentile |
| Highest CAGR anywhere inside policy | **16.97%** — but this is the *existing* 185d/8-name equity trend book at 1.25x, **not** the new sleeves |
| Drawdown of that 16.97% book | **27.89%** historical; **43.74%** MC 95th-percentile |
| Plain verdict | The new sleeves are **diversifiers, not return engines**. They cut drawdown by ~7 points but also cut CAGR by ~3 points. Commodities are the only new sleeve that survives OOS, and their edge is regime-dependent. The best defensible cross-asset CAGR is **13.2% at 1.0x, requiring ~15% drawdown**; leverage to 1.25x adds only 0.4 CAGR points and is not worth the extra 4.6 drawdown points. If you need 16–17%, you are really running the old equity trend book with a larger drawdown, not a better cross-asset book. |

All returns are after the cost model described in §1.3, on a unit book. A
$250,000 account scales linearly with the percentages.

---

## 1. Universe and data provenance

### 1.1 Universe

| Sleeve group | Tickers |
|---|---|
| Equities | `SPY QQQ IWM EFA EEM EWJ` |
| Bonds / credit | `TLT IEF SHY LQD HYG TIP` |
| Commodities / real assets | `GLD SLV DBC USO` |
| US sectors | `XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC` |
| Cash proxy | `BIL` (and `SGOV` where it exists) |

That is 29 real ETFs. The risk universe excludes `BIL`/`SGOV` (cash) and has
27 names. There is no crypto, no leveraged fund, no inverse fund, no futures
contract and no synthetic price.

### 1.2 Data facts

| Item | Value |
|---|---|
| Snapshot | `data/yahoo_all/*.csv` |
| Sessions | 4,266 |
| First bar | 2010-01-04 |
| Last bar | 2026-12-17 |
| Cash proxy | BIL total return, every session |
| Late inceptions | `XLRE` 2015-10-08, `XLC` 2018-06-19, `SGOV` 2020-06-01 |
| Adjusted prices | `adjclose/close` factor applied to open/high/low/close |
| Header repair | the CSVs store the trailing `volume,adjclose` values under the opposite labels; the loader detects the price-like column instead of trusting the header |
| Survivorship | none in this ETF universe; each ticker exists only from its own first bar to its own last bar |

The late-inception names are never back-filled. A sleeve can hold `XLRE` or
`XLC` only after that ticker has its own 185/200 sessions of history.

### 1.3 Execution and cost model

The simulator is event driven and enforces the session-N close → session-N+1
open lag:

1. at session N's close, compute the target;
2. at session N+1's open, execute the target (overnight leg uses the old
   weights, intraday leg uses the new weights);
3. charge one-way trading cost on one-way turnover
   `0.5 × Σ|target − drifted|`;
4. mark at the close and repeat.

| Cost item | Base | High |
|---|---:|---:|
| Commission | $0.00 | $0.00 |
| Half-spread | 5 bps | 5 bps |
| Slippage | 5 bps | 10 bps |
| **One-way total** | **10 bps** | **15 bps** |
| Cash yield | BIL total return | BIL total return |
| Margin interest (only >1.0x) | 7.5% / yr | 7.5% / yr |

No margin is used at 1.0x. The 1.5x row is explicitly diagnostic and is
labelled **NOT PROMOTABLE** everywhere it appears.

### 1.4 Rule lookbacks

Only standard lookbacks are used: **50 sessions** for realised volatility,
**200 sessions** for the broad trend/absolute-momentum gate, and **185
sessions** for the pre-existing V11 equity trend book. There is no
year-specific parameter, no date dummy, no regime switch keyed to a calendar
year, and no tuning to the OOS window. The `50d-rank` dual-momentum variant is
reported only as a robustness check.

---

## 2. Phase 1 — sleeve screen

Each sleeve is simulated once over the full 2010-01-04 → 2026-12-17 path, then
sliced into IS (2010-01-04 → 2018-12-31) and OOS (2019-01-01 → 2026-12-07; the
snapshot sessions after 2026-12-07 are excluded from the OOS slice). Slices share the
same continuous path, so there is no boundary restart.

### 2.1 Phase 1.1 — cross-asset time-series trend

Rule: every risk asset receives a 1/vol budget across the eligible universe
(50-session realised vol, 25% single-name cap); the name is held only while
`close > SMA200`. A down-trending name's budget goes to BIL cash. Rebalance on
the last session of each month; fill next open.

### 2.2 Phase 1.2 — commodities and real assets only

Same budget/trend rule on `GLD SLV DBC USO`, with a 50% single-name cap. Cash
when no commodity is above its 200-session trend.

### 2.3 Phase 1.3 — credit and duration risk parity

Rule: always long `TLT IEF LQD HYG TIP`, inverse-vol risk parity (50-session
vol, 40% cap), monthly. No trend gate in the primary row. The OOS correlation
to SPY is **0.269** — genuinely low, but the sleeve still lost money after
2022.

### 2.4 Phase 1.4 — cross-asset dual momentum

Rule: absolute gate `200-session return > 0`, then rank by 200-session return,
hold the top 5, inverse-vol (35% cap), monthly, cash if none qualify.

### 2.5 Phase 1.5 — the existing equity trend book

The V11-selected book: 17-ETF equity/sector universe, rank by 185-session
return, hold the top 8, equal weight across the names actually held, monthly,
cash if none qualify. This is the reference book, not a new sleeve.

### 2.6 Primary screen results

| Phase | Sleeve | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month | OOS corr to SPY |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.1 | **A — cross-asset trend (SMA200)** | 3.52% | 0.805 | −4.86% | 5.20% | 0.530 | −8.05% | 4.76% | −2.63% | 0.656 |
| 1.2 | **B — commodities trend** | −1.78% | −0.182 | −40.35% | **12.15%** | **0.693** | −20.66% | 14.18% | −13.32% | **0.110** |
| 1.3 | **C — credit/duration risk parity** | 4.22% | 0.857 | −8.76% | 1.92% | −0.077 | −19.93% | 6.80% | −5.78% | 0.269 |
| 1.4 | **D — cross-asset dual momentum** | 5.22% | 0.457 | −20.27% | 10.18% | 0.509 | −21.68% | 16.50% | −9.34% | 0.580 |
| 1.5 | **E — existing 185d/8 equity trend** | **9.44%** | **0.777** | −16.80% | **16.06%** | **0.850** | −22.59% | 15.89% | −9.67% | 0.884 |

What the screen says:

- **Commodities are the only new sleeve with a real OOS return.** 12.15% OOS
  CAGR at 0.693 Sharpe and only 0.110 correlation to SPY. But the same rule
  lost money in the IS window (−1.78% CAGR, −40.35% max drawdown) because
  2011–2015 was a commodity bear/choppy market. The edge is regime-dependent,
  not a stable diversifier.
- **Credit/duration fails OOS.** 1.92% CAGR and a negative Sharpe; 2022 alone
  was −16.1%. It is a 2022 hedge that did not pay for itself over the full OOS
  window.
- **The broad cross-asset trend is low-vol and low-return.** 4.76% OOS vol and
  a −8.05% max drawdown are attractive, but 5.20% CAGR is not enough to lead a
  growth book.
- **Dual momentum is the best of the new sleeves after commodity trend**, but
  0.509 Sharpe and −21.68% DD are still clearly behind the existing equity
  trend book.

### 2.7 Robustness variants

| Sleeve variant | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | Comment |
|---|---:|---:|---:|---:|---:|---|
| A trend, 200d-return gate instead of SMA200 | 3.30% | 5.20% | 0.480 | −11.84% | 5.32% | no better |
| A trend, fully invested among trends | 4.59% | 4.83% | 0.279 | −21.64% | 8.73% | worse DD, lower Sharpe |
| B commodity, 200d-return gate | −2.25% | **14.57%** | **0.836** | −20.66% | 14.32% | higher OOS return, same IS failure; not the primary row |
| B commodity, fully invested among trends | −3.74% | 17.88% | 0.756 | −28.19% | 21.24% | much worse DD |
| C credit, SMA200 overlay | 3.49% | 2.12% | −0.072 | −12.93% | 5.58% | still fails |
| D dual momentum, 50d rank | 4.78% | 10.46% | 0.554 | −20.62% | 15.27% | marginal improvement |
| E equity trend, existing 185d/8 | 9.44% | 16.06% | 0.850 | −22.59% | 15.89% | reference |

The 200d-return commodity variant is shown for completeness but is **not**
selected: choosing it on OOS 14.57% would be exactly the year-specific /
window-specific tuning the brief forbids. The primary commodity row stays the
pre-specified SMA200 rule.

### 2.8 Full-run context (2010-01-04 → 2026-12-17)

| Book | CAGR | Sharpe | MaxDD | Vol | Worst month |
|---|---:|---:|---:|---:|---:|
| A cross-asset trend | 4.26% | 0.655 | −8.05% | 4.42% | −2.63% |
| B commodities trend | 4.51% | 0.319 | −40.35% | 11.69% | −13.32% |
| C credit risk parity | 3.14% | 0.326 | −19.93% | 5.76% | −5.78% |
| D cross-asset dual momentum | 7.37% | 0.470 | −23.90% | 14.41% | −9.34% |
| E equity trend (existing) | **12.35%** | **0.799** | −22.59% | 14.10% | −9.67% |
| A+B+D ensemble | 4.98% | 0.555 | −10.40% | 6.68% | −5.80% |
| E+B cross-asset blend | 7.54% | 0.652 | −16.56% | 9.78% | −9.70% |

The full run is the honest long-horizon picture: commodities and credit were a
drag for most of 2010–2018, so the cross-asset blend's full-run CAGR (7.54%) is
well below its OOS CAGR (13.19%). The equity trend book is the only sleeve that
compounds at a double-digit rate over the whole 17-year window.

---

## 3. Phase 2 — ensemble of surviving sleeves

Survivor rule from the brief: positive OOS CAGR and OOS Sharpe > 0.3.
**Survivors: A (cross-asset trend), B (commodities), D (dual momentum).**
Credit (C) does not survive. The ensemble weights the survivors by inverse
50-session realised vol, rebalanced monthly, with a 2 bps sleeve-switch cost on
top of each sleeve's own trading cost.

### 3.1 Ensemble result

| Book | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month | Calmar |
|---|---:|---:|---:|---:|---:|---:|
| A + B + D inverse-vol | **8.04%** | **0.692** | **−10.16%** | 7.78% | −4.42% | 0.791 |
| SPY buy-and-hold (same OOS) | 15.99% | 0.727 | −33.72% | 19.32% | −12.49% | 0.474 |
| BIL cash (same OOS) | 2.69% | 0.000 | −0.21% | 0.25% | −0.02% | — |

The ensemble is a genuine low-drawdown book: −10.16% OOS max drawdown and a
0.692 Sharpe. It is also only 8.04% CAGR. It is a **defensive** result, not a
growth result.

### 3.2 OOS correlation matrix (daily returns, 2019-01-01 → 2026-12-07)

| | A trend | B commodity | C credit | D dual | E equity trend |
|---|---:|---:|---:|---:|---:|
| **A trend** | 1.000 | 0.392 | 0.469 | 0.724 | 0.752 |
| **B commodity** | 0.392 | 1.000 | **0.101** | 0.572 | **0.258** |
| **C credit** | 0.469 | 0.101 | 1.000 | 0.261 | 0.282 |
| **D dual** | 0.724 | 0.572 | 0.261 | 1.000 | 0.761 |
| **E equity trend** | 0.752 | 0.258 | 0.282 | 0.761 | 1.000 |

Commodities are the only sleeve with a correlation below 0.3 to the equity
trend book. Credit is also low-correlated, but its return is too weak to use.

### 3.3 Phase 2 verdict

The ensemble satisfies the brief's survivor test but is dominated by the
Phase-5 blend on both CAGR and Sharpe. It is kept as the honest "new sleeves
only" result: **8.0% CAGR at −10.2% drawdown**.

---

## 4. Phase 5 — blend with the existing equity trend book

The best non-equity sleeve by OOS Sharpe is **B (commodities, 0.693)**. The
Phase-5 book is E + B at inverse-vol risk parity (50-session vol, 0.75 cap),
monthly, with a 2 bps sleeve-switch cost. The OOS correlation between E and B
is **0.258**.

| Book | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month | Calmar |
|---|---:|---:|---:|---:|---:|---:|---:|
| E alone (equity trend) | 9.44% | 16.06% | 0.850 | −22.59% | 15.89% | −9.67% | 0.711 |
| B alone (commodities) | −1.78% | 12.15% | 0.693 | −20.66% | 14.18% | −13.32% | 0.588 |
| **E + B risk parity** | **2.90%** | **13.19%** | **0.895** | **−15.18%** | **11.64%** | **−6.02%** | **0.869** |
| E + C risk parity (OOS reference) | — | 6.13% | 0.469 | −17.47% | 7.64% | −7.37% | 0.351 |
| E + B + C (all three) | — | 6.69% | 0.573 | −14.92% | 7.11% | −5.91% | 0.448 |
| E + B + D (all three) | — | 12.46% | 0.789 | −15.11% | 12.51% | −6.89% | 0.825 |
| A + B + C + D + E (all five) | — | 6.61% | 0.596 | −11.88% | 6.65% | −3.07% | 0.556 |

The E+B blend is the **best risk-adjusted book in the study**: highest OOS
Sharpe (0.895), best Calmar (0.869), lowest drawdown among double-digit-CAGR
candidates. It gives up 2.9 CAGR points versus E alone to remove 7.4 drawdown
points.

The blend's full-run CAGR is only 7.54% because the commodity sleeve was a
drag in 2010–2018. The IS/OOS split is unusually kind to commodities; that is
why the walk-forward in §6 matters more than the full-OOS headline.

---

## 5. Phase 3 — leverage frontier

The policy ceiling is **1.25x**. The 1.50x row is a single diagnostic and is
**NOT PROMOTABLE**. Margin interest is charged at 7.5% per year on the borrowed
portion. The ladder is on the E+B cross-asset blend; the equity-trend reference
is shown separately because it has the highest raw CAGR.

### 5.1 Frontier on the best cross-asset blend (E + B)

Base OOS vol is 11.64%. Vol-target rows above ~11.6% therefore hit the 1.25x
policy ceiling; the 10% target is the only one that maps below the ceiling.

| Gross | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month | Turnover/yr | Status |
|---:|---:|---:|---:|---:|---:|---:|---|
| 1.00x | **13.19%** | **0.895** | **−15.18%** | 11.64% | −6.02% | 0.70x | PROMOTABLE |
| 1.05x | 13.28% | 0.864 | −16.11% | 12.22% | −6.36% | 0.74x | PROMOTABLE |
| 1.10x | 13.36% | 0.836 | −17.03% | 12.80% | −6.69% | 0.77x | PROMOTABLE |
| 1.15x | 13.44% | 0.811 | −17.95% | 13.38% | −7.03% | 0.81x | PROMOTABLE |
| 1.20x | 13.51% | 0.787 | −18.86% | 13.97% | −7.36% | 0.84x | PROMOTABLE |
| 1.25x | **13.58%** | 0.766 | **−19.76%** | 14.55% | −7.69% | 0.88x | PROMOTABLE |
| 1.50x | 13.88% | 0.680 | −24.17% | 17.46% | −9.34% | 1.05x | **NOT PROMOTABLE — diagnostic only** |

**Leverage is not worth it on this book.** Moving from 1.0x to 1.25x adds
0.39 CAGR points, raises max drawdown by 4.58 points and lowers Sharpe from
0.895 to 0.766. The 1.5x diagnostic adds only 0.69 CAGR points over 1.0x for a
9-point larger drawdown.

### 5.2 Requested vol targets (blend)

| Requested vol | Gross used | Realised OOS vol | OOS CAGR | OOS Sharpe | OOS MaxDD | Status |
|---:|---:|---:|---:|---:|---:|---|
| 10% | 1.00x | 11.64% | 13.19% | 0.895 | −15.18% | PROMOTABLE |
| 15% | 1.25x (capped) | 14.55% | 13.58% | 0.766 | −19.76% | PROMOTABLE |
| 20% | 1.25x (capped) | 14.55% | 13.58% | 0.766 | −19.76% | PROMOTABLE |
| 25% | 1.25x (capped) | 14.55% | 13.58% | 0.766 | −19.76% | PROMOTABLE |
| 30% | 1.25x (capped) | 14.55% | 13.58% | 0.766 | −19.76% | PROMOTABLE |
| 35% | 1.25x (capped) | 14.55% | 13.58% | 0.766 | −19.76% | ceiling binds |
| 35% diagnostic | 1.50x | 17.46% | 13.88% | 0.680 | −24.17% | **NOT PROMOTABLE** |

The requested 10–35% vol range is largely outside the 1.25x policy ceiling on
this book. Only the 10% rung is reachable at 1.0x; everything from 15% upward
is capped at 1.25x and still realises only ~14.5% vol.

### 5.3 Reference frontier — existing equity trend book E

| Gross | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month | Status |
|---:|---:|---:|---:|---:|---:|---|
| 1.00x | 16.06% | 0.850 | −22.59% | 15.89% | −9.67% | PROMOTABLE |
| 1.10x | 16.44% | 0.807 | −24.74% | 17.48% | −10.68% | PROMOTABLE |
| 1.25x | **16.97%** | 0.755 | **−27.89%** | 19.86% | −12.18% | PROMOTABLE |
| 1.50x | 17.71% | 0.692 | −32.94% | 23.84% | −14.65% | **NOT PROMOTABLE — diagnostic only** |

This is the highest CAGR inside the policy ceiling, but it is the old book and
it carries a much larger drawdown. The cross-asset blend does not beat it on
CAGR at any leverage rung.

---

## 6. Four-fold walk-forward

Folds are expanding-window: each fold trains on everything up to the day
before the test window and tests on the next three calendar years. The fixed
rules do not tune anything per fold. For the selection variants, the sleeve set
is chosen **only on the training window** using the same `Sharpe > 0.3 and
positive return` test.

| Fold | Test window | Final E+B blend CAGR | Sharpe | MaxDD | Vol | Worst month |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 2015-01-01 → 2017-12-31 | 5.07% | 0.802 | −5.39% | 6.12% | −2.52% |
| 2 | 2018-01-01 → 2020-12-31 | 9.75% | 0.801 | −13.22% | 10.59% | −4.50% |
| 3 | 2021-01-01 → 2023-12-31 | 6.71% | 0.439 | −15.18% | 11.69% | −6.02% |
| 4 | 2024-01-01 → 2026-12-07 | 19.45% | 1.192 | −10.69% | 11.91% | −5.54% |

**Final E+B blend: all 4 folds positive, median CAGR 8.23%, median Sharpe
0.802, worst fold drawdown −15.18%.**

Reference equity trend book E, same folds:

| Fold | Test window | E CAGR | Sharpe | MaxDD | Vol | Worst month |
|---:|---|---:|---:|---:|---:|---:|
| 1 | 2015-01-01 → 2017-12-31 | 9.92% | 0.887 | −11.89% | 11.10% | −6.54% |
| 2 | 2018-01-01 → 2020-12-31 | 14.15% | 0.775 | −22.59% | 17.24% | −7.37% |
| 3 | 2021-01-01 → 2023-12-31 | 11.80% | 0.632 | −17.52% | 16.59% | −9.67% |
| 4 | 2024-01-01 → 2026-12-07 | 15.95% | 0.834 | −13.58% | 13.75% | −5.00% |

**Equity trend E: all 4 folds positive, median CAGR 12.98%, median Sharpe
0.804, worst fold drawdown −22.59%.**

### 6.1 Selection honesty check

| Walk-forward variant | Median fold CAGR | Median Sharpe | Worst fold CAGR | Worst fold MaxDD | Positive folds |
|---|---:|---:|---:|---:|---:|
| E equity trend (fixed) | **12.98%** | 0.804 | 9.92% | −22.59% | 4/4 |
| E+B blend (B fixed) | 8.23% | 0.802 | 5.07% | −15.18% | 4/4 |
| E + best non-equity chosen on train | 5.92% | 0.667 | 2.38% | −17.47% | 4/4 |
| A/B/C/D ensemble chosen on train | 4.14% | 0.520 | 0.88% | −11.60% | 4/4 |
| A/B/D ensemble (OOS survivors fixed) | 4.87% | 0.629 | 2.78% | −10.16% | 4/4 |

This is the most important robustness result in the document. When the
non-equity sleeve is chosen **only on the training data**, the walk-forward
picks credit (C), not commodities (B), because commodities had a negative
training Sharpe in folds 1–3 and never beat credit on training Sharpe, including
fold 4. That train-selected blend earns only **5.92%**
median fold CAGR. The 13.19% OOS number for E+B is therefore
**selection-optimistic**: B is chosen with knowledge of its 2019–2026 run.
The honest forward expectation for the cross-asset blend is closer to the
**~6%** median fold level, not 13%.

The equity trend book has no such selection caveat: it is a fixed rule and it
delivers the highest median fold CAGR (12.98%) with no cross-asset tuning.

---

## 7. Monte Carlo — 1,000 block-bootstrap paths

Method: 20-session block bootstrap of the OOS daily returns, 1,000 paths,
deterministic seed **20261206**. Block bootstrap preserves short-horizon
autocorrelation and fat tails better than an IID shuffle. CAGR percentiles are
on the compounded path; DD percentiles are on drawdown **magnitude**, so the
95th percentile is the severe tail.

| Book | Median CAGR | 5th-pct CAGR | 95th-pct CAGR | Median MaxDD | 95th-pct MaxDD | Worst MaxDD | P(CAGR>0) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **E+B blend, 1.0x** | **13.26%** | **6.55%** | 20.48% | **15.38%** | **24.45%** | 37.66% | 100.0% |
| E+B blend, 1.25x | 13.64% | 5.31% | 22.82% | 20.12% | 32.13% | 46.64% | 99.7% |
| E equity trend, 1.0x | 16.59% | 7.18% | 25.86% | 21.93% | 34.48% | 51.34% | 99.9% |
| E equity trend, 1.25x | 17.63% | 5.81% | 29.54% | 27.84% | 43.74% | 61.72% | 99.5% |

The cross-asset blend's 95th-percentile drawdown is **24.45%** at 1.0x. The
equity trend book's is **34.48%** at 1.0x and **43.74%** at 1.25x. That is the
real price of the extra 3 CAGR points.

---

## 8. Cost sensitivity

The base run is 10 bps one-way (5 bps half-spread + 5 bps slippage). The high
run is 15 bps one-way (5 bps half-spread + 10 bps slippage). Both include the
2 bps sleeve-switch overlay on the blend.

| Cost assumption | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS vol | OOS worst month |
|---|---:|---:|---:|---:|---:|
| 10 bps | 13.19% | 0.895 | −15.18% | 11.64% | −6.02% |
| 15 bps | 13.04% | 0.883 | −15.23% | 11.64% | −6.02% |

The result is not cost-fragile: 5 extra bps of slippage costs about 0.15 CAGR
points. Turnover is low because both sleeves are monthly and the blend overlay
turns over only 0.70x a year. The underlying equity sleeve turns over about
3.0x a year and the commodity sleeve about 2.5x a year; those costs are
already inside each sleeve's net return.

---

## 9. Year table and worst drawdown month

Calendar-year returns, full run, after costs:

| Year | E+B blend | E equity trend | SPY buy-and-hold |
|---|---:|---:|---:|
| 2010 | +8.75% | +8.81% | +13.14% |
| 2011 | −1.51% | −2.11% | +1.90% |
| 2012 | −2.68% | +8.54% | +15.99% |
| 2013 | +6.98% | +31.55% | +32.31% |
| 2014 | −1.69% | +13.10% | +13.46% |
| 2015 | −0.19% | +3.42% | +1.23% |
| 2016 | +7.33% | +10.38% | +12.00% |
| 2017 | +7.34% | +16.29% | +21.70% |
| 2018 | +2.57% | −1.55% | −4.57% |
| 2019 | +13.07% | +21.98% | +31.22% |
| 2020 | +14.91% | +23.87% | +18.33% |
| 2021 | +18.35% | +26.42% | +28.73% |
| 2022 | +2.50% | +4.49% | −18.18% |
| 2023 | +0.17% | +5.65% | +26.18% |
| 2024 | +17.26% | +18.55% | +24.89% |
| 2025 | +26.77% | +23.51% | +17.72% |
| 2026 | +12.86% | +3.42% | +6.05% |

SPY year returns are buy-and-hold adjusted-close returns from the same snapshot;
they are context only and are not used by the blend.

Worst drawdown months:

| Book | OOS worst month | OOS date | Full-run worst month | Full-run date |
|---|---|---:|---|---:|
| **E+B blend** | **−6.02%** | 2022-09 | −9.70% | 2011-09 |
| E equity trend | −9.67% | 2022-09 | −9.67% | 2022-09 |

The blend's worst OOS month is September 2022, the same month that hit the
equity trend book; the blend cuts that month's loss by about one third.

---

## 10. Plain verdict

1. **The new sleeves do not raise the top-line.** Commodities are the only new
   sleeve with a positive OOS Sharpe above 0.3 and real diversification
   (0.11 correlation to SPY), but they lost money in the 2010–2018 training
   window and made their entire OOS return in 2019–2026. Credit/TIPS is a
   return drag with a negative OOS Sharpe. International equities and the broad
   cross-asset trend are too low-return to lead. Dual momentum is the best
   broad new sleeve, but still trails the existing equity trend book.
2. **They do buy drawdown reduction.** The E+B blend cuts OOS max drawdown
   from 22.59% to 15.18% and the 95th-percentile Monte Carlo drawdown from
   34.48% to 24.45%, at a cost of about 2.9 CAGR points versus the equity book.
3. **Leverage does not help the blend.** At 1.25x it adds 0.39 CAGR points and
   4.58 drawdown points, and Sharpe falls from 0.895 to 0.766. The 1.5x
   diagnostic is strictly worse and is **NOT PROMOTABLE**.
4. **The best defensible cross-asset CAGR is 13.2% at 1.0x.** It requires a
   **15.18% historical max drawdown** and a **24.45% 95th-percentile Monte
   Carlo drawdown**. At the 1.25x policy ceiling the figure is 13.58% with a
   19.76% historical / 32.13% MC 95th-percentile drawdown.
5. **If you need 16–17%, the cross-asset book is not the answer.** The existing
   185d/8-name equity trend book does 16.06% OOS at −22.59% drawdown (34.48%
   MC 95th percentile), and 16.97% at 1.25x with −27.89% drawdown (43.74% MC
   95th percentile). That is a higher CAGR inside policy, but it is the old
   book with a larger drawdown, not a better cross-asset book.
6. **Selection caveat.** The 13.19% OOS number for E+B uses commodities chosen
   with knowledge of the 2019–2026 commodity run. A train-only walk-forward
   would have chosen credit and delivered only ~5.9% median fold CAGR. Treat
   the cross-asset blend as an **8–13% CAGR book with a 15–20% drawdown**, not
   as a 13% guarantee. The fixed equity trend book's 12.98% median fold CAGR is
   the more robust number in the study.

**Bottom line:** the highest defensible cross-asset CAGR the data supports is
**~13.2% at 1.0x, requiring ~15% drawdown** (and ~24% in the MC 95th
percentile). The highest CAGR anywhere inside the policy ceiling is **~17.0%**
from the existing equity trend book at 1.25x, but it requires **~28% drawdown**
(and ~44% in the MC 95th percentile) and is not a cross-asset result.

---

## 11. Reproducibility

- Runner: `tools/v12_nocrypto_research.py`
- Raw results: `scratch/v12_nocrypto_results.json` (git-ignored)
- Deterministic: fixed data snapshot, fixed dates, fixed seeds
  (`MC_SEED = 20261206`), no random decisions in the backtest.
- Commands: `python tools/v12_nocrypto_research.py`
- No orders, no live settings, no V10.1 changes, no execution-path changes.
