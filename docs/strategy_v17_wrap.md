# Strategy V17-WRAP — wrapper ETFs, honest NAVs, real prices

**Status:** research only. **Not live, not paper-eligible, no orders placed.**
This track does not touch V10.1, the execution path, broker integration, live
settings or the V10.1 signal rules. V10.1 remains RTH-close signals, SMA200 +
1.25 % buffer, 20-day volatility ladder, session-N close → session-N+1 open,
cash-only at $0 margin. Nothing in this document changes that.

**One-line verdict:** No wrapper class comes close to the 40 % CAGR / 25 %
drawdown target. The best wrapper sleeve is a lower-volatility equity proxy
(income, ~10.7 % CAGR, ~0.94 Sharpe, −17 % MaxDD) that is ~0.93 correlated to
SPY; the only genuine diversifier is managed futures (~8.6 % CAGR, ~0.73
Sharpe, negative SPY correlation), but it is too low-return to matter for the
gate. A risk-parity blend with V10.1 and the trend book reaches only ~14–17 %
CAGR. Marked **UNREJECTED — needs audited data** wherever a short history is
doing the work.

---

## 1. Data and method

**Universe:** `data/yahoo_wrap`, real Yahoo daily bars through **2026-12-04**.
The wrapper set is exactly the one in the brief:

| Class | Tickers |
|---|---|
| Covered-call / income | QYLD, JEPI, DIVO, XYLD, RYLD |
| Managed futures | DBMF, KMLM |
| Tail / buffer | CAOS, BUFR |
| Reference | SPY, QQQ, TLT, GLD, SVXY, VIXY |

**Price handling.** The CSV header's last two labels are swapped relative to
the values; the loader identifies the price-like trailing column instead of
trusting the label, then applies `adjclose/close` to open, high and low. All
returns below are total returns from the adjusted close. VIXY's split-adjusted
series was cross-checked against Yahoo's split events (1:5, 1:5, 1:4, 1:4,
1:5, 1:4); its −99 % history is real, not a data hole.

**No synthetic data, no model-priced options, no back-filled tickers.** A fund
is present only from its own first bar. DBMF starts 2019-05-08, KMLM
2020-12-02, CAOS 2023-03-06 and BUFR 2020-08-11; those windows are stated in
every table. No 7-year claim is made for a 2–4-year series.

**Costs.** Every wrapper's own fees, option execution and tracking are already
inside its NAV. Trading the wrapper itself is charged at **5 bps one-way** in
the base case, **10 bps** in the falsification. The overlay uses session-N
close signal → session-N+1 open fill. Monthly sleeves rebalance at the last
session of the month and charge turnover.

**Reference legs used in the blend.**

- **V10.1** is reproduced with the repository's own `V10Simulator` on real
  Yahoo TQQQ/QLD/BIL/QQQ/SPY bars. It reproduces the committed reference
  (**29.46 % CAGR / 0.82 Sharpe / 39.56 % MaxDD** vs the locked
  29.48 % / 0.82 / 39.56 %) and its calendar years match
  `docs/strategy_v11_backtest.md` within 0.1–0.7 pp. V10.1 itself is unchanged.
  The V10 leg is a reproduction from the same real Yahoo endpoint; the extra
  TQQQ/QLD/BIL bars are not added to the committed wrapper snapshot.
- **Trend book** is the V11-T selected book: 185-session absolute trend, top 8
  of the 17 real ETFs, equal weight across names held, monthly rebalance, cash
  when nothing qualifies. The local daily reproduction gives **17.04 % CAGR /
  1.066 Sharpe / −22.54 % MaxDD** over 2019–2026; the committed figure is
  16.16 % / 1.037 / −21.42 %. The small difference is the 2026-12-04 data end
  and a close-to-close reproduction; it is used here only for the blend and
  correlation, not to restate the committed V11-T result.

---

## 2. Test 1 — buy-and-hold each wrapper

Window is 2019-01-02 → 2026-12-04 unless the fund's real inception is later.
Worst year is the worst calendar-year total return inside that window.

### 2.1 Wrapper funds

| Ticker | Window | Years | Total return | CAGR | Sharpe | MaxDD | Worst year |
|---|---|---:|---:|---:|---:|---:|---:|
| QYLD | 2019-01-02 → 2026-12-04 | 7.9 | +100.7 % | +9.21 % | 0.62 | −24.75 % | 2022 −19.1 % |
| JEPI | 2020-05-21 → 2026-12-04 | 6.5 | +96.9 % | +10.95 % | 1.02 | −13.71 % | 2022 −3.5 % |
| DIVO | 2019-01-02 → 2026-12-04 | 7.9 | +165.4 % | +13.14 % | 0.89 | −30.04 % | 2022 −1.5 % |
| XYLD | 2019-01-02 → 2026-12-04 | 7.9 | +91.9 % | +8.59 % | 0.63 | −33.46 % | 2022 −12.1 % |
| RYLD | 2019-04-22 → 2026-12-04 | 7.6 | +45.7 % | +5.08 % | 0.38 | −41.52 % | 2022 −13.0 % |
| DBMF | 2019-05-08 → 2026-12-04 | 7.6 | +95.2 % | +9.51 % | 0.79 | −20.39 % | 2023 −8.9 % |
| KMLM | 2020-12-02 → 2026-12-04 | 6.0 | +41.5 % | +6.27 % | 0.48 | −31.01 % | 2023 −5.7 % |
| CAOS | 2023-03-06 → 2026-12-04 | 3.7 | +18.7 % | +4.71 % | 1.09 | −3.60 % | 2026 +1.8 % |
| BUFR | 2020-08-11 → 2026-12-04 | 6.3 | +82.5 % | +10.02 % | 0.98 | −13.73 % | 2022 −7.6 % |

**What actually delivers.**

- **DIVO** is the best total-return wrapper: **13.14 % CAGR**, 0.89 Sharpe,
  −30 % MaxDD over 7.9 years. It still trails SPY's 16.13 % CAGR and does not
  beat SPY on drawdown.
- **JEPI** is the best risk-adjusted income wrapper: **10.95 % CAGR**, 1.02
  Sharpe, only **−13.7 % MaxDD**, and a worst year of only −3.5 %. That is a
  real lower-volatility profile, but it is still an equity product and it is
  short (2020-05+).
- **BUFR** is the best tail/buffer result: **10.02 % CAGR**, 0.98 Sharpe,
  −13.7 % MaxDD over 6.3 years. It behaves like a lower-volatility SPY
  substitute, not a return engine.
- **CAOS** has the highest Sharpe (**1.09**) but only **4.71 % CAGR** over
  **3.7 years** and a tiny −3.6 % drawdown. Too short to promote; any claim is
  **UNREJECTED — needs audited data**.
- **DBMF** is the better managed-futures wrapper (**9.51 % CAGR**, 0.79 Sharpe,
  −20 % MaxDD); **KMLM** is weaker (**6.27 %**, 0.48, −31 %). Both are marked
  **UNREJECTED — needs audited data** because their histories start in 2019 and
  2020.
- **QYLD / XYLD / RYLD** are the classic yield traps on total return: 5–9 %
  CAGR with 24–42 % drawdowns and a −12 % to −19 % 2022. The distribution is
  not extra return.

### 2.2 Reference funds

| Ticker | Window | Years | Total return | CAGR | Sharpe | MaxDD | Worst year |
|---|---|---:|---:|---:|---:|---:|---:|
| SPY | 2019-01-02 → 2026-12-04 | 7.9 | +226.1 % | +16.13 % | 0.87 | −33.72 % | 2022 −18.2 % |
| QQQ | 2019-01-02 → 2026-12-04 | 7.9 | +343.0 % | +20.72 % | 0.90 | −35.12 % | 2022 −32.6 % |
| TLT | 2019-01-02 → 2026-12-04 | 7.9 | −16.8 % | −2.30 % | −0.07 | −48.35 % | 2022 −31.2 % |
| GLD | 2019-01-02 → 2026-12-04 | 7.9 | +185.9 % | +14.21 % | 0.83 | −34.89 % | 2026 −12.5 % |
| SVXY | 2019-01-02 → 2026-12-04 | 7.9 | +152.0 % | +12.40 % | 0.51 | −62.19 % | 2020 −36.5 % |
| VIXY | 2019-01-02 → 2026-12-04 | 7.9 | −99.3 % | −47.08 % | −0.49 | −99.64 % | 2023 −72.7 % |

VIXY is included only as a reference; it is not an investable wrapper for this
track. Its split-adjusted total return is genuinely catastrophic.

---

## 3. Test 2 — wrapper + 200-session trend overlay

Rule: hold the wrapper while its own adjusted close is above its own SMA200,
cash otherwise. Signal at session-N close, fill at session-N+1 open, 5 bps
one-way. The buy-and-hold comparison is the *same window* (the overlay cannot
start until 200 sessions exist), so some BH starts differ from Table 2.1.

| Ticker | Overlay window | Time in market | Overlay CAGR | Overlay Sharpe | Overlay MaxDD | BH CAGR | BH Sharpe | BH MaxDD |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| QYLD | 2019-01-03 → 2026-12-04 | 76 % | +5.99 % | 0.60 | −19.33 % | +9.41 % | 0.63 | −24.75 % |
| JEPI | 2021-03-10 → 2026-12-04 | 87 % | +3.77 % | 0.48 | −17.26 % | +8.82 % | 0.83 | −13.71 % |
| DIVO | 2019-01-03 → 2026-12-04 | 87 % | +8.07 % | 0.80 | −17.24 % | +13.54 % | 0.92 | −30.04 % |
| XYLD | 2019-01-03 → 2026-12-04 | 78 % | +3.30 % | 0.42 | −17.64 % | +8.84 % | 0.65 | −33.46 % |
| RYLD | 2020-02-06 → 2026-12-04 | 63 % | +3.22 % | 0.39 | −22.74 % | +4.33 % | 0.33 | −41.52 % |
| DBMF | 2020-04-20 → 2026-12-04 | 65 % | +5.11 % | 0.50 | −18.27 % | +8.68 % | 0.74 | −20.39 % |
| KMLM | 2021-12-23 → 2026-12-04 | 49 % | +5.27 % | 0.47 | −24.81 % | +4.43 % | 0.37 | −31.01 % |
| CAOS | 2023-12-26 → 2026-12-04 | 100 % | +3.07 % | 0.82 | −3.60 % | +3.32 % | 0.89 | −3.60 % |
| BUFR | 2021-05-28 → 2026-12-04 | 84 % | +5.75 % | 0.81 | −11.03 % | +8.97 % | 0.88 | −13.73 % |

**Does timing improve the wrapper? Mostly no.**

- Across the nine wrappers, the overlay cuts CAGR by **2.98 pp on average**,
  cuts the drawdown by **6.70 pp on average**, and cuts Sharpe by **0.10**.
- The overlay improves Sharpe only for **RYLD** and **KMLM**, and improves
  CAGR only for **KMLM** (5.27 % vs 4.43 %, with a smaller drawdown). That is
  one weak, short-history exception, not a wrapper-class result.
- The income wrappers lose too much compounding: QYLD 9.41 % → 5.99 %, JEPI
  8.82 % → 3.77 %, DIVO 13.54 % → 8.07 %. The drawdown reduction is real, but
  you can get a similar de-risking by holding less of the wrapper.
- SPY's overlay is also illustrative: 16.49 % → 10.14 % CAGR, −33.72 % →
  −19.52 % MaxDD. Timing is a drawdown tool, not a return tool.

---

## 4. Test 3 — income sleeve (equal-weight, monthly)

Sleeve: equal weight **QYLD / JEPI / DIVO / XYLD / RYLD**, rebalanced at the
last session of each month. Common window starts when JEPI exists:
**2020-05-21 → 2026-12-04** (6.5 years). Daily returns are used for MaxDD and
Sharpe; 5 bps turnover cost. 2020 is a partial year.

| Metric | Income sleeve |
|---|---:|
| Total return | **+93.6 %** |
| CAGR | **+10.66 %** |
| Sharpe | **0.94** |
| MaxDD | **−16.95 %** |
| Volatility | 11.5 % |
| Worst year | 2022 **−9.93 %** |
| Correlation to SPY (daily) | **0.933** |
| Correlation to SPY (monthly) | **0.917** |

Calendar years:

| Year | 2020* | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Income sleeve | +20.95 % | +19.33 % | −9.93 % | +9.90 % | +15.59 % | +9.68 % | +6.86 % |

\* 2020 is partial from 2020-05-21.

The sleeve earns about **10.7 % total return**, not the headline distribution
yield, and it is **~0.93 correlated to SPY**. It is a lower-volatility equity
proxy: it cuts SPY's drawdown from −33.7 % to −17.0 %, but it also cuts SPY's
CAGR from 16.1 % to 10.7 %. It is not a new return source.

---

## 5. Test 4 — managed-futures sleeve (DBMF + KMLM)

Sleeve: equal weight **DBMF + KMLM**, monthly rebalanced. Common window
**2020-12-02 → 2026-12-04** (5.7 years). 2020 is a partial month.

| Metric | Managed-futures sleeve |
|---|---:|
| Total return | **+60.1 %** |
| CAGR | **+8.60 %** |
| Sharpe | **0.73** |
| MaxDD | **−22.00 %** |
| Volatility | 12.3 % |
| Worst year | 2023 **−7.22 %** |
| Correlation to SPY (daily) | **−0.033** |
| Correlation to SPY (monthly) | **−0.302** |
| Correlation to 185d/8-ETF trend book (daily) | **0.091** |
| Correlation to trend book (monthly) | **−0.128** |

Calendar years:

| Year | 2020* | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Managed futures | +4.19 % | +9.34 % | +23.08 % | −7.22 % | +2.81 % | +5.21 % | +13.80 % |

\* 2020 is partial from 2020-12-02.

This is the **only wrapper sleeve with genuinely useful diversification**: it
is flat-to-negative to SPY and essentially uncorrelated to the trend book. The
cost is a low CAGR and a 22 % drawdown. It is a diversifier, not a return
engine. Any claim that it is a winner is **UNREJECTED — needs audited data**
(KMLM starts 2020-12, DBMF 2019-05).

---

## 6. Test 5 — blend: best sleeve + V10.1 + trend book

### 6.1 Selection of the “best wrapper sleeve”

There are two plausible readings of “best”:

- **Best standalone risk-adjusted sleeve:** the income sleeve, at 10.66 % CAGR
  / 0.94 Sharpe / −17.0 % MaxDD, versus managed futures at 8.60 % / 0.73 /
  −22.0 %.
- **Best diversifier:** the managed-futures sleeve, which is the only one with
  negative SPY correlation and near-zero trend-book correlation.

Both blends are shown so the choice is explicit rather than hidden.

### 6.2 Risk-parity construction

Monthly rebalanced, **inverse-volatility** weights from full-sample daily
returns, applied to the three legs. V10.1 and the trend book are the same
series described in §1. The blend is a portfolio of the three return streams;
no V10.1 rule is changed.

### 6.3 Results

| Blend | Window | Weights (sleeve / V10.1 / trend) | CAGR | Sharpe | MaxDD | MC 5th pct | Worst year |
|---|---|---|---:|---:|---:|---:|---:|---:|
| Income sleeve + V10.1 + trend | 2020-05-22 → 2026-12-04 | 49.6 % / 13.2 % / 37.2 % | **+16.73 %** | **1.104** | **−17.54 %** | **+6.30 %** | 2022 −6.18 % |
| MF sleeve + V10.1 + trend | 2020-12-08 → 2026-12-04 | 47.7 % / 14.0 % / 38.2 % | **+14.01 %** | **1.100** | **−12.16 %** | **+4.98 %** | 2020 +2.04 %* |

\* 2020 is a one-month partial for the MF blend.

MC 5th percentile is a 20,000-path, 21-session block bootstrap of the daily
blend returns over a 5-year horizon; the median is 16.67 % (income) and
13.85 % (MF). The blend is a drawdown-control product: it turns V10.1's
−39.6 % MaxDD into −12 % to −18 %, but it also turns V10.1's 29.5 % CAGR into
14–17 %. **No blend reaches 40 % CAGR.**

Correlation of the legs (daily):

| Pair | Income blend | MF blend |
|---|---:|---:|
| sleeve ↔ V10.1 | 0.52 | 0.12 |
| sleeve ↔ trend | 0.85 | 0.09 |
| V10.1 ↔ trend | 0.63 | 0.59 |

The income sleeve is largely a second equity/trend exposure (0.85 to the trend
book). The managed-futures sleeve is the only leg that adds a different return
stream, which is why its blend has the better drawdown and the same Sharpe
despite a lower CAGR.

Annual returns:

| Year | Income blend | MF blend |
|---|---:|---:|
| 2020* | +29.82 % | +2.04 % |
| 2021 | +28.44 % | +16.91 % |
| 2022 | −6.18 % | +12.03 % |
| 2023 | +18.12 % | +9.90 % |
| 2024 | +23.00 % | +16.95 % |
| 2025 | +14.59 % | +12.61 % |
| 2026 | +5.13 % | +9.17 % |

\* Partial first year.

---

## 7. Test 6 — falsification

The rule: for any sleeve that looks good, rerun with a **one-day signal delay**
and **2× costs**. For monthly sleeves, a one-day delay is immaterial because
the signal is month-end, so the harsher **one-month stale-signal** test is also
reported for the trend book and the blends.

### 7.1 Wrapper trend overlay, delayed signal + 2× costs

This is the daily wrapper overlay with the signal shifted one extra session and
costs doubled to 10 bps one-way.

| Ticker | Base overlay CAGR | Delayed + 2× CAGR | Delayed + 2× Sharpe | Delayed + 2× MaxDD |
|---|---:|---:|---:|---:|
| QYLD | +5.99 % | +6.24 % | 0.61 | −14.8 % |
| JEPI | +3.77 % | +2.36 % | 0.31 | −18.8 % |
| DIVO | +8.07 % | +5.75 % | 0.56 | −19.9 % |
| XYLD | +3.30 % | +2.77 % | 0.33 | −21.9 % |
| RYLD | +3.22 % | +1.84 % | 0.24 | −27.2 % |
| DBMF | +5.11 % | +5.02 % | 0.50 | −19.8 % |
| KMLM | +5.27 % | +2.45 % | 0.26 | −31.3 % |
| CAOS | +3.07 % | +3.11 % | 0.83 | −3.6 % |
| BUFR | +5.75 % | +5.15 % | 0.71 | −14.6 % |

The delayed, costlier overlay does **not** die — but it was never a winner.
Every delayed+2× row still earns less than buying and holding the wrapper, and
the only positive changes (QYLD, CAOS) are small and within noise. The timing
overlay does not survive as an improvement.

### 7.2 Sleeves and blends, 2× costs

| Strategy | Base CAGR | 2× CAGR | Base Sharpe | 2× Sharpe | Base MaxDD | 2× MaxDD |
|---|---:|---:|---:|---:|---:|---:|
| Income sleeve | +10.66 % | +10.65 % | 0.940 | 0.939 | −16.95 % | −16.95 % |
| MF sleeve | +8.60 % | +8.59 % | 0.730 | 0.729 | −22.00 % | −22.01 % |
| Trend book | +17.04 % | +16.70 % | 1.066 | 1.048 | −22.54 % | −22.55 % |
| Income blend | +16.73 % | +16.60 % | 1.104 | 1.096 | −17.54 % | −17.62 % |
| MF blend | +14.01 % | +13.87 % | 1.100 | 1.091 | −12.16 % | −12.26 % |

None of these dies at 2× costs. The monthly sleeves barely notice because
turnover is low; the trend book loses about 0.34 pp of CAGR and the blends
about 0.13–0.15 pp.

### 7.3 Harsher test: one-month stale signal + 2× costs

| Strategy | Base CAGR | Stale 1m + 2× CAGR | Base Sharpe | Stale + 2× Sharpe | Base MaxDD | Stale + 2× MaxDD |
|---|---:|---:|---:|---:|---:|---:|
| Trend book | +17.04 % | +15.91 % | 1.066 | 0.946 | −22.54 % | −28.05 % |
| Income blend | +16.73 % | +15.93 % | 1.104 | 1.052 | −17.54 % | −17.70 % |
| MF blend | +14.01 % | +12.98 % | 1.100 | 1.032 | −12.16 % | −12.86 % |

The trend book survives a full month of stale signal, but its drawdown widens
from −22.5 % to −28.1 % and its worst year turns negative (2022 −3.9 % instead
of +4.7 %). The blends remain positive but lose Sharpe. This is the honest
sensitivity: the signal is not a one-day fragile artifact, but it is also not
strong enough to promise the gate.

---

## 8. Gate result

Target: **40 % CAGR / 25 % MaxDD**.

| Candidate | CAGR | MaxDD | Meets CAGR? | Meets DD? | Status |
|---|---:|---:|---|---|---|
| DIVO (best wrapper CAGR) | +13.14 % | −30.04 % | No | No | rejected |
| CAOS (best wrapper Sharpe) | +4.71 % | −3.60 % | No | Yes | UNREJECTED — needs audited data (3.7y) |
| JEPI (best income wrapper) | +10.95 % | −13.71 % | No | Yes | UNREJECTED — needs audited data (6.5y) |
| BUFR (best buffer wrapper) | +10.02 % | −13.73 % | No | Yes | UNREJECTED — needs audited data (6.3y) |
| DBMF (best managed futures) | +9.51 % | −20.39 % | No | Yes | UNREJECTED — needs audited data (7.6y) |
| Income sleeve | +10.66 % | −16.95 % | No | Yes | UNREJECTED — needs audited data |
| MF sleeve | +8.60 % | −22.00 % | No | Yes | UNREJECTED — needs audited data |
| Income blend | +16.73 % | −17.54 % | No | Yes | UNREJECTED — needs audited data |
| MF blend | +14.01 % | −12.16 % | No | Yes | UNREJECTED — needs audited data |
| Trend book (reference) | +17.04 % | −22.54 % | No | Yes | not a wrapper |
| V10.1 (reference) | +29.46 % | −39.56 % | No | No | not a wrapper |

**No wrapper, sleeve or risk-parity blend reaches 40 % CAGR.** The 25 %
drawdown gate is met by most of the lower-return products, but that is not a
promotion: a 10–17 % CAGR product does not meet the return target regardless of
its drawdown.

Short-history names (DBMF 2019+, KMLM 2020+, CAOS 2023+, BUFR 2020+, JEPI
2020+, RYLD 2019+) are labelled **UNREJECTED — needs audited data** wherever
they are described as winners. Do not quote their 3–7-year numbers as a
7-year result.

---

## 9. Plain verdict

**Do any wrapper classes add enough to matter?**

- **Covered-call/income (QYLD, JEPI, DIVO, XYLD, RYLD):** Yes for drawdown
  control, no for return. The equal-weight sleeve earns ~10.7 % CAGR with a
  ~17 % drawdown and ~0.94 Sharpe, but it is ~0.93 correlated to SPY. It is a
  lower-vol equity proxy, not a new engine. The individual funds mostly
  destroy total return relative to SPY; DIVO is the only one that gets close
  to a respectable equity CAGR (13.1 %) and it still trails SPY.
- **Managed futures (DBMF, KMLM):** The only genuinely diversifying wrapper
  class. The sleeve is ~0.0 daily / −0.30 monthly correlated to SPY and ~0.09
  daily / −0.13 monthly correlated to the trend book. But at 8.6 % CAGR and a
  22 % drawdown, it is too low-return to move the 40 % gate. It is a useful
  ballast sleeve, not a candidate.
- **Tail/buffer (CAOS, BUFR):** BUFR is a credible lower-vol SPY substitute
  (10.0 % CAGR, 0.98 Sharpe, −13.7 % MaxDD); CAOS has a high Sharpe but only
  3.7 years and 4.7 % CAGR. Neither is a return engine, and CAOS is too short
  to trust.
- **Trend overlay on wrappers:** It reduces drawdown but costs ~3 pp of CAGR
  on average and ~0.10 Sharpe; only KMLM improves, and that is a short-history
  managed-futures fund. It does not turn a wrapper into a winner.
- **Blend:** Risk-parity blending the best sleeve with V10.1 and the trend
  book produces a genuinely calmer portfolio (14–17 % CAGR, 1.10 Sharpe,
  −12 % to −18 % MaxDD, MC 5th percentile ~5–6 %), but it is nowhere near
  40 % CAGR. It is a drawdown-control allocation, not a target-hitting one.

**Bottom line:** the wrappers are honest, real, and measurable, and they do
what they say on the tin — income funds trade upside for yield, managed futures
diversify, buffer funds dampen. None of them adds enough return to matter for
the 40 % CAGR / 25 % DD gate, and the honest measurement is that the gate is
not reached by this route. The best that can be said is that the managed-futures
sleeve is a real diversifier and the income/buffer sleeves are real
drawdown-control tools. Everything that looks like a winner is on a short
history and remains **UNREJECTED — needs audited data**.
