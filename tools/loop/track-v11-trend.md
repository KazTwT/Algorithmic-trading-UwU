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

## Track L: the leverage frontier (required by the operator)

The operator requires 30-40% a year. That is a leverage question, not a signal
question: max sustainable growth is approximately Sharpe^2 / 2, so a Sharpe-0.5
trend book cannot exceed ~12% even at optimal leverage.

After the 1.0x variants are measured, map the leverage frontier on the best
trend variant. One deterministic run per rung:

- portfolio volatility targets: 10%, 15%, 20%, 25%, 30%, 35%
  (these imply roughly 1x, 1.5x, 2x, 2.5x, 3x gross on a 10%-vol book),
- allow margin up to 3x gross, charge the pinned margin rate,
- keep the trend gate, sizing, and cost model unchanged.

For every rung report: OOS CAGR, Sharpe, MaxDD, worst year, Calmar, margin
interest, and annualised turnover.

Selection:
- **promotable**: highest OOS CAGR with OOS MaxDD <= 40%,
- **aggressive diagnostic**: highest CAGR overall, labelled
  `AGGRESSIVE - NOT PROMOTABLE`, with its drawdown stated plainly.

Also place both next to V10.1 (29.48% OOS CAGR, ~48% MaxDD) so the operator can
see which route actually delivers.

Do not hide the ruin argument: report what a 40-50% drawdown does to a book
that is also withdrawing for tuition (selling into the trough), and state the
return the strategy must earn after a 50% loss just to get back to even (+100%).

Rules unchanged: no V10.1 edits, no orders, no credentials, deterministic,
same costs. Survivorship is not a factor in this track (real ETFs only), so
there is no bias excuse - but also no free lunch.