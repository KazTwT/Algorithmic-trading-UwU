# T-V17: wrapper ETFs (honest, free, untested classes)

We cannot price options ourselves, but real funds already run those strategies
and publish honest NAVs. Test the wrappers, not a model.

Universe (`data/yahoo_wrap`): QYLD JEPI DIVO XYLD RYLD (covered-call/income),
DBMF KMLM (managed futures), CAOS BUFR (tail/buffer), SPY QQQ TLT GLD SVXY VIXY.
Real prices only; each fund's own fees and execution are inside its NAV.

## Tests, one per turn

1. **Buy-and-hold each wrapper** 2019-2026 (or from inception): CAGR, Sharpe,
   MaxDD, worst year. Establish which wrapper actually delivers.
2. **Wrapper + 200-session trend overlay**: hold the wrapper above its own SMA200,
   cash otherwise. Does timing improve the wrapper?
3. **Income sleeve**: equal-weight QYLD/JEPI/DIVO/XYLD/RYLD, monthly, and its
   correlation to SPY. Report total return, not yield.
4. **Managed-futures sleeve**: DBMF + KMLM equal weight; correlation to SPY and
   to the 185d/8-ETF trend book. This is the free proxy for the futures
   diversification we could not test directly.
5. **Blend**: best wrapper sleeve + V10.1 + trend book, risk-parity weights.
   Report CAGR, Sharpe, MaxDD, MC 5th percentile.
6. **Falsification check**: for any sleeve that looks good, rerun with a one-day
   signal delay and 2x costs. If it dies, say so.

## Gate

40% CAGR / 25% DD remains the target, but this track is honest measurement:
report the real numbers, and mark any winner `UNREJECTED - needs audited data`
rather than candidate if it relies on a short history (DBMF 2019+, KMLM 2020+,
CAOS 2022+, BUFR 2020+).

## Rules

- No model-priced options, no synthetic data, no back-filled tickers.
- No V10.1/execution/settings edits, no orders, no printed credentials.
- Short histories must be stated; no claiming a 7-year result from 2 years.
- Do not commit or push; the controller commits.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v17_wrap.md`: wrapper table, trend-overlay table, sleeves,
blend, falsification, and a plain verdict on whether any wrapper class adds
enough to matter.

## Next test (Builder): look through DBMF's NAV

Does the managed-futures wrapper's edge come from real trend exposure, or from
its roll schedule and fee structure? Free data, new test:

1. Pull free Yahoo front-month futures: CL=F, GC=F, ZN=F, ES=F, 6E=F (state
   which exist and their history).
2. Build a simple 200-session trend signal per contract, equal risk.
3. Regress DBMF's daily NAV returns on that replica (beta, RÂ², tracking error).
4. Report whether DBMF's return is explained by the replica, and whether the
   residual (roll/selection) is positive and persistent.

Verdict: this is a falsification tool only (Gatekeeper). No promotion from
tracking error. If the replica explains most of the NAV, the sleeve is
testable without buying fund data; if not, the wrapper is doing something we
cannot see for free. Do not tune the trend rule.
## Operator mandate: 30/40/50 leverage frontier on the stacked blend

The operator wants to see how far the best stacked sleeve can be pushed. On the
best risk-parity blend from section 6 (managed-futures or income sleeve +
V10.1 + trend), run:

- gross 1.00x, 1.25x, 1.50x, 2.00x (2x is a labelled diagnostic),
- margin at 7.5% on the borrowed part,
- report OOS CAGR, Sharpe, MaxDD, worst year, MC 5th-pct CAGR and P(touch 40% DD),
- report the 30/40/50 rows side by side: what gross is needed and what drawdown
  it implies.

Do not tune weights or signals. If 30% requires >1.25x, say so; if 50% requires
>3x or a drawdown above 60%, say so. This is the last free-data frontier for the
operator's target, so make the table explicit.
## Council-approved final test: income + managed-futures mix

Builder's proposal, accepted by the Gatekeeper as a robustness test (it cannot
buy the missing 23 points, but it can improve the book the operator actually
runs).

Rules:
- sleeve A = 1.25x income (QYLD/JEPI/DIVO/XYLD/RYLD equal weight),
- sleeve B = 1.25x managed futures (DBMF/KMLM equal weight),
- equal volatility risk budget between A and B, monthly rebalance,
- same window and costs, walk-forward 4 folds, MC 1,000 paths.

Kill criterion (pre-registered): if the blend's MaxDD is not at least **5pp
better than income alone at equal CAGR**, drop the mix and run income alone.
Report CAGR, Sharpe, MaxDD, worst year, and the gap to 16.7%/50% explicitly.