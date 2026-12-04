# T-V11S: beat V10.1 with a stock + ETF universe

V11 currently ranks only 17 US ETFs, which caps its upside: a diversified,
inverse-vol, 75-100% gross ETF book cannot match V10.1's 3x leveraged trend
engine. The fix is a broader universe, not more leverage.

## Universe

Both snapshots are in the repo and must be used together:

- `data/yahoo/*.csv` — 17 US ETFs (the original V11 universe).
- `data/yahoo_stocks/*.csv` — ~45 liquid large caps, one CSV per ticker, same
  OHLCV+adjclose schema.
- `data/yahoo_stocks/sectors.json` — `{ticker: sector}` for the stock names.
  ETFs keep using `V11_REAL_SECTORS`.

**Caveat you must state in every report:** the stock list is today's large-cap
set, so the stock backtest carries survivorship bias. Label it clearly; never
present the stock-universe numbers as an investable index.

## Goal

Beat V10.1 on real data without weakening the strategy:

- out-of-sample (2019-01 .. 2026-12) CAGR >= 29.48%,
- out-of-sample Sharpe >= 0.86,
- out-of-sample max drawdown <= 30%,
- in-sample (2010-2018) CAGR >= 7.90% (do not regress the baseline),
- determinism, no lookahead, `session-N close -> N+1 open`, same cost model.

## Work, one change per turn

1. Extend the runner (`tools/v11_backtest_runner.py`) to load both snapshots and
   to accept `--universe etf|stock|all`. Keep the ETF-only baseline reproducible.
2. Establish the baseline for `--universe all` (same V11 config, 45 stocks added).
3. Then one hypothesis per turn: momentum windows, rank weighting, number of
   holdings, sector caps, volatility targeting, rebalance cadence, a quality
   proxy, a stock-vs-ETF tilt. State the hypothesis, run it, record the row.
4. Keep a variant only if ALL gate conditions above hold. Otherwise revert.
5. Append every run to `docs/strategy_v11_stocks.md`: date, hypothesis, universe,
   IS CAGR/Sharpe, OOS CAGR/Sharpe/MaxDD, verdict.

## Hard rules (unchanged, enforced)

- Never edit `trading/services/strategy_v10.py`, execution, order, broker, risk,
  or settings code. V10.1 stays byte-identical.
- Never enable trading, never place orders, never touch credentials.
- No synthetic data in any reported number.
- Not allowed to win by weakening: `min_positions`/`target_positions` >= 3,
  `max_position_weight` <= 0.50, keep `cash_only=True`, `max_gross` <= 1.0,
  no inflated safety thresholds, no flattened `regime_steps`, no leveraged ETFs.
- Do not commit or push; the controller commits after each turn.
- Never touch `main` or any branch other than this one.

## Definition of done

Reply `DONE` when a variant satisfies every gate condition, or when the turn
budget is exhausted with `docs/strategy_v11_stocks.md` current and tests green.
