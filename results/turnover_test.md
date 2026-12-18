# Turnover / hysteresis test -- V8 baseline (top_n=6, vol 32%, weekly, 5bps round trip)

Baseline reproduced exactly (max equity diff 0.0e+00): CAGR 31.82% Sharpe 1.04 DD -34.0% gross 114.2%.

## 1. Baseline turnover
Annualised turnover 790% of NAV/yr (15.6% per weekly rebalance, 0.30 names swapped per rebalance).
Cost drag 19.7 bps/yr at 5bps round trip (compounded CAGR give-up 25.9 bps).
Gross of cost: CAGR 32.08% Sharpe 1.04.
Key point: v8_trend already holds a name until it leaves the top-40 (RANK_BUFFER=40), so the baseline is not a top-6 churner. Turnover is already low and cost is ~0.2% of the 32% CAGR, so there is little for a buffer to save.

## 2. Buffer rule (hold until out of top-K, refill from top-6)
K=6: CAGR 21.2 Sharpe 0.77 DD -35.4 turnover 2930%
K=7: CAGR 21.1 Sharpe 0.77 DD -35.8 turnover 2334%
K=8: CAGR 19.4 Sharpe 0.72 DD -36.3 turnover 1981%
K=10: CAGR 21.1 Sharpe 0.77 DD -34.6 turnover 1600%
K=12: CAGR 22.2 Sharpe 0.79 DD -41.5 turnover 1440%
K=20: CAGR 24.8 Sharpe 0.87 DD -34.6 turnover 1099%
K=40 (baseline): CAGR 31.8 Sharpe 1.04 DD -34.0 turnover 790%

## 3. Score hysteresis (challenger must beat held by h)
h=0.00: CAGR 21.2 Sharpe 0.77 DD -35.4 turnover 2930%
h=0.05: CAGR 19.6 Sharpe 0.73 DD -35.8 turnover 2490%
h=0.10: CAGR 19.7 Sharpe 0.73 DD -36.3 turnover 2176%
h=0.20: CAGR 21.1 Sharpe 0.77 DD -34.6 turnover 1758%

## 4. Rebalance frequency (buffer on = K40, off = K6)
weekly_buffer_on: CAGR 31.8 Sharpe 1.04 DD -34.0 turnover 790%
weekly_buffer_off: CAGR 21.2 Sharpe 0.77 DD -35.4 turnover 2930%
biweekly_buffer_on: CAGR 24.9 Sharpe 0.84 DD -51.7 turnover 700%
biweekly_buffer_off: CAGR 17.1 Sharpe 0.65 DD -43.1 turnover 1993%
monthly_buffer_on: CAGR 23.8 Sharpe 0.82 DD -40.8 turnover 623%
monthly_buffer_off: CAGR 16.9 Sharpe 0.65 DD -36.4 turnover 1288%

## 5. Cost sensitivity (baseline vs highest-turnover variant buffer_K6)
0bps round trip: baseline Sharpe 1.04 CAGR 32.1% vs buffer_K6 Sharpe 0.79 CAGR 22.1% (edge -0.25)
5bps round trip: baseline Sharpe 1.04 CAGR 31.8% vs buffer_K6 Sharpe 0.77 CAGR 21.2% (edge -0.27)
10bps round trip: baseline Sharpe 1.03 CAGR 31.6% vs buffer_K6 Sharpe 0.74 CAGR 20.3% (edge -0.28)
20bps round trip: baseline Sharpe 1.02 CAGR 31.0% vs buffer_K6 Sharpe 0.70 CAGR 18.5% (edge -0.32)
40bps round trip: baseline Sharpe 0.99 CAGR 30.0% vs buffer_K6 Sharpe 0.60 CAGR 15.1% (edge -0.39)
At 0bps the churner still loses, so the gap is selection, not cost.

## Verdict
No variant beats the baseline by a meaningful margin (best buffer_K40 Sharpe 1.04 vs 1.04, edge +0.00). The hypothesis fails. Turnover is already 790%/yr and costs only 20bps/yr, so there is almost nothing to recover; and the tight-buffer churner loses even at zero cost (Sharpe 0.79 vs 1.04 gross), so the gap is selection, not trading frictions. Reject the buffer/hysteresis change and keep RANK_BUFFER=40.
