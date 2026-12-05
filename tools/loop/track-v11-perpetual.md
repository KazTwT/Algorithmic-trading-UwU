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

## Session timing and the 23/5 market

The market is moving to a 23/5 schedule. Continuous overnight history does not
exist, so it cannot be backtested directly - but the daily bars already contain
both components of every session:

- overnight return = next open / today's close - 1
- intraday return  = today's close / today's open - 1

Test these as hypotheses, one per turn:

1. **Decompose the current best variant's P&L** into overnight and intraday
   components. Report the split per year. If the edge is mostly overnight, the
   23/5 schedule is a tailwind and execution should move into the overnight
   session; if it is intraday, overnight trading adds cost for nothing.
2. **Overnight-only sleeve**: hold names with positive trailing overnight drift
   from close to next open and flatten during the regular session.
3. **Avoid/flatten names with negative overnight drift** (a filter, not a new
   universe).
4. **Session-spanning holds** versus flat-at-open, and the cost of the extra
   session.

Overnight sessions are thinner than RTH: apply a conservative extra spread
(+10 to +25 bps) to any overnight leg and keep the variant only if it survives
that cost. State that this is an out-of-sample structural change with no direct
history, so any overnight result is a hypothesis, not a validated edge.

Rules, gate and plateau rule are unchanged.
## V6 lessons (from the retired engine)

V6 reached high daily P&L with a broad book plus leverage and compounding into
winners, not with a single leveraged bet: up to 35 positions, half-Kelly
(8.31%), 1.25x in a strong bull, pyramiding at +10% (0.35x tranche) and +25%
(0.25x tranche), chandelier and breakeven ratchets.

V11 currently has pyramid machinery but the selected variants do not use it,
and has no breakeven ratchet or chandelier exit. Test these, one at a time:

1. **Pyramiding into confirmed winners** - add 0.25-0.35x of the original
   tranche at +10%, again at +25%, never exceeding `max_position_weight`.
2. **Breakeven ratchet** - once a position is +8%, raise the stop to entry
   (or entry plus costs) so a winner cannot become a loser.
3. **Chandelier exit** - trail at the highest close minus 2.5-3x ATR(14)
   instead of a fixed percentage.
4. **Half-Kelly sizing with the concentration cap** - size by
   `score x kelly_fraction / vol`, capped as today.

Report the effect on both CAGR and drawdown; a winner-adding rule that also
raises drawdown must be judged against the 40% cap. These rules are only for
promotable variants if the gate and the unbiased ETF cross-check both hold.