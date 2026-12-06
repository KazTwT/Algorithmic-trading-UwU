# T-V12N: cross-asset book, no crypto

Goal: the highest defensible CAGR with the lowest drawdown the data allows,
using real assets only. No crypto, no leverage above the policy ceiling.

## Universe (`data/yahoo_all`)

Equities: SPY QQQ IWM EFA EEM EWJ
Bonds: TLT IEF SHY LQD HYG TIP
Commodities / real assets: GLD SLV DBC USO
Sectors: XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC
Cash: BIL SGOV

## Why this is the last lever

Equities, bonds and gold are already in the blend. The untested part is
**commodities (DBC, USO), credit (LQD, HYG), TIPS (TIP) and international
(EWJ, EEM)**. If those are genuinely diversifying, they lift Sharpe and let the
same drawdown carry more return.

## Phase 1 - screen (one per turn)

1. **Cross-asset time-series trend**: hold each asset while its own 200-session
   trend is up, inverse-vol weights, monthly, cash otherwise.
2. **Commodities and real assets only**: GLD SLV DBC USO trend, monthly.
3. **Credit and duration sleeve**: TLT IEF LQD HYG TIP risk parity, monthly;
   report correlation to SPY.
4. **Cross-asset dual momentum**: absolute + relative top 5, monthly.
5. **Blend with the equity trend book**: the best non-equity sleeve combined
   with the existing trend book (185d, 8 ETFs), risk-parity weights.

## Phase 2 - ensemble

Combine surviving sleeves (positive OOS, Sharpe > 0.3) inverse-vol; report the
correlation matrix and the combined CAGR/Sharpe/MaxDD.

## Phase 3 - leverage frontier

Vol targets 10-35% on the best combination, 1.0x-1.25x only (promotable).
A single 1.5x diagnostic row is allowed for information, labelled
NOT PROMOTABLE.

## Gate / reporting

- 4-fold walk-forward, every fold reported,
- Monte Carlo 1,000 paths: median and 5th-percentile CAGR, 95th-percentile DD,
- cost model plus 5-10 bps slippage,
- year table and worst drawdown month,
- standard lookbacks (20/50/200) only; no year-specific tuning.

## Rules

- No crypto, no leveraged ETFs, no V10.1/execution/settings edits, no orders.
- No synthetic data. Deterministic seeds.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v12_nocrypto.md`: phase tables, ensemble, frontier, Monte Carlo,
and a plain verdict: what is the best defensible CAGR, and what drawdown does
it require?

Reply `DONE` when the phases are complete.
