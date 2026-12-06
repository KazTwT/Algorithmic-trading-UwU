# T-V13: aggressive leveraged momentum (maximum return)

The operator wants the highest CAGR available and accepts high drawdowns.
This track is a labelled **aggressive diagnostic**, not a promotable strategy,
and must never be described as safe.

Universe: `data/yahoo_aggr`, 18 leveraged ETFs (3x index/sector funds) plus
UGL (2x gold) and TMF (3x Treasuries). 2010-2026 where history exists.

## Variants, one per turn

1. **Top-2 momentum rotation**: rank by 126-session return, hold the top 2 with
   a positive 200-session trend, equal weight, monthly. Report CAGR/Sharpe/MaxDD,
   worst year, and the worst drawdown month.
2. **Top-5 diversified momentum**: same but hold the top 5, equal weight. Lower
   single-name risk, lower CAGR. Report holdings count.
3. **Trend-gated top-3 with vol targeting**: scale gross to 25% or 30% vol with
   a 1.0x cap; report whether the gate reduces drawdown without killing CAGR.
4. **TQQQ-only control**: buy and hold TQQQ for reference.
5. **Monte Carlo** (1,000 block-bootstrap paths): median CAGR,
   5th-percentile CAGR, 95th-percentile MaxDD, probability of a 70% drawdown.

## Reporting

For every row: CAGR, Sharpe, MaxDD, worst year, Calmar, turnover, cost, and the
year table. State explicitly that a 3x ETF can lose 80-95% in a bad cycle, and
that these funds can be closed or reverse-split.

## Rules

- No crypto, no V10.1/execution/settings edits, no orders, no credentials.
- No synthetic data. Real prices only.
- This is NOT promotable regardless of results; label every row
  `AGGRESSIVE - DIAGNOSTIC ONLY`.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v13_aggr.md`: the variant table, year table, Monte Carlo, and the
plain statement of the highest CAGR and the drawdown that comes with it.

Reply `DONE` when the variants and Monte Carlo are complete.
