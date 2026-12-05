# T-V11MAX: the return frontier

Objective: maximise OOS CAGR. The only constraint that matters is survival:
a strategy that compounds 80%/yr and then draws down 70% has not made money.

## Method

Map the frontier with a small, fixed grid - not a parameter sweep:

- `max_gross` in {1.0, 1.25, 1.5, 2.0}
- breadth in {3, 5, 8}
- momentum lookback in {63, 105, 126}
- regime-scaled leverage: full gross in RISK_ON, 1.0 neutral, 0.5 DEFENSIVE,
  0 in EXTREME
- keep the M5R absolute trend gate, ATR 2.5x stop, sector caps and breaker

That is at most 36 combinations. Run each once, deterministically, and record
the full row.

## Reporting

For every row: IS CAGR, OOS CAGR, OOS Sharpe, OOS MaxDD, worst calendar year,
Calmar, annualised turnover, cost drag, and years beaten vs V10.1.

## Selection

- **Promotable winner**: highest OOS CAGR with OOS MaxDD <= 40% and no OOS
  calendar year worse than -30%.
- **Aggressive diagnostic**: the highest OOS CAGR overall, clearly labelled
  `AGGRESSIVE - NOT PROMOTABLE`. It may exceed 40% DD; report it so the frontier
  is visible, never ship it.
- Run the promotable winner on the **unbiased 17-ETF snapshot** as the honesty
  check and report that number next to the biased stock number.

## Hard rules

- Promotable variants: `max_gross` <= 1.25; `margin_limit` <= 0.25; default
  stops, breaker and `regime_steps`; `min_positions` >= 3;
  `max_position_weight` <= 0.50; no leveraged ETFs; no V10.1 / execution /
  broker / settings edits; no orders; no credentials; no synthetic data.
- Diagnostics above 1.25x are allowed only as labelled rows.
- Survivorship bias must be stated in every summary.

## Deliverable

Append a "Return frontier" section to `docs/strategy_v11_m5.md` with the full
grid table, the promotable winner, the aggressive diagnostic, and the unbiased
ETF cross-check. Reply `DONE` when the grid is complete or turns are exhausted.
