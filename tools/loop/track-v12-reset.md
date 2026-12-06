# T-V12: cross-asset reset (the last honest lever)

Everything so far lives in US equities, Treasuries and gold. The one untested
lever that can add return without adding US-equity beta is **new asset
classes**: crypto and commodities. This track changes the universe, not just the
parameters.

## Universe (`data/yahoo_all`)

Equities: SPY QQQ IWM EFA EEM EWJ
Bonds: TLT IEF SHY LQD HYG TIP
Commodities: GLD SLV DBC USO
Sectors: XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC
Crypto: BTC-USD ETH-USD (2014+/2015+ history)
Cash: BIL SGOV

## Mandate

Find the highest CAGR the data supports, and report the drawdown honestly. Do
not stop at a low number because the equity-only books were low; test what the
new assets actually do.

## Phase 1 - single-family screen (one per turn)

1. **Cross-asset time-series trend** on all assets: hold each while its own
   200-session (or 10-month) trend is up; inverse-vol weights; monthly.
2. **Crypto trend**: BTC/ETH trend with vol targeting and a hard -25% stop per
   position; report its drawdown honestly.
3. **Commodity/real-asset trend**: GLD SLV DBC USO only, trend, monthly.
4. **Risk parity across all five asset classes**, monthly, with and without a
   trend filter.
5. **Dual momentum across asset classes**: absolute + relative, top 5.

## Phase 2 - ensemble

Combine the surviving sleeves (positive OOS return, Sharpe > 0.3) with
inverse-vol risk weighting; report the correlation matrix and the combined
CAGR/Sharpe/MaxDD.

## Phase 3 - leverage frontier

Vol targets 10-35% on the best combination, 1.0x-2.0x, financing charged at
7.5%. Report CAGR, Sharpe, MaxDD, worst year, and the return after a 50%
drawdown (the +100% recovery fact).

## Gate / reporting

- every fold of a 4-fold walk-forward reported,
- Monte Carlo 1,000 paths: median and 5th-percentile CAGR, 95th-percentile DD,
- same cost model plus 5-10 bps slippage,
- report the year table and the worst drawdown month,
- do not tune to individual years; standard lookbacks (20/50/200) only.

## Rules

- No V10.1, execution, broker or settings edits. No orders, no credentials.
- No synthetic data; real prices only. Crypto uses its own 24/7 calendar and
  must be aligned honestly to the simulation clock.
- Promotable leverage <= 1.25x; 1.5x-2.0x only as labelled diagnostics.
- Do not commit or push; the controller commits after each turn.
- Never touch `main`; work only on this branch.

## Deliverable

`docs/strategy_v12_reset.md`: single-family table, ensemble, leverage frontier,
Monte Carlo, and a plain verdict: what is the highest defensible CAGR, and what
drawdown does it require?

Reply `DONE` when the phases are complete.
