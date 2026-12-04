# T-V11R: V11 real-data walk-forward

The V11 engine, simulator, tests and docs are already committed on this branch
(`loop/v11`, commit d7f55ba). The only thing missing is a real-market backtest:
the published report used a synthetic snapshot and the promotion gate is closed.

## Real data

`data/yahoo/` contains daily OHLCV+adjclose CSV per ticker, downloaded from the
Yahoo chart API on 2026-12-03:

SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC

- 2010-01-04 .. 2026-12-03 for most; XLRE starts 2015-10, XLC 2018-06
  (their real inception dates). Treat a ticker as unavailable before its first
  row; never backfill or look ahead.
- ETFs do not delist, so this universe has no survivorship bias.
- Use adjusted close for returns and splits/dividends.

## Work

1. Add a loader that reads `data/yahoo/*.csv` into whatever snapshot structure
   `historical_simulator.py` already consumes. Keep `build_synthetic_snapshot`
   for tests; do not delete it.
2. Re-run the same walk-forward: in-sample 2010-2018, out-of-sample 2019-2026,
   $250,000 each, same commission/slippage/margin assumptions as the existing
   report. Deterministic, no lookahead: decide on session N close, fill N+1 open.
3. Compare V11 against V10.1 on the same dates and capital.
4. Rewrite `docs/strategy_v11_backtest.md` with:
   - data provenance and the exact ticker list,
   - the real results tables (CAGR, Sharpe, Sortino, max DD, worst day/month,
     turnover, hit rate, avg hold, max gross),
   - per-year and per-regime breakdown,
   - an explicit verdict: does V11 beat V10.1 on CAGR and Sharpe while keeping
     max drawdown inside the documented limit? If not, say so plainly and close
     the promotion gate.
5. Keep every existing test green. Add a test for the CSV loader and for the
   no-lookahead boundary if practical.

## Rules

- Work only in this worktree on `loop/v11`. Never merge, never touch main.
- Do not edit V10.1 or its invariants.
- Do not invent numbers: every figure in the report must come from the run.
- The gate is `trading.tests.test_strategy_v10` + `trading.tests.test_strategy_v11`.
- Reply with a line containing exactly DONE when the report is rewritten and
  the gate passes.
