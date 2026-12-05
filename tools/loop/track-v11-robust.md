# T-V11R: risk-adjusted robust book (Sortino > 2, Calmar > 1.5)

## Mandate

Build and measure one strategy against this specification. Do not sweep
parameters to hit the targets; report the honest result per walk-forward fold.

Universe: the 17 real ETFs in `data/yahoo` (unbiased), plus BIL/SGOV as the
cash vehicle if data exists; otherwise use uninvested cash at 0% and say so.

## 1. Dynamic position sizing

- Size each satellite inversely to its 20-session realised volatility (or
  ATR(14)); standard lookbacks only (20/50/200).
- Cap each position's contribution to portfolio risk at 1.5-2.0% per trade:
  position risk = weight x ATR% (or 20d vol). Implement the cap explicitly and
  report the binding frequency.
- Drawdown-based de-leveraging: scale total gross down in steps as portfolio
  drawdown from its high deepens (e.g. 100% at 0-5% DD, 75% at 5-10%, 50% at
  10-15%, 25% beyond 15%). Exact ladder may be chosen once, a priori.

## 2. Regime-aware execution

- Long satellite trades only when SPY is above its 200-session SMA AND SPY
  20-session realised vol is below its 80th percentile (compute the percentile
  from trailing data only).
- In a hostile regime, satellite allocation goes to BIL/SGOV (or cash).

## 3. Asymmetric exits

- Hard stop: -5% from entry OR 2.5x ATR(14) trailing, whichever is tighter,
  no override.
- Let winners run: trailing volatility stop or time-decay exit; no fixed profit
  target.
- Exits execute on the next open, like every other fill.

## 4. Robustness protocol (mandatory)

- **Walk-forward**: anchored/rolling 70/30 folds. Use at least 4 folds over
  2010-2026 (e.g. train 2010-2014/test 2015-2016; train 2010-2016/test
  2017-2018; train 2010-2018/test 2019-2022; train 2010-2022/test 2023-2026).
  Report CAGR, Sortino, Calmar, MaxDD for every fold and the aggregate.
- **Monte Carlo**: bootstrap the monthly (or trade) return sequence 1,000
  times; report median CAGR, 5th-percentile CAGR and 95th-percentile MaxDD.
- **Costs**: the existing cost model plus **5-10 bps explicit slippage per
  execution** and $0 commission; state the setting used.
- **No parameter sweeps**: standard lookbacks only, one configuration, chosen
  before the results. If a change is made, record the reason and rerun all
  folds.

## Targets (report against, do not fit to)

- Sortino > 2.0, Calmar > 1.5 on the aggregate out-of-sample,
- MaxDD <= 25% if achievable,
- every fold positive where possible.

If the targets are not met, say so plainly and report the best honest numbers.

## Rules

- No V10.1, execution, broker or settings edits. No orders, no credentials.
- No synthetic data. Deterministic seeds for Monte Carlo.
- No leverage above 1.25x; no leveraged ETFs.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v11_robust.md`: the spec-to-implementation map, the fold table,
the Monte Carlo summary, the trade/cost statistics, and an explicit verdict on
Sortino and Calmar.

Reply `DONE` when the folds and Monte Carlo are complete.
