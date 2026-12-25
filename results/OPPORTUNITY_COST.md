# Opportunity cost — the V8 headline book

2260 sessions, 2017-01-04..2025-12-30.  Headline book: 53.8% CAGR, Sharpe 1.4859, maxDD -25.85%, vol 32.52%.

## Definitions

- **flat_month** — calendar-month return between -3% and +3%
- **underwater** — equity below its prior high-water mark
- **underwater_stretch** — peak -> recovery, in sessions
- **time_in_cash** — mean of max(0, 1 - leverage): the share of NAV not invested
- **defensive_session** — leverage below 1.0x
- **opportunity_cost** — what a benchmark earned over the same window

## The book against the alternatives, same window

| series | CAGR | Sharpe | maxDD | vol | time underwater |
|---|---|---|---|---|---|
| V8 headline | 53.8% | 1.4859 | -25.85% | 32.52% | 88.3% |
| SPY | 15.08% | 0.8525 | -33.72% | 18.49% | 84.4% |
| QQQ | 20.96% | 0.9446 | -35.12% | 22.94% | 84.6% |
| T-bills | 2.49% | 19.9294 | 0.0% | 0.12% | 0.0% |
| 60/40 | 10.32% | 0.9413 | -21.28% | 11.09% | 81.8% |

## Worst rolling windows, and what the alternatives did

| window | worst | date | SPY | QQQ | T-bills | 60/40 |
|---|---|---|---|---|---|---|
| 3m | -17.84% | 2025-05-14 | -2.32% | -1.67% | 1.09% | -0.64% |
| 6m | -20.59% | 2025-06-10 | 0.04% | 2.69% | 2.2% | 1.29% |
| 12m | -11.67% | 2022-09-08 | -9.94% | -20.64% | 0.86% | -5.26% |

## Longest underwater stretches

| peak | trough | recovered | depth | sessions | SPY | QQQ | T-bills | 60/40 |
|---|---|---|---|---|---|---|---|---|
| 2021-09-08 | 2021-10-04 | 2023-03-02 | -25.85% | 371 | -9.85% | -22.41% | 2.92% | -4.15% |
| 2018-01-22 | 2018-07-30 | 2018-09-10 | -15.12% | 159 | 3.62% | 9.66% | 1.19% | 2.81% |
| 2021-01-12 | 2021-01-29 | 2021-07-22 | -6.8% | 131 | 15.75% | 16.03% | 0.02% | 9.3% |
| 2025-02-13 | 2025-06-10 | 2025-07-18 | -20.72% | 105 | 4.64% | 6.52% | 1.87% | 3.89% |
| 2018-09-27 | 2019-01-22 | 2019-02-25 | -9.27% | 100 | -3.01% | -5.56% | 0.97% | -1.23% |

## Time in cash / defensive exposure

- mean leverage 1.475x, median 1.277x
- mean cash weight 23.4% of NAV
- leverage below 1.0x in 43.4% of sessions, below 0.5x in 24.3%, zero in 5.3%
- leverage above 2.5x in 22.3% of sessions

## The flat windows, with every benchmark (annualised)

| window | sessions | book | SPY | QQQ | T-bills | 60/40 | avg lev |
|---|---|---|---|---|---|---|---|
| 2021-09-08..2023-03-02 | 373 | 0.83% | -6.77% | -15.75% | 1.96% | -2.83% | 1.02x |
| 2025-02-13..2025-07-18 | 107 | 6.0% | 11.26% | 16.03% | 4.46% | 9.4% | 1.7x |
| 2018-01-22..2018-09-10 | 161 | 2.69% | 5.72% | 15.52% | 1.87% | 4.44% | 0.77x |
| 2023-12-12..2024-03-18 | 66 | 9.43% | 53.13% | 49.13% | 5.6% | 32.18% | 3.09x |

## Monthly shape

108 months: 40 negative, 45 flat (|return| < 3%). Worst -15.21% (2021-09), best 91.56% (2025-09).
