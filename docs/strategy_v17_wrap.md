# Strategy V17-WRAP — wrapper ETFs, honest NAVs, real prices

**Status:** research only. **Not live, not paper-eligible, no orders placed.**
This track does not touch V10.1, the execution path, broker integration, live
settings or the V10.1 signal rules. V10.1 remains RTH-close signals, SMA200 +
1.25 % buffer, 20-day volatility ladder, session-N close → session-N+1 open,
cash-only at $0 margin. Nothing in this document changes that.

**One-line verdict:** No wrapper class comes close to the 40 % CAGR / 25 %
drawdown target. The best wrapper sleeve is a lower-volatility equity proxy
(income, ~10.7 % CAGR, ~0.94 Sharpe, −17 % MaxDD) that is ~0.93 correlated to
SPY; the managed-futures sleeve is the only real diversifier (~8.6 % CAGR,
~0.73 Sharpe, near-zero/negative SPY correlation over its short window), but it
is too low-return to matter for the gate. A risk-parity blend with V10.1 and
the trend book reaches only ~14–17 % CAGR. The DBMF look-through (§10) shows a
free 5-contract replica explains only ~17 % of DBMF's variance, and the
30/40/50 leverage frontier (§11) tops out below 30 % CAGR, so leverage does not
rescue the gate. The final council-approved income + managed-futures mix (§12)
fails its own pre-registered kill test at the operator's 7.5 % financing: at
equal CAGR it improves drawdown by only ~2.5 pp, not 5 pp, so the mix is
dropped and the book runs income alone. Marked **UNREJECTED — needs audited
data** wherever a short history is doing the work.

---

## 1. Data and method

**Universe:** `data/yahoo_wrap`, real Yahoo daily bars. Every result in this
document is frozen at the **2026-12-04** close. Later sessions in the committed
snapshot (2026-12-07 → 2026-12-16) are excluded here so all tables share one
cutoff and the data date matches the analysis date. Yahoo also revises adjusted
history on re-download; a few figures move by 0.1–0.3 pp between snapshots
(most visibly JEPI's total return), which does not change any ranking or
conclusion. The wrapper set is exactly the one in the brief:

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

**Annualisation convention.** CAGR uses trading-day annualisation,
`years = sessions / 252`, so a 7.9-calendar-year series with ~1,990 sessions is
treated as 7.9 years. Sharpe is the daily mean excess return over daily
volatility × √252. Calendar-year rows are labelled as such. This is the same
convention in the standalone wrapper table and the DBMF look-through, so
DBMF's CAGR is **+9.25 %** in both places.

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
| DBMF | 2019-05-08 → 2026-12-04 | 7.6 | +95.2 % | +9.25 % | 0.78 | −20.39 % | 2023 −8.9 % |
| KMLM | 2020-12-02 → 2026-12-04 | 6.0 | +41.5 % | +5.97 % | 0.47 | −31.01 % | 2023 −5.7 % |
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
- **DBMF** is the better managed-futures wrapper (**9.25 % CAGR**, 0.78 Sharpe,
  −20 % MaxDD); **KMLM** is weaker (**5.97 %**, 0.47, −31 %). Both are marked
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

**CAGR note.** This table preserves the original 5.7-year arithmetic. The real
calendar span is 6.0 years and the correct unlevered CAGR is **8.16 %**, not
8.60 %; §12.1 documents the correction. Later tables keep the original 8.60 %
label for continuity, but 8.16 % is the figure to quote.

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
| DBMF (best managed futures) | +9.25 % | −20.39 % | No | Yes | UNREJECTED — needs audited data (7.6y) |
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

---

## 10. DBMF look-through — real trend exposure, or a black box?

**Status: falsification tool only (Gatekeeper). No promotion from tracking
error.** The question is narrow: can a free 5-contract futures replica explain
DBMF's daily NAV? If it can, the managed-futures sleeve is testable without
buying fund data. If it cannot, the wrapper is doing something we cannot see
for free. The trend rule was fixed before the regression was run and was not
tuned.

### 10.1 Free front-month futures: which exist

All five requested Yahoo continuous front-month contracts exist and have long
histories. The snapshot was fetched from Yahoo Finance on **2026-12-06** into
the git-ignored `data/yahoo_futures` research cache (the repository's `data/`
directory is not committed, so this snapshot is local and disposable). The row
counts below come from that fetch; the regression does not depend on the raw
files being committed.

| Contract | Yahoo symbol | Rows | First bar | Last bar |
|---|---|---:|---|---|
| Crude oil | CL=F | 5,514 | 2005-01-03 | 2026-12-04 |
| Gold | GC=F | 5,512 | 2005-01-03 | 2026-12-04 |
| 10-year Treasury note | ZN=F | 5,505 | 2005-01-03 | 2026-12-04 |
| S&P 500 E-mini | ES=F | 5,524 | 2005-01-03 | 2026-12-04 |
| Euro FX | 6E=F | 5,524 | 2005-01-03 | 2026-12-04 |

These are **front-month continuous** series. They contain real roll gaps and
contract switches; that is a limitation of free data, not synthetic data. The
DBMF overlap used below is **2019-05-09 → 2026-12-04, 1,905 daily
observations**, so DBMF's 2019 inception is the binding constraint, not the
futures history.

### 10.2 Replica rule (fixed a priori, not tuned)

For each contract `i`:

1. Compute the 200-session simple moving average of the continuous close.
2. Signal `+1` while close > SMA200, `−1` while close ≤ SMA200 (long/short,
   because DBMF is a trend-following managed-futures fund, not a long-only
   commodity fund).
3. Signal is formed at session-N close and applied to session-N+1's return.
4. Risk-weight each contract by the inverse of its 60-session realised daily
   volatility; normalise the absolute weights each day so `Σ|w_i| = 1` across
   the contracts that have data. This is equal risk contribution, not equal
   dollars.
5. No costs in the headline regression; a 5 bps per-unit-turnover check was
   run and does not change the conclusion.

The replica's natural annualised volatility is **5.6 %**. DBMF's is **12.3 %**.
That scale difference does not affect `R²` or correlation; it only scales
beta. If the replica is rescaled to DBMF's 12.3 % vol, beta falls from 0.91 to
about 0.41, with the same `R²` and tracking error.

### 10.3 Regression: DBMF NAV on the replica

Ordinary least squares with an intercept on daily returns. "Total return" uses
DBMF's adjusted NAV. "Excess" subtracts the BIL daily total return to remove
the T-bill collateral that DBMF holds but a pure futures replica does not.
"Replica + BIL" adds the same collateral back to the replica.

| Dependent return | Alpha (ann.) | Alpha t | Beta | Beta t | R² | Tracking error | Correlation |
|---|---:|---:|---:|---:|---:|---:|---:|
| DBMF total | **+6.17 %** | 1.51 | **0.906** | 19.87 | **0.172** | **11.23 %** | 0.414 |
| DBMF excess over BIL | **+3.54 %** | 0.86 | **0.905** | 19.80 | **0.171** | **11.25 %** | 0.413 |
| DBMF vs replica + BIL | +3.84 % | 0.94 | 0.897 | 19.69 | 0.169 | 11.24 % | 0.411 |

**The replica explains very little of DBMF.** `R²` is only ~0.17, so ~83 % of
DBMF's daily variance is not explained by the free 5-contract trend replica.
Tracking error is **11.2 %**, almost as large as DBMF's own 12.3 % volatility.
The beta is statistically strong (t ≈ 20) but economically low: DBMF's return
series has a lot of independent movement.

Annualised returns over the same overlap:

| Series | CAGR | Sharpe | MaxDD | Vol |
|---|---:|---:|---:|---:|
| DBMF | +9.25 % | 0.78 | −20.39 % | 12.3 % |
| Free replica | +3.70 % | 0.67 | −8.29 % | 5.6 % |
| Free replica + BIL collateral | +6.47 % | — | — | — |
| BIL alone | +2.67 % | — | — | — |

The replica and the wrapper are not the same return stream. Over this longer
DBMF window, DBMF's own daily correlation to SPY is **+0.19**, not negative;
the near-zero/negative figure in §5 is specific to the shorter 2020-12+
MF-sleeve window. The replica is actually negatively correlated to SPY
(−0.21), so the two are not interchangeable.

### 10.4 Residual: is roll/selection positive and persistent?

With an intercept, the regression residual has zero mean by construction. The
economic "unexplained" return is the **alpha** (a constant earned every day)
plus the noise around it. The alpha is positive in the total-return regression
(+6.17 % annualised) but not statistically significant (t = 1.51), and it is
smaller once collateral is removed (+3.54 %, t = 0.86). The residual
autocorrelation is **−0.10**, i.e. no persistence.

Calendar-year unexplained return from the total-return regression:

| Year | 2019* | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Residual | +6.49 % | −9.29 % | +2.60 % | +9.07 % | −14.81 % | −4.11 % | +3.20 % | +4.61 % |

\* 2019 is partial from 2019-05-09.

Four positive and four negative years, with the largest single year
(**2023 −14.81 %**) dominating the cumulative result. The excess-return
residual tells the same story: +7.00 %, −7.22 %, +5.44 %, +10.41 %, −16.68 %,
−6.41 %, +1.71 %, +3.98 % by year, alpha +3.54 % (t = 0.86). There is no
persistent positive roll/selection residual that survives the 2023–2024 swing.

**Verdict (DBMF look-through):** the free replica does **not** explain most of
DBMF's NAV. Only ~17 % of daily variance and a 11.2 % tracking error mean the
wrapper is doing something the five free contracts do not capture — a broader
contract set, a different roll schedule, position sizing/vol targeting, fees,
and cash management. This is a falsification result, not a discovery: the
managed-futures sleeve cannot be promoted from tracking error and remains
**UNREJECTED — needs audited data**. The replica is a useful stress diagnostic,
not a replacement for the fund.

---

## 11. Operator mandate — 30/40/50 leverage frontier on the stacked blend

The mandate is explicit: take the best risk-parity blend from §6 and apply
gross 1.00x, 1.25x, 1.50x, 2.00x (2x is a labelled diagnostic), with **7.5 %
annual margin on the borrowed part**, and report OOS CAGR, Sharpe, MaxDD, worst
year, MC 5th-percentile CAGR and P(touch 40 % DD). No weights or signals were
tuned.

### 11.1 Which blend, and the local reproduction

Section 6 contains two blends. Both are run, because "best" depends on the
objective:

- **Income blend**: higher CAGR, `16.79 %` local reproduction (`16.73 %` in the
  committed §6 table), Sharpe `1.106`, MaxDD `−17.29 %`, MC 5th `6.17 %`.
- **MF blend**: higher Sharpe and lower drawdown, `14.61 %` local
  (`14.01 %` committed), Sharpe `1.151`, MaxDD `−12.09 %`, MC 5th `5.81 %`.

The local reproduction uses the same monthly inverse-volatility weights and
the same legs; small differences from §6 are the 2026-12-04 data end and the
close-to-close trend-book reproduction. The weights are unchanged:

| Blend | Window | Sleeve | V10.1 | Trend | 1x CAGR | 1x Sharpe | 1x MaxDD |
|---|---|---|---:|---:|---:|---:|---:|---:|
| Income | 2020-05-22 → 2026-12-02 | 49.65 % | 13.24 % | 37.11 % | +16.79 % | 1.106 | −17.29 % |
| MF | 2020-12-03 → 2026-12-02 | 48.27 % | 13.88 % | 37.85 % | +14.61 % | 1.151 | −12.09 % |

Both are **OOS windows of only 6.5 and 6.0 years**. Neither is a 7-year result,
and the sleeve legs (DBMF 2019+, KMLM 2020+) remain short-history
**UNREJECTED — needs audited data**.

Construction of the levered series: daily net return = `gross × blend_return −
(gross − 1) × 0.075 / 252`. The blend's existing transaction costs stay inside
its return; no extra trading cost is added for the leverage rebalance. The
Monte Carlo is a 20,000-path, 21-session block bootstrap of the daily levered
returns over a 5-year horizon, same seed for every row.

### 11.2 Gross ladder

**Income blend**

| Gross | OOS CAGR | Sharpe | MaxDD | Worst year | MC 5th pct CAGR | P(touch 40 % DD) |
|---:|---:|---:|---:|---:|---:|---:|
| 1.00x | +16.79 % | 1.106 | −17.29 % | 2022 −5.57 % | +6.17 % | 0.07 % |
| 1.25x | +18.73 % | 1.006 | −22.42 % | 2022 −8.98 % | +5.39 % | 1.36 % |
| 1.50x | +20.53 % | 0.940 | −27.32 % | 2022 −12.40 % | +4.44 % | 5.59 % |
| 2.00x (diagnostic) | +23.68 % | 0.857 | −36.41 % | 2022 −19.22 % | +2.08 % | **27.83 %** |

**MF blend**

| Gross | OOS CAGR | Sharpe | MaxDD | Worst year | MC 5th pct CAGR | P(touch 40 % DD) |
|---:|---:|---:|---:|---:|---:|---:|
| 1.00x | +14.61 % | 1.151 | −12.09 % | 2020* +4.02 % | +5.81 % | 0.00 % |
| 1.25x | +16.09 % | 1.031 | −15.49 % | 2020* +4.90 % | +5.04 % | 0.29 % |
| 1.50x | +17.48 % | 0.951 | −19.01 % | 2020* +5.77 % | +4.17 % | 1.95 % |
| 2.00x (diagnostic) | +19.94 % | 0.851 | −26.43 % | 2020* +7.53 % | +2.09 % | **13.90 %** |

\* 2020 is a partial first year for the MF blend.

Leverage buys return at a steep risk cost. The income blend's Sharpe falls from
1.106 to 0.857 by 2x and its drawdown doubles; the 25 % DD budget is breached
between 1.25x and 1.50x. The MF blend breaches 25 % DD at 2x, not before, but
it starts from a much lower CAGR.

### 11.3 The 30/40/50 rows, side by side

"Naive gross" is `target ÷ 1x CAGR`, i.e. the leverage that would be needed if
margin were free. The next columns show what actually happens at that gross
once 7.5 % margin is charged. The final columns show the maximum CAGR that is
reachable at **any** gross under 7.5 % financing.

| Target | Blend | Naive gross | CAGR at that gross | MaxDD at that gross | Worst year | MC 5th | P(touch 40 %) | Max CAGR reachable | Gross at max | DD at max |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 30 % | Income | 1.79x | +22.42 % | −32.65 % | 2022 −16.31 % | +3.15 % | 16.66 % | **29.37 %** | 3.95x | −64.20 % |
| 30 % | MF | 2.05x | +20.18 % | −27.20 % | 2020* +7.72 % | +1.85 % | 15.98 % | **25.26 %** | 4.30x | −54.94 % |
| 40 % | Income | 2.38x | +25.65 % | −42.75 % | 2022 −24.38 % | −0.07 % | 51.12 % | **29.37 %** | 3.95x | −64.20 % |
| 40 % | MF | 2.74x | +22.77 % | −36.60 % | 2026 +8.41 % | −1.63 % | 48.79 % | **25.26 %** | 4.30x | −54.94 % |
| 50 % | Income | 2.98x | +27.92 % | −51.67 % | 2022 −32.26 % | −4.07 % | 80.88 % | **29.37 %** | 3.95x | −64.20 % |
| 50 % | MF | 3.42x | +24.46 % | −45.16 % | 2026 +6.45 % | −5.75 % | 77.83 % | **25.26 %** | 4.30x | −54.94 % |

The reachable-max rows are the important ones: with 7.5 % margin, the income
blend peaks at **29.37 % CAGR at 3.95x** and the MF blend peaks at **25.26 %
at 4.30x**. Both peaks are below 30 %, and both imply drawdowns of **−64.2 %**
and **−54.9 %** respectively. The Monte Carlo 5th-percentile CAGR at those
peaks is **negative** (−11.9 % and −11.8 %), and P(touch 40 % DD) is **98.2 %**
and **95.3 %**. Leverage does not merely miss the target; it destroys the
left tail.

### 11.4 Leverage-frontier verdict

- **1.25x is not enough for 30 %.** It produces 18.73 % CAGR (income) and
  16.09 % (MF), with drawdowns of −22.4 % and −15.5 %.
- **30 % is not reachable at any gross under 7.5 % financing.** The income
  blend needs >3.9x just to peak at 29.37 %, and the MF blend needs >4.3x to
  peak at 25.26 %; both miss 30 % and both exceed a 60 % / 55 % drawdown.
- **40 % and 50 % are not reachable.** The naive no-margin gross figures
  (2.38x and 2.98x for income; 2.74x and 3.42x for MF) do not hit the target
  once financing is charged: they deliver 25.7 % / 27.9 % (income) and 22.8 % /
  24.5 % (MF), with drawdowns of −42.8 % / −51.7 % and −36.6 % / −45.2 %,
  and P(touch 40 % DD) of 51 % / 81 % and 49 % / 78 %.
- **The 2x row is a diagnostic, not a candidate.** It already has a 27.8 %
  (income) / 13.9 % (MF) chance of touching a 40 % drawdown over five years
  and a −36.4 % / −26.4 % historical MaxDD.
- **No promotion.** The leverage frontier confirms the free-data stack cannot
  reach 40 % CAGR / 25 % DD. The only rows that stay inside a 25 % historical
  drawdown are low leverage (income 1.25x at −22.4 %, MF up to 1.50x at
  −19.0 %), and they deliver 18.7 % / 17.5 % CAGR. Any wrapper-linked winner is
  still short-history and remains **UNREJECTED — needs audited data**.

---

## 12. Council-approved final test — income + managed-futures mix

**Status: robustness test, not a promotion.** This test asks whether a 1.25x
income sleeve plus a 1.25x managed-futures sleeve, risk-budgeted between the
two, improves the book the operator actually runs. It cannot buy the missing
23 points of CAGR; the only question is whether it improves drawdown enough at
equal return to justify replacing income alone.

### 12.1 Construction and window

- **Sleeve A:** equal-weight QYLD / JEPI / DIVO / XYLD / RYLD, monthly
  rebalance, 5 bps one-way turnover cost, then **1.25x gross** with **7.5 %
  annual margin on the 0.25x borrowed part**.
- **Sleeve B:** equal-weight DBMF / KMLM, monthly rebalance, 5 bps one-way,
  then **1.25x gross** with the same 7.5 % margin.
- **Blend:** equal-volatility risk budget between A and B, monthly rebalance.
  Weights are the inverse of each sleeve's trailing 63-session realised
  volatility at the rebalance date, so the weights use only past data. Average
  realised weights were **54.2 % income / 45.8 % managed futures** (range
  20–73 % income).
- **Window:** **2020-12-03 → 2026-12-04** (6.0 years), the common window
  forced by KMLM's 2020-12-02 inception. Every leg uses the same window and
  the same costs. 2020 is a one-month partial.
- **Walk-forward:** four contiguous folds of the recursive, no-lookahead
  monthly blend. **MC:** 1,000 paths, 21-session block bootstrap, five-year
  horizon, fixed seed.

**Arithmetic note.** The §5 managed-futures sleeve said “5.7 years”; the real
calendar span is 6.0 years. The total return (+60.1 %) is unchanged, but the
correct unlevered CAGR on that series is **8.16 %**, not 8.60 %. At 1.25x with
7.5 % financing the MF sleeve is **8.02 %**, because the financing cost is
larger than the return gained from the extra 0.25x. This note does not change
any earlier conclusion.

### 12.2 Headline results

| Strategy | CAGR | Sharpe | MaxDD | Worst year | MC 5th-pct CAGR | MC median | P(touch 40 % DD) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Income alone, 1.25x | **+8.38 %** | 0.635 | **−22.06 %** | 2022 −14.24 % | −0.37 % | +8.24 % | 0.9 % |
| Managed futures alone, 1.25x | +8.02 % | 0.589 | −30.58 % | 2023 −10.78 % | −3.03 % | +7.50 % | 4.1 % |
| **Income + MF mix** | **+7.97 %** | **0.796** | **−13.48 %** | **2023 +0.18 %** | **+1.34 %** | +7.75 % | **0.0 %** |
| Income alone, 1.0x (reference) | +8.49 % | 0.768 | −16.95 % | 2022 −9.93 % | — | — | — |

The mix is the calmest series: −13.5 % MaxDD, a positive worst year, a 1.34 %
MC 5th percentile and essentially no chance of a 40 % drawdown. But it also
earns **less than income alone** (7.97 % vs 8.38 % at 1.25x, or 8.49 % at 1.0x).
The diversification is real; the return is not.

Calendar years:

| Year | 2020* | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Income 1.25x | +1.86 % | +22.24 % | −14.24 % | +10.35 % | +17.51 % | +9.83 % | +6.61 % |
| MF 1.25x | +5.09 % | +9.49 % | +26.62 % | −10.78 % | +1.48 % | +4.50 % | +15.26 % |
| Mix | +3.45 % | +15.89 % | +3.69 % | +0.18 % | +9.87 % | +5.34 % | +9.94 % |

\* 2020 is a one-month partial.

### 12.3 Walk-forward, four folds

| Fold | Window | Mix CAGR | Mix Sharpe | Mix MaxDD | Income CAGR | Income MaxDD |
|---|---|---:|---:|---:|---:|---:|
| 1 | 2020-12-03 → 2022-06-02 | **+20.09 %** | 1.591 | −6.24 % | +7.68 % | −14.53 % |
| 2 | 2022-06-03 → 2023-12-01 | **−3.63 %** | −0.340 | −12.16 % | +2.08 % | −14.67 % |
| 3 | 2023-12-04 → 2025-06-05 | **+2.98 %** | 0.342 | −12.37 % | +10.36 % | −19.60 % |
| 4 | 2025-06-06 → 2026-12-04 | **+14.14 %** | 1.436 | −9.48 % | +13.83 % | −10.52 % |

The mix wins fold 1, loses folds 2 and 3, and only matches income in fold 4.
The full-sample Sharpe is better, but the fold record is not a consistent
improvement — it is a drawdown smoother with a return cost.

### 12.4 Pre-registered kill criterion

The rule was fixed before the run: **if the blend's MaxDD is not at least
5 pp better than income alone at equal CAGR, drop the mix and run income
alone.**

| Comparison at equal CAGR | CAGR | MaxDD | Sharpe | Worst year |
|---|---:|---:|---:|---:|
| Income + MF mix (actual) | +7.97 % | **−13.48 %** | 0.796 | 2023 +0.18 % |
| Income alone de-levered to the mix's CAGR (94.3 % income + 5.7 % cash at 0 %) | +7.97 % | **−16.01 %** | 0.766 | 2022 −9.33 % |

The drawdown improvement is **2.53 pp**, not 5 pp. **The kill criterion
triggers: drop the mix and run income alone.** The mix does not earn its return
cost; it turns a 22 % income drawdown into a 13.5 % drawdown, but only by
giving up more return than the de-levered income comparison gives up.

**Which income baseline?** The pre-registered sleeve A is 1.25x income, but at
7.5 % financing that sleeve is dominated by 1.0x income: +8.38 % vs +8.49 %
CAGR, with −22.06 % vs −16.95 % MaxDD. The table therefore uses the *best*
equal-CAGR income alternative, 0.94x income de-levered to the mix's 7.97 %.
For completeness, if the literal 1.25x sleeve is the baseline, scaling that
levered series to the mix's CAGR (~0.946x) gives ≈−21.0 % MaxDD and a ≈7.5 pp
improvement, which would pass. That comparison is not used because it requires
running a dominated sleeve; against the income book an operator should
actually run, the mix improves only ~2.5 pp and fails. The baseline choice is
explicit so the council can see which reading drives the verdict.

**Financing sensitivity (important).** If the 7.5 % margin on the borrowed
part is ignored, the mix earns 10.01 % / −12.14 % and income levered to the
same 10.01 % has a −20.13 % drawdown — a **7.98 pp** improvement, which would
pass. The pass therefore depends entirely on free borrowing. Under the
operator's actual 7.5 % financing, the mix fails. The base case above is the
funded case, not the free-leverage case.

### 12.5 Cost falsification and gap to the benchmark

At **2x costs** the mix is still +7.90 % CAGR / 0.789 Sharpe / −13.52 % MaxDD;
income is +8.38 % / −22.07 % and MF is +8.01 % / −30.60 %. The mix does not die
at 2x costs, but it also does not overtake income.

Gap to the **16.7 % CAGR / 50 % drawdown** reference:

| Metric | Mix | Reference | Gap |
|---|---:|---:|---:|
| CAGR | +7.97 % | +16.7 % | **−8.73 pp** |
| MaxDD | −13.48 % | −50 % | **36.52 pp inside the ceiling** |
| MaxDD vs the 25 % gate | −13.48 % | −25 % | 11.52 pp inside |

The 50 % drawdown ceiling is not the problem; the return is. The mix misses the
16.7 % CAGR reference by 8.7 pp and misses the 40 % gate by ~32 pp. It also
misses the return of the simpler income sleeve it was meant to improve.

### 12.6 Verdict

**KILL the mix; run income alone at ~1.0x.** The council-approved mix is a
genuine drawdown smoother — −13.5 % vs −22.1 % for 1.25x income, with a
positive worst year and a 1.3 % MC 5th percentile — but measured against the
best equal-CAGR income book (0.94x income) it fails the pre-registered test
(2.53 pp < 5 pp), and it earns less than income alone. The literal 1.25x
baseline would pass on drawdown (~7.5 pp), but that sleeve is dominated by
1.0x income under 7.5 % financing, so it is not the book to run. The mix
cannot buy the missing 23 points, and it does not improve the book enough to
justify the added sleeve. KMLM (2020+), DBMF (2019+), JEPI (2020+) and the
whole 2020-12+ window remain short-history **UNREJECTED — needs audited
data**; no promotion is claimed.

---

## 13. Final take after the look-through, the frontier and the council mix

1. **Wrapper classes:** covered-call/income is a lower-vol equity proxy, not a
   new engine; managed futures is the only real diversifier but is low-return;
   tail/buffer funds dampen, they do not compound. No wrapper class adds enough
   to matter for the gate.
2. **DBMF look-through:** a free 5-contract 200-session trend replica explains
   only ~17 % of DBMF's variance, with an 11.2 % tracking error and a
   non-persistent residual. The managed-futures edge cannot be reproduced from
   free futures data; the sleeve stays a wrapper-only result.
3. **Leverage frontier:** the best stacked blend tops out at 29.37 % CAGR
   (income) / 25.26 % (MF) at ~4x, with −64 % / −55 % drawdowns. 30 % is
   unreachable; 40 % and 50 % are further away. Leverage is not a path to the
   operator's target on this data.
4. **Council mix:** the final 1.25x income + 1.25x managed-futures blend is a
   real drawdown smoother (−13.5 % vs −22.1 % MaxDD) but fails its own
   pre-registered equal-CAGR kill test at 7.5 % financing: 2.53 pp of drawdown
   improvement, not the required 5 pp, and a lower CAGR than income alone. It
   is dropped; the book runs income alone. The pass only appears if borrowing
   is free, which is not the operator's cost model.
5. **Honest measurement:** every apparently attractive result relies on a short
   history (DBMF 2019+, KMLM 2020+, CAOS 2023+, BUFR 2020+, JEPI 2020+, income
   blend 2020+, MF blend 2020+). Nothing here is eligible for promotion; the
   correct label is **UNREJECTED — needs audited data**.

---

## 14. Verification of the committed result

This section records the guarded-gate and spot-check run for the committed
artifact. It changes no test, no weight and no signal. The three gate commands
were re-run on the current `loop/v17-wrap` worktree on **2026-12-18** and
passed unchanged (check clean, migrations clean, 1,182 tests OK). The same
three commands passed on 2026-12-17; the 2026-12-18 run is the confirmation for
the final artifact.

**Gate (offline process guard, this worktree):**

| Check | Command | Result |
|---|---|---|
| Django system check | `offline_test_guard.py . check` | PASSED — no issues |
| Migration drift | `offline_test_guard.py . migrations` | PASSED — no changes detected |
| Trading + portfolio suite | `offline_test_guard.py . test` | PASSED — 1,182 tests, 0 failures/errors |

The gate ran against the same worktree and branch as this document, with the
network/child-process guard active. V10.1 was not edited: the repository files
under `trading/services/` and `portfolio/` are unchanged by this track.

**Spot-check (re-run against the 2026-12-16 snapshot).** The buy-and-hold table
and the income/MF sleeves were re-derived from the committed
`data/yahoo_wrap` snapshot (2026-12-16 data end) at the 2026-12-04 cutoff. They
reproduce Table 2.1 and the sleeve rows within 0.1–0.3 pp (Yahoo revises
adjusted history between snapshots; the largest movement is JEPI's total
return, as already noted in §1). The council mix reproduces at +7.79 % CAGR /
−13.48 % MaxDD on the later snapshot versus +7.97 % / −13.48 % in §12.2. At
equal CAGR the de-levered 1.0x income comparison (0.966x income) still improves
drawdown by only **2.92 pp** (2.53 pp in §12.4), so the pre-registered 5 pp
kill criterion still triggers. The literal 1.25x baseline would show a ~8.3 pp
gap (pass), but §12.4 explains why that sleeve is dominated by 1.0x income
under 7.5 % financing. Verdict unchanged: **drop the mix, run ~1.0x income
alone**.

**No promotion.** Every result remains real-price, real-NAV measurement with
the stated short histories, and every attractive row remains
**UNREJECTED — needs audited data**.
