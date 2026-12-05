# Strategy V11R — risk-adjusted robust book

**Status:** research only. This is a separate backtest host in
`tools/v11_robust_runner.py`; it does not import, edit, dispatch through, or
relax V10.1. No orders were placed and no credentials were touched. V10.1
remains the live strategy.

## 1. Verdict against the targets

| Target | Required | V11R aggregate out-of-sample | Result |
|---|---:|---:|---|
| Sortino | > 2.00 | **0.42** | **FAIL** |
| Calmar | > 1.50 | **0.25** | **FAIL** |
| Max drawdown | <= 25% | **13.22%** | **PASS** |
| Every fold positive | where possible | 3 of 4 positive | **FAIL** (2015-2016) |

The honest result is that the robust book **does not meet the Sortino or Calmar
targets**. The drawdown target is met on the aggregate and in the Monte Carlo
95th-percentile drawdown. The shortfall is not hidden with leverage: the book is
cash-only, gross exposure is capped at 1.00x, and no leveraged ETF is used.

## 2. Data and universe

* Source: the 17 real ETF snapshots in `data/yahoo`, last session 2026-12-02.
* Regime series: SPY.
* Satellite universe: the other 16 ETFs (`QQQ IWM EFA TLT GLD XLE XLF XLK XLV
  XLI XLP XLU XLB XLRE XLY XLC`).
* `BIL` and `SGOV` are **not present** in the snapshot, so hostile-regime
  satellite allocation is **uninvested cash at 0%**. No synthetic cash series
  was created.
* Prices are total-return adjusted by the existing loader; membership starts at
  each ETF's real first bar (XLC 2018-06-19, XLRE 2015-10-08).
* No survivorship bias is introduced by the ETF list; all 17 names are real
  current listings and none is backfilled before inception.

## 3. One configuration, fixed before the final run

| Item | Setting |
|---|---|
| Satellite selection | 200-session total-return momentum, top 10 |
| Selection cadence | every 21 sessions |
| Rank buffer | hold an existing name while it remains in the top 15 |
| Eligibility | price >= $1, 20-day dollar volume >= $1m, finite 20/200/ATR history |
| Sizing | inverse 20-session realised vol, normalised to target gross |
| Target gross | 1.00 x drawdown ladder; hard cap 1.00x, $0 margin |
| Position risk cap | `weight x vol20 <= 1.75%` |
| Max single weight | 15% |
| Max sector weight | 25% |
| Regime | SPY close > SMA200(200) **and** SPY vol20 <= trailing 80th percentile |
| Stop | `max(entry x 0.95, peak_close - 2.5 x ATR14_at_entry)` |
| Profit target | none; the trailing ATR stop is the exit |
| Execution | session-N close decision -> session-N+1 open fill |
| Costs | existing `CostModel` + **5 bps explicit slippage per execution**, **$0 commission** |
| Leverage | none; cash-only |
| Monte Carlo | 1,000 bootstrap runs, seed 11011 |

Standard lookbacks only are used: 20-session volatility, 200-session trend /
momentum, and ATR(14). The ATR unit in the trail is fixed at entry so a falling
ATR does not tighten the stop inside the same trade.

### Change log before the final measurement

The first draft used 50-session selection momentum, a current-ATR trail and
7.5 bps explicit slippage. A review found excessive turnover and stop churn, so
the final a priori configuration uses 200-session momentum with a rank buffer,
the entry ATR as the trail unit, and 5 bps explicit slippage (the low end of the
allowed 5-10 bps for liquid ETFs). The targets were **not** used to choose these
values, and all four folds were rerun after the change. The resulting strategy
still fails both risk-adjusted targets.

## 4. Spec-to-implementation map

| Specification | Implementation |
|---|---|
| Size each satellite inversely to 20-session realised volatility | `_target_weights` uses `1 / vol20`, normalised to the current gross target |
| Cap each position's risk at 1.5-2.0% per trade | `min(weight, 1.75% / vol20)` plus the 15% single-name cap; binding frequency reported below |
| Drawdown de-leveraging in steps | 100% at 0-5% DD, 75% at 5-10%, 50% at 10-15%, 25% beyond 15%; checked on the close and applied to the next-open book |
| Long only when SPY > SMA200 | `_spy_regime` requires `SPY close > SPY SMA200` |
| SPY 20-session vol below its 80th percentile | Expanding trailing percentile over all finite SPY vol20 observations, minimum 252 observations; no future values |
| Hostile regime goes to BIL/SGOV or cash | Target book becomes empty; BIL/SGOV absent, so proceeds sit in cash at 0% |
| Hard stop -5% from entry or 2.5x ATR(14) trailing, whichever is tighter | `max(entry * 0.95, peak_close - 2.5 * ATR14_at_entry)`; close at or below the stop is an exit |
| Let winners run; no fixed profit target | No profit target. The trailing stop is the only winner exit |
| Exits execute on the next open | A close-N signal becomes a pending order consumed at the N+1 open |
| Walk-forward 70/30 folds | Four anchored folds: 2010-2014 / 2015-2016, 2010-2016 / 2017-2018, 2010-2018 / 2019-2022, 2010-2022 / 2023-2026 |
| Monte Carlo monthly bootstrap 1,000x | `_monte_carlo` resamples the aggregate OOS monthly return sequence with seed 11011 |
| Existing cost model plus 5-10 bps slippage, $0 commission | Existing spread/impact/regulatory model plus 5 bps extra on every fill; commission is zero |
| No parameter sweeps | One final configuration; the pre-final change is recorded above |
| No leverage above 1.25x; no leveraged ETFs | Gross is capped at 1.00x and all 16 satellites are unleveraged ETFs |

## 5. Walk-forward fold table

The folds are anchored and the test windows are contiguous, so the aggregate
out-of-sample period is simply 2015-01-02 through 2026-12-02. Train metrics use
the anchored history from 2010; they are shown for completeness because the
strategy has no fitted parameters.

| Fold | Train | Test | Test CAGR | Test Sortino | Test Calmar | Test MaxDD |
|---|---|---|---:|---:|---:|---:|
| 1 | 2010-2014 | 2015-2016 | **-3.82%** | **-0.51** | **-0.29** | 13.22% |
| 2 | 2010-2016 | 2017-2018 | 5.89% | 1.01 | 0.77 | 7.65% |
| 3 | 2010-2018 | 2019-2022 | 4.04% | 0.44 | 0.55 | 7.37% |
| 4 | 2010-2022 | 2023-2026 | 4.91% | 0.61 | 0.63 | 7.86% |

| Train window | Train CAGR | Train Sortino | Train Calmar | Train MaxDD |
|---|---:|---:|---:|---:|
| 2010-2014 | 3.54% | 0.44 | 0.43 | 8.26% |
| 2010-2016 | 1.38% | 0.19 | 0.10 | 13.22% |
| 2010-2018 | 2.36% | 0.33 | 0.18 | 13.22% |
| 2010-2022 | 2.88% | 0.37 | 0.22 | 13.22% |

### Aggregate

| Window | CAGR | Sharpe | Sortino | Calmar | MaxDD | Total return |
|---|---:|---:|---:|---:|---:|---:|
| Aggregate OOS 2015-2026 | 3.26% | 0.53 | 0.42 | 0.25 | 13.22% | 46.48% |
| Full 2010-2026 | 3.34% | 0.55 | 0.43 | 0.25 | 13.22% | 74.24% |

The full-run $250,000 grows to $435,603. The aggregate OOS window starts from
the 2014 year-end equity, not a fresh $250,000.

## 6. Monte Carlo summary

Monthly return sequence, 1,000 bootstrap resamples, deterministic seed 11011.

| Sample | Median CAGR | 5th-pct CAGR | 95th-pct CAGR | Median MaxDD | 95th-pct MaxDD |
|---|---:|---:|---:|---:|---:|
| Aggregate OOS (144 months) | 3.29% | 0.38% | 6.09% | 11.64% | **21.26%** |
| Full run (204 months) | 3.34% | 0.82% | 5.86% | 12.30% | **22.32%** |

The 5th-percentile CAGR is positive in both samples. The 95th-percentile
drawdown stays below the 25% target, but the return distribution is far too
weak for the Sortino and Calmar targets.

## 7. Trade and cost statistics

| Statistic | Value |
|---|---:|
| Executions | 2,702 |
| Closed trades | 1,290 |
| Wins / losses | 657 / 633 |
| Win rate | 50.9% |
| Profit factor | 1.50 |
| Average holding period | 26.4 sessions |
| Annualised turnover | 11.49x |
| Average gross exposure | 0.505x |
| Maximum gross exposure | 1.000x |
| Average names held | 5.58 |

| Cost line | USD | % of initial |
|---|---:|---:|
| Commission | $0.00 | 0.00% |
| Regulatory (SEC/TAF) | $998.17 | 0.40% |
| Spread + market impact | $31,898.58 | 12.76% |
| Explicit slippage (5 bps) | $31,483.02 | 12.59% |
| **Total** | **$64,379.77** | **25.75%** |

The explicit-slippage line is a subset of total slippage; it is not added twice
to the total.

Exit reasons: trailing ATR stop 682, regime exit 279, rebalance trim 317, hard
-5% stop 12. The trailing stop does most of the exit work, as the mandate
intends, but it also drives the high turnover and cost load.

## 8. Risk-control binding diagnostics

| Diagnostic | Value |
|---|---:|
| Sizing events | 1,720 |
| Position-risk cap binding events | 150 |
| **Risk-cap binding frequency (sizing)** | **8.72%** |
| Position-days | 23,759 |
| Position-days at the risk cap | 1,207 |
| **Risk-cap binding frequency (position-days)** | **5.08%** |
| Favorable regime sessions | 3,070 (72.17%) |
| Hostile regime sessions | 1,184 (27.83%) |
| Stop exits | 694 |
| Regime exits | 279 |
| Drawdown ladder: 100% / 75% / 50% / 25% sessions | 3,194 / 934 / 126 / 0 |

The 1.75% risk cap is active but not dominant: it binds on about one in twelve
sizing decisions and about one in twenty position-days. The drawdown ladder
spends most sessions at full gross, with the 75% rung used during the deeper
pullbacks and the 50% rung used briefly.

## 9. Limitations and honest caveats

* The 2015-2016 fold is negative. The aggregate is carried by the later three
  folds, especially 2017-2018 and 2023-2026.
* The strategy is cash-only and unleveraged. It never uses the 1.25x allowance.
* No BIL/SGOV data exists, so hostile-regime cash earns 0%.
* The ETF momentum signal plus a tight 2.5x ATR trail produces high turnover;
  costs consume about 25.75% of initial capital over the full run.
* The work is measured on real repository snapshots only. There is no synthetic
  data, no order path, and no live-settings change.

## 10. Explicit verdict

**Sortino > 2.0: NOT MET.** Aggregate out-of-sample Sortino is **0.42**.

**Calmar > 1.5: NOT MET.** Aggregate out-of-sample Calmar is **0.25**.

The only target met is **MaxDD <= 25%** (13.22% aggregate; 21.26% at the Monte
Carlo 95th percentile). The book should not be promoted on these numbers.
