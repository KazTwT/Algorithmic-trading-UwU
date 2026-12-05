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
## Consistency objective (replaces per-year matching)

Do NOT tune to match V10.1 year by year - that is curve fitting. Optimise the
full-period result with a consistency constraint:

- OOS CAGR >= 28% (average, not a floor),
- OOS Sharpe >= 1.10,
- OOS MaxDD <= 30%,
- at least 7 of the 8 OOS calendar years positive,
- worst OOS year >= -10%,
- both OOS halves positive.

M5R already meets the positive-years and worst-year tests (8 of 8 positive,
worst +1.11% in 2022). Its shortfall is **magnitude in the melt-up years**: it
beats V10.1 only 4 of 8 times because a 1.0x book cannot outrun 3x QQQ in
2019, 2021, 2023 and 2024.

## Where the gap actually is

The gap is the strong-bull years, not the bear years. Do not fix it by curving
the yearly numbers. Test, one per turn:

1. **Higher-beta selection within the same rules**: add higher-beta growth and
   small-cap names to the candidate pool, keep the trend gate and 5-name
   concentration, and measure the melt-up years and MaxDD.
2. **Momentum acceleration**: rank on 63-session momentum *and* the change in
   that momentum over the last 21 sessions, so the book rotates into names
   still accelerating rather than already-extended winners.
3. **Concentration with a cap**: 4 names at 0.25 each vs 5 at 0.20, within the
   50% per-name cap, and measure both CAGR and MaxDD.
4. **Optional crash protection**: 1x inverse ETFs (SH, PSQ, TBF) may be added
   as candidates or as a defensive sleeve. They are allowed because they are
   1x; TQQQ/QLD/UPRO/SSO stay banned.

A variant is kept only if it passes the consistency gate above and does not
regress the unbiased 17-ETF cross-check by more than one point.
## Gate update: every OOS year must be positive

The consistency gate is now:

- **every one of the 8 OOS calendar years strictly positive (worst year > 0%)**,
- OOS CAGR >= 28%,
- OOS Sharpe >= 1.10,
- OOS MaxDD <= 30%,
- both OOS halves positive.

The current M5R winner already satisfies the per-year rule on the stock
snapshot (2019 +21.46, 2020 +103.45, 2021 +27.41, 2022 +1.11, 2023 +55.61,
2024 +12.46, 2025 +20.33, 2026 +22.34; worst +1.11%). Treat that as the floor
to protect, not as evidence that the edge is real: the unbiased 17-ETF version
of the same rules has a *negative* 2022, so the all-positive record is partly a
property of the biased stock snapshot. Report both numbers for every kept
variant and never claim the biased all-positive record as an investable fact.
## Two tracks (operator decision)

### Track A - hedged long/short (PROMOTABLE)

Add **1x inverse ETFs** to the universe or as a defensive sleeve: SH (inverse
S&P), PSQ (inverse QQQ), TBF (short 20y). No SQQQ in this track.

Test, one per turn:
1. inverse ETFs as candidates in the same momentum rank (they must pass the
   same trend gate);
2. inverse sleeve: 15-25% of gross in SH/PSQ when SPY is below its SMA200;
3. bear-regime switch: 0% long equities plus an inverse sleeve when both SPY
   and breadth are below trend.

Gate: every OOS year strictly positive, average CAGR >= 28%, Sharpe >= 1.10,
MaxDD <= 30%, both halves positive. Report turnover and cost, and the effect on
the melt-up years (2019/2021/2023/2024) explicitly - a hedge that fixes 2022
but guts 2023 is a bad trade.

### Track B - force a 28% floor (NON-PROMOTABLE DIAGNOSTIC)

Answer the question "what would it take?" and label the row
`AGGRESSIVE - NOT PROMOTABLE` no matter how good it looks:

- allow `max_gross` up to 2.0 and inverse ETFs including SQQQ (3x),
- test whether ANY configuration produces every OOS year >= 28%,
- report the full year table, MaxDD, margin interest, and how much of the
  result depends on the 2022 short leg.

Never propose Track B for paper or live. Its purpose is to show the operator
the real cost of a guaranteed floor.

Anti-gaming rules still apply to Track A. Track B is exempt from the promotion
rules but must be reported honestly.