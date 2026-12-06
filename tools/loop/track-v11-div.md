# T-V11DIV: many holdings, high return, low single-name risk

The operator dislikes single-ticker risk: one wrong call and the account is
gone. The goal is a book with **8-12 simultaneous holdings across asset
classes** that still earns a high CAGR.

Data: `data/yahoo_div`, 44 real US ETFs (no crypto): broad equity, factor ETFs
(MTUM QUAL USMV VTV VUG IWD IWF SCHD VYM), sectors, bonds/credit, real assets,
and a small set of leveraged funds for diagnostics only.

## Phase 1 - broad cross-sectional momentum

Rank all non-leveraged, non-cash ETFs by 6-month (126-session) total return,
hold the top 8-12 with a positive 200-session trend, inverse-vol weights,
monthly rebalance. Report holdings per month (min/median/max) and how many
months had at least 8 names.

## Phase 2 - factor rotation

Rank only the factor/equity-style ETFs (MTUM QUAL USMV VTV VUG IWD IWF SCHD
VYM RSP SPY QQQ IWM) by 126-session momentum, hold the top 3-5, monthly. Report
whether factor momentum beats broad index buy-and-hold.

## Phase 3 - leveraged risk parity (diagnostic)

UPRO + TMF + GLD, inverse-vol weights, monthly, rebalanced to a 15% vol target
with a 1.25x cap. This is the classic levered risk-parity book; report its
2022 drawdown honestly. Above 1.25x is labelled NOT PROMOTABLE.

## Phase 4 - ensemble of the survivors

Combine sleeves with positive OOS and Sharpe > 0.3, inverse-vol, monthly.
Report the number of holdings the combined book actually holds, its
correlation to V10.1, and CAGR/Sharpe/MaxDD.

## Gate

- at least 8 holdings on average for a promotable book,
- OOS MaxDD <= 40%, OOS Sharpe > 0.9,
- report the real CAGR even if below 28%,
- 4-fold walk-forward and Monte Carlo for the best book,
- costs: shared model + 5-10 bps slippage.

## Rules

- No crypto, no V10.1/execution/settings edits, no orders, no credentials.
- No synthetic data. Leverage <= 1.25x promotable; 1.5x/2x diagnostics only.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v11_div.md`: phase tables, holdings statistics, ensemble,
correlation to V10.1, walk-forward and Monte Carlo, and a verdict: can a
many-holding book reach 20-25%+ without single-name risk?

Reply `DONE` when the phases are complete.
