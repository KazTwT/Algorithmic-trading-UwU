# Strategy V12 — cross-asset reset (research only)

**Status:** research only. **Not live, not paper-eligible, no orders, no
credentials, no V10.1 changes.** This track changes the research universe, not
the live engine. It uses the pinned Yahoo snapshot in `data/yahoo_all`, not
synthetic data. The reproduction command is:

```bash
python tools/v12_reset_runner.py --output scratch/v12_results.json
```

The runner decides on session `N`'s close and fills at session `N+1`'s open on
the US equity session clock. It never writes to the trading database and never
touches the V10.1 execution path.

---

## 1. Verdict

The cross-asset reset is real diversification, but it is **not** a path to a
diversified 28% CAGR at a tolerable drawdown.

- The best diversified combination is a four-sleeve, inverse-vol weighted book
  of **risk parity + commodity trend + dual momentum top-5 + crypto trend**.
  At **1.0x** it delivers **15.62% OOS CAGR, 1.14 Sharpe, 20.68% MaxDD**, worst
  year **−10.06%**, and a 1,000-path Monte Carlo 95th-percentile drawdown of
  **34.71%**.
- At the **1.15x** tail-constrained point it delivers **16.65% OOS CAGR,
  1.07 Sharpe, 24.28% MaxDD**, and a Monte Carlo 95th-percentile drawdown of
  **39.94%** — the highest diversified CAGR that keeps the 95th-percentile
  drawdown under 40%.
- At the full **1.25x** promotable leverage cap it reaches **17.32% OOS CAGR,
  1.03 Sharpe, 26.61% MaxDD**, but the Monte Carlo 95th-percentile drawdown is
  **43.58%**. That is only defensible if a mid-40s tail drawdown is acceptable.
- The **absolute highest CAGR at ≤1.25x** is a concentrated **dual-momentum
  top-5 equal-weight** book: **26.69% OOS CAGR, 0.89 Sharpe, 40.23% MaxDD**,
  worst year **−21.17%**, Monte Carlo 95th-percentile drawdown **63.31%**. It
  is a single-sleeve, nearly 40%-drawdown bet, not a diversified mandate.
- Raw crypto trend reaches **27.39% OOS CAGR** at 1.0x, but with **80.11%
  MaxDD**, a **−49.25%** worst month, and a Monte Carlo 95th-percentile
  drawdown of **92.19%** (5th-percentile CAGR **−11.87%**). It is not
  defensible.
- For context, buy-and-hold SPY over the same OOS window is **16.13% CAGR,
  0.87 Sharpe, 33.72% MaxDD**. The best diversified book at 1.0x gives up a
  little CAGR but has a materially higher Sharpe and about 61% of the
  drawdown; at 1.15x it slightly beats SPY CAGR with roughly 72% of the
  drawdown.

**Plain answer:** the highest defensible *diversified* CAGR is approximately
**16.6% at 1.15x**, requiring a **~24% historical MaxDD** and a **~40% Monte
Carlo tail drawdown**. The 1.0x book is the conservative version at **15.6%**
CAGR and **~21% MaxDD**. The 28% target is only *approached* by concentrating
in the dual-momentum equal-weight book (≈27% CAGR at 1.25x, ≈40% historical
MaxDD, ≈63% tail drawdown; ≈29% at the 1.5x diagnostic) or by holding raw
crypto (≈27% CAGR, ≈80% MaxDD). Neither is a defensible diversified promotion.

**Selection caveat:** the OOS window 2019-01-01 → 2026-12-04 was also used to
choose the surviving sleeves and prune redundant ones. The OOS figures are
therefore selection-optimistic, not a fresh holdout. The in-sample numbers,
the four folds and the weak 2011-2014 fold are the main evidence that the
result is not a single lucky point. A fresh holdout is required before any
promotion.

---

## 2. Universe, data and clock

The universe is exactly the V12 mandate:

`SPY QQQ IWM EFA EEM EWJ` · `TLT IEF SHY LQD HYG TIP` ·
`GLD SLV DBC USO` · `XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC` ·
`BTC-USD ETH-USD` · `BIL SGOV`.

| Ticker | Role | First bar | Last bar | Rows |
|---|---|---:|---:|---:|
| SPY | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| QQQ | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| IWM | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| EFA | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| EEM | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| EWJ | Equity | 2010-01-04 | 2026-12-10 | 4,261 |
| TLT | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| IEF | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| SHY | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| LQD | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| HYG | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| TIP | Bond | 2010-01-04 | 2026-12-10 | 4,261 |
| GLD | Commodity | 2010-01-04 | 2026-12-10 | 4,261 |
| SLV | Commodity | 2010-01-04 | 2026-12-10 | 4,261 |
| DBC | Commodity | 2010-01-04 | 2026-12-10 | 4,261 |
| USO | Commodity | 2010-01-04 | 2026-12-10 | 4,261 |
| XLE | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLF | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLK | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLV | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLI | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLP | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLU | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLB | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLRE | Sector | 2015-10-08 | 2026-12-10 | 2,810 |
| XLY | Sector | 2010-01-04 | 2026-12-10 | 4,261 |
| XLC | Sector | 2018-06-19 | 2026-12-10 | 2,132 |
| BTC-USD | Crypto | 2014-09-17 | 2026-12-06 | 4,463 |
| ETH-USD | Crypto | 2017-11-09 | 2026-12-06 | 3,314 |
| BIL | Cash proxy | 2010-01-04 | 2026-12-10 | 4,261 |
| SGOV | Cash proxy | 2020-06-01 | 2026-12-10 | 1,642 |

The snapshot on disk runs through **2026-12-10**; the simulation stops at the
last complete week, **2026-12-04**, so every report below is measured through
that date (4,005 backtest sessions from 2011-01-03, after the 2010 warm-up).

All prices are split/dividend adjusted; the loader applies the
adjusted-close factor to open, high and low. A name is present only from its
own first row to its own last row; the simulator never backfills before
inception or carries a series past its final observation. There are no
delisted names in this snapshot.

**Clock and crypto alignment.** The simulation clock is the US equity session
calendar taken from SPY (4,005 sessions from the 2011-01-03 backtest start
through the 2026-12-04 simulation end; the refreshed file holds 4,261 SPY bars
through 2026-12-10). Crypto is sampled on those same
sessions: a crypto position is marked and traded at the crypto bar whose date
is the US session date. Weekend and US-holiday crypto bars are deliberately
not inserted into the equity clock. This avoids fabricating an equity bar on a
day equities did not trade; it also means the backtest does not capture
weekend crypto moves. That is a conservative, honest alignment, not a 24/7
crypto backtest.

**Dates.** Backtest start **2011-01-03** (after the 200-session warm-up from
the 2010 data start), in-sample split **2019-01-01**, end **2026-12-04**.
That gives **191 monthly rebalances**, a 2011-2018 in-sample period and a
2019-2026 out-of-sample period. Capital is **$250,000** per run.

**Lookbacks.** Only standard windows are used: **200-session** trend /
momentum and **20-session** realized volatility. The 50-session window was not
needed. No signal is fitted or tuned to an individual year.

### Execution and cost model

The simulator is event driven and structurally enforces the fill lag:

1. mark positions at session `N`'s open;
2. execute the decision formed at session `N−1`'s close at that open;
3. accrue margin interest only when cash is negative;
4. mark positions at session `N`'s close;
5. form the next decision after the close.

The shared `trading.services.execution_costs.CostModel` is applied:

- zero per-share commission;
- SEC Section 31 and FINRA TAF on **ETF/equity sales only** (crypto is not a
  US equity and is not charged SEC/TAF);
- 5–35 bps half-spread from ADV;
- square-root market impact with a 10 bps coefficient;
- 5% of prior-session volume participation cap;
- 7.5% annual margin interest on a debit cash balance;
- 0.000001 price tick for adjusted quotes;
- **0% return on idle cash** (conservative);
- fractional shares, with whole-share rounding only for the regulatory-fee
  calculation.

Slippage sensitivity adds **5 bps** and **10 bps** to every fill. The
Phase-1 books run at **1.0x gross, no margin**. Leverage appears only in
Phase 3 and is charged 7.5% financing on the borrowed fraction.

---

## 3. Phase 1 — single-family screens

All rows are net of the cost model above. “OOS worst mo” is the worst calendar
month return in 2019-2026. “Cost bps/yr” is total implementation cost divided
by average equity, annualised.

| Variant | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS worst mo | OOS turn/yr | OOS cost bps/yr |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `trend_all` (200d SMA, inv-vol) | 5.32% | 0.87 | 10.74% | 5.11% | 0.60 | 22.75% | -16.56% | -9.52% | 6.16x | 33.72 |
| `trend_all_cap25` (25% name cap) | 5.37% | 0.78 | 12.40% | 6.10% | 0.67 | 22.67% | -15.63% | -9.23% | 5.81x | 31.92 |
| `trend_all_equal` (equal weight, sensitivity) | 7.44% | 0.78 | 14.73% | 12.67% | 0.96 | 20.89% | -13.68% | -9.40% | 5.12x | 28.17 |
| `crypto_trend` (raw, -25% stop) | 38.62% | 0.96 | 71.36% | 27.39% | 0.72 | 80.11% | -37.87% | -49.25% | 2.96x | 14.82 |
| `commodity_trend` (GLD/SLV/DBC/USO) | -5.09% | -0.33 | 55.39% | 17.46% | 0.87 | 28.34% | -4.25% | -14.49% | 5.87x | 49.73 |
| `risk_parity` (5 classes) | 5.10% | 0.84 | 9.62% | 8.81% | 0.97 | 17.84% | -12.27% | -7.17% | 3.40x | 20.08 |
| `risk_parity_trend` (with 200d filter) | 5.08% | 0.83 | 11.51% | 6.91% | 0.75 | 23.74% | -17.67% | -9.64% | 7.11x | 39.79 |
| `dual_momentum` (top 5, inv-vol) | 7.94% | 0.66 | 20.66% | 17.11% | 0.92 | 25.25% | -11.65% | -9.88% | 9.66x | 53.70 |
| `dual_momentum_equal` (top 5, equal) | 15.19% | 0.96 | 26.95% | 24.08% | 0.95 | 31.48% | -15.43% | -10.56% | 6.80x | 37.77 |
| `crypto_vol20` (20% vol target) | 14.88% | 0.79 | 33.80% | 15.29% | 0.68 | 46.04% | -24.71% | -26.18% | 2.83x | 14.18 |
| `crypto_vol30` (30% vol target) | 21.94% | 0.91 | 39.36% | 17.22% | 0.64 | 59.26% | -30.13% | -38.62% | 3.48x | 17.42 |
| `crypto_vol40` (40% vol target) | 27.01% | 0.96 | 44.26% | 19.78% | 0.65 | 69.47% | -35.58% | -49.25% | 3.50x | 17.49 |

### 1. Cross-asset time-series trend

The literal mandate — hold every risk asset while its own 200-session trend is
up, inverse-vol weights, monthly — produces only **5.11% OOS CAGR** and a
**22.75% MaxDD**. The reason is structural: inverse-vol across a universe that
contains SHY, IEF and TLT puts most of the book in low-volatility duration.
The result is a bond-heavy trend book, not an equity-like return stream. A 25%
per-name cap improves OOS CAGR to **6.10%** but does not change the conclusion.
Equal-weighting the trending names is much better (**12.67% OOS CAGR, 0.96
Sharpe, 20.89% MaxDD**), but that is a weighting sensitivity, not the specified
inverse-vol rule. The honest read is that pure inverse-vol across the full
asset list over-diversifies into duration.

### 2. Crypto trend

BTC/ETH with a 200-session trend, monthly re-entry, a hard −25% stop from
average entry, and a 1.0x gross cap:

| Variant | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Worst month | MC 95th DD |
|---|---:|---:|---:|---:|---:|---:|
| Raw (no vol target) | 27.39% | 0.72 | 80.11% | -37.87% | -49.25% | 92.19% |
| 20% vol target | 15.29% | 0.68 | 46.04% | -24.71% | -26.18% | — |
| **30% vol target** | **17.22%** | **0.64** | **59.26%** | **-30.13%** | **-38.62%** | — |
| 40% vol target | 19.78% | 0.65 | 69.47% | -35.58% | -49.25% | — |

The hard stop does not make crypto safe. A −25% stop from entry can be jumped
by a gap, and monthly re-entry repeatedly buys back into a falling market. The
raw book's worst month is **−49.25%**. The 30% vol target is used as the
representative crypto sleeve in the ensemble; it still carries a **59.26%**
historical MaxDD and a **−30.13%** worst year. Crypto is a return source, not a
drawdown solution.

### 3. Commodity / real-asset trend

GLD, SLV, DBC and USO, 200-session trend, inverse-vol, monthly:

- IS **−5.09% CAGR, −0.33 Sharpe, 55.39% MaxDD**.
- OOS **17.46% CAGR, 0.87 Sharpe, 28.34% MaxDD**, worst year **−4.25%**.

This is a regime sleeve. It lost money in the 2011-2018 commodity bear and made
money in the 2019-2022 commodity boom. It survives the OOS rule but its
negative IS record is a real warning; it is included only because the mandate
says to combine surviving OOS sleeves, and its low correlation to risk parity
(0.39) and crypto (0.11) is useful.

### 4. Risk parity across the five asset classes

Class-level inverse-vol with within-class inverse-vol, monthly:

| Variant | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Turnover | Cost |
|---|---:|---:|---:|---:|---:|---:|
| No trend filter | **8.81%** | **0.97** | **17.84%** | -12.27% | 3.40x | 20.1 bps/yr |
| With 200d trend filter | 6.91% | 0.75 | 23.74% | -17.67% | 7.11x | 39.8 bps/yr |

The trend filter **hurt** on every metric and more than doubled turnover. In
this universe, the filter tends to cut bonds and commodities at exactly the
wrong time. The unfiltered risk-parity book is the low-volatility core of the
ensemble.

### 5. Dual momentum across asset classes

Rank every risk asset by its 200-session return, require positive absolute
return, hold the top 5, monthly:

| Variant | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst year | Turnover | Cost |
|---|---:|---:|---:|---:|---:|---:|
| Top 5, inverse-vol | 17.11% | 0.92 | 25.25% | -11.65% | 9.66x | 53.7 bps/yr |
| **Top 5, equal-weight** | **24.08%** | **0.95** | **31.48%** | **-15.43%** | 6.80x | 37.8 bps/yr |

Top-5 equal weight is the natural interpretation of “top 5” and is the primary
dual-momentum sleeve. It has the highest OOS CAGR of any diversified screen,
but its **31.48%** MaxDD and **−15.43%** worst year are the price. At 1.25x
leverage this single sleeve reaches **26.69% CAGR** with **40.23% MaxDD**; the
Monte Carlo 95th-percentile drawdown is **63.31%**. It is the high-CAGR
diagnostic, not the recommendation.

---

## 4. Phase 2 — ensemble

### Survival and pruning

The survival rule is positive OOS return and OOS Sharpe > 0.3. Six family
sleeves survive:

`trend_all`, `crypto_vol30`, `commodity_trend`, `risk_parity`,
`risk_parity_trend`, `dual_momentum_equal`.

Naively combining all six with inverse-vol weights gives only **10.93% OOS
CAGR, 1.03 Sharpe, 21.00% MaxDD**. The reason is redundancy: `trend_all` and
`risk_parity_trend` are highly correlated with `risk_parity` (0.78 and 0.85)
and are dominated by it on OOS CAGR, Sharpe and MaxDD. Dropping those two
*dominated* sleeves gives the three-sleeve pruned book:

`commodity_trend` 25.2% + `risk_parity` 54.1% + `dual_momentum_equal` 20.7%:

- **14.76% OOS CAGR, 1.15 Sharpe, 20.12% MaxDD**, worst year **−7.28%**.

Crypto is also dominated on standalone CAGR/Sharpe/MaxDD by commodity trend,
but standalone dominance ignores correlation. `crypto_vol30` has only
**0.11–0.58** OOS correlation to the three kept sleeves. Retaining it gives the
**best diversified combination**:

`commodity_trend` 22.3% + `risk_parity` 47.8% + `dual_momentum_equal` 18.3% +
`crypto_vol30` 11.7%:

- **15.62% OOS CAGR, 1.14 Sharpe, 20.68% MaxDD**, worst year **−10.06%**.
- IS: **6.88% CAGR, 0.82 Sharpe, 12.16% MaxDD**.
- Full 2011-2026: **11.14% CAGR, 0.99 Sharpe, 20.68% MaxDD**.

The full survivor set and the pruned/best sets are shown side by side:

| Ensemble | Sleeves | IS CAGR | IS Sharpe | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS worst mo | Full CAGR | Full MaxDD |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| All survivors | 6 | 6.11% | 0.90 | 9.17% | 10.93% | 1.03 | 21.00% | -13.49% | -7.95% | 8.48% | 21.00% |
| Dominance-pruned | 3 | 4.68% | 0.60 | 12.67% | 14.76% | 1.15 | 20.12% | -7.28% | -7.68% | 9.58% | 20.12% |
| **Best (pruned + crypto)** | **4** | **6.88%** | **0.82** | **12.16%** | **15.62%** | **1.14** | **20.68%** | **-10.06%** | **-9.29%** | **11.14%** | **20.68%** |

### OOS correlation matrix (best ensemble)

| | `commodity_trend` | `risk_parity` | `dual_momentum_equal` | `crypto_vol30` |
|---|---:|---:|---:|---:|
| `commodity_trend` | 1.00 | 0.39 | 0.44 | 0.11 |
| `risk_parity` | 0.39 | 1.00 | 0.64 | 0.44 |
| `dual_momentum_equal` | 0.44 | 0.64 | 1.00 | 0.58 |
| `crypto_vol30` | 0.11 | 0.44 | 0.58 | 1.00 |

The crypto sleeve is the diversifier: its correlation to commodity trend is
only 0.11 and to risk parity 0.44. That is why it survives the portfolio test
even though it is dominated as a standalone. The full six-sleeve correlation
matrix is in the appendix.

### Four-fold walk-forward

There are no fitted parameters, so this is a four-fold chronological
walk-forward report rather than an anchored train/test fit. Every fold is
reported, including the weak first fold.

| Ensemble | Fold | CAGR | Sharpe | MaxDD | Worst yr |
|---|---|---:|---:|---:|---:|
| All survivors | 2011-01-03..2014-12-31 | 3.70% | 0.60 | 7.04% | 1.52% |
| All survivors | 2015-01-01..2018-12-31 | 8.58% | 1.17 | 9.17% | -5.19% |
| All survivors | 2019-01-01..2022-12-31 | 9.68% | 0.83 | 21.00% | -13.49% |
| All survivors | 2023-01-01..2026-12-04 | 12.23% | 1.33 | 8.53% | 2.72% |
| Dominance-pruned | 2011-01-03..2014-12-31 | 1.54% | 0.22 | 12.67% | -0.94% |
| Dominance-pruned | 2015-01-01..2018-12-31 | 7.91% | 1.00 | 10.93% | -5.42% |
| Dominance-pruned | 2019-01-01..2022-12-31 | 14.71% | 1.05 | 20.12% | -7.28% |
| Dominance-pruned | 2023-01-01..2026-12-04 | 14.83% | 1.28 | 11.36% | 6.67% |
| **Best** | **2011-01-03..2014-12-31** | **1.39%** | **0.22** | **11.18%** | **-0.80%** |
| **Best** | **2015-01-01..2018-12-31** | **12.66%** | **1.29** | **12.15%** | **-8.66%** |
| **Best** | **2019-01-01..2022-12-31** | **15.82%** | **1.06** | **20.68%** | **-10.06%** |
| **Best** | **2023-01-01..2026-12-04** | **15.43%** | **1.25** | **11.71%** | **3.03%** |

All four folds are positive, but the 2011-2014 fold is only **1.39% CAGR**.
That is the honest weak spot: the diversified book did very little while
commodities and trend were poor. The OOS strength is concentrated in the
2015-2018 and 2019-2026 folds.

---

## 5. Phase 3 — leverage frontier

### Method

The frontier applies a monthly volatility target to the **best ensemble** OOS
daily returns. At each month-end, trailing 20-session realized volatility sets
the next month's gross exposure:

`gross = min(leverage_cap, target_vol / realized_vol)`.

Leverage above 1.0x pays **7.5%** on the borrowed fraction. Leverage changes
are applied monthly; the underlying sleeve returns already include the shared
cost model. The mandated 1.0x/1.25x/1.5x/2.0x grid is in the second table
below. **Promotable leverage is ≤1.25x; 1.5x–2.0x rows are labelled
diagnostics.** The **1.15x** row is an extra interpolated point, not one of the
four grid steps; it is included because it is the tail-constrained point where
the Monte Carlo 95th-percentile drawdown is still just under 40%.

### Static leverage (best ensemble)

| Leverage | Avg gross | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | OOS worst mo | Years to recover a 50% DD |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1.00x | 1.00x | 15.62% | 1.14 | 20.68% | -10.06% | -9.29% | 4.78 |
| **1.15x** | **1.15x** | **16.65%** | **1.07** | **24.28%** | **-12.63%** | **-10.70%** | **4.50** |
| 1.25x | 1.25x | 17.32% | 1.03 | 26.61% | -14.34% | -11.63% | 4.34 |
| 1.50x (diagnostic) | 1.50x | 18.91% | 0.95 | 32.19% | -18.52% | -13.92% | 4.00 |
| 2.00x (diagnostic) | 1.99x | 21.71% | 0.86 | 42.36% | -26.62% | -18.53% | 3.53 |

The **+100% recovery fact**: after a 50% drawdown, the book must return
**+100%** just to get back to the old peak. The last column is the number of
years at that CAGR required for the +100% recovery, `ln(2) / ln(1 + CAGR)`.
At 1.0x the best ensemble needs **4.78 years**; at 1.25x, **4.34 years**; at
2.0x, **3.53 years**. Higher leverage shortens the arithmetic recovery time but
increases the chance of needing it.

### Vol-target / leverage grid (best ensemble, OOS)

| Vol target | Leverage cap | Avg gross | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | Years to recover a 50% DD |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10% | 1.00x | 0.88x | 11.34% | 1.04 | 18.31% | -4.99% | 6.45 |
| 10% | 1.25x | 0.99x | 11.06% | 0.96 | 20.31% | -4.34% | 6.61 |
| 10% | 1.50x | 1.08x | 10.86% | 0.92 | 21.46% | -5.53% | 6.73 |
| 10% | 2.00x | 1.18x | 10.95% | 0.90 | 21.99% | -5.85% | 6.67 |
| 15% | 1.00x | 0.97x | 14.31% | 1.10 | 20.26% | -8.09% | 5.18 |
| 15% | 1.25x | 1.16x | 14.82% | 0.99 | 25.27% | -9.51% | 5.02 |
| 15% | 1.50x | 1.31x | 14.72% | 0.92 | 27.85% | -8.81% | 5.05 |
| 15% | 2.00x | 1.53x | 13.97% | 0.83 | 31.26% | -9.79% | 5.30 |
| 20% | 1.00x | 0.99x | 15.05% | 1.11 | 20.69% | -10.06% | 4.94 |
| 20% | 1.25x | 1.22x | 16.38% | 1.01 | 25.58% | -12.14% | 4.57 |
| 20% | 1.50x | 1.42x | 16.99% | 0.93 | 30.61% | -13.49% | 4.42 |
| 20% | 2.00x | 1.74x | 16.93% | 0.83 | 36.90% | -13.62% | 4.43 |
| 25% | 1.00x | 1.00x | 15.33% | 1.12 | 20.68% | -10.06% | 4.86 |
| 25% | 1.25x | 1.24x | 16.69% | 1.00 | 26.61% | -14.34% | 4.49 |
| 25% | 1.50x | 1.47x | 17.95% | 0.93 | 30.61% | -16.61% | 4.20 |
| 25% | 2.00x | 1.87x | 18.88% | 0.83 | 40.28% | -19.50% | 4.01 |
| 30% | 1.00x | 1.00x | 15.44% | 1.13 | 20.68% | -10.06% | 4.83 |
| 30% | 1.25x | 1.25x | 16.95% | 1.01 | 26.61% | -14.34% | 4.43 |
| 30% | 1.50x | 1.49x | 18.17% | 0.93 | 32.20% | -18.52% | 4.15 |
| 30% | 2.00x | 1.93x | 20.11% | 0.84 | 40.18% | -22.26% | 3.78 |
| 35% | 1.00x | 1.00x | 15.54% | 1.13 | 20.68% | -10.06% | 4.80 |
| 35% | 1.25x | 1.25x | 17.06% | 1.02 | 26.61% | -14.34% | 4.40 |
| 35% | 1.50x | 1.49x | 18.46% | 0.94 | 32.19% | -18.52% | 4.09 |
| 35% | 2.00x | 1.96x | 20.51% | 0.84 | 41.30% | -25.23% | 3.72 |

The frontier is flat-to-modest because the best ensemble already runs at only
**13.58%** OOS volatility. Vol targeting at 10-15% often de-levers below 1.0x;
at 30-35% it simply pins the leverage cap. The best 1.25x grid point is
**17.06% CAGR, 1.02 Sharpe, 26.61% MaxDD** — a modest improvement over 1.0x,
not a transformation.

### High-CAGR diagnostics (not the recommendation)

| Book | Leverage | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr | MC 95th DD |
|---|---:|---:|---:|---:|---:|---:|
| `dual_momentum_equal` | 1.25x | 26.69% | 0.89 | 40.23% | -21.17% | 63.31% |
| `dual_momentum_equal` | 1.50x | 29.04% | 0.85 | 48.64% | -26.85% | — |
| `dual_momentum_equal` | 2.00x | 32.28% | 0.80 | 62.89% | -35.85% | — |
| `commodity_trend` | 1.25x | 18.94% | 0.79 | 35.25% | -7.41% | — |
| `crypto_trend` | 1.00x | 26.87% | 0.72 | 80.11% | -37.87% | 92.19% |
| `crypto_trend` | 1.25x | 23.14% | 0.66 | 87.10% | -46.56% | 97.12% |

These are the only routes to a 28%-ish CAGR, and every one requires a
drawdown that is not compatible with a diversified, tuition-withdrawal-aware
mandate. The `crypto_trend` 1.0x row here is 26.87% rather than the Phase-1
27.39% because the leverage overlay includes the pre-split boundary session;
that is a boundary effect, not a strategy change.

---

## 6. Monte Carlo

**Method:** 1,000 paths, stationary block bootstrap with **20-session blocks**
on the best ensemble's OOS daily returns, resampled to the same number of
sessions. Each path is compounded; CAGR is `final^(252/n) − 1`, and drawdown is
peak-to-trough on the synthetic equity path. This is a serial-correlation-aware
bootstrap, not an iid shuffle.

| Ensemble | Leverage | Median CAGR | 5th pct CAGR | Median MaxDD | 95th pct MaxDD |
|---|---:|---:|---:|---:|---:|
| All survivors | 1.00x | 11.04% | 4.57% | 17.61% | 28.80% |
| All survivors | 1.15x | 11.43% | 3.97% | 20.71% | 33.74% |
| All survivors | 1.25x | 11.68% | 3.57% | 22.80% | 36.87% |
| Dominance-pruned | 1.00x | 14.84% | 6.77% | 18.81% | 30.22% |
| Dominance-pruned | 1.15x | 15.77% | 6.46% | 21.97% | 35.10% |
| Dominance-pruned | 1.25x | 16.37% | 6.23% | 24.01% | 38.36% |
| **Best** | **1.00x** | **15.88%** | **7.11%** | **20.85%** | **34.71%** |
| **Best** | **1.15x** | **16.97%** | **6.82%** | **24.23%** | **39.94%** |
| **Best** | **1.25x** | **17.68%** | **6.60%** | **26.46%** | **43.58%** |

The tail is the point. At 1.15x the 95th-percentile drawdown is **39.94%** —
right at the 40% line. At 1.25x it is **43.58%**. The 1.0x book is the only one
with a comfortable tail cushion (**34.71%**). The 5th-percentile CAGR is still
positive at every leverage (**6.6–7.1%** for the best ensemble), which is a
useful sanity check.

---

## 7. Costs, slippage, yearly table and worst month

### Slippage sensitivity (best ensemble, OOS)

| Slippage | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst yr |
|---:|---:|---:|---:|---:|
| 0 bps | 15.62% | 1.14 | 20.68% | -10.06% |
| 5 bps | 15.34% | 1.12 | 20.84% | -10.26% |
| 10 bps | 15.07% | 1.10 | 20.99% | -10.45% |

The strategy is not cost-fragile. Adding 10 bps to every fill costs about
**0.55 pp** of OOS CAGR and **0.04** of Sharpe. The weighted implementation
cost of the best ensemble is roughly **30 bps/yr** before the slippage add-on:
commodity trend 49.7 bps, risk parity 20.1 bps, dual momentum equal 37.8 bps,
crypto 17.4 bps, at the stated weights.

### Year table — best ensemble, full 2011-2026

| Year | Return |
|---:|---:|
| 2011 | 3.33% |
| 2012 | -0.80% |
| 2013 | 3.34% |
| 2014 | -0.24% |
| 2015 | -0.70% |
| 2016 | 21.65% |
| 2017 | 45.79% |
| 2018 | -8.66% |
| 2019 | 11.59% |
| 2020 | 34.73% |
| 2021 | 33.01% |
| 2022 | -10.06% |
| 2023 | 15.11% |
| 2024 | 21.73% |
| 2025 | 21.28% |
| 2026 | 3.03% |

The book is not a single-year wonder, but it is also not smooth: 2011-2015
are essentially flat, 2017 is a +45.79% outlier driven by the crypto/dual-
momentum sleeves, and 2022 is the only double-digit losing year at **−10.06%**.
The OOS-only table is 2019-2026: 11.59%, 34.73%, 33.01%, −10.06%, 15.11%,
21.73%, 21.28%, 3.03%.

**Worst drawdown month.** The worst calendar month in the full sample is
**November 2026 at −9.29%**; in OOS the same month is the worst. The maximum
drawdown itself is **20.68%**, from the **2021-11-09** peak to the
**2022-09-26** trough, requiring **566 sessions (about 2.25 years)** to
recover. At 1.25x the historical MaxDD rises to **26.61%** and the worst month
to **−11.63%**.

---

## 8. What the reset actually proved

1. **New assets help, but mostly as small sleeves.** Crypto adds about
   **0.86 pp** of OOS CAGR to the diversified ensemble (15.62% vs 14.76%
   without it) and slightly lowers Sharpe (1.14 vs 1.15) while adding a little
   drawdown (20.68% vs 20.12%). Its value is the **0.11–0.58** correlation,
   not a standalone return claim.
2. **The pure inverse-vol mandate is bond-heavy.** Cross-asset trend on all
   assets at inverse-vol weights returns only **5.11%** OOS because duration
   dominates the risk budget. Capping or equal-weighting the trend book fixes
   that, but those are weighting changes, not the literal screen.
3. **Commodity trend is a regime sleeve.** It has a negative IS
   (**−5.09%**) and a strong OOS (**17.46%**). It earns its place through
   correlation, not through a stable standalone record.
4. **Risk-parity trend filtering hurt.** The 200-session filter lowered OOS
   CAGR from 8.81% to 6.91%, lowered Sharpe from 0.97 to 0.75, raised MaxDD
   from 17.84% to 23.74%, and doubled turnover.
5. **Dual momentum is the highest-CAGR engine.** Top-5 equal weight reaches
   **24.08%** OOS at 1.0x, but with **31.48%** MaxDD and **−15.43%** worst
   year. At 1.25x it reaches **26.69%** with **40.23%** MaxDD and a **63.31%**
   Monte Carlo tail drawdown. It is the only diversified-screen path that gets close to the 28% target,
   and the drawdown is the price.
6. **Leverage is not a free lunch.** The best ensemble's 1.25x frontier adds
   about **1.4–1.7 pp** of CAGR over 1.0x but raises the historical MaxDD from
   ~21% to ~27% and the Monte Carlo 95th-percentile drawdown from ~35% to
   ~44%.
7. **The 28% target is not defensible on a diversified basis.** The
   diversified best book tops out at **~16.6%** CAGR with a **~40%** tail
   drawdown (1.15x) or **~17.3%** with a **~44%** tail drawdown (1.25x). The
   only way to approach 28% is to concentrate in dual momentum (≈27% at 1.25x,
   ≈29% at the 1.5x diagnostic) or crypto (≈27% at 1.0x) and accept a
   **~40% to ~80%** historical drawdown.

**Recommendation:** if the mandate is diversified multi-asset exposure with a
sub-40% Monte Carlo tail drawdown, the **1.15x best ensemble** is the highest
defensible point: **~16.6% CAGR, ~24.3% historical MaxDD, ~39.9% tail
drawdown**. If the mandate is “highest CAGR at ≤1.25x regardless of
concentration,” the answer is the **dual-momentum top-5 equal-weight book at
1.25x**: **~26.7% CAGR, ~40.2% historical MaxDD**, with a **~63%** tail
drawdown and a **−21.2%** worst year. Those are different mandates; they should
not be conflated. No V10.1, execution, broker or settings edits were made.

---

## Appendix A — full six-sleeve OOS correlation

| | `trend_all` | `crypto_vol30` | `commodity_trend` | `risk_parity` | `risk_parity_trend` | `dual_momentum_equal` |
|---|---:|---:|---:|---:|---:|---:|
| `trend_all` | 1.00 | 0.25 | 0.44 | 0.78 | 0.94 | 0.56 |
| `crypto_vol30` | 0.25 | 1.00 | 0.11 | 0.44 | 0.40 | 0.58 |
| `commodity_trend` | 0.44 | 0.11 | 1.00 | 0.39 | 0.53 | 0.44 |
| `risk_parity` | 0.78 | 0.44 | 0.39 | 1.00 | 0.85 | 0.64 |
| `risk_parity_trend` | 0.94 | 0.40 | 0.53 | 0.85 | 1.00 | 0.64 |
| `dual_momentum_equal` | 0.56 | 0.58 | 0.44 | 0.64 | 0.64 | 1.00 |

## Appendix B — best-ensemble static leverage vs vol-target grid

The static table is the cleanest leverage diagnostic. The vol-target grid is
in Section 5. The static 1.15x and 1.25x rows are the only promotable leverage
points; 1.5x and 2.0x are diagnostics. At 1.15x the Monte Carlo 95th-percentile
drawdown is **39.94%**; at 1.25x it is **43.58%**.

## Appendix C — reproducibility

- Data: `data/yahoo_all/*.csv` (adjusted Yahoo snapshot, 2010-2026).
- Runner: `tools/v12_reset_runner.py`.
- Output: `python tools/v12_reset_runner.py --output scratch/v12_results.json`.
- Session clock: SPY dates; crypto sampled on US sessions only.
- Start/split/end: 2011-01-03 / 2019-01-01 / 2026-12-04.
- Costs: shared `CostModel`; slippage 5 and 10 bps re-runs in Section 7.
- Monte Carlo: 1,000 paths, 20-session block bootstrap, seed 20261206.
- No orders, no broker calls, no credentials, no V10.1/settings edits.
