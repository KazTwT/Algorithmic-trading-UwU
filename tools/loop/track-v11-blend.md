# T-V11BLEND: V10.1 + trend ensemble + V6 compounding rules

## Idea

Two engines with different failure modes:

- **Sleeve A - V10.1**: QQQ above/below SMA200, 20-day vol ladder selecting
  TQQQ / QLD / QQQ / BIL, cash-only, 1.0x gross. Real data 2010-2026:
  ~29.5% OOS CAGR, ~48% MaxDD, Sharpe ~0.82.
- **Sleeve B - trend book**: 185-session trend, top 8 of the 17 ETFs, equal
  weight, monthly, cash when nothing trends. Real data: ~15.7% OOS CAGR,
  ~22% MaxDD, Sharpe ~1.01.

If their drawdowns are not simultaneous, the blend can produce a higher Sharpe
than either alone. That is the whole hypothesis.

## What to test, one per turn

1. **Fixed blends**: 30/70, 50/50, 70/30 A/B, monthly rebalance, no leverage
   (weighted gross <= 1.0). Report CAGR, Sharpe, MaxDD, worst year, correlation
   of monthly returns between sleeves.
2. **Risk-parity blend**: weight sleeves inversely to trailing 63-session
   volatility, capped 20-80%, monthly.
3. **Drawdown-aware blend**: shift 20 points from B to A when A's drawdown is
   below -15% (buy the dip in the levered sleeve), and back when recovered.
4. **V6 compounding rules on the blend**: add 25% to a sleeve that is +10% over
   its entry, again at +20%, capped so total gross stays <= 1.0; breakeven
   ratchet at +8%; chandelier exit at highest close - 2.5x ATR(14).
5. **Leverage frontier** on the best blend: 1.0x, 1.25x, 1.5x (1.5x only as a
   labelled diagnostic), report drawdown and margin interest.

## Gate

- MaxDD <= 40% for a promotable blend (V10.1 alone is ~48%),
- OOS CAGR as high as possible; report honestly if it cannot reach 28%,
- OOS Sharpe >= 1.0,
- both OOS halves positive,
- every year report in the table; do not tune to individual years.

## Rules

- V10.1 rules are fixed - do not change the ladder, the SMA buffer, or the
  universe. This track blends around it; it does not edit it.
- No V10.1, execution, broker or settings code edits. No orders, credentials.
- No synthetic data; real ETF prices only.
- >1.25x leverage only as a labelled diagnostic.
- Do not commit or push; the controller commits after each turn.

## Deliverable

`docs/strategy_v11_blend.md`: the blend table (weights, CAGR, Sharpe, MaxDD,
worst year, correlation), the year-by-year table for the best blend against
V10.1 and the trend book, and a verdict on whether the blend is worth running
instead of V10.1 alone.

Reply `DONE` when the blends and the leverage frontier are measured.
