# Strategy V11-BLEND — V10.1 + trend ensemble with V6 compounding rules

**Status:** research only. **Not live, not paper-eligible, no orders, no
credentials.** This track blends around V10.1; it does not edit V10.1, the
execution path, the broker integration or any live setting.

**Data:** real Yahoo Finance daily adjusted OHLCV only, 2010-01-04 through
2026-12-02. Sleeve A uses `data/yahoo_v10` (QQQ, TQQQ, QLD, BIL, SPY). Sleeve B
uses the 17-ETF snapshot in `data/yahoo`. No synthetic price series, no
back-filled tickers, no year-specific tuning.

---

## 1. Verdict

The blend is **worth running for risk-adjusted reasons, not for raw CAGR**.

- The best 1.0x blend is the **risk-parity blend**. It delivers **22.35% OOS
  CAGR, 1.13 OOS Sharpe and 25.97% OOS MaxDD**, versus V10.1 alone at **29.31%
  OOS CAGR, 0.82 Sharpe and 39.59% MaxDD**. It cuts the out-of-sample drawdown
  by 13.6 points and lifts Sharpe by 0.31, at the cost of 7.0 CAGR points.
- The best **policy-allowed levered** blend is the same risk-parity book at
  **1.25x gross**: **25.52% OOS CAGR, 1.05 Sharpe and 31.81% OOS MaxDD**. It
  passes the 40% drawdown cap and the 1.0 Sharpe gate, and both OOS halves are
  positive. It does **not** reach 28% CAGR.
- Only the **1.5x diagnostic** reaches 28.45% OOS CAGR. It is labelled
  **DIAGNOSTIC ONLY — NOT PROMOTABLE** by the track rules. Its MaxDD (37.32%)
  is inside the cap, but its exact OOS Sharpe is **0.998** (1.00 rounded),
  which misses the 1.0 gate, and the rung is outside policy anyway.
- The V6 compounding overlay **does not help this blend**. Applied at sleeve
  level, the +8% breakeven ratchet and the 2.5 x ATR(14) chandelier are too
  tight for a diversified sleeve; they whipsaw the book into cash and drop OOS
  Sharpe to roughly 0.5. It is reported below as a failed test, not as a
  candidate.
- The two sleeves' monthly returns are positively correlated (**0.544 full,
  0.455 OOS**). The drawdown benefit is therefore not from negative
  correlation; it comes from different return magnitudes and different failure
  timing (V10.1's 2022 loss versus the trend book's 2022 gain).

**Recommendation:** paper A/B the **1.0x risk-parity blend** against V10.1
first. Treat **1.25x** as an optional second rung only after an explicit
margin-interest and tuition-withdrawal review. Do not run 1.5x. V10.1 remains
the only live strategy until a blend passes a paper A/B.

---

## 2. Sleeves and method

### 2.1 Sleeve A — V10.1 (unchanged)

The existing V10.1 simulator is used without modification:

- QQQ above/below SMA200 with the fixed 1.25% re-entry buffer;
- the fixed 20-day volatility ladder selecting TQQQ / QLD / QQQ / BIL;
- cash-only, **1.0x gross**, no margin;
- RTH-close decision at session N, fill at session N+1 open;
- the shared `CostModel` with commissions, SEC/TAF, half-spread, square-root
  impact, volume participation cap and the micro-cent backtest tick.

The only new input is the real V10.1 comparison cache (`data/yahoo_v10`). The
ladder, buffer, universe and execution rules are not touched.

### 2.2 Sleeve B — V11-T trend book

The selected trend book is re-implemented from its track definition:

- at session N, `r_i(N) = close_i(N) / close_i(N - 185) - 1`;
- eligible names must have 185 sessions of history, be inside their real
  inception window, and have `r_i(N) > 0`;
- rank descending, tie-break by ticker, hold the top 8;
- equal weight **1/n across the names actually held** (not 1/8 with idle cash);
- rebalance on the last session of each calendar month;
- decision at the session-N close, fill at session-N+1 open;
- cash when nothing trends;
- 1.0x gross, no leverage, same `CostModel`.

The re-implementation measures **12.57% full CAGR / 0.91 Sharpe / 22.52%
MaxDD** and **16.52% continuous-slice OOS CAGR / 1.05 Sharpe / 22.52% MaxDD**.
A fresh $250,000 restart on 2019-01-01 gives **15.65% / 1.00 / 22.52%**, which
matches the track's ~15.7% OOS headline. The small differences from the
published 16.16% are integer-share and rebalance-rounding differences, not a
different signal.

### 2.3 Blend overlay

The blend is a **monthly return-space overlay** on the two daily sleeve equity
curves:

- sleeve returns already include their own trading costs;
- at each month-end the blend rebalances to the target sleeve weights;
- the overlay charges **5 bps per unit of sleeve turnover** to move capital
  between sleeves;
- weights sum to **1.0 in the unlevered tests**; no sleeve runs above 1.0;
- metrics use daily blended equity: CAGR, annualised daily Sharpe and daily
  peak-to-trough MaxDD. Calendar-year returns come from the same daily curve.

OOS is **2019-01-01 → 2026-12-02**. The two OOS halves are **2019-2022** and
**2023-2026**. The full run is **2010-01-04 → 2026-12-02**. No variant is
selected or tuned on an individual year.

### 2.4 Sleeve baselines

| Book | Full CAGR | Full Sharpe | Full MaxDD | Continuous OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year |
|---|---:|---:|---:|---:|---:|---:|---:|
| V10.1 | 28.22% | 0.82 | 47.74% | 29.31% | 0.82 | 39.59% | -22.11% (2022) |
| Trend book | 12.57% | 0.91 | 22.52% | 16.52% | 1.05 | 22.52% | +4.44% (2022) |

A fresh 2019 restart gives V10.1 **29.48% / 0.82 / 39.56%** and the trend book
**15.65% / 1.00 / 22.52%**. The blend tables below use the continuous slice so
that the blend is measured as one continuous account.

Monthly-return correlation between the sleeves: **0.544 full period, 0.455
OOS**.

---

## 3. Fixed blends (no leverage)

Weights are **A / B**, where A is V10.1 and B is the trend book. Monthly
rebalance, gross = 1.0.

| Blend A/B | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst year | Full CAGR | Full Sharpe | Full MaxDD | Full worst year | OOS halves 2019-22 / 2023-26 | Gate |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **30 / 70** | 21.82% | **1.02** | 27.60% | -3.22% (2022) | 18.31% | 0.94 | 27.60% | -6.44% (2011) | +23.70% / +20.52% | **PASS** |
| 50 / 50 | 24.69% | 0.95 | 30.68% | -8.50% (2022) | 21.68% | 0.90 | 30.68% | -9.62% (2011) | +25.97% / +23.85% | fail Sharpe |
| 70 / 30 | 27.00% | 0.89 | 33.55% | -13.89% (2022) | 24.64% | 0.87 | 36.33% | -13.89% (2022) | +27.69% / +26.58% | fail Sharpe |
| **Risk parity** | 22.35% | **1.13** | **25.97%** | -4.98% (2022) | 17.52% | 0.96 | **25.97%** | -8.67% (2011) | +21.50% / +23.41% | **PASS** |
| Drawdown-aware | 23.34% | 0.84 | 34.09% | -12.54% (2022) | 21.45% | 0.82 | 34.09% | -13.24% (2011) | +24.82% / +22.28% | fail Sharpe |

The fixed 30/70 and the risk-parity blend are the only 1.0x candidates that
clear all gate tests. Risk parity dominates 30/70 on OOS CAGR (22.35% vs
21.82%), Sharpe (1.13 vs 1.02) and MaxDD (25.97% vs 27.60%). It is the best
1.0x blend.

### 3.1 Risk parity

At each month-end, weight each sleeve inversely to its trailing **63-session**
realised volatility, then cap A at **20-80%** and give the remainder to B. If
either sleeve lacks 63 sessions, the blend falls back to 50/50. The rule
therefore does not need an arbitrary fixed weight and adapts to the fact that
V10.1 is the higher-volatility sleeve.

### 3.2 Drawdown-aware

The base is 50/50. When sleeve A's own running drawdown falls below **-15%**,
shift 20 points from B to A (target 70/30). Return to 50/50 once A recovers
above **-10%** (a 5-point hysteresis band to avoid month-end whipsaw). This is
the "buy the dip in the levered sleeve" test. It raises OOS CAGR to 23.34% but
also raises MaxDD to 34.09% and lowers Sharpe to 0.84, so it fails the Sharpe
gate. Buying the dip in V10.1 does work on return, but not enough to justify the
extra drawdown.

---

## 4. V6 compounding rules on the blend

The V6 overlay was tested on the 30/70, 50/50 and 70/30 base blends:

- **Pyramiding:** add 25% to a sleeve's current allocation when that sleeve is
  **+10%** over its entry, and again at **+20%**, funded from the other sleeve
  so total gross never exceeds 1.0.
- **Breakeven ratchet:** once a sleeve is **+8%** over entry, arm a stop at
  that entry.
- **Chandelier exit:** exit a sleeve to cash when its close is below its
  post-entry peak minus **2.5 x ATR(14)**.
- A stopped sleeve re-enters at a later month-end only when its own 20-session
  return is positive.
- All triggers and stops are evaluated at the monthly blend rebalance. ATR(14)
  is computed on daily sleeve equity changes, and the breakeven stop uses the
  original entry (a pyramid add does not reset it).

| V6 base | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst year | Full CAGR | Full Sharpe | Full MaxDD | Avg gross | Min gross |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 / 70 | 8.81% | 0.49 | 34.13% | -20.78% (2026) | 9.74% | 0.53 | 34.33% | 0.862 | 0.000 |
| 50 / 50 | 11.54% | 0.53 | 35.87% | -20.59% (2026) | 11.82% | 0.55 | 37.57% | 0.862 | 0.000 |
| 70 / 30 | 13.69% | 0.55 | 36.42% | -22.19% (2026) | 14.04% | 0.57 | 42.48% | 0.842 | 0.000 |

**Result: reject.** Every V6 row loses both CAGR and Sharpe relative to its
same-weight base, and the 70/30 overlay even breaches the 40% full-run
drawdown cap (42.48%). The reason is mechanical: a 2.5 x ATR(14) trailing stop
on a diversified sleeve is only about a 2-3% trail, so normal noise stops the
sleeve out. The breakeven ratchet then locks in a cash position and the
20-session re-entry filter misses the recovery. The average gross falls to
84-86% and the book spends part of the sample in 100% cash. V6 works on
individual positions; applied to a sleeve it is a whipsaw machine.

---

## 5. Leverage frontier on the best blend

The best 1.0x blend is risk parity. The frontier scales both sleeves to the
stated gross, charges **7.5% annual margin interest** on the borrowed part
daily, and rebalances the underlying sleeve weights as before. 1.5x is a
**labelled diagnostic**, not a promotable setting.

| Gross | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst year | OOS halves 2019-22 / 2023-26 | OOS margin interest | Full margin interest | Full CAGR | Full Sharpe | Full MaxDD | Status |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| **1.00x** | 22.35% | **1.13** | **25.97%** | -4.98% | +21.50% / +23.41% | $0 | $0 | 17.52% | 0.96 | 25.97% | **PROMOTABLE** |
| **1.25x** | 25.52% | **1.05** | **31.81%** | -8.06% | +24.41% / +26.90% | $386,366 | $470,925 | 19.43% | 0.88 | 31.81% | **PROMOTABLE** |
| 1.50x | 28.45% | 1.00 | 37.32% | -11.08% | +27.07% / +30.17% | $939,181 | $1,115,795 | 21.10% | 0.83 | 37.32% | **DIAGNOSTIC ONLY — NOT PROMOTABLE** |

The margin line is not cosmetic. At 1.25x the OOS interest bill is **$386,366**
on a $250,000 starting book (154% of initial capital over 7.9 years); at 1.5x it
is **$939,181** (376% of initial). The frontier is still profitable after that
carry because the blended edge is strong, but the interest is a real cash drag
and must be funded, not ignored.

**Highest CAGR inside policy:** **25.52% at 1.25x**. The 28% goal is not
reachable at 1.0x or 1.25x. The only 28%+ row is the 1.5x diagnostic at
28.45%, and it is not promotable under this track's rules.

---

## 6. Year-by-year: best blend vs V10.1 and the trend book

The best blend is **risk parity at 1.0x**. All figures are full-run calendar
years on the same continuous account. The OOS years are 2019-2026.

| Year | Risk-parity blend | V10.1 | Trend book | Blend minus V10.1 |
|---:|---:|---:|---:|---:|
| 2010 | +10.69% | +16.63% | +8.84% | -5.94 pp |
| 2011 | **-8.67%** | -18.51% | -2.12% | +9.84 pp |
| 2012 | +20.35% | +25.95% | +8.51% | -5.60 pp |
| 2013 | +49.95% | +114.48% | +31.44% | -64.53 pp |
| 2014 | +19.39% | +44.38% | +13.06% | -24.99 pp |
| 2015 | +2.13% | -1.31% | +3.39% | +3.44 pp |
| 2016 | +2.15% | -1.25% | +10.62% | +3.40 pp |
| 2017 | +34.84% | +117.33% | +16.20% | -82.49 pp |
| 2018 | +2.55% | +11.14% | -1.56% | -8.59 pp |
| 2019 | +24.81% | +38.63% | +21.87% | -13.82 pp |
| 2020 | +33.45% | +54.30% | +23.75% | -20.85 pp |
| 2021 | +35.87% | +66.78% | +26.31% | -30.91 pp |
| 2022 | **-4.98%** | -22.11% | +4.44% | +17.13 pp |
| 2023 | +38.05% | +100.18% | +5.58% | -62.13 pp |
| 2024 | +26.63% | +56.90% | +18.51% | -30.27 pp |
| 2025 | +22.93% | +1.47% | +23.39% | +21.46 pp |
| 2026 | +5.09% | -14.05% | +6.90% | +19.14 pp |

The blend's worst full year is **2011 at -8.67%**; its worst OOS year is
**2022 at -4.98%**. It gives up a great deal of V10.1's 2013/2017/2023 upside
but turns the two V10.1 disaster years (2011, 2022) into much smaller losses,
and it is positive in 2026 when V10.1 is down 14%.

### OOS year detail

| Year | Risk-parity blend | V10.1 | Trend book |
|---:|---:|---:|---:|
| 2019 | +24.81% | +38.63% | +21.87% |
| 2020 | +33.45% | +54.30% | +23.75% |
| 2021 | +35.87% | +66.78% | +26.31% |
| 2022 | -4.98% | -22.11% | +4.44% |
| 2023 | +38.05% | +100.18% | +5.58% |
| 2024 | +26.63% | +56.90% | +18.51% |
| 2025 | +22.93% | +1.47% | +23.39% |
| 2026 | +5.09% | -14.05% | +6.90% |

The full-run 2019 figure differs slightly from the fresh-restart OOS figure
because the continuous account carries 2018 capital into the year.

---

## 7. Gate check

Gate: MaxDD <= 40%; OOS CAGR as high as possible; OOS Sharpe >= 1.0; both OOS
halves positive; every year reported; no year-specific tuning.

| Gate | Requirement | Risk parity 1.0x | Risk parity 1.25x |
|---|---|---:|---:|
| OOS MaxDD | <= 40% | **25.97% PASS** | **31.81% PASS** |
| OOS CAGR | as high as possible; not required to be 28% | 22.35% | **25.52%** |
| OOS Sharpe | >= 1.0 | **1.13 PASS** | **1.05 PASS** |
| Both OOS halves positive | yes | **+21.50% / +23.41% PASS** | **+24.41% / +26.90% PASS** |
| Year-by-year reported | yes | **PASS** | **PASS** |
| 1.5x diagnostic | not promotable | — | OOS 28.45% / 37.32%; exact Sharpe 0.998 |

The 1.0x and 1.25x risk-parity blends both clear the numeric gate. The 1.25x
rung is the higher-CAGR choice; the 1.0x rung is the higher-Sharpe, lower-
drawdown choice. Neither reaches 28% OOS CAGR. That is the honest result: the
blend converts V10.1's return advantage into a much better drawdown and Sharpe
profile, but it does not manufacture the missing 28% without the prohibited
1.5x rung.

---

## 8. Is the blend worth running instead of V10.1 alone?

**On raw CAGR, no.** V10.1 is still the return engine: 29.31% continuous OOS
CAGR versus 22.35% for the 1.0x blend and 25.52% for the policy-allowed 1.25x
blend. If the only objective is the highest terminal equity, V10.1 wins.

**On survivability and risk-adjusted return, yes.** The 1.0x risk-parity blend
cuts OOS MaxDD from 39.59% to 25.97%, raises OOS Sharpe from 0.82 to 1.13,
turns V10.1's -22.11% 2022 into -4.98%, and still compounds at 22.35% OOS. The
1.25x rung keeps the drawdown at 31.81% and gets to 25.52% with a 1.05 Sharpe.
For a tuition-funded account that cannot afford to sell into a 40-48% trough,
that is a materially better operating point.

The blend's correlation is positive (0.455 OOS), so this is not a
negative-correlation free lunch. It is a **failure-mode** improvement: V10.1's
worst years are the trend book's better years, and the risk-parity weighting
keeps the blend from being dominated by the more volatile sleeve.

**Final recommendation:** keep V10.1 intact and keep it live. Paper A/B the
**1.0x risk-parity blend** as the primary challenger. Consider **1.25x** only
after an explicit review of the $386k OOS margin bill and the withdrawal
schedule. Do not promote the 1.5x diagnostic. The blend is worth running, but
it is not a 28%-CAGR replacement for V10.1.

---

## 9. Reproduction

From the repository root:

```bash
python tools/v11_blend_runner.py --json /tmp/v11_blend.json
```

The runner reads `data/yahoo` (17 trend ETFs) and `data/yahoo_v10` (V10.1
comparison cache). If the V10 cache is missing it downloads the five real Yahoo
CSVs automatically. It prints the full JSON payload with every table in this
document: sleeve baselines, fixed blends, risk parity, drawdown-aware, the three
V6 overlays, the leverage frontier, yearly returns and monthly-return
correlations.

The V10.1 sleeve is the repository's existing `V10Simulator`; the trend sleeve
and the blend overlay are research-only code in `tools/v11_blend_runner.py`.
Nothing in `trading/services`, execution, broker or settings was edited.

---

## 10. Limitations

- **Selection-optimistic OOS.** The OOS window was also used to choose among
  the blend variants. The fixed 30/70 and risk-parity rows are close enough on
  Sharpe that the ranking is not driven by one lucky year, but this is not a
  fresh holdout.
- **Sleeve-level V6 stops.** The V6 rules are single-position rules. Applying
  the chandelier to a diversified sleeve is the most literal reading of the
  brief, but it is also why the overlay failed. A position-level implementation
  would need daily holdings for both sleeves and is out of scope here.
- **Monthly overlay costs are an estimate.** The blend charges 5 bps per unit
  of sleeve turnover. The sleeves' own internal costs are exact within the
  shared `CostModel`; the cross-sleeve transfer cost is a conservative
  approximation.
- **Margin interest uses the shared 7.5% annual rate.** A different broker rate
  changes the 1.25x result. The 1.0x headline is unaffected.
- **Trend book reimplementation.** The published track's 16.16% OOS is close
  to this runner's 16.52% continuous slice / 15.65% fresh restart, but not
  identical because of integer-share rounding and rebalance mechanics.
- **No live wiring.** This track produces research numbers only. No strategy
  choice, live setting, broker code or execution path is changed.
