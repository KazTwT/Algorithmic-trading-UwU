# V8 and cross-asset trend | 13 December 2026

**Research decision. Keep the existing votes. Do not switch the tuition account to the risk-parity blend.** The nine-fund sleeve met the two standalone point targets. An equal-risk allocation then assigned too little capital to the stock book to meet the growth objective under the shared exposure limits.

All performance estimates below are conditional, unaudited upper-bound screens with 90% paired stationary block intervals. The local membership filter covers 585 of 702 symbols with some tradable history. The bias can move either way. A broader public replay also falls short. No live configuration changed.

## Reproduction

Run these commands from the repository root.

```powershell
.\.venv\Scripts\python.exe -B tools\loop\tsmom_blend.py
.\.venv\Scripts\python.exe -B tools\loop\test_tsmom_blend.py -v
.\.venv\Scripts\python.exe -B -m unittest trading.tests.test_v8_final
```

The run writes to `results/tsmom_blend`. The prices are original adjusted closes in `data/tsmom`. The frozen volume file `data/refs/tsmom_volume.csv.gz` is in the evidence pack because Git ignores market data. The run never fetches prices or places orders. See `protocol.md`, `inputs.csv` and `etf_sources.csv` in that results directory.

## In order

1. Use 252-session positive own return, long or cash. Weight by inverse trailing 60-day volatility with a 5% floor, divided by the number of ETFs in each of five families. Target 10% standalone volatility using the trailing covariance. All 17 ETFs gave Sharpe 0.891 [0.361, 1.479] and correlation to V8 0.505 [0.465, 0.541]. The prespecified control removed the eight stock and REIT funds. TLT, IEF, SHY, LQD, HYG, GLD, SLV, DBC and UUP gave Sharpe 0.781 [0.254, 1.387] and correlation 0.277 [0.235, 0.316]. Both intervals cross the requested cutoffs.
2. Equalize forecast risk every five sessions. Use the two trailing net sleeve volatilities ending before the decision close. The stock capital fraction is ETF volatility divided by the sum. The current baskets supply startup history. Reprice fixed quantities at the next close and charge 2.5 bp on every dollar traded. The nine-fund blend achieved Sharpe 0.958 [0.455, 1.499], up 0.319 [−0.051, +0.695] from V8. The broader [dated public snapshot](https://github.com/Johnbrick123/sp500-data/releases/tag/snapshot-2026-12) gave 0.922 [0.421, 1.454].
3. The 32%, 40% and 50% ladder targets generated identical net returns within each blend. At the 1.25× gross and 1.25/6 per-name limits, the nine-fund blend realized 6.10% vol [5.58%, 6.62%], 5.95% CAGR [2.79%, 9.23%], Sharpe 0.977 [0.468, 1.520] and −9.15% drawdown [−14.89%, −5.95%]. Neither blend funded all eight payments in any of the 3,000 paths at any target, 0% [0%, 0%]. The simulation cannot exclude rarer successes. Reaching 32% forecast vol on the nine-fund mix would have required median gross 5.94× [5.17×, 6.52×] even before name limits.
4. Run the leverage grid only on the blends. At a 4× ceiling, the nine-fund blend delivered 18.69% CAGR [7.53%, 31.00%], −28.05% drawdown [−42.84%, −18.33%] and 10.77% survival [0.50%, 54.08%]. All 17 ETFs gave 22.75% CAGR [8.38%, 38.67%] and −34.43% drawdown [−53.25%, −24.02%]. This stress test assumes free borrowing and no margin calls.
5. At matched vol50, removing the votes changed stock-only survival by +6.87 percentage points [−1.44, +17.30] and drawdown by −11.00 points [−13.86, +1.75]. Requiring both below-half dated breadth and weak HYG/LQD before cutting risk changed survival by +4.10 points [−2.83, +13.10] and drawdown by −4.01 points [−10.31, +1.75]. Neither improved blended survival. The earlier comparison used a single SMA at vol50 against no regime at vol32.

## Payment timing

The first bill is due immediately after 945 returns, followed by seven more at 126-session intervals. Assuming a constant 16% annual return during payments gives $50,000 × Σ(1.16)^(−k/2) over k = 0 through 7, or $312,981. The handoff’s $290,596 delays every bill by six months. Growth from $100,000 over 3.75 years must be 35.56% annualized. Under a constant 16% throughout, the equivalent single changes are $179,391 today, $27,872 per payment or 7.69 years to the first payment. These are cash-flow identities.

## Audit boundaries

Use `ens_final.load_inputs` and `edge_hunt.engine` with dated membership and the original eight votes. No cap=1 clusters enter this experiment. `sector_lev.py:31` forms labels from the entire sample, which would expose early trades to future returns. Legacy ETF returns and older study files are excluded. The independent replay checks membership, fees, fixed units and the full 2017-01-03 to 2025-12-30 window. A held mid-life gap still raises, including ABMD on 2022-12-23. The blend replay also rejects unverified terminal proceeds.

Intervals resample the same dates across books in 3,000 circular stationary draws, with 20-session mean blocks. Tuition uses 3,000 inner paths per history. Positive changes to max drawdown mean smaller losses. The risk intervals do not account for a retrospectively chosen ETF list, missing securities, model selection or future financing rates.
