# T-V11P: perpetual improvement (stop only on a real plateau)

You are continuing an ongoing research program. Work from the current state of
this branch, never restart from scratch.

## Read first

- `docs/strategy_v11_stocks.md` - the stock-universe history.
- `docs/strategy_v11_m5.md` - M5R, the barbell results, and the return frontier.
- `tools/v11_backtest_runner.py` - the only way results are produced.

## Objective

Maximise OOS CAGR subject to survival. Current rules:

- promotable: OOS MaxDD <= 40%, no OOS year worse than -30%, IS CAGR >= 7.90%,
  `max_gross` <= 1.25, `margin_limit` <= 0.25, default stops/breaker/regime,
  `min_positions` >= 3, `max_position_weight` <= 0.50, no leveraged ETFs;
- the unbiased 17-ETF run is the honesty check and must be reported next to every
  winner;
- survivorship bias must be stated in every summary.

## How to spend each turn

1. Read the current best row (highest OOS CAGR that passes).
2. Propose ONE hypothesis that could plausibly beat it. Vary the *idea*, not the
   third decimal: new signal family (trend, carry/proxy, reversal, breadth,
   dispersion, volatility risk premium proxy, seasonality), new sleeve
   structure (core+sleeve split, sleeve sizing), or new risk control
   (time stops, partial de-risking, crash filter).
3. Run it once, deterministically. Append the row.
4. Keep it only if it beats the current best AND passes the gate.

## Plateau rule (this is what ends the program)

If **three consecutive turns** produce no gate-passing improvement, or the last
six rows are within 0.5 CAGR points of each other with no better drawdown, then:

1. write the line `PLATEAU: STOP` at the top of `docs/strategy_v11_m5.md`,
2. summarise the best variant, its unbiased cross-check, and why further search
   is now noise-fitting,
3. reply `DONE`.

Do not delete or weaken earlier rows.

## Hard rules

- Never edit V10.1, execution, broker, risk or settings code. No orders, no
  credentials, no synthetic data.
- Do not commit or push; the controller commits after each turn.
- Never touch `main` or any branch other than this one.
