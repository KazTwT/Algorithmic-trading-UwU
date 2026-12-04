# T-V11M: make V11S-M5 the best it can be

## Baseline to beat

V11S-M5 (already on this branch, see `docs/strategy_v11_stocks.md`):

- 5 names, pure 63-session momentum (unclipped), rank weighting,
  21-session selection cadence, correlation proxy 0.20.
- Default stops, breaker and stepped regime ladder. `cash_only=True`,
  `max_gross=1.0`, `max_position_weight=0.50`.
- Stock snapshot results (survivorship-biased): **IS 20.56%, OOS 30.42%,
  OOS Sharpe 1.17, OOS MaxDD 29.61%**.

Its weakness: 2023 supplies most of the excess, 2024 is weak (2.54%), and
drawdown sits right at the 30% line. Make it robust, not just lucky.

## Optimisation gate (all must hold)

- OOS CAGR >= 29.48% (V10.1) and >= the current 30.42% baseline where possible,
- OOS Sharpe >= 1.17,
- OOS max drawdown <= 30%,
- IS CAGR >= 7.90% (do not regress),
- **stability**: OOS split 2019-2022 and 2023-2026, both halves positive, and
  neither half may supply more than 70% of total OOS P&L,
- no single calendar year may supply more than 50% of cumulative OOS P&L,
- deterministic, same costs, `session-N close -> N+1 open`, no lookahead.

Report turnover and cost drag for every kept variant.

## Hypotheses, one per turn

1. Momentum lookback grid and blends: 42, 84, 105, 126, (63+126), 12-minus-1
   (skip the most recent month).
2. Rank weighting shape: equal, linear, exponential decay, score-squared.
3. Breadth: 4, 5, 6, 7, 8 names.
4. **Absolute trend gate**: hold a name only while `close > SMA200` and its
   126-session absolute return is positive; otherwise hold cash for that slot.
5. Sector discipline: max two names per sector, 0.40 sector weight cap.
6. Volatility-aware rank: `momentum / vol_63` instead of raw momentum.
7. Cadence and churn: 10 / 21 / 30-session selection, plus a rank-change buffer.
8. Defensive sleeve: when fewer than 5 stocks pass the trend gate, park the
   unused weight in TLT (or BIL) from the ETF snapshot.
9. Stop policy inside the documented defaults: trailing 15/18/22%, ATR 2.5/3/4x.
10. Correlation proxy 0.15-0.30 and its effect on gross.

## Hard rules (unchanged)

- Never edit `strategy_v10.py`, execution, order, broker, risk or settings code.
- Never enable trading, never place orders, never touch credentials.
- No synthetic data. No leveraged ETFs (TQQQ/QLD/UPRO/SSO/SHY/BIL as holdings;
  BIL may be used only as the defensive sleeve in hypothesis 8).
- Not allowed to win by weakening: `min_positions` >= 3, `max_position_weight`
  <= 0.50, `cash_only=True`, `max_gross` <= 1.0, default `regime_steps`,
  default breaker and stops unless a hypothesis above explicitly tests them.
- Do not commit or push; the controller commits after each turn.

## Deliverable

Rewrite `docs/strategy_v11_m5.md` (create it) with:

- the baseline row and every tested variant (date, hypothesis, IS/OOS CAGR,
  Sharpe, MaxDD, both OOS halves, verdict),
- the selected variant's full config JSON and per-year table,
- the stability and cost checks,
- an explicit statement of how much of the edge is survivorship bias.

Reply `DONE` when the best variant passing the full gate is found, or when the
turn budget is exhausted with the document current and tests green.
