# Turnover / hysteresis test -- V8 baseline (top_n=6, vol 32%, weekly, 5bps round trip)

Baseline reproduced exactly (max equity diff 0.0e+00): CAGR 17.85% Sharpe 0.67 DD -40.7% gross 110.4%.

## 1. Baseline turnover
Annualised turnover 922% of NAV/yr (18.3% per weekly rebalance, 0.38 names swapped per rebalance).
Cost drag 23.0 bps/yr at 5bps round trip (compounded CAGR give-up 27.2 bps).
Gross of cost: CAGR 18.12% Sharpe 0.67.
Key point: v8_trend already holds a name until it leaves the top-40 (RANK_BUFFER=40), so the baseline is not a top-6 churner. Turnover is already low and cost is ~0.2% of the 32% CAGR, so there is little for a buffer to save.

## 2. Buffer rule (hold until out of top-K, refill from top-6)
K=6: CAGR 14.4 Sharpe 0.57 DD -48.7 turnover 2909%
K=7: CAGR 14.3 Sharpe 0.57 DD -45.4 turnover 2442%
K=8: CAGR 13.9 Sharpe 0.56 DD -43.1 turnover 2095%
K=10: CAGR 18.7 Sharpe 0.69 DD -41.5 turnover 1669%
K=12: CAGR 13.1 Sharpe 0.54 DD -48.8 turnover 1500%
K=20: CAGR 16.3 Sharpe 0.63 DD -40.8 turnover 1178%
K=40 (baseline): CAGR 17.8 Sharpe 0.67 DD -40.7 turnover 922%

## 3. Score hysteresis (challenger must beat held by h)
h=0.00: CAGR 14.4 Sharpe 0.57 DD -48.7 turnover 2909%
h=0.05: CAGR 13.8 Sharpe 0.56 DD -47.0 turnover 2500%
h=0.10: CAGR 12.5 Sharpe 0.52 DD -45.2 turnover 2185%
h=0.20: CAGR 13.2 Sharpe 0.54 DD -43.7 turnover 1790%

## 4. Rebalance frequency (buffer on = K40, off = K6)
weekly_buffer_on: CAGR 17.8 Sharpe 0.67 DD -40.7 turnover 922%
weekly_buffer_off: CAGR 14.4 Sharpe 0.57 DD -48.7 turnover 2909%
biweekly_buffer_on: CAGR 17.7 Sharpe 0.66 DD -44.1 turnover 794%
biweekly_buffer_off: CAGR 19.6 Sharpe 0.71 DD -40.0 turnover 1982%
monthly_buffer_on: CAGR 14.1 Sharpe 0.56 DD -39.8 turnover 666%
monthly_buffer_off: CAGR 18.8 Sharpe 0.68 DD -41.6 turnover 1284%

## 5. Cost sensitivity (baseline vs highest-turnover variant buffer_K6)
0bps round trip: baseline Sharpe 0.67 CAGR 18.1% vs buffer_K6 Sharpe 0.60 CAGR 15.2% (edge -0.08)
5bps round trip: baseline Sharpe 0.67 CAGR 17.8% vs buffer_K6 Sharpe 0.57 CAGR 14.4% (edge -0.09)
10bps round trip: baseline Sharpe 0.66 CAGR 17.6% vs buffer_K6 Sharpe 0.55 CAGR 13.6% (edge -0.11)
20bps round trip: baseline Sharpe 0.65 CAGR 17.0% vs buffer_K6 Sharpe 0.51 CAGR 11.9% (edge -0.14)
40bps round trip: baseline Sharpe 0.62 CAGR 16.0% vs buffer_K6 Sharpe 0.42 CAGR 8.7% (edge -0.20)
At 0bps the churner still loses, so the gap is selection, not cost.

## Verdict
Best biweekly_buffer_off: Sharpe 0.71 vs baseline 0.67 (edge +0.04). Check the cost sweep before believing it.
