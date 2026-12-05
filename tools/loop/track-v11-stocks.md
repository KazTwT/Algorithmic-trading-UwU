# T-V11B2: 5 core slots + a short-term sleeve

## Idea under test

Replace the single 5-name momentum book with a barbell:

- **Core sleeve**: the current V11S-M5R rules - 5 names, 63-session momentum,
  21-session selection cadence, rank weighting, absolute trend gate
  (`close > SMA200` and 84-session return > 0), ATR 2.5x, max 4 names/sector.
- **Tactical sleeve**: the rest of the capital in short-horizon trades with
  5-10 session holds, re-ranked daily or every 2 sessions.
- Capital splits to test: **60/40 and 50/50** core/tactical.

## Tactical sleeve candidates (one per turn, not a parameter sweep)

1. 5-session breakout: buy names making a new 20-session high, exit after
   5-10 sessions or on a 5% stop.
2. Short-term reversal: buy the worst 5-day performers among liquid names that
   are still above SMA200, exit after 3-5 sessions.
3. 10-session momentum: top 3-5 names by 10-session return above SMA50.
4. Earnings-drift style proxy: 10-session momentum after a 20-session high,
   exit on a 7-session hold.

## Gate (net of the shared cost model)

- OOS CAGR >= 29.48% and >= the M5R baseline 30.53% if possible,
- OOS Sharpe >= 1.00,
- OOS max drawdown <= 30%,
- IS CAGR >= 7.90%,
- both OOS halves positive, no year worse than -15%,
- **report turnover and total cost drag explicitly** - short-term trading must
  pay for itself after spreads and impact.

Report a year-by-year table (V11 barbell, V10.1, beat/lose) for every kept
variant, and compare against the M5R single-book baseline.

## Hard rules

- `cash_only=True`, `max_gross` <= 1.0 for promotable variants. No leverage in
  this track (leverage is tested elsewhere).
- `min_positions` >= 3 in each sleeve; `max_position_weight` <= 0.50; default
  stops, breaker and `regime_steps` preserved.
- No leveraged ETFs, no V10.1/execution/broker/settings edits, no orders, no
  credentials, no synthetic data.
- State survivorship bias in every report.
- Do not commit or push; the controller commits after each turn.

## Deliverable

Append a "Barbell (core + tactical)" section to `docs/strategy_v11_m5.md`:
variant table (split, sleeve rule, IS/OOS CAGR, Sharpe, MaxDD, turnover, cost),
the year-by-year table, and an explicit verdict on whether the tactical sleeve
adds net return after costs. Reply `DONE` when the best barbell variant is found
or turns are exhausted.
