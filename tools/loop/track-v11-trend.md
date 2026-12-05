# T-V11T: trend following on the real ETF universe (new family)

## Why this is a different strategy

The stock-momentum track failed on the point-in-time 2010 universe (2.11% OOS).
Do not re-tune it. This track tests a different, evidence-backed family:

**Time-series momentum (trend following)** - hold an asset only while its own
trend is up; otherwise hold cash. It has a century of out-of-sample evidence
across asset classes, and it is the family V10.1 belongs to (a concentrated 3x
version of it).

## Universe

`data/yahoo` - the 17 real ETFs (no survivorship bias):
SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC.

This is a multi-asset set: US and international equity, Treasuries, gold and
sectors. Enough breadth for a diversified trend book.

## Baseline to beat

| Book | OOS CAGR | OOS Sharpe | MaxDD |
|---|---:|---:|---:|
| V11S-M5R on 17 ETFs | 5.64% | 0.49 | 16.73% |
| Buy and hold SPY (reference) | ~10-11% | ~0.6 | ~34% |

## Hypotheses, one per turn

1. **Classic 12-minus-1 momentum, monthly**: for each ETF, hold if
   `close > SMA200` AND its 12-1 return (252 sessions skipping the last 21) is
   positive. Inverse-vol weight across held names, max 8 names, rebalance
   monthly. Cash for the rest.
2. **Dual momentum**: rank held names by 12-1 momentum and keep the top 5;
   require absolute momentum > 0 to be held at all.
3. **Volatility targeting**: scale gross to a 12-15% portfolio vol target
   (cap 1.0x; no margin).
4. **Trend on bonds and gold separately**: they often trend when equities do
   not; test whether allowing them to be held independently improves the
   worst years.
5. **Rebalance cadence**: monthly vs weekly, and the cost of each.

## Gate

- every OOS year strictly positive is the stretch goal; report the real table,
- OOS CAGR as high as it goes; report honestly if it cannot reach 28%,
- OOS Sharpe > 1.0,
- OOS max drawdown <= 30%,
- IS CAGR >= 7.90%,
- deterministic, same cost model, session-N close -> N+1 open fill.

## Rules

- No V10.1, execution, broker or settings edits. No orders, no credentials.
- No synthetic data; do not invent series.
- No leverage above 1.25x, no leveraged ETFs, no weakened stops/breaker.
- Do not commit or push; the controller commits after each turn.
- Never touch `main` or any branch other than this one.

## Deliverable

Write `docs/strategy_v11_trend.md`: the variant table (IS/OOS CAGR, Sharpe,
MaxDD, worst year, turnover, cost), the year-by-year table against V10.1, and
a plain verdict: is diversified trend following a real edge here, and what is
the highest CAGR it reaches inside the 30% drawdown cap?

Report the unbiased universe result as the headline - there is no stock
snapshot in this track, so there is no survivorship excuse.

Reply `DONE` when the best variant is found or turns are exhausted.
