# Strategy V14-QQQL — levered QQQ via margin

**Status:** research only. Not live, not paper-eligible, no orders placed, no
broker or settings changes. This track does not modify V10.1, the execution
path, the V11 engine or any live credential.

**Data:** `data/yahoo`, real adjusted prices 2010-01-04 → 2026-12-02 for QQQ,
SPY, TLT, GLD and the 17-ETF trend universe. No synthetic data, no back-filled
tickers, no TQQQ snapshot in this checkout.

---

## 1. Verdict: the target is not met

**CAGR >= 30% with MaxDD <= 35% is NOT MET.**

The unlevered monthly SMA200 gate on QQQ earns **13.62% CAGR with a 28.56%
maximum drawdown**. Margin leverage raises the return but raises the drawdown
faster:

- **1.8x gross:** 18.19% CAGR, **47.76%** MaxDD.
- **2.6x gross:** 21.40% CAGR, **63.91%** MaxDD.
- The leverage scan peaks at **23.10% CAGR at 3.5x with 78.96% MaxDD**. At
  4.0x the return is slightly lower (23.08%) and the drawdown is 86.07%.
- Beyond 4x the book is destroyed: 4.5x is 22.28% CAGR / 92.38% MaxDD, 5.0x is
  20.67% / 97.96%, and 6.0x and 8.0x hit zero equity (ruin) in 2020 and 2011.

There is no tested gross exposure that reaches even the 30% rung, let alone
40% or 50%. The highest CAGR tested inside the 35% drawdown limit is **1.2x at
14.88% CAGR / 33.67% MaxDD**; it misses the return target by more than half.

This is not a tuning failure. The brief's signal is fixed (monthly QQQ above
SMA200) and was not changed after seeing results. The arithmetic is simply
brutal: a 13.62% unlevered book needs roughly **3.68x** to reach 30% before
volatility drag and **5.31x** to reach 40% before drag, while borrowing is
charged at 7.5%. Realised leverage at that level does not deliver the linear
return; it delivers a near-total loss.

**Margin is the conservative proxy here.** There is no futures snapshot in the
repository, so the levered sleeve borrows at the pinned **7.5%** annual margin
rate. Futures financing would be cheaper, but even free leverage does not
rescue the target: 1.8x with zero financing would only be about
`1.8 × 13.62% = 24.52%` before volatility drag, and the 30% rung still needs
about 2.2x with no financing cost — a leverage that already produces a 56%
drawdown in the margin run.

---

## 2. Data provenance and universe

The core leverage test uses four real series:

| Ticker | First bar | Last bar | Rows | Role |
|---|---|---|---:|---|
| QQQ | 2010-01-04 | 2026-12-02 | 4,255 | levered sleeve |
| SPY | 2010-01-04 | 2026-12-02 | 4,255 | broad-market reference |
| TLT | 2010-01-04 | 2026-12-02 | 4,255 | trend-book member |
| GLD | 2010-01-04 | 2026-12-02 | 4,255 | trend-book member |

The blend sleeve uses the full 17-ETF snapshot:
`SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC`.
XLRE starts on 2015-10-08 and XLC on 2018-06-19; neither is back-filled.

All prices go through the repository's own `load_yahoo_csv` loader, which
applies the adjusted-close factor to the open, high and low as well as the
close. That keeps splits and dividends on the same total-return scale as the
V11 research track. There is no survivorship adjustment because the ETF
snapshot contains no delisted names.

There is **no `data/yahoo_v10`** directory in this checkout and therefore no
TQQQ series. The TQQQ control in §8 is unavailable, as the brief permits.

---

## 3. Rules tested

For each session `N` that is the last session of a calendar month:

```
signal(N) = 1  if close_QQQ(N) > SMA200_QQQ(N)
          = 0  otherwise
```

- If `signal(N) = 1`, the QQQ sleeve is rebalanced at session `N+1`'s open to
  the chosen gross exposure (1.0x, 1.6x, 1.8x, 2.2x, 2.6x, or a dynamic
  volatility-target gross capped at 1.8x).
- If `signal(N) = 0`, the sleeve is sold to cash at `N+1`'s open and holds
  cash until the next monthly decision.
- Shares are held between monthly decisions, so gross exposure can drift
  intra-month. It is restored at the next month-end.
- The fill lag is the V10.1 convention: **session-N close → session-N+1 open**.
- Margin is the only leverage. The debit cash balance is charged **7.5% a
  year, accrued daily**. Idle cash earns **0%** (deliberately conservative;
  live T-bills have paid roughly 4%).
- One-way trading cost is **5 bps of traded notional** with zero commission.
  This is a simple research cost, not the V10.1/V11 `CostModel`.
- No leveraged ETF is used in any levered sleeve. The only TQQQ reference is
  the unavailable control.
- No stop-loss, no V11 breaker, no volatility ladder from V10.1, no intra-month
  discretionary exit, and no margin call / forced liquidation model.

The no-margin-call choice matters for the aggressive rows and is treated
explicitly in §9. For the 1.0x–1.8x rows the realised gross stays below 2.23x,
so a typical 25–30% maintenance requirement is not breached. The 2.6x row does
breach it intra-month.

### Reference points

| Book | CAGR | Sharpe | MaxDD | Worst year |
|---|---:|---:|---:|---:|
| QQQ buy-and-hold, 1.0x | 18.10% | 0.90 | 35.12% | -32.58% |
| QQQ monthly SMA200 gate, 1.0x | 13.62% | 0.83 | 28.56% | -8.45% |
| V11 185d / top-8 ETF trend, 1.0x | 12.62% | 0.91 | 22.60% | -2.11% |

The gate gives up about 4.5 CAGR points versus QQQ buy-and-hold in exchange
for about 6.6 points less drawdown and a much smaller worst year. That is a
reasonable trend filter, but it is not a high-return engine, and leverage
cannot turn it into one without destroying the drawdown budget.

The V11 trend sleeve here is a transparent reimplementation of the published
185-session, top-8, equal-weight, monthly book with the same 5 bps one-way
cost. It produces 12.62% full-period CAGR / 22.60% MaxDD, close to the
published 12.88% / 21.41%; the small gap is the simplified cost model.

---

## 4. Headline results

All rows use $250,000 starting capital. Full period is 2010-01-04 →
2026-12-02. OOS is 2019-01-01 → 2026-12-02. “Margin interest” is the total
dollar interest paid over the full period. “MC 5th” and “MC 95th DD” are from
the block bootstrap in §11.

### 4.1 Full period

| Variant | CAGR | Sharpe | MaxDD | Worst year | Calmar | Margin interest |
|---|---:|---:|---:|---:|---:|---:|
| QQQ 1.0x, monthly gate | 13.62% | 0.83 | 28.56% | -8.45% | 0.48 | $26 |
| QQQ 1.6x, monthly gate | 17.17% | 0.71 | 43.26% | -14.22% | 0.40 | $862,650 |
| QQQ 1.8x, monthly gate | 18.19% | 0.68 | 47.76% | -16.90% | 0.38 | $1,307,680 |
| QQQ 1.8x + 25% vol target | 16.44% | 0.74 | 41.37% | -10.80% | 0.40 | $624,814 |
| QQQ 1.8x + 30% vol target | 17.53% | 0.73 | 43.35% | -11.58% | 0.40 | $907,949 |
| **AGGRESSIVE — DIAGNOSTIC ONLY:** QQQ 2.2x | 19.98% | 0.66 | 56.19% | -22.26% | 0.36 | $2,482,853 |
| **AGGRESSIVE — DIAGNOSTIC ONLY:** QQQ 2.6x | 21.40% | 0.65 | 63.91% | -27.60% | 0.33 | $4,056,450 |
| Blend 50% QQQ 1.8x / 50% V11 trend | 15.93% | 0.74 | 38.40% | -10.77% | 0.41 | $653,840 (attributed) |
| Blend 70% QQQ 1.8x / 30% V11 trend | 16.92% | 0.71 | 42.67% | -13.82% | 0.40 | $915,376 (attributed) |

### 4.2 Out-of-sample

| Variant | OOS CAGR | OOS Sharpe | OOS MaxDD | OOS worst year | OOS margin interest |
|---|---:|---:|---:|---:|---:|
| QQQ 1.0x | 16.26% | 0.86 | 28.56% | -8.45% | $20 |
| QQQ 1.6x | 21.15% | 0.76 | 43.26% | -14.22% | $704,437 |
| QQQ 1.8x | 22.57% | 0.74 | 47.76% | -16.90% | $1,088,681 |
| QQQ 1.8x + 25% vol target | 19.85% | 0.83 | 32.92% | -8.99% | $455,113 |
| QQQ 1.8x + 30% vol target | 21.39% | 0.81 | 35.76% | -10.91% | $712,689 |
| **AGGRESSIVE:** QQQ 2.2x | 25.05% | 0.72 | 56.19% | -22.26% | $2,131,080 |
| **AGGRESSIVE:** QQQ 2.6x | 27.03% | 0.71 | 63.91% | -27.60% | $3,558,768 |
| Blend 50/50 | 20.34% | 0.80 | 38.40% | -10.77% | — |
| Blend 70/30 | 21.36% | 0.76 | 42.67% | -13.82% | — |

The full-period MaxDD for the static-leverage rows is the 2020 COVID crash, so
it is also the OOS MaxDD. The vol-target rows cut the full-period drawdown
because their worst drawdown was the 2015–16 whipsaw, before the OOS split.

---

## 5. The exact leverage path

The gate is the same for every static-gross row. It is on for **165 of 195
monthly decisions (84.6%)** and off for **30**. In session terms the 1.8x
sleeve is invested on **3,461 of 4,255 sessions (81.3%)** and in cash on 794.
The first trade is 2010-11-01, after the SMA200 warm-up.

The target-gross buckets for the static rows are exactly:

- 1.0x: 165 months at 1.00x, 30 months at 0.00x.
- 1.6x: 165 months at 1.60x, 30 months at 0.00x.
- 1.8x: 165 months at 1.80x, 30 months at 0.00x.
- 2.2x: 165 months at 2.20x, 30 months at 0.00x.
- 2.6x: 165 months at 2.60x, 30 months at 0.00x.

Between rebalances shares are fixed, so realised gross drifts:

| Target | Median gross | 95th percentile | Maximum | Days >= 3.33x (30% equity) | Days >= 4.0x (25% equity) |
|---|---:|---:|---:|---:|---:|
| 1.0x | 1.000 | 1.000 | 1.001 | 0 | 0 |
| 1.6x | 1.588 | 1.658 | 1.866 | 0 | 0 |
| 1.8x | 1.782 | 1.888 | 2.223 | 0 | 0 |
| 2.2x | 2.166 | 2.366 | 3.079 | 0 | 0 |
| 2.6x | 2.548 | 2.868 | 4.198 | 24 | 3 |

The 2.6x row's 4.198x peak means equity briefly falls below 25% of the position
value. A real broker would issue a maintenance call and likely liquidate. The
2.6x backtest does **not** model that liquidation, so its numbers are
optimistic even before the ruin probabilities in §9.

### 1.8x transition table (exact)

The 1.6x, 2.2x and 2.6x rows flip on exactly the same dates; only the on-state
gross changes.

| Execution date | Target gross | Gate |
|---|---:|---|
| 2010-11-01 | 1.80x | ON |
| 2011-09-01 | 0.00x | OFF |
| 2011-11-01 | 1.80x | ON |
| 2012-01-03 | 0.00x | OFF |
| 2012-02-01 | 1.80x | ON |
| 2015-09-01 | 0.00x | OFF |
| 2015-11-02 | 1.80x | ON |
| 2016-02-01 | 0.00x | OFF |
| 2016-04-01 | 1.80x | ON |
| 2016-05-02 | 0.00x | OFF |
| 2016-06-01 | 1.80x | ON |
| 2018-11-01 | 0.00x | OFF |
| 2019-03-01 | 1.80x | ON |
| 2020-04-01 | 0.00x | OFF |
| 2020-05-01 | 1.80x | ON |
| 2022-02-01 | 0.00x | OFF |
| 2023-02-01 | 1.80x | ON |
| 2025-04-01 | 0.00x | OFF |
| 2025-06-02 | 1.80x | ON |
| 2026-04-01 | 0.00x | OFF |
| 2026-05-01 | 1.80x | ON |
| 2026-12-01 | 0.00x | OFF |

The gate did its job in 2022: it was off from 2022-02-01 until 2023-02-01, so
the 1.8x sleeve lost 15.72% in 2022 rather than the roughly 32.6% of unlevered
QQQ buy-and-hold. It also whipsawed in 2011, 2015–16 and 2025–26, which is
where the return leak comes from.

### Volatility-target path

The vol-target variants use trailing **20-session** annualised QQQ volatility
at the month-end decision, set `gross = min(1.8, target_vol / realised_vol)`
and hold that gross until the next month-end. They are not a different signal.

| Variant | Months off | Months at 1.8x cap | Months scaled between 0 and 1.8x | Average gross | Maximum realised gross |
|---|---:|---:|---:|---:|---:|
| 25% target | 30 | 74 | 91 | 1.257 | 2.049 |
| 30% target | 30 | 106 | 59 | 1.352 | 2.049 |

The cap binds often, especially in the calm 2013–2017 and 2023–2024 periods.
The scaler cuts exposure in 2020 and 2022, which is why the vol-target rows
have lower drawdowns than static 1.8x, but it also gives up return.

---

## 6. Volatility target: 25% vs 30%

The 30% target is the better of the two on both CAGR and the drawdown budget,
but it still misses 30% CAGR by a wide margin.

| Variant | CAGR | Sharpe | MaxDD | Worst year | OOS CAGR | OOS MaxDD | Calmar |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1.8x static | 18.19% | 0.68 | 47.76% | -16.90% | 22.57% | 47.76% | 0.38 |
| 1.8x + 25% target | 16.44% | 0.74 | 41.37% | -10.80% | 19.85% | 32.92% | 0.40 |
| 1.8x + 30% target | 17.53% | 0.73 | 43.35% | -11.58% | 21.39% | 35.76% | 0.40 |

The 25% row is the only static sleeve variant whose **OOS** MaxDD is under
35%, and it still only earns 19.85% OOS CAGR. The 30% row is just over the
line at 35.76% OOS MaxDD. Neither is a path to 30% CAGR.

---

## 7. Blend with the 185d / 8-ETF trend book

The blend allocates capital at inception, runs the two sleeves independently,
and does not rebalance capital between them. The QQQ sleeve is 1.8x; the trend
sleeve is the 1.0x cash-only 185-session top-8 book. “Margin interest” is the
levered sleeve's interest scaled by the blend weight.

| Blend | CAGR | Sharpe | MaxDD | Worst year | OOS CAGR | OOS MaxDD | Calmar | MC 5th CAGR | MC 95th DD | P(touch 50%) | P(touch 60%) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 50% QQQ 1.8x / 50% trend | 15.93% | 0.74 | 38.40% | -10.77% | 20.34% | 38.40% | 0.41 | 7.28% | 60.15% | 18.80% | 5.16% |
| 70% QQQ 1.8x / 30% trend | 16.92% | 0.71 | 42.67% | -13.82% | 21.36% | 42.67% | 0.40 | 7.06% | 66.12% | 34.60% | 11.18% |

The 50/50 blend is the best drawdown-adjusted compromise in the whole study:
its full-period CAGR is only 15.93%, but its MaxDD is 38.40%, its worst year is
-10.77%, and its Monte Carlo P(touch 50% DD) is 18.80%. It is still nowhere
near 30% CAGR. Adding the trend book does not lever the return; it dilutes the
QQQ sleeve's already-insufficient return while improving the tail. That is the
correct trade for a tuition-funded account, but it is not the target.

---

## 8. TQQQ control — unavailable

**The TQQQ 1.0x control is unavailable.** There is no `data/yahoo_v10`
directory and no TQQQ CSV anywhere in this checkout. The brief says to state
that rather than invent or download a series, so no decay comparison is made.

This does not weaken the main conclusion. The whole point of the margin design
is to avoid the daily reset; a TQQQ control would only quantify how much the
reset costs, not make the levered QQQ sleeve reach 30% CAGR. The margin sleeve
already has no daily-reset decay, and it still tops out at 23.10% CAGR.

---

## 9. Aggressive diagnostics — `AGGRESSIVE - DIAGNOSTIC ONLY`

These rows are reported because the brief asks for them. They are **not
promotable** and must not be read as a recommendation.

| Variant | CAGR | Sharpe | MaxDD | Worst year | Calmar | MC 5th CAGR | MC 95th DD | P(touch 50% DD) | P(touch 60% DD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **AGGRESSIVE - DIAGNOSTIC ONLY** QQQ 2.2x | 19.98% | 0.66 | 56.19% | -22.26% | 0.36 | 5.06% | 82.25% | **84.00%** | **53.92%** |
| **AGGRESSIVE - DIAGNOSTIC ONLY** QQQ 2.6x | 21.40% | 0.65 | 63.91% | -27.60% | 0.33 | 3.43% | 88.90% | **95.94%** | **78.46%** |

Plain reading:

- 2.2x loses more than half the book in the historical 2020 drawdown, loses
  22.26% in 2026, and touches a 50% drawdown in **84%** of bootstrap paths and
  a 60% drawdown in **54%**.
- 2.6x loses nearly two-thirds in the historical drawdown, loses 27.60% in
  2026, and touches a 50% drawdown in **96%** of bootstrap paths and a 60%
  drawdown in **78%**.
- 2.6x also reaches **4.198x realised gross** intra-month (24 sessions above
  3.33x, 3 above 4.0x). A real margin account would have been liquidated
  before the backtest's month-end rebalance. These numbers are therefore
  optimistic, not conservative.

### What happens above 4x

The scan beyond the requested diagnostics shows why the 40–50% rungs are not
reachable with this signal and this financing:

| Gross | CAGR | Sharpe | MaxDD | Worst year | Outcome |
|---:|---:|---:|---:|---:|---|
| 3.5x | 23.10% | 0.65 | 78.96% | -39.35% | near-ruin |
| 4.0x | 23.08% | 0.66 | 86.07% | -45.62% | near-ruin |
| 4.5x | 22.28% | 0.67 | 92.38% | -51.63% | near-ruin |
| 5.0x | 20.67% | 0.56 | 97.96% | -57.34% | near-ruin |
| 6.0x | — | — | 100.00% | -100.00% | **equity hits zero, 2020-03-16** |
| 8.0x | — | — | 100.00% | -100.00% | **equity hits zero, 2011-08-08** |

The CAGR column is deliberately blank for the ruined rows: once equity reaches
zero the return is -100%, not a meaningful annualised figure. The lesson is
the same at every high gross: more leverage does not buy more return, it buys
a higher probability of touching ruin.

---

## 10. Target ladder: 30% / 40% / 50% CAGR

The linear leverage needed to hit each rung, before volatility drag and
before the fact that realised leverage stops working, is:

| Requested CAGR | Linear gross needed `(rung - 7.5%) / (13.62% - 7.5%)` | Any tested gross reaches it? | Closest tested row | CAGR | MaxDD | MC 5th CAGR | MC 95th DD | P(touch 50%) | P(touch 60%) |
|---:|---:|---|---|---:|---:|---:|---:|---:|---:|
| **30%** | **3.68x** | **No** | 3.5x | 23.10% | 78.96% | -1.98% | 96.93% | 99.94% | 98.68% |
| **40%** | **5.31x** | **No** | 5.0x | 20.67% | 97.96% | — | — | ~100% | ~100% |
| **50%** | **6.94x** | **No** | 6.0x / 8.0x | ruin | 100.00% | — | — | ~100% | ~100% |

The 30%-rung row (closest tested: 3.5x) is already at 78.96% historical
drawdown, a 98.68% bootstrap probability of touching a 60% drawdown, and a
5th-percentile CAGR of -1.98%. The 40% and 50% rungs are worse: the nearest
tested gross either breaks the book in 2020 or wipes equity out entirely.
There is no rung on this ladder
that comes with an acceptable drawdown, and the target's 30% / 35% combination
is not on the frontier at all.

For comparison, even the **1.2x** row — the only tested static row whose
*realised* MaxDD stays under 35% — has a **53.75%** 95th-percentile bootstrap
MaxDD, a **9.26%** probability of touching a 50% drawdown and a **1.46%**
probability of touching a 60% drawdown. Its 14.88% CAGR is not close to 30%.
The 30% / 35% target is therefore unreachable both in the historical path and
in the bootstrap tails.

**No signal tuning was performed to try to hit a rung.** The SMA200 rule,
monthly cadence, fill lag, cost assumption and leverage set were fixed by the
brief before the run. The scan is a diagnostic, not a search.

---

## 11. Monte Carlo method

The bootstrap is a **circular block bootstrap** of daily net strategy returns:

- 5,000 paths;
- 21-session blocks (about one trading month);
- path length equal to the strategy's own non-cash sample (about 4,046
  sessions);
- fixed seed **20261206**, so the run is reproducible;
- 5th and 95th percentiles of terminal CAGR;
- 95th percentile of path maximum drawdown;
- `P(touch 50%)` and `P(touch 60%)` are the fractions of paths whose running
  drawdown from a prior peak reaches 50% or 60% at any point.

This is a block bootstrap, not a regime-switching or fat-tailed model. It
preserves short-run autocorrelation and volatility clustering inside each
21-session block, but it cannot invent a 1929 or a 2008 that is not in the
2010–2026 sample. It also does not model margin calls, taxes, or the possibility
that the broker raises the margin rate. Those omissions make the aggressive
tail probabilities **lower bounds**, not comfort.

The trend-book bootstrap uses the same settings; it has a 95th-percentile
MaxDD of 36.91% and only a 0.14% probability of touching a 50% drawdown.

---

## 12. Year-by-year

Full-run calendar returns, same dates and starting capital. The 2026 column is
a partial year through 2026-12-02.

| Year | QQQ 1.0x | QQQ 1.6x | QQQ 1.8x | QQQ 2.2x | QQQ 2.6x | Blend 50/50 | V11 trend | QQQ B&H |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2010 | +4.15% | +5.87% | +6.44% | +7.59% | +8.74% | +7.65% | +8.87% | +18.41% |
| 2011 | +0.77% | -2.90% | -4.17% | -6.76% | -9.43% | -3.13% | -2.11% | +3.48% |
| 2012 | +10.30% | +11.07% | +11.12% | +10.88% | +10.19% | +9.80% | +8.54% | +18.11% |
| 2013 | +36.63% | +56.79% | +64.03% | +79.33% | +95.78% | +47.63% | +31.55% | +36.63% |
| 2014 | +19.18% | +26.01% | +28.28% | +32.79% | +37.26% | +21.45% | +13.11% | +19.18% |
| 2015 | -2.38% | -8.20% | -10.21% | -14.35% | -18.60% | -4.50% | +3.42% | +9.44% |
| 2016 | -1.97% | -6.88% | -8.55% | -11.94% | -15.37% | +0.04% | +10.38% | +7.10% |
| 2017 | +32.66% | +49.66% | +55.69% | +68.32% | +81.73% | +35.96% | +16.29% | +32.66% |
| 2018 | +9.74% | +10.42% | +10.41% | +10.04% | +9.19% | +5.29% | -1.55% | -0.13% |
| 2019 | +22.83% | +32.10% | +35.05% | +40.68% | +45.88% | +29.82% | +21.98% | +38.96% |
| 2020 | +27.71% | +37.77% | +40.59% | +45.29% | +48.59% | +34.30% | +23.87% | +48.41% |
| 2021 | +27.42% | +39.76% | +43.95% | +52.40% | +60.94% | +37.86% | +26.42% | +27.42% |
| 2022 | -8.45% | -13.90% | -15.72% | -19.37% | -23.03% | -9.28% | +4.49% | -32.58% |
| 2023 | +39.99% | +62.04% | +69.74% | +85.66% | +102.19% | +46.24% | +5.65% | +54.86% |
| 2024 | +25.58% | +36.63% | +40.35% | +47.85% | +55.39% | +34.58% | +18.55% | +25.58% |
| 2025 | +9.01% | +9.50% | +9.48% | +9.14% | +8.39% | +12.75% | +23.51% | +20.77% |
| 2026 | -6.26% | -14.22% | -16.90% | -22.26% | -27.60% | -10.77% | +7.05% | +8.83% |

The pattern is clear. Leverage helps enormously in 2013, 2017, 2020, 2023 and
2024, and it hurts enormously in 2015–16, 2022 and 2026. The gate avoids the
worst of 2022 but not the whipsaws. The blend's 2016 and 2022 relative
resilience comes from the trend sleeve, not from the QQQ gate.

---

## 13. Honest caveats

- **Margin is conservative.** The 7.5% borrowing rate is the pinned repo rate.
  Futures would finance cheaper, but even zero financing at 1.8x only reaches
  about 24.5% CAGR before drag, so it cannot close the gap to 30% without
  leverage that already breaches the drawdown budget.
- **Cash earns 0%.** The brief deliberately makes idle cash conservative. Live
  T-bills paid roughly 4% over much of the sample; modelling them would add a
  little to the 0x months but nowhere near 12–16 CAGR points.
- **No margin calls.** The aggressive 2.6x row breaches a 25% maintenance
  threshold intra-month. A real broker would liquidate, so its 21.40% CAGR and
  63.91% historical MaxDD are optimistic.
- **No taxes, no advisory fees, no tracking error.** The 5 bps one-way cost is
  a research assumption, not a live execution estimate. QQQ is highly liquid,
  so the assumption is not unreasonable, but it is not a promise.
- **Single-asset concentration.** The levered sleeve is 100% QQQ when the gate
  is on. The trend and blend sleeves diversify, but the core proposal is a
  concentrated US technology bet.
- **Full sample is not a fresh holdout.** The variants were fixed by the brief
  and were not selected on OOS performance. The OOS columns are reported for
  transparency; they are not a second independent experiment.
- **No synthetic data and no survivorship adjustment were used.** The data is
  the real snapshot in the repository, ending 2026-12-02.

---

## 14. Reproduction

The supporting script is `tools/v14_qqql_backtest.py`. It is research-only and
does not import or change the live V10.1 strategy, settings, broker client or
execution path.

```bash
python tools/v14_qqql_backtest.py --paths 5000 --output /tmp/qqql.json
```

The JSON contains every variant, the full leverage scan, the extended
above-4x ruin rows, the exact monthly ledger for each gate, the yearly returns
and the block-bootstrap output. The report above is generated from that run
with seed 20261206 and 21-session blocks.

---

## 15. Bottom line

- **Target: CAGR >= 30% and MaxDD <= 35% — NOT MET.**
- The best tested risk-compliant row is **1.2x: 14.88% CAGR / 33.67% MaxDD**.
- The best tested return row inside 4x is **3.5x: 23.10% CAGR / 78.96% MaxDD**,
  with a 99.94% bootstrap chance of touching a 50% drawdown.
- The requested **1.8x** earns **18.19% CAGR / 47.76% MaxDD**; it is not a
  30% book and its drawdown is already outside the target.
- The requested **2.2x / 2.6x aggressive diagnostics** earn 19.98% / 21.40%
  CAGR with 56.19% / 63.91% historical drawdowns and 84.00% / 95.94%
  bootstrap probabilities of touching a 50% drawdown. They are not a route to
  40–50% CAGR; they are a route to ruin.
- Margin on QQQ is the honest, conservative proxy for the agents' proposal.
  The conclusion is not that the mechanism is broken. It is that the
  underlying trend-gated QQQ return is too low for 1.6–1.8x leverage to reach
  30% CAGR without a drawdown that violates the account's risk budget.
