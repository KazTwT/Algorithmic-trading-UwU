# T-V11SPRINT: test every credible family, not one

The stock-momentum family failed on a point-in-time universe (2.11% OOS). The
operator requires 30-40%/yr. Stop arguing about whether it exists and test the
families systematically on **unbiased ETF data**, one per turn, with the same
runner, costs and dates.

Universe: `data/yahoo` (17 real ETFs, no survivorship). Use `--universe etf`.
Dates: IS 2010-2018, OOS 2019-2026, $250k, default cost model, N close -> N+1
open.

## Family queue (one per turn, in order)

1. **Cross-sectional 12-1 momentum**: rank ETFs by 12-minus-1 return, hold the
   top 3-5 with positive absolute momentum, monthly, inverse-vol weights.
2. **Short-term reversal**: buy the worst 3-5 day performers among ETFs above
   SMA200, hold 3-5 sessions, equal weight, strict stop.
3. **Dual momentum**: absolute (own 12-1 > 0) AND relative (top N), monthly.
4. **Sector rotation**: rank the 11 sector ETFs by 63-session momentum, hold top
   3, cash if below SMA200.
5. **Risk parity**: inverse-vol across equities (SPY), long bonds (TLT), gold
   (GLD), monthly rebalance, no trend filter, then add the trend filter.
6. **Pairs / stat-arb**: trade the z-score of the spread for two correlated
   pairs (SPY/QQQ, GLD/SLV, XLE/XLB), dollar-neutral, exit at z=0.
7. **Fast/slow trend blend**: 6-month and 12-month trend votes per asset, hold
   when both positive, half size when split.
8. **Turn-of-month / seasonality**: long equities only in the last 2 and first 3
   sessions of the month, flat otherwise; measure honestly.
9. **Crash-protected trend**: trend book plus a TLT/GLD sleeve sized by inverse
   vol; compare worst-year and MaxDD against the pure trend book.
10. **Leverage frontier on the best family from 1-9**: vol targets 10-35%,
    report CAGR/DD; promotable only under 40% DD.

If a family fails, record the row and move on. Do not tune a failed family.

## Gate

- IS CAGR >= 7.90%, OOS Sharpe > 1.0, OOS MaxDD <= 30% for a promotable row,
- report the real CAGR even when it is far below 28%,
- every OOS year positive where possible,
- deterministic, same costs, no lookahead, no synthetic data.

## Rules

- No V10.1/execution/broker/settings edits. No orders. No credentials.
- No leverage above 1.25x for promotable rows; >1.25x only as a labelled
  diagnostic in family 10.
- Never touch `main`; work only on this branch.
- Do not commit or push; the controller commits each turn.

## Deliverable

`docs/strategy_v11_sprint.md`: one row per family (IS/OOS CAGR, Sharpe, MaxDD,
worst year, turnover, cost, verdict), the year table for the best family, and a
plain statement of which families are worth pursuing and which are dead.

Reply `DONE` when the queue is exhausted or a family passes the gate and the
leverage frontier is mapped on it.

## Extended family queue (11-22)

Continue after family 10, one per turn. Same universe, costs, dates, gate.

11. **Risk-managed momentum**: 12-1 momentum scaled by realised vol; cut the
    book by half after a momentum drawdown > 10%.
12. **Multi-lookback trend**: average the sign of 1/3/6/12-month returns per
    asset; hold when the average is positive, size by inverse vol.
13. **50/200 crossover**: long SPY/QQQ when SMA50 > SMA200, cash otherwise;
    the simplest possible trend rule, as a control.
14. **Bollinger reversion**: buy SPY at 2 sigma below its 20-day mean, exit at
    the mean or after 10 sessions; cash otherwise.
15. **Drawdown buyer**: buy SPY after a 10% drawdown from its 60-day high, hold
    until a 5% recovery, then flat.
16. **Low-volatility tilt**: hold the 3 lowest-vol sector ETFs that are above
    SMA200, monthly.
17. **52-week-high momentum**: hold the ETFs closest to their 52-week high
    (George-Hwang), monthly, absolute trend filter.
18. **Cross-asset momentum**: rank equities/bonds/gold/sectors together by 12-1
    and hold the top 3 with positive absolute momentum.
19. **Sell-in-May**: long equities November-April, cash May-October; measure
    honestly, do not tune the months.
20. **Vol-targeted buy-and-hold**: SPY exposure scaled to a 10-15% vol target;
    the passive control that tells us whether any timing rule beats it.
21. **Overnight-only book**: hold the trend names from close to next open and
    flatten intraday, charging the extra overnight spread; uses the measured
    overnight edge.
22. **Vol-regime switch**: when SPY 20-day vol is below its median, hold the
    trend book; when above, hold TLT/GLD only.

## Phase 2 - ensemble the survivors

Do not stop at single families. After the family rows are recorded:

1. Select every family with a positive OOS return and Sharpe > 0.3.
2. Build a combined book: allocate risk equally across selected sleeves,
   rebalance monthly, and account for their realised correlation (report the
   correlation matrix).
3. Report the ensemble's IS/OOS CAGR, Sharpe, MaxDD and worst year.
4. Diversification is the point: several 0.3-0.5 Sharpe sleeves with low
   correlation can produce a 0.8-1.0 Sharpe book. That is the credible path to
   a high CAGR at a survivable drawdown.

## Phase 3 - leverage frontier on the ensemble

Vol targets 10-35% on the ensemble, same reporting as family 10. Promotable
only under 40% MaxDD.

This is the whole program: many families, keep the survivors, combine them,
then size them. Do not declare the ceiling until Phase 2 and 3 are reported.