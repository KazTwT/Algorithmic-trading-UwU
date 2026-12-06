# T-V18: custom composite engine (the V6-style build)

Stop testing wrappers. Build a new engine from the ideas that worked, then
measure it honestly. Free ETF data only.

## Engine spec (implement in the research branch)

**Universe**: the 17 ETFs in `data/yahoo` plus the factor/sector set already in
`data/yahoo_div` if available. Real prices only.

**Regime gate**
- risk-on when SPY close > SMA200 AND SPY 20-session vol < trailing 80th pct;
- half-size when only one condition holds; cash when neither.

**Ranking** (custom composite, not a single factor)
- score = 0.45 * 126-session return + 0.30 * 63-session return + 0.25 * trend
  (close/SMA200 - 1, clipped);
- require positive 126-session return;
- hold the top 8, equal risk budget.

**Sizing**
- inverse 20-session vol, floor 8%, cap 20% per name;
- portfolio vol target 20%, gross cap 1.25x;
- Kelly-style cap: no name above 0.20 weight, no sector above 0.50.

**V6 compounding rules**
- pyramid: add 0.25x of the original tranche at +10%, again at +20%, capped by
  the per-name weight limit;
- breakeven ratchet: once +8%, stop to entry;
- chandelier exit: highest close - 3.0x ATR(14);
- hard stop: -15% from entry.

**Risk brake**
- drawdown ladder: 1.25x -> 1.0x at -8%, -> 0.75x at -14%, -> 0.5x at -20%;
  restore one step after a 5% recovery.

## Measurement

- 2011-2026, IS 2011-2018 / OOS 2019-2026, $250k, session-N close -> N+1 open,
  shared cost model + 5-10 bps slippage.
- 4-fold walk-forward, Monte Carlo 1,000 paths, per-year table.
- Compare against V10.1 (29.4%/40%), the blend (24.3%/25%), trend (16.8%/23%).

## Gate

40% CAGR / 25% MaxDD. Report the real number; mark any winner `UNREJECTED` if
it depends on a short or biased sample. No tuning after seeing results; one
configuration, a priori.

## Rules

- No V10.1/execution/settings edits, no orders, no credentials.
- No synthetic data, no back-filled tickers.
- Do not commit or push; the controller commits.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v18_composite.md`: the spec-to-code map, IS/OOS table, fold
table, MC, year table, and a plain verdict.

## Keep-only-if-better rule (operator mandate)

Do not accumulate components. Evaluate every change against the current best on
the SAME out-of-sample window:

- keep a change only if it **improves OOS CAGR** without worsening MaxDD, OR
- improves OOS Sharpe by >= 0.05 with no CAGR loss, OR
- cuts MaxDD by >= 3 points with no CAGR loss.

Otherwise revert it immediately and record one row: "no improvement".

Test one change at a time. If the base engine is already worse than the current
best honest book (24.26% CAGR / 24.95% DD), say so in the first turn and stop
adding components; report the base result and the gap.