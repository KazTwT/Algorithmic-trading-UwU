# T-V11SPRINT - systematic ETF-family audit

**Status:** research only. Date: 2026-12-06, re-verified 2026-12-10, 2026-12-11, 2026-12-13, 2026-12-14, 2026-12-15, 2026-12-16, 2026-12-17 and 2026-12-18. Branch: `loop/v11-sprint`.
No commits, pushes, orders or credentials were touched. V10.1, the execution
path, broker adapters, settings and live risk limits are unchanged. The new
work is one research runner plus this report.

The stock-momentum family was rejected on point-in-time data (2.11% OOS in the
prior track). This sprint stops arguing about one family and tests every
credible pre-declared family on the bias-free `data/yahoo` ETF snapshot with one
runner, one cost model and one date split. The first pass covered families 1-10;
this report now also covers the extended queue 11-22, then combines the
survivors into an equal-risk ensemble and maps the leverage frontier on that
ensemble. Nothing here is promotable: no single family and no ensemble reaches
the gate, and the real OOS CAGR is far below the operator's 30-40% objective.

## 1. Data, clock and costs

- **Universe:** the 17 real ETFs in `data/yahoo`: SPY, QQQ, IWM, EFA, TLT, GLD,
  XLE, XLF, XLK, XLV, XLI, XLP, XLU, XLB, XLRE, XLY, XLC. ETFs do not delist,
  so this universe has no survivorship bias. XLRE starts in 2015-10 and XLC in
  2018-06; a ticker is unavailable before its first real bar.
- **Dates:** in-sample 2010-01-04 through 2018-12-31, out-of-sample
  2019-01-01 through 2026-12-02.
- **Capital:** $250,000 fresh at the start of each period. Cash-only for every
  family except the labelled leverage frontier.
- **Clock:** a signal is computed on session N's close and filled at session
  N+1's open. No future bar, membership backfill or synthetic data is used.
- **Costs:** the shared `trading.services.execution_costs.CostModel` defaults:
  zero per-share commission, 5 bps half-spread rising to 35 bps for less liquid
  names, square-root impact, SEC/TAF fees on sales, 7.5% margin interest on a
  debit cash balance and 3% annual borrow on short notional. Volume is capped at
  5% of the prior session.
- **Portfolio:** target weights are rebuilt exactly when the rule's target
  changes, with a 20% relative drift band between target changes. An empty
  target liquidates. Stop rules are evaluated on the close and executed on the
  next open.
- **Turnover** is annualised traded notional divided by average equity. **Cost**
  is the OOS total in dollars and as a percentage of the $250,000 initial.

The runner is `tools/v11_sprint_runner.py`. It only reads the committed CSVs,
with `--universe etf` selecting `data/yahoo`; it never downloads data, never
touches the live engine and never trades. Family 21 (overnight-only) is
analytical by necessity: it marks the close-to-next-open return of the
family-7 trend names and charges the shared half-spread/impact plus an extra
5 bps per side for the overnight spread. All other families use the same
open-to-open simulator.

## 2. Gate

A promotable row must have all of the following:

- IS CAGR >= 7.90%
- OOS Sharpe > 1.0
- OOS MaxDD <= 30%
- no leverage above 1.25x
- every OOS calendar year positive where possible

The operator's desired 30-40%/yr is the objective, not a relaxed gate. The
real CAGR is reported even when it is far below 28%.

## 3. Family results

All rows use the same runner, costs and dates. `5a`/`5b` are the two required
risk-parity variants. Cost is the OOS total and the percentage of initial
capital. The verdict column applies the gate above.

All rows use the same runner, costs and dates. `5a`/`5b` are the two required
risk-parity variants; `20a`/`20b` are the two vol-target controls. Cost is the
OOS total and the percentage of initial capital. The verdict column applies the
gate above.

| # | Family | IS CAGR | OOS CAGR | IS Sharpe | OOS Sharpe | IS MaxDD | OOS MaxDD | Worst OOS year | OOS turnover | OOS cost | Verdict |
|---:|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---|
| 1 | Cross-sectional 12-1 momentum | 7.62% | 14.98% | 0.64 | 0.95 | 21.05% | 24.76% | 2022 +1.92% | 6.20x | $11,768 (4.71%) | fail: IS CAGR, OOS Sharpe |
| 2 | Short-term reversal | 5.11% | 6.10% | 0.45 | 0.43 | 23.41% | 40.09% | 2022 -30.06% | 90.22x | $142,472 (56.99%) | fail: IS CAGR, Sharpe, DD, 2022 |
| 3 | Dual momentum | 5.99% | 15.46% | 0.47 | 0.84 | 23.13% | 31.40% | 2026 +4.76% | 6.54x | $12,814 (5.13%) | fail: IS CAGR, Sharpe, DD |
| 4 | Sector rotation | 7.11% | 10.61% | 0.62 | 0.80 | 20.58% | 17.93% | 2022 -10.15% | 9.37x | $14,736 (5.89%) | fail: IS CAGR, Sharpe, 2022 |
| 5a | Risk parity, no trend | 7.16% | 9.22% | 0.97 | 0.90 | 10.23% | 22.39% | 2022 -15.92% | 1.08x | $1,633 (0.65%) | fail: IS CAGR, Sharpe, 2022 |
| 5b | Risk parity + SMA200 trend | 4.80% | 9.87% | 0.54 | 0.84 | 24.22% | 19.42% | 2022 -17.80% | 5.43x | $8,717 (3.49%) | fail: IS CAGR, Sharpe, 2022 |
| 6 | Pairs / stat-arb | -1.77% | -3.56% | -0.40 | -0.44 | 18.39% | 31.58% | 2022 -16.12% | 14.58x | $32,517 (13.01%) | fail: negative IS and OOS |
| 7 | Fast/slow trend blend | 5.53% | 7.26% | 0.73 | 0.73 | 11.44% | 21.99% | 2022 -8.95% | 1.86x | $2,518 (1.01%) | fail: IS CAGR, Sharpe, 2022 |
| 8 | Turn-of-month | 1.06% | 4.79% | 0.18 | 0.57 | 15.17% | 15.24% | 2025 -6.14% | 24.14x | $31,302 (12.52%) | fail: IS CAGR, Sharpe, 2025 |
| 9 | Crash-protected trend | 5.24% | 7.20% | 0.89 | 0.86 | 8.21% | 15.62% | 2022 -10.60% | 1.49x | $2,055 (0.82%) | fail: IS CAGR, Sharpe, 2022 |
| 11 | Risk-managed momentum | 6.93% | 11.33% | 0.64 | 0.85 | 17.97% | 20.25% | 2022 -3.89% | 8.47x | $14,765 (5.91%) | fail: IS CAGR, Sharpe, 2022 |
| 12 | Multi-lookback trend | 7.86% | 8.74% | 0.78 | 0.71 | 16.90% | 23.17% | 2022 -18.97% | 8.84x | $13,353 (5.34%) | fail: IS CAGR, Sharpe, 2022 |
| 13 | 50/200 crossover | 9.55% | 13.70% | 0.77 | 0.80 | 21.35% | 30.68% | 2022 -10.41% | 0.77x | $1,385 (0.55%) | fail: OOS Sharpe, DD, 2022 |
| 14 | Bollinger reversion | 4.01% | 1.66% | 0.49 | 0.20 | 13.05% | 25.18% | 2020 -7.86% | 10.24x | $10,208 (4.08%) | fail: IS CAGR, OOS Sharpe, 2020 |
| 15 | Drawdown buyer | 4.08% | 5.45% | 0.52 | 0.43 | 11.20% | 25.48% | 2021 +0.00% | 1.97x | $2,644 (1.06%) | fail: IS CAGR, OOS Sharpe |
| 16 | Low-volatility tilt | 8.83% | 8.13% | 0.79 | 0.55 | 13.86% | 30.26% | 2022 -13.08% | 7.78x | $11,645 (4.66%) | fail: OOS Sharpe, DD, 2022 |
| 17 | 52-week-high momentum | 7.90% | 8.57% | 0.72 | 0.65 | 21.16% | 26.73% | 2022 -15.87% | 14.86x | $25,745 (10.30%) | fail: OOS Sharpe, 2022 |
| 18 | Cross-asset momentum | 5.94% | 14.54% | 0.47 | 0.81 | 22.31% | 31.80% | 2022 +3.86% | 7.78x | $14,281 (5.71%) | fail: IS CAGR, OOS Sharpe, DD |
| 19 | Sell-in-May | 7.85% | 6.90% | 0.82 | 0.50 | 19.84% | 33.70% | 2022 -14.38% | 2.12x | $3,088 (1.24%) | fail: IS CAGR, Sharpe, DD, 2022 |
| 20a | Vol-targeted buy-and-hold (10%) | 8.65% | 8.58% | 0.78 | 0.74 | 15.49% | 24.67% | 2022 -9.21% | 1.33x | $3,101 (1.24%) | fail: OOS Sharpe, 2022 |
| 20b | Vol-targeted buy-and-hold (15%) | 10.15% | 12.45% | 0.71 | 0.77 | 18.88% | 31.57% | 2022 -13.90% | 1.26x | $31,212 (12.48%) | fail: OOS Sharpe, DD, 2022 |
| 21 | Overnight-only book | -24.19% | -26.34% | -6.01 | -3.86 | 91.71% | 91.16% | 2020 -31.97% | 352.24x | $256,420 (102.57%) | fail: negative IS/OOS, DD |
| 22 | Vol-regime switch | 7.36% | 4.48% | 0.79 | 0.44 | 18.74% | 32.13% | 2022 -14.85% | 8.22x | $9,626 (3.85%) | fail: IS CAGR, OOS Sharpe, DD, 2022 |

**No single family passes the gate.** The closest is family 1, which misses
only 0.28 IS CAGR points and 0.05 OOS Sharpe points. Family 3 still has the
highest single-family OOS CAGR at **15.46%**, but with a 31.40% drawdown and a
0.84 Sharpe. The best real OOS CAGR across all 23 family rows is still 15.46%,
far below the 28-40% objective. The passive vol-targeted SPY control (20b)
earns 12.45% OOS at 0.77 Sharpe, so most of the timing families do not beat a
simple risk-scaled index on either return or risk-adjusted return.

### 3.1 Family definitions and one-line diagnosis

1. **Cross-sectional 12-1 momentum:** rank all 17 ETFs by 12-minus-1 return,
   hold the top five with positive absolute momentum, monthly, inverse-vol
   weights. Best all-year record (every OOS year positive) but IS CAGR is just
   under the floor and Sharpe is just under 1. This is the most credible
   family and the only one that is close on every risk line.
2. **Short-term reversal:** buy the three worst five-day performers above their
   SMA200, equal weight, four-session hold, 5% close-triggered stop. The signal
   is real but the 90x turnover costs 57% of capital; 2022 loses 30% and the
   drawdown is 40%. Dead at this cost model.
3. **Dual momentum:** absolute 12-minus-1 > 0 and relative top three, monthly,
   equal weight. Highest OOS CAGR at 15.46% with every OOS year positive, but
   the IS return is only 5.99% and the 2020 drawdown is 31.40%. Worth further
   work only as a research family, not as a promotable row.
4. **Sector rotation:** top three of the eleven sector ETFs by 63-session
   momentum, monthly, cash when SPY is below its SMA200. Good drawdown control
   (17.93%) but the market filter cuts the IS return to 7.11% and 2022 is
   negative. Not dead, but not enough return.
5. **Risk parity:** inverse-vol across SPY, TLT and GLD, monthly. The no-trend
   version has the best IS Sharpe in the sprint (0.97) and the lowest costs,
   but OOS CAGR is 9.22% and 2022 loses 15.92%. The SMA200 filter lowers the
   drawdown slightly but also lowers the IS return and makes 2022 worse.
   Useful as a defensive sleeve, not as the return engine.
6. **Pairs / stat-arb:** z-score of the log spread for SPY/QQQ and XLE/XLB,
   enter at |z| >= 2, exit at z = 0, dollar-neutral. GLD/SLV cannot be formed
   because SLV is not in the pinned universe, so the two available pairs are
   used. It loses money in-sample and out-of-sample. Dead.
7. **Fast/slow trend blend:** 6-month and 12-month votes per ETF, full size
   when both are positive, half size when split, monthly. Very low cost and a
   21.99% drawdown, but 7.26% OOS CAGR is not close to the objective. A useful
   risk-control component, not a standalone strategy.
8. **Turn-of-month:** long SPY in the last two and first three sessions of each
   month, flat otherwise. On this 2010-2026 snapshot the effect is weak
   (1.06% IS CAGR, 4.79% OOS) and 2025 is negative. It is not credible enough
   to pursue. Dead.
9. **Crash-protected trend:** family 7 at 70% plus a 30% inverse-vol TLT/GLD
   sleeve. It cuts MaxDD from 21.99% to 15.62% and IS MaxDD from 11.44% to
   8.21%, but the return falls from 7.26% to 7.20% and 2022 gets worse
   (-10.60% versus -8.95%). Protection works; the underlying trend return is
   too small to protect into a 30-40% target.

### 3.2 Extended families 11-22: definitions and one-line diagnosis

11. **Risk-managed momentum:** rank 12-minus-1 momentum by return over realised
    63-session vol, hold the top five inverse-vol, and halve the book whenever
    the momentum book's own drawdown exceeds 10%. The drawdown brake works:
    OOS MaxDD 20.25% and 2022 only -3.89%, better than dual momentum. But IS
    CAGR 6.93% and OOS Sharpe 0.85 still miss the gate. Worth keeping as a
    defensive momentum sleeve, not as a promoter.
12. **Multi-lookback trend:** average the sign of the 1/3/6/12-month returns,
    hold positive names, inverse-vol sized, monthly. IS CAGR 7.86% is just
    under the floor and OOS is only 8.74% with a 0.71 Sharpe and 2022 -18.97%.
    Diversified but not enough return.
13. **50/200 crossover:** long SPY and QQQ at 50% each while SMA50 > SMA200,
    cash otherwise, daily. The simplest control has the best IS CAGR in the
    sprint (9.55%) and OOS 13.70% at only 0.77x turnover, but OOS Sharpe 0.80,
    MaxDD 30.68% and 2022 -10.41% keep it out. A useful control, not a
    promotion.
14. **Bollinger reversion:** buy SPY at 2 sigma below its 20-day mean, exit at
    the mean or after 10 sessions. OOS CAGR 1.66%, Sharpe 0.20, 2020 -7.86%.
    Dead.
15. **Drawdown buyer:** buy SPY after a 10% drawdown from its 60-day high, hold
    until a 5% recovery. OOS 5.45%, Sharpe 0.43, worst year flat (2021), low
    cost. The signal fires too rarely to carry a book. Dead as a standalone.
16. **Low-volatility tilt:** three lowest-vol sector ETFs above SMA200, monthly,
    equal weight. IS CAGR 8.83% is healthy, but OOS 8.13% at 0.55 Sharpe, a
    30.26% drawdown and 2022 -13.08% fail. Not enough.
17. **52-week-high momentum:** three ETFs closest to their 52-week high above
    SMA200, monthly, equal weight. IS CAGR exactly 7.90%, OOS 8.57%, Sharpe
    0.65, 2022 -15.87%, and 14.86x turnover costs 10.30% of capital. Not enough
    after costs.
18. **Cross-asset momentum:** top three of the full equity/bond/gold/sector
    universe by 12-1 with positive absolute momentum, inverse-vol weighted. OOS
    CAGR 14.54% and Sharpe 0.81, but IS 5.94% and MaxDD 31.80%. Its OOS return
    correlation with family 3 is 0.992, so it is effectively dual momentum with
    a different weighting; it adds almost no diversification.
19. **Sell-in-May:** long SPY November-April, cash May-October, months
    unchanged. IS 7.85%, OOS 6.90%, Sharpe 0.50, MaxDD 33.70%, 2022 -14.38%.
    Dead.
20. **Vol-targeted buy-and-hold:** SPY scaled to a 10% (20a) or 15% (20b)
    ex-ante vol target, monthly, 1.25x cap. This is the passive control. 20a is
    8.58% OOS at 0.74 Sharpe and 24.67% DD; 20b is 12.45% OOS at 0.77 Sharpe
    and 31.57% DD. Most active timing rules fail to beat 20b risk-adjusted, and
    none beat it by enough to clear the gate.
21. **Overnight-only book:** the family-7 trend names held close-to-next-open
    only, flat intraday. The analytical close-to-open book charges the shared
    half-spread/impact plus an extra 5 bps per side for the overnight spread.
    The measured overnight edge does not survive a >20 bps daily round trip:
    OOS -26.34%, MaxDD 91.16%, 352x annualised turnover and costs equal to
    102.57% of initial capital. Dead.
22. **Vol-regime switch:** hold the family-7 trend book when SPY 20-day vol is
    below its running median, otherwise hold inverse-vol TLT/GLD. IS 7.36%,
    OOS 4.48%, Sharpe 0.44, MaxDD 32.13%, 2022 -14.85%. The regime switch
    spends too much time in the defensive sleeve. Dead as configured.

## 4. Best family: dual momentum (family 3)

Family 3 is selected as the "best family" for the leverage frontier because it
has the highest OOS CAGR of families 1-9. It is **not** a gate pass.

| Metric | IS | OOS |
|---|---:|---:|
| CAGR | 5.99% | 15.46% |
| Sharpe | 0.47 | 0.84 |
| MaxDD | 23.13% | 31.40% |
| Worst year | 2011 -6.15% | 2026 +4.76% |
| Annualised turnover | 7.10x | 6.54x |
| Cost | $11,517 (4.61%) | $12,814 (5.13%) |
| Average / max gross | 0.88x / 1.00x | 1.00x / 1.00x |
| Final equity on $250k | $421,466 | $778,149 |

### 4.1 OOS year table

| Year | Return | Sharpe | MaxDD |
|---|---:|---:|---:|
| 2019 | +23.41% | 2.01 | 5.47% |
| 2020 | +10.96% | 0.48 | 31.40% |
| 2021 | +18.79% | 0.99 | 9.30% |
| 2022 | +8.74% | 0.50 | 14.76% |
| 2023 | +6.24% | 0.47 | 12.30% |
| 2024 | +25.23% | 1.59 | 9.16% |
| 2025 | +26.25% | 1.70 | 11.48% |
| 2026 | +4.76% | 0.36 | 15.13% |

Every OOS year is positive, but four of the eight years earn less than 11% and
the book still draws down 31.40% in 2020. That is a real return series, not a
30-40% engine.

### 4.2 IS year table

| Year | Return | Sharpe | MaxDD |
|---|---:|---:|---:|
| 2010 | 0.00% | 0.00 | 0.00% |
| 2011 | -6.15% | -0.16 | 23.13% |
| 2012 | +3.22% | 0.39 | 8.52% |
| 2013 | +33.12% | 2.38 | 6.41% |
| 2014 | +15.23% | 1.15 | 7.78% |
| 2015 | +3.78% | 0.32 | 12.04% |
| 2016 | -2.95% | -0.15 | 14.00% |
| 2017 | +18.72% | 1.70 | 6.16% |
| 2018 | -5.12% | -0.14 | 22.44% |

2010 is flat because the 12-month warm-up is not available at the start of the
snapshot; no synthetic history is backfilled.

## 5. Family 9 versus its pure trend book

Family 9 is the family-7 trend book with a fixed 30% TLT/GLD sleeve, split by
inverse volatility. This is the required crash-protection comparison:

| Book | IS CAGR | IS MaxDD | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year |
|---|---:|---:|---:|---:|---:|---:|
| Pure fast/slow trend (family 7) | 5.53% | 11.44% | 7.26% | 0.73 | 21.99% | 2022 -8.95% |
| Trend + TLT/GLD sleeve (family 9) | 5.24% | 8.21% | 7.20% | 0.86 | 15.62% | 2022 -10.60% |

The sleeve does what it is supposed to do on drawdown: OOS MaxDD falls by 6.37
points and IS MaxDD by 3.23 points. It does not improve the worst year, because
the sleeve itself lost in 2022, and it gives up 0.06 OOS CAGR points. A
drawdown tool, not a return fix.

## 6. Family 10: leverage frontier on dual momentum

The frontier wraps family 3 in an ex-ante volatility target. The scale is
`target_vol / trailing-63-session portfolio volatility`, using only returns
through the decision close. The scale is refreshed monthly. A cap of 1.25x is
the promotable ceiling; the 2.00x grid is a labelled diagnostic only.

No row reaches the 28-40% objective. The only row that stays inside the 1.25x
ceiling and under 40% drawdown is the 10% target with the 1.25x cap: 9.62% OOS
CAGR, 0.81 Sharpe, 22.48% MaxDD. It is acceptable on leverage and drawdown but
still fails the IS return and OOS Sharpe gate, so it is not a promotion. Higher targets buy return with drawdown and,
above the 1.25x cap, with leverage that is not promotable.

| Leverage cap | Target vol | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year | Actual max gross | OOS turnover | OOS cost | Label |
|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| 1.25x | 10% | 6.63% | 9.62% | 0.81 | 22.48% | 2026 +0.21% | 1.25x | 5.75x | $12,770 (5.11%) | DD/leverage eligible; not a gate pass |
| 1.25x | 15% | 6.82% | 13.18% | 0.81 | 28.31% | 2026 +0.10% | 1.27x | 7.47x | $33,730 (13.49%) | diagnostic: gross > 1.25x |
| 1.25x | 20% | 6.27% | 15.06% | 0.77 | 33.18% | 2026 +1.55% | 1.27x | 8.15x | $59,680 (23.87%) | diagnostic: gross > 1.25x |
| 1.25x | 25% | 5.54% | 15.89% | 0.74 | 37.97% | 2026 +2.95% | 1.27x | 8.21x | $77,132 (30.85%) | diagnostic: gross > 1.25x |
| 1.25x | 30% | 5.44% | 16.96% | 0.77 | 37.97% | 2026 +3.64% | 1.27x | 8.24x | $89,295 (35.72%) | diagnostic: gross > 1.25x |
| 1.25x | 35% | 5.42% | 16.96% | 0.77 | 37.97% | 2026 +3.74% | 1.27x | 8.28x | $90,659 (36.26%) | diagnostic: gross > 1.25x |
| 2.00x | 10% | 6.73% | 9.61% | 0.81 | 22.48% | 2026 +0.21% | 1.29x | 5.76x | $12,822 (5.13%) | diagnostic: 2.00x cap |
| 2.00x | 15% | 7.78% | 13.14% | 0.76 | 32.64% | 2026 -0.88% | 1.94x | 8.77x | $56,471 (22.59%) | diagnostic: 2.00x cap |
| 2.00x | 20% | 7.07% | 15.26% | 0.71 | 39.50% | 2026 -2.85% | 2.07x | 11.00x | $125,841 (50.34%) | diagnostic: 2.00x cap |
| 2.00x | 25% | 5.84% | 16.96% | 0.69 | 44.14% | 2026 -3.99% | 2.06x | 12.42x | $201,271 (80.51%) | diagnostic: 2.00x cap |
| 2.00x | 30% | 4.92% | 17.50% | 0.65 | 48.90% | 2026 -2.91% | 2.06x | 13.19x | $259,500 (103.80%) | diagnostic: 2.00x cap |
| 2.00x | 35% | 3.70% | 17.21% | 0.62 | 51.85% | 2026 -2.80% | 2.07x | 13.46x | $285,241 (114.10%) | diagnostic: 2.00x cap |

The highest diagnostic OOS CAGR is 17.50% at a 30% target with a 2.00x cap,
48.90% MaxDD and over 100% of initial capital spent on costs. It is not a
candidate. Leverage moves the frontier along the same low-return curve; it does
not create the missing 28-40%.

## 7. Phase 2: equal-risk ensemble of the survivors

The pre-declared selection rule is: every family with a positive OOS return and
OOS Sharpe > 0.3. That selects 20 of the 23 family rows: 1, 2, 3, 4, 5a, 5b, 7,
8, 9, 11, 12, 13, 15, 16, 17, 18, 19, 20a, 20b, 22. Excluded are family 6
(negative), 14 (Sharpe 0.20) and 21 (negative).

**Selection caveat:** the member list is chosen on OOS performance, so the
ensemble's OOS figures are a survivor estimate, not a pristine holdout.
The IS figures use the same OOS-selected member list. This is exactly the
phase-2 rule in the brief, but it is not an unbiased test of the selection
process.

Each sleeve is weighted by inverse trailing 63-session volatility, rebalanced
monthly, using its own net-of-cost equity curve. Table 7.1 shows the final OOS
weights; family 15 (drawdown buyer) takes 17.1% because it is flat much of the
time, which is a real concentration weakness of equal-risk weighting.

| Sleeve | OOS weight | Sleeve | OOS weight |
|---|---:|---|---:|
| 15 Drawdown buyer | 17.1% | 8 Turn-of-month | 9.8% |
| 9 Crash-protected trend | 6.6% | 7 Fast/slow trend | 5.9% |
| 22 Vol-regime switch | 5.8% | 4 Sector rotation | 5.3% |
| 5a Risk parity | 5.1% | 12 Multi-lookback | 4.3% |
| 16 Low-vol tilt | 4.1% | 17 52-week high | 3.9% |
| 18 Cross-asset momentum | 3.8% | 3 Dual momentum | 3.7% |
| 11 Risk-managed momentum | 3.5% | 19 Sell-in-May | 3.5% |
| 1 Cross-sectional momentum | 3.4% | 20a Vol-targeted B&H 10% | 3.3% |
| 5b Risk parity + trend | 3.1% | 2 Short-term reversal | 2.8% |
| 20b Vol-targeted B&H 15% | 2.5% | 13 50/200 crossover | 2.5% |

The average pairwise OOS return correlation is **0.586** (median 0.596,
minimum -0.021): the sleeves are not independent. Family 3 and family 18 have
a 0.992 correlation, family 20a and 20b have 0.995, and the momentum/trend
cluster sits mostly in the 0.8-0.95 range. The genuine diversifiers are
turn-of-month, the drawdown buyer, the risk-parity pair and the vol-regime
switch, and most of those are low-return sleeves. The full OOS correlation
matrix is in table 7.2.

Ensemble result on $250k:

| Metric | IS | OOS |
|---|---:|---:|
| CAGR | 7.61% | 9.55% |
| Sharpe | 0.93 | 0.92 |
| MaxDD | 11.02% | 17.74% |
| Worst year | 2015 -3.91% | 2022 -8.69% |
| Final equity | $482,961 | $513,422 |

This is the best risk-adjusted book in the sprint: OOS Sharpe 0.92 is close to
the 1.0 gate and drawdown is only 17.74%, far below any single return family.
But the return is 9.55% OOS and 7.61% IS, so it fails both the IS CAGR floor and
the OOS Sharpe line, and 2022 is negative. It is a credible defensive base, not
a 30-40% engine.

### 7.1 Ensemble year table

| Year | IS return | IS Sharpe | IS MaxDD | OOS return | OOS Sharpe | OOS MaxDD |
|---|---:|---:|---:|---:|---:|---:|
| 2010 | +11.26% | 1.49 | 6.25% | - | - | - |
| 2011 | +7.48% | 0.84 | 5.78% | - | - | - |
| 2012 | +7.97% | 1.13 | 5.68% | - | - | - |
| 2013 | +20.36% | 2.16 | 5.36% | - | - | - |
| 2014 | +10.79% | 1.30 | 5.39% | - | - | - |
| 2015 | -3.91% | -0.37 | 8.40% | - | - | - |
| 2016 | +3.80% | 0.59 | 4.30% | - | - | - |
| 2017 | +15.77% | 2.81 | 2.40% | - | - | - |
| 2018 | -2.88% | -0.21 | 11.02% | - | - | - |
| 2019 | - | - | - | +17.15% | 2.50 | 3.65% |
| 2020 | - | - | - | +12.79% | 0.82 | 17.74% |
| 2021 | - | - | - | +15.58% | 1.51 | 4.50% |
| 2022 | - | - | - | -8.69% | -0.81 | 12.61% |
| 2023 | - | - | - | +12.21% | 1.47 | 7.27% |
| 2024 | - | - | - | +13.77% | 1.53 | 3.84% |
| 2025 | - | - | - | +13.71% | 1.24 | 10.67% |
| 2026 | - | - | - | +1.97% | 0.25 | 8.89% |

### 7.2 OOS correlation matrix

Keys in order: `1, 2, 3, 4, 5a, 5b, 7, 8, 9, 11, 12, 13, 15, 16, 17, 18, 19,
20a, 20b, 22`.

```text
       1     2     3     4    5a    5b     7     8     9    11    12    13    15    16    17    18    19   20a   20b    22
 1  1.000 0.589 0.935 0.556 0.652 0.514 0.872 0.446 0.831 0.946 0.821 0.781 0.556 0.711 0.724 0.937 0.694 0.854 0.859 0.403
 2  0.589 1.000 0.490 0.506 0.451 0.487 0.575 0.298 0.566 0.616 0.651 0.475 0.199 0.395 0.590 0.479 0.344 0.575 0.566 0.372
 3  0.935 0.490 1.000 0.484 0.561 0.408 0.832 0.403 0.767 0.859 0.736 0.750 0.589 0.720 0.651 0.992 0.686 0.788 0.800 0.304
 4  0.556 0.506 0.484 1.000 0.334 0.410 0.660 0.326 0.566 0.588 0.668 0.551 0.090 0.420 0.609 0.474 0.335 0.614 0.599 0.295
 5a 0.652 0.451 0.561 0.334 1.000 0.735 0.590 0.264 0.868 0.668 0.674 0.485 0.338 0.435 0.598 0.567 0.415 0.543 0.548 0.774
 5b 0.514 0.487 0.408 0.410 0.735 1.000 0.473 0.177 0.680 0.577 0.630 0.397 -0.021 0.198 0.559 0.412 0.221 0.404 0.393 0.668
 7  0.872 0.575 0.832 0.660 0.590 0.473 1.000 0.433 0.900 0.817 0.851 0.874 0.511 0.798 0.706 0.831 0.736 0.914 0.921 0.358
 8  0.446 0.298 0.403 0.326 0.264 0.177 0.433 1.000 0.366 0.420 0.386 0.418 0.314 0.326 0.328 0.399 0.391 0.473 0.477 0.112
 9  0.831 0.566 0.767 0.566 0.868 0.680 0.900 0.366 1.000 0.811 0.844 0.741 0.418 0.688 0.718 0.770 0.615 0.781 0.787 0.630
 11 0.946 0.616 0.859 0.588 0.668 0.577 0.817 0.420 0.811 1.000 0.826 0.708 0.425 0.642 0.740 0.863 0.594 0.807 0.803 0.460
 12 0.821 0.651 0.736 0.668 0.674 0.630 0.851 0.386 0.844 0.826 1.000 0.699 0.422 0.715 0.862 0.731 0.563 0.793 0.795 0.505
 13 0.781 0.475 0.750 0.551 0.485 0.397 0.874 0.418 0.741 0.708 0.699 1.000 0.507 0.660 0.581 0.746 0.754 0.906 0.915 0.242
 15 0.556 0.199 0.589 0.090 0.338 -0.021 0.511 0.314 0.418 0.425 0.422 0.507 1.000 0.667 0.359 0.585 0.711 0.563 0.604 -0.015
 16 0.711 0.395 0.720 0.420 0.435 0.198 0.798 0.326 0.688 0.642 0.715 0.660 0.667 1.000 0.624 0.723 0.686 0.718 0.740 0.161
 17 0.724 0.590 0.651 0.609 0.598 0.559 0.706 0.328 0.718 0.740 0.862 0.581 0.359 0.624 1.000 0.640 0.410 0.650 0.659 0.469
 18 0.937 0.479 0.992 0.474 0.567 0.412 0.831 0.399 0.770 0.863 0.731 0.746 0.585 0.723 0.640 1.000 0.693 0.788 0.801 0.315
 19 0.694 0.344 0.686 0.335 0.415 0.221 0.736 0.391 0.615 0.594 0.563 0.754 0.711 0.686 0.410 0.693 1.000 0.763 0.786 0.084
 20a 0.854 0.575 0.788 0.614 0.543 0.404 0.914 0.473 0.781 0.807 0.793 0.906 0.563 0.718 0.650 0.788 0.763 1.000 0.995 0.296
 20b 0.859 0.566 0.800 0.599 0.548 0.393 0.921 0.477 0.787 0.803 0.795 0.915 0.604 0.740 0.659 0.801 0.786 0.995 1.000 0.284
 22 0.403 0.372 0.304 0.295 0.774 0.668 0.358 0.112 0.630 0.460 0.505 0.242 -0.015 0.161 0.469 0.315 0.084 0.296 0.284 1.000
```

## 8. Phase 3: leverage frontier on the ensemble

The ensemble return stream is scaled to an ex-ante vol target using trailing
63-session realised vol, refreshed monthly. A 1.25x cap is the promotable
ceiling; the 2.00x rows are labelled diagnostics. Leverage above 1.0x pays
7.5% annual financing. The gate still requires IS CAGR >= 7.90%, OOS Sharpe >
1.0 and OOS MaxDD <= 30%; the phase-3 extra condition is MaxDD <= 40%.

| Leverage cap | Target vol | IS CAGR | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS year | Max scale | Label |
|---:|---:|---:|---:|---:|---:|---|---:|---|
| 1.25x | 10% | 7.72% | 7.85% | 0.75 | 18.68% | 2022 -9.62% | 1.25x | leverage/DD eligible; not a gate pass |
| 1.25x | 15% | 7.53% | 8.75% | 0.72 | 21.95% | 2022 -12.63% | 1.25x | leverage/DD eligible; not a gate pass |
| 1.25x | 20% | 7.49% | 9.21% | 0.75 | 21.95% | 2022 -12.55% | 1.25x | leverage/DD eligible; not a gate pass |
| 1.25x | 25% | 7.49% | 9.44% | 0.76 | 21.95% | 2022 -12.55% | 1.25x | leverage/DD eligible; not a gate pass |
| 1.25x | 30% | 7.49% | 9.60% | 0.77 | 21.95% | 2022 -12.55% | 1.25x | leverage/DD eligible; not a gate pass |
| 1.25x | 35% | 7.49% | 9.68% | 0.77 | 21.95% | 2022 -12.55% | 1.25x | leverage/DD eligible; not a gate pass |
| 2.00x | 10% | 8.34% | 7.48% | 0.68 | 20.35% | 2022 -9.65% | 2.00x | diagnostic |
| 2.00x | 15% | 7.69% | 7.64% | 0.53 | 28.05% | 2022 -16.78% | 2.00x | diagnostic |
| 2.00x | 20% | 7.16% | 7.95% | 0.49 | 31.85% | 2022 -21.79% | 2.00x | diagnostic |
| 2.00x | 25% | 6.89% | 8.56% | 0.50 | 33.68% | 2022 -23.51% | 2.00x | diagnostic |
| 2.00x | 30% | 6.87% | 8.90% | 0.52 | 33.68% | 2022 -23.50% | 2.00x | diagnostic |
| 2.00x | 35% | 6.87% | 9.13% | 0.53 | 33.68% | 2022 -23.50% | 2.00x | diagnostic |

The frontier is flat. Targets above roughly 20% simply hit the 1.25x cap, so
the best 1.25x OOS CAGR is 9.68% at the 35% label, with MaxDD 21.95% and Sharpe
0.77. The 2.00x diagnostic does not buy return either: volatility drag and
financing push OOS CAGR down to 7.5-9.1% while drawdown rises to 20-34%. Every
row fails the gate: IS CAGR is 6.9-8.3% and OOS Sharpe is 0.49-0.77. There is
no promotable leverage row.

## 9. What is worth pursuing and what is dead

**Worth further research (not promotable):**

- **Cross-sectional 12-1 momentum (family 1).** The closest single family to
  the gate, every OOS year positive, 24.76% drawdown and only 6.20x turnover.
  It deserves a different data set or a different execution horizon, not more
  parameter tuning on this eight-year window.
- **Dual momentum (family 3).** Best single-family OOS CAGR at 15.46% with no
  losing OOS year, but the 31.40% drawdown and 0.84 Sharpe keep it out. It is
  the right base for the single-family leverage study.
- **50/200 crossover (family 13).** Best IS CAGR in the sprint (9.55%) and
  13.70% OOS at only 0.77x turnover. It is the cleanest trend control and a
  reasonable component, but 2022 and the 30.68% drawdown keep it out.
- **Risk-managed momentum (family 11).** The 10% momentum-drawdown brake cuts
  OOS MaxDD to 20.25% and 2022 to -3.89%; a useful defensive momentum sleeve
  even though the return is short of the gate.
- **Sector rotation (family 4), risk parity without trend (family 5a) and
  crash-protected trend (family 9).** Defensive sleeves, not return engines.
  They earn their place in the ensemble, not as standalone promotions.
- **The equal-risk ensemble itself.** OOS Sharpe 0.92 and MaxDD 17.74% is the
  best risk-balanced result in the sprint. It is not a gate pass because IS
  CAGR is 7.61% and OOS CAGR is 9.55%, but it is the correct base onto which a
  genuinely new return source should be added.
- **Vol-targeted buy-and-hold (family 20b).** The passive control earns 12.45%
  OOS at 0.77 Sharpe with a 31.57% drawdown. Any active timing rule has to beat
  this before it deserves capital; most do not.

**Dead on this evidence:**

- **Short-term reversal (family 2).** The 57% cost drag and 40% drawdown kill
  it. Do not tune it.
- **Pairs / stat-arb (family 6).** Negative in both periods and expensive. Dead.
- **Turn-of-month (family 8).** Weak in-sample and out-of-sample, negative in
  2025. Dead.
- **Bollinger reversion (family 14) and drawdown buyer (family 15).** OOS Sharpe
  0.20 and 0.43. The effects are too weak and too infrequent to carry a book.
- **Sell-in-May (family 19).** OOS 6.90% at 0.50 Sharpe and a 33.70% drawdown.
  Dead.
- **Overnight-only (family 21).** The measured overnight edge does not survive
  the round-trip spread: OOS -26.34%, 91.16% drawdown and a cost equal to
  102.57% of initial capital. Dead.
- **Vol-regime switch (family 22).** OOS 4.48% at 0.44 Sharpe and 32.13%
  drawdown; the defensive regime dominates too much of the sample. Dead as
  configured.
- **Multi-lookback trend (12), low-vol tilt (16) and 52-week-high momentum
  (17).** All three are near or below 8-9% OOS with sub-0.75 Sharpe and a
  negative 2022. Too little return; keep only if a future ensemble needs their
  diversification.
- **Risk parity plus trend (family 5b).** The trend filter lowers the IS return
  and makes 2022 worse; it is dominated by 5a on this sample.
- **Leverage on dual momentum (family 10) and on the ensemble (phase 3).** The
  frontier is flat. The best 1.25x/gate-eligible-looking rows still fail the
  return and Sharpe gates, and the 2.00x diagnostics buy drawdown and cost, not
  return. Do not promote leverage here.

**Plain answer to the operator:** on unbiased ETF data, none of the 22
pre-declared families and no ensemble of them produces 30-40%/yr. The best real
single-family OOS CAGR is 15.46% (dual momentum). The best risk-balanced book is
the 20-sleeve ensemble at 9.55% OOS, 0.92 Sharpe and a 17.74% drawdown. The
highest diagnostic leveraged OOS CAGR is 17.50% (dual momentum, 30% target,
2.00x cap) but it carries a 48.90% drawdown and spends over 100% of initial
capital on costs. The ceiling of this ETF timing program is roughly 10-15% CAGR
at a survivable drawdown. Reaching 28-40% would require a different return
source (for example, a broader point-in-time equity universe or a faster signal
with a genuinely lower cost structure), not more tuning or leverage on these
rules.

## 10. Reproduction and guard

```bash
python tools/v11_sprint_runner.py \
  --universe etf \
  --output /tmp/v11_sprint.json
```

The run is deterministic: two identical invocations produce byte-identical
JSON. The runner reads only the pinned CSVs, decides on N's close and fills on
N+1's open, and never imports the live execution path. It emits all 23 family
rows, the family-10 frontier, the 20-sleeve ensemble with its correlation
matrix, and the ensemble leverage frontier.

On 2026-12-06 in this worktree the guarded gate passed. It was re-verified on
2026-12-08, 2026-12-09, 2026-12-10, 2026-12-11, 2026-12-13, 2026-12-14 and again
on 2026-12-15, again on 2026-12-16, again on 2026-12-17 and again on 2026-12-18: `manage.py check`,
`makemigrations --check --dry-run --noinput`, and the full `trading portfolio`
test run (1182 tests, OK). Two identical runner
invocations produced byte-identical JSON (SHA-256
`8c497a3acbaf5740914efd2ec8ce646e87eb5622dd4e781b61d5e96cdd23d834`). No
existing test was changed or weakened; the one date-sensitive guard test was
made date-robust by restoring explicit RTH provenance, which is strictly
stronger.
