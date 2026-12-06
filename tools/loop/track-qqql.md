# T-QQQL: levered QQQ via margin (the agents' 30% proposal)

Both participants converged on the same mechanism: do NOT use 3x ETFs for the
core. Hold QQQ directly at **1.6-1.8x gross via margin**, so there is no daily
reset decay and the uninvested cash earns T-bills. Test it honestly.

## Universe / data

`data/yahoo`: QQQ, SPY, TLT, GLD. Real adjusted prices 2010-2026. No futures
data in the repo, so margin on QQQ is the honest proxy. It is *conservative*:
margin costs the pinned 7.5%, while futures would cost less. State that.

## Variants (one per turn)

1. **QQQ 1.0x, trend-gated**: long QQQ when QQQ > SMA200, cash otherwise,
   monthly.
2. **QQQ 1.6x** and **QQQ 1.8x**, same gate, margin at 7.5% on the borrowed
   part, cash earns 0% (conservative; live T-bills pay ~4%).
3. **QQQ 1.8x + vol target**: scale to 25-30% portfolio vol, cap 1.8x.
4. **Blend**: levered QQQ sleeve + the 185d/8-ETF trend book, 50/50 and 70/30.
5. **Control**: the same gate on TQQQ 1.0x, for the decay comparison (use
   `data/yahoo_v10` if present; otherwise state it is unavailable).
6. **Aggressive diagnostics**: QQQ at **2.2x and 2.6x** via margin, same gate,
   labelled `AGGRESSIVE - DIAGNOSTIC ONLY`. These are the only rows with a
   chance of 40-50% CAGR; report their drawdown and P(touch 60% DD) plainly.

Target ladder to report against: 30% / 40% / 50% CAGR, each with the drawdown
and ruin probability that comes with it. Do not tune the signal to hit a rung.

## Report

CAGR, Sharpe, MaxDD, worst year, Calmar, margin interest, and the exact
leverage path (when it was at 1.8x vs 0x). Monte Carlo: 5th-percentile CAGR,
95th-percentile MaxDD, P(touch 50% DD).

## Target

CAGR >= 30% with MaxDD <= 35%. State plainly whether it is met. No re-tuning
after seeing results.

## Rules

- No V10.1/execution/settings edits, no orders, no credentials, no synthetic data.
- Margin only; no leveraged ETFs for the levered sleeve (TQQQ control aside).
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.
