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
