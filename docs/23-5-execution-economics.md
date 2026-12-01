# 23/5 execution economics: is the overnight leg worth it?

Status: **research note, read-only measurement.** This document does not change
the locked V10.1 rules, the production defaults, or the order gates. The
production default remains `SystemSettings.overnight_execution_mode = "off"`.
It is the economic evidence behind the guarded path described in
[`docs/23-5-overnight.md`](23-5-overnight.md).

Prepared 2026-12-01, before the 2026-12-06 23/5 launch. There is no live 23/5
data yet; the intraday sample is the last ~60 days of the existing extended
session, used as a proxy for the first 30 minutes of the broker's night book.

---

## 1. The question

V10.1 makes one decision from the completed 16:00 ET regular-session (RTH)
close and executes it at the next session open. The 23/5 path adds one optional
choice:

> At 20:00-20:30 ET, should the rotation start early in the broker's night
> book, or should it wait for the unchanged 09:30 open?

That is an **execution** question, not a strategy question. The signal is fixed.
The only things that can change are price, spread, fill probability, and the
risk of an unprotected overnight position.

The economics are asymmetric by leg:

* **Entry** (cash/BIL -> QQQ/TQQQ/QLD): buying early can capture a positive
  close-to-open move, but pays the night spread and may buy into a move that
  continues against the eventual open.
* **Exit** (risk -> BIL or lower beta): selling early can reduce risk before a
  gap, but gives up the open price and may sell into a bounce. A risk exit can
  be justified by risk policy even when its expected P&L is negative.
* **Risk-to-risk switch** (QLD <-> TQQQ, etc.): two legs, two spreads, and no
  cash buffer; this is the least forgiving case.

The analysis therefore separates entries, exits, and switches rather than
averaging them into one "overnight return" number.

---

## 2. Bottom line

At the measured spreads, the **only** subset with a positive mean, a positive
median, and a confidence interval that excludes zero is the **entry from
cash/BIL into a risk asset**:

| Subset | Events | Gross close->open | Captured at 20:00 | Spread cost | Net | Median net | Win rate | 95% CI of mean net |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| All rotations | 124 | +8.8 bps | +7.7 | -4.1 | **+3.6** | -10.3 | 42.7% | [-17.0, +24.3] |
| Entry from cash/BIL | 20 | +69.5 | +59.9 | -2.6 | **+57.3** | +34.5 | 70.0% | [+9.7, +107.4] |
| Beta-up entries (all) | 62 | +25.4 | +22.0 | -4.1 | **+17.9** | +3.7 | 51.6% | [-3.8, +40.6] |
| Risk-to-risk rotations | 83 | -4.8 | -4.3 | -4.8 | **-9.1** | -13.9 | 37.3% | [-26.1, +7.8] |
| Beta-down / de-risking | 62 | -7.8 | -6.6 | -4.0 | **-10.6** | -24.6 | 33.9% | not separately bootstrapped |

All figures are bps of portfolio equity per rebalance event; a positive number
means the 20:00 execution beat waiting for the open. "Captured" scales the
historical close-to-open gap by the measured fraction still available at 20:00.
"Net" subtracts the modelled night-versus-open spread.

The result is not "overnight trading is profitable". It is narrower:

1. **Do not run exits overnight for expected return.** De-risking sells are the
   worst subset. They can still be justified by risk policy, but they should be
   logged as risk reduction, not alpha.
2. **Do not run every rotation overnight.** The all-rotation mean is positive
   only because a few large favourable gaps offset a negative median. Most
   rotations lose money versus the open after cost.
3. **The cash-to-risk entry is the one economically defensible use case.** It
   has a positive mean, a positive median, and a 70% win rate in this sample,
   but only 20 observations.
4. **Keep the default `off`.** The evidence is not strong enough to change a
   production default before the launch, and the 2026 subset is negative even
   for entries (small n: one cash entry, four beta-up entries).

The practical recommendation is in section 10: keep `off`; if an operator
wants a pilot, use `guarded` with the current 0.50% tolerance and treat every
night SELL as an explicit risk decision, not as an expected-return trade. The
current mode taxonomy has no "entries only" mode, which is the main gap between
this evidence and the shipped controls.

---

## 3. How to read the numbers

* **1 bp = 0.01%.** A 100 bps move is 1.00%.
* **Event.** A rebalance from the target held at close `t` to the target
  decided at close `t` and executed at open `t+1`. The replay uses the locked
  V10.1 rules and produces 124 events from 2010-02-22 to 2026-11-02.
* **Gross edge.**
  `sum_i (w_new_i - w_old_i) * (open_i(t+1) / close_i(t) - 1)`.
  Because V10.1 holds BIL (weight 1.0) as its cash asset, a full switch has
  one-way turnover 2.0: sell 100% of one asset, buy 100% of another.
* **Capture ratio `r_i`.** The fraction of the full close-to-open move that is
  still available after 20:00:
  `r_i = median((price_19:55 -> open_i) / (close_i -> open_i))`.
  The measured values are 0.882 (QQQ), 0.885 (TQQQ), 0.823 (QLD), 0.983 (BIL).
* **Captured edge.** `sum_i dw_i * gap_i * r_i`. This is deliberately
  conservative for TQQQ/QLD: the mean capture ratio is distorted by one night
  and the median is used.
* **Spread cost.**
  `sum_i |dw_i| * (s_night_i - s_open_i) / 2`.
  Only the difference from the open is charged, because the 09:30 plan also
  pays a spread. This assumes the same mid price at 20:00 and at the open.
* **Net.** Captured edge minus spread cost. It still excludes adverse selection,
  partial fills, fees (zero here), and true market impact. Those are treated as
  sensitivities in section 9.
* **Mean vs median.** The distributions are skewed. A positive mean with a
  negative median means "a few large wins pay for many small losses". That is
  not the same as a reliable edge, which is why both are shown.

---

## 4. Data and method

### 4.1 Daily bars

Yahoo Finance chart API, `interval=1d`, adjusted with `adjclose / close`, pulled
2008-01-01 through 2026-11-30. The same endpoint and adjustment convention as
`seed_v10_history`.

| Ticker | First | Last | Bars |
|---|---|---|---:|
| QQQ | 2008-01-02 | 2026-11-30 | 4,758 |
| TQQQ | 2010-02-11 | 2026-11-30 | 4,226 |
| QLD | 2008-01-02 | 2026-11-30 | 4,758 |
| BIL | 2008-01-02 | 2026-11-30 | 4,758 |

Unconditional close-to-open gaps over the full sample are positive for the risk
assets but small relative to their volatility:

| Ticker | Full mean | Median | Std dev | t | 5y mean | 5y t | 1y mean |
|---|---:|---:|---:|---:|---:|---:|---:|
| QQQ | +4.59 bps | +7.45 | 84.1 | 3.76 | +4.08 | 1.59 | +6.57 |
| TQQQ | +14.35 | +23.21 | 240.0 | 3.89 | +8.34 | 1.09 | +16.31 |
| QLD | +8.23 | +14.47 | 167.7 | 3.39 | +5.68 | 1.11 | +11.86 |
| BIL | +0.46 | 0.00 | 3.6 | 8.94 | +1.44 | 34.41 | +1.46 |

This is the unconditional drift that any long overnight position earns. It is
not the V10.1 execution edge, which depends on **which** asset is bought or sold
on a rebalance night.

### 4.2 Intraday proxy for 20:00

Yahoo chart API, `interval=5m`, `includePrePost=true`, last 60 days. For each
decision evening `t` the sample keeps:

* the 15:55-16:00 bar close as the RTH close,
* the last 19:55-20:00 bar close as the 20:00 proxy,
* the first 09:30-09:35 bar open on the next session.

The result is 59 usable overnight transitions, 2026-09-04 through 2026-11-30.
The 5m 16:00 close agrees with the daily close to a median of 0.7-1.6 bps and a
maximum of 26.2 bps (QQQ), 48.5 (TQQQ), 14.5 (QLD), 1.6 (BIL). That is close
enough to trust the window boundaries; it is not a tick-level tape.

### 4.3 The 20:00-20:30 proxy

Alpaca's overnight ATS opens at 20:00 ET, while the exchanges are in their
20:00-21:00 maintenance pause. The first 30 minutes are the only part of the
broker book this strategy uses. The 19:55 bar is therefore a five-minute proxy
for the 20:00 quote; the first real BOATS print can be worse.

### 4.4 What is not modelled

* No live 23/5 tape exists before 2026-12-06.
* The 60-day intraday sample is one regime (a generally rising market in late
  2026), not a multi-year microstructure sample.
* Spreads are point estimates, not a per-symbol quote history. The sensitivities
  in section 9 widen them by 2x-6x.
* Market impact is ignored. At the strategy's order sizes it is small; the
  relevant risk is partial fill and adverse selection, not a permanent price
  impact.
* Overnight halts, LULD bands, corporate actions, and broker outages are
  operational risks handled by the policy, not by this P&L calculation.

---

## 5. What the tape shows

### 5.1 Most of the close-to-open move happens after 19:55

| Ticker | 16:00 -> 19:55 | 19:55 -> open | 16:00 -> open | Median capture `r` |
|---|---:|---:|---:|---:|
| QQQ | -0.08 bps | +6.02 | +6.12 | 0.882 |
| TQQQ | -0.32 | +12.45 | +13.91 | 0.885 |
| QLD | +0.23 | +10.11 | +11.23 | 0.823 |
| BIL | -0.04 | +0.39 | +0.35 | 0.983 |

For QQQ/TQQQ/QLD the mean 19:55-to-open move is positive, and the median
capture ratio is 0.82-0.89. A 20:00 order can therefore capture most of the
historical close-to-open move **if** it is on the right side and fills.

But the medians tell a more cautious story: the median 19:55-to-open move is
negative for QQQ (-3.9 bps), TQQQ (-14.2), and QLD (-5.0). The positive means
come from a right tail. Overnight long exposure is not a steady carry trade; it
is a positively skewed bet that loses on the typical night and pays in the tail.

This is exactly why the all-rotation median net is negative (section 2). A
strategy that needs to survive a typical night should not treat the mean as the
whole distribution.

### 5.2 The night book is thin, and its spreads are wider

NYSE Research measured overnight at about 0.1% of share volume, with ETPs
roughly 61% of that volume. QQQ/TQQQ/QLD are in the liquid ETP subset, but the
book is still much thinner than RTH.

5m proxies from the sample:

| Ticker | 19:55 bar range (median) | 09:30 bar range (median) | Roll spread (median) | Modelled 20:00 spread |
|---|---:|---:|---:|---:|
| QQQ | 4.7 bps | 32.7 | 6.4 | 4.0 |
| TQQQ | 14.2 | 99.3 | 17.9 | 8.0 |
| QLD | 4.6 | 63.7 | 14.7 | 6.0 |
| BIL | 0.0 | 1.1 | 0.7 | 1.5 |

The modelled spread is deliberately below the Roll estimate because Roll is
computed from 5m returns and is a noisy upper bound. Section 9 reruns the P&L
with 2x-6x wider spreads; the entry-from-cash result survives 3x, while the
all-rotation and beta-up results do not survive 2x-3x.

The 19:55 bar range is not a spread; it is the high-low range of a 5m bar,
which includes volatility. It is useful only as a scale check. The rollout in
section 10 therefore says to replace these estimates with observed live quotes
before any production decision.

### 5.3 Weekday effects are descriptive, not a rule

QQQ close-to-open gaps by decision weekday (full sample):

| Decision close | Mean gap | t |
|---|---:|---:|
| Monday | +8.04 bps | 3.10 |
| Tuesday | +7.80 | 3.33 |
| Wednesday | +2.83 | 1.08 |
| Thursday | +1.31 | 0.48 |
| Friday | +3.14 | 0.95 |

Monday and Tuesday closes have the strongest next-open drift; Wednesday and
Thursday are weak. TQQQ and QLD show the same ordering. This is consistent with
a weekend/early-week risk premium, but it is not stable enough to be a V10.1
rule and the strategy is not allowed to add a weekday filter. It is a caution:
an overnight entry on a Wednesday or Thursday evening has less historical
support than a Monday or Tuesday one.

---

## 6. Where the edge comes from

### 6.1 Per-ticker attribution

Signed contribution `dw_i * gap_i` for every leg with a non-zero weight change,
in bps of portfolio equity:

| Ticker | Entry legs | Entry mean | Exit legs | Exit mean |
|---|---:|---:|---:|---:|
| QQQ | 7 | +64.00 | 7 | -67.97 |
| TQQQ | 47 | +20.85 | 47 | -0.46 |
| QLD | 49 | +27.51 | 50 | -23.69 |
| BIL | 21 | +0.09 | 20 | -0.16 |

The pattern is consistent: **buying a risk asset early is positive; selling a
risk asset early is zero or negative.** QQQ entries look spectacular (+64 bps)
but there are only 7 of them and the standard deviation is 58 bps, so this is a
tail estimate, not a stable QQQ effect. TQQQ/QLD entries are the real sample.

BIL is correctly a near-zero leg: it is the cash asset, and moving BIL earlier
or later is worth less than a basis point on average.

### 6.2 Transition matrix

Mean edge by transition (n, mean bps of equity):

| From -> To | n | Mean |
|---|---:|---:|
| BIL -> TQQQ | 9 | +79.9 |
| BIL -> QQQ | 2 | +83.8 |
| BIL -> QLD | 9 | +56.0 |
| QQQ -> QLD | 4 | +32.1 |
| QLD -> TQQQ | 38 | +1.5 |
| TQQQ -> QLD | 36 | -8.2 |
| QLD -> BIL | 7 | -59.1 |
| QLD -> QQQ | 5 | -58.3 |
| TQQQ -> BIL | 11 | +81.7 |
| QQQ -> BIL | 3 | -127.5 |

The entries from BIL are uniformly positive. The exits to BIL are mixed: TQQQ
to BIL is positive, but QLD/QQQ to BIL are strongly negative. This is not a
clean "sell everything early" rule. It depends on which asset is being sold and
what happened to the gap distribution.

### 6.3 It is not a beta-timing effect

Regressing event edge on the change in portfolio beta gives:

`edge = 8.9 bps + 7.9 bps * delta_beta`, `R2 = 0.010`, `corr = 0.099`.

Mean `delta_beta = -0.016`, so the average carry term is about -0.2 bps. The
overnight edge is not explained by "own more beta before the open". It is
concentrated in specific entry events and in the tails of the gap distribution.

### 6.4 Era split

| Subset | 2010-2019 | 2020-2026 | 2023-2026 |
|---|---:|---:|---:|
| All rotations | +37.6 bps (54) | -13.4 (70) | -14.4 (35) |
| Beta-up entries | +19.4 (28) | +30.4 (34) | +29.5 (18) |
| Entry from cash/BIL | +43.2 (14) | +131.0 (6) | +110.3 (4) |

The non-entry subsets deteriorated after 2019. The entry subsets stayed
positive, but the recent sample is tiny: only four cash entries and one in 2026
(-45 bps), so the "stable entry edge" claim is provisional.

Recent years are a warning, not a confirmation:

| Year | All rotations | Entry from cash | Beta-up entries |
|---|---:|---:|---:|
| 2025 | +369 bps (12) | +296 (1) | +323 (6) |
| 2026 YTD | -768 (9) | -45 (1) | -131 (4) |

2026 is the most recent and the most negative for every subset. That alone is
enough to keep the production default off until live data accumulates.

---

## 7. Costs and break-even

### 7.1 Spread cost per rotation

At the modelled spreads the cost is small relative to the entry edge:

| Subset | Mean one-way turnover | Modelled spread cost |
|---|---:|---:|
| All rotations | 2.00 | 4.1 bps |
| Entry from cash/BIL | 2.00 | 2.6 bps |
| Beta-up entries | 2.00 | 4.1 bps |
| Risk-to-risk | 2.00 | 4.8 bps |

The cost is small because the estimated 20:00 spread is 4-8 bps and the open
spread is 2 bps. If the night spread is actually 2x-3x wider, the all-rotation
and beta-up results go to zero or negative (section 9). The entry-from-cash
result still survives 3x.

### 7.2 Break-even quoted spread

For a **single entry leg**, the night execution beats the open when

`s_night <= s_open + 2 * r * mean_gap`.

The **unconditional** per-ticker inputs (every close-to-open gap in the daily
sample, not just the V10.1 entry legs) are:

| Ticker | Gap obs. | Mean gap (bps) | SD (bps) | Est. 20:00 spread (bps) | Half-spread cost (bps) | Break-even `s*` (bps) | Sign |
|---|---:|---:|---:|---:|---:|---:|:--:|
| QQQ | 4,757 | +4.59 | 84.1 | 4.0 | 2.0 | 10.1 | + |
| TQQQ | 4,225 | +14.35 | 240.0 | 8.0 | 4.0 | 27.4 | + |
| QLD | 4,757 | +8.23 | 167.7 | 6.0 | 3.0 | 15.5 | + |
| BIL | 4,757 | +0.46 | 3.6 | 1.5 | 0.75 | 1.9 (5y 3.8) | + (tiny) |

`Half-spread cost` is the one-way cost of crossing at the touch, `0.5 x` the
quoted spread. `s*` uses the full-sample mean and the row's `r`; the 5-year BIL
mean is higher, which is why its 5-year break-even is 3.8 bps. The sign column
says whether A beats B at the modelled 20:00 spread. All four are non-negative,
but BIL's margin is inside the estimation error and the risk ETFs' unconditional
break-evens are much wider than on the strategy's actual entry legs.

Using the measured capture ratio and the mean gap on **the strategy's entry
days** (the relevant break-even for V10.1):

| Ticker | Entry days | Mean entry gap | `r` | Break-even quoted spread | Modelled 20:00 spread | Margin |
|---|---:|---:|---:|---:|---:|---:|
| QQQ | 7 | +64.00 bps | 0.882 | 114.9 bps | 4.0 | +110.9 |
| TQQQ | 47 | +20.85 | 0.885 | 38.9 | 8.0 | +30.9 |
| QLD | 49 | +27.51 | 0.823 | 47.3 | 6.0 | +41.3 |
| BIL | 21 | +0.09 | 0.983 | 1.2 | 1.5 | -0.3 |

Read this table carefully:

* The QQQ row is not a 115 bps opportunity. It is seven observations with a 58
  bps standard deviation. Do not size a rule on it.
* TQQQ and QLD have 47-49 entry legs and break-even spreads of roughly 39-47
  bps. Their modelled spreads are 6-8 bps, so there is room, but not unlimited
  room.
* BIL is not an entry asset; its break-even is below its own spread. Moving BIL
  early is a cost, not an edge.

For a **two-leg switch**, both legs pay the spread. With the same spread on both
legs the break-even is approximately

`s_night <= s_open + r * (gap_new - gap_old)`.

The distribution is wide: across 60 switch events the mean break-even is
+18.6 bps, the median +0.9 bps, the 25th percentile -46.0 and the 75th +80.1.
For beta-up switches (24 events) the mean is +56.1, median +39.3, 25th -5.0 and
75th +111.4.

That means **at least half of all switches do not cover even a 2 bps spread**.
The positive average is driven by the upper quartile. A blanket "always switch
at 20:00" rule is therefore not supported; a selective entry rule is.

### 7.3 The current spread caps

`overnight_max_spread_bps = 75` and `overnight_exit_max_spread_bps = 300` were
chosen as circuit breakers, not as economic thresholds. At 75 bps an entry can
pass the gate while paying more than the 39-47 bps break-even of TQQQ/QLD. That
is acceptable only because normal spreads are 4-8 bps and a 75 bps quote is a
broken market. Operators should not read "the cap is 75" as "a 70 bps fill is
fine".

A future refinement, after live quotes exist, is to set the entry cap near the
observed break-even (for example 25-40 bps) and reserve the 300 bps budget for
risk exits. This document does not change the defaults; the current values are
defensible as fail-closed circuit breakers.

### 7.4 Spread-cap sensitivity (10 / 25 / 50 bps)

Net edge per event if the 20:00 book is exactly at the cap, using the captured
edge in section 2 and the same 2 bps open-spread baseline:

| Entry cap | All rotations | Entry from cash/BIL | Beta-up entries |
|---:|---:|---:|---:|
| 10 bps | -0.3 bps | +51.9 bps | +14.0 bps |
| 25 bps | -15.3 | +36.9 | -1.0 |
| 50 bps | -40.3 | +11.9 | -26.0 |

At a binding 10 bps cap the cash entry still clears by a wide margin; beta-up
is marginal and the all-rotation policy is negative. At 25 bps only the cash
entry survives; at 50 bps even that is thin. This is why the cap should be tied
to the observed break-even, not left at the 75 bps circuit breaker. The
limit-tolerance side of the same trade-off is in section 8.

---

## 8. Gate calibration

The gates in `overnight_policy.assess_order()` are: mode, window, proven RTH
close, two-sided quote, quote age <= 60 s, sane quote, spread cap, top-of-book
>= min(qty, 100) shares, price tolerance vs the RTH close, positive quantity,
and no bracket/OCO.

The two economic gates are the **price tolerance** and the **spread cap**. The
tolerance is the one that decides whether the night price is close enough to the
RTH close to be worth taking.

A bootstrap that pairs each historical rebalance with an observed 16:00-20:00
after-hours move (60 nights, 200 draws per event) gives:

| Subset | Tolerance | Gate pass rate | Conditional gross edge |
|---|---:|---:|---:|
| All rotations | 0.25% | 43.1% | +43.3 bps |
| All rotations | 0.50% | 63.2% | +30.4 |
| All rotations | 1.00% | 78.7% | +20.4 |
| Beta-up entries | 0.25% | 39.9% | +68.5 |
| Beta-up entries | 0.50% | 63.3% | +46.4 |
| Beta-up entries | 1.00% | 76.6% | +38.0 |
| Entry from cash/BIL | 0.25% | 63.3% | +122.1 |
| Entry from cash/BIL | 0.50% | 79.9% | +108.8 |
| Entry from cash/BIL | 1.00% | 88.5% | +96.5 |

The pattern is monotone: a tighter tolerance buys a higher conditional edge but
fills less often. The current 0.50% is a reasonable compromise:

* 0.25% rejects too many entries (only 40-63% pass) for a strategy that rotates
  only a few times a year.
* 1.00% admits materially worse prices and still only raises the pass rate to
  77-89%, while the conditional edge falls by 10-20 bps.
* 0.50% keeps 63-80% of events and retains most of the edge.

The bootstrap is illustrative, not a forecast: it uses 60 observed after-hours
moves from one regime and assumes they are exchangeable with 2010-2026 events.
The qualitative ranking (tighter tolerance -> higher conditional edge, lower
fill rate) is more trustworthy than the exact bps.

The gate also acts as a **momentum filter**. A large after-hours move tends to
continue into the open (the sample correlation between the 16:00-20:00 move and
the 20:00-open move is +0.32 to +0.39 for QQQ/TQQQ/QLD). By refusing to chase a
large early move, the tolerance gate avoids the nights where waiting for the
open would have been most costly. That is a real economic function, not just a
price cap, but it is measured on only 60 nights.

---

## 9. Adverse selection, partial fills, and the median trade

A 20:00 limit order has optionality: it can fill at or better than the limit, or
not fill at all. That optionality is not free. The cases that fill are
disproportionately the cases where the market is moving through the limit, and
the eventual open can be worse than the 20:00 print. The model in section 2
does not charge for this; the sensitivity below does.

If only a fraction `f` of the captured move is realised (the rest is lost to
adverse selection, partial fill, or a worse open), mean net edge becomes:

| `f` | All rotations | Entry from cash/BIL | Beta-up entries |
|---:|---:|---:|---:|
| 1.00 | +3.6 bps | +57.3 | +17.9 |
| 0.75 | +1.7 | +42.3 | +12.4 |
| 0.50 | -0.2 | +27.3 | +6.9 |
| 0.25 | -2.1 | +12.4 | +1.4 |
| 0.00 | -4.1 | -2.6 | -4.1 |

The all-rotation result is fragile: at 50% realisation it is already negative.
The cash entry survives even at 25% realisation. The beta-up entry is marginal
at 25%.

The same picture appears in the wider-spread sensitivity:

| 20:00 spread multiplier | All rotations | Entry from cash/BIL | Beta-up entries |
|---:|---:|---:|---:|
| x1 | +3.6 bps | +57.3 | +17.9 |
| x2 | -2.3 | +53.2 | +11.9 |
| x3 | -8.2 | +49.1 | +6.0 |
| x6 | -25.9 | +36.8 | -11.8 |

The median is the other warning. Net edge distribution:

| Subset | Mean | Median | 5th pct | 95th pct | Win rate |
|---|---:|---:|---:|---:|---:|
| All rotations | +3.6 | -10.3 | -175.2 | +167.1 | 42.7% |
| Entry from cash/BIL | +57.3 | +34.5 | -114.4 | +258.6 | 70.0% |
| Beta-up entries | +17.9 | +3.7 | -114.4 | +155.3 | 51.6% |
| Risk-to-risk | -9.1 | -13.9 | -132.8 | +111.9 | 37.3% |
| Beta-down / de-risking | -10.6 | -24.6 | -213.8 | +164.5 | 33.9% |

Only the cash entry has a comfortable positive median. Beta-up entries are a
coin flip on the typical night. Risk-to-risk and de-risking are negative on the
typical night and on average.

Partial fills are operationally acceptable because the remainder stays in the
09:30 plan, but they make the realised edge path-dependent. A half-filled sell
leg can leave the book partly rotated until the open. The current code skips all
buys if a sell leg fails, which is the right fail-closed behaviour; it does not
eliminate the risk of a partial fill.

At the strategy's order sizes, permanent impact is not the issue:

| Order notional | QQQ | TQQQ | QLD | BIL |
|---|---:|---:|---:|---:|
| $250k | 0.0009% ADV | 0.0069% | 0.0749% | 0.0292% |
| $1m | 0.0035% | 0.0276% | 0.2998% | 0.1169% |

Those ADV percentages are RTH medians. The overnight book is a small fraction of
RTH, so the same order is a much larger share of the night book. The top-of-book
gate (100 shares) is the only depth evidence the policy has; it is deliberately
minimal. This is a fill-risk problem, not a modelled price-impact problem.

---

## 10. Policy recommendation

### 10.1 Production default

Keep `overnight_execution_mode = "off"` through the launch. The all-rotation
edge is statistically indistinguishable from zero, the median is negative, and
the most recent year is negative for every subset. The strategy does not need
the night leg to work.

### 10.2 If an operator wants a pilot

Use `guarded`, not `exits_only`.

* `exits_only` monetises the half of the book this analysis finds negative. It
  may still be used as a risk policy, but it should not be presented as an
  execution-alpha feature.
* `guarded` includes both entries and exits. The entries are the defensible
  part; the exits need a separate risk justification.

Suggested pilot controls (no code change required, but they need operator
discipline or a future mode):

1. Only enter from BIL/cash. Skip risk-to-risk switches and all de-risking sells
   unless the risk layer explicitly requires the exit before 09:30.
2. Keep `overnight_entry_tolerance_pct = 0.50`. Do not loosen it to 1.00% to
   "get fills".
3. Keep the 60 s quote-age gate, the two-sided quote gate, the 100-share
   top-of-book gate, `LIMIT`/`DAY`/`extended_hours=true`, and the 20:30 cancel.
4. Do not add brackets, OCO/OTO, stops, or trailing stops to a night order.
   Alpaca rejects them with `extended_hours=true`; the policy rejects them
   before the broker does.
5. Log every night order with the gate code and compare its fill price with the
   16:00 RTH close and the next open. The dashboard's `Trade.is_overnight`
   flag and the `AutomationLog` entries already support this.
6. Treat a wide-spread skip as a success, not a failure. The default 75 bps cap
   is a circuit breaker; a high skip rate is healthy.

**Pilot settings (exact):**

| Setting | Value |
|---|---|
| `overnight_execution_mode` | **`off`** (production). `guarded` only as a manually supervised pilot; it cannot be limited to entries by settings. |
| `overnight_entry_tolerance_pct` | **0.50** |
| `overnight_exit_tolerance_pct` | **2.00** (risk exit); **0.50** for a normal/funding sell |
| `overnight_max_spread_bps` | **25** for the pilot (75 remains the hard broken-market circuit breaker) |
| `overnight_exit_max_spread_bps` | **300** (risk exit) |
| Window | **20:00–20:30 ET** |
| Cancel | **20:30 ET** |
| Re-arm | **09:30 ET** |

The 25 bps pilot cap is inside the TQQQ/QLD entry-day break-even (39–47 bps) and
above the modelled 4–8 bps, so it admits a normal book but rejects the tail. At
25 bps the all-rotation policy is −15.3 bps/event and beta-up is −1.0; only the
cash/BIL entry (+36.9) survives. That is why the pilot must be restricted to the
cash/BIL entry, not run as a blanket `guarded` policy.

Because `guarded` has no direction gate, a "cash/BIL entry only" pilot is **not
enforceable by configuration**: the service will place the sell leg on any
rotation. If the operator cannot supervise every night and skip the de-risking
days by hand, do not run the pilot; wait for `guarded_entries`.

The mode the evidence actually supports, once it exists, is **`guarded_entries`**
(entries plus the funding sell only). The current taxonomy has no such value;
§10.4 describes the code-level gap.

### 10.3 What to measure in the pilot

Before changing any default, collect at least 20-30 live night fills per leg and
report:

* fill rate and partial-fill rate,
* realised price vs the 16:00 close (the tolerance the gate allowed),
* realised edge vs the next open (the number that matters),
* skip-code mix (`OVERNIGHT_SPREAD_TOO_WIDE`, `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE`,
  `OVERNIGHT_TOP_OF_BOOK_TOO_THIN`, etc.),
* any night order still open at 20:30,
* any halt or corporate-action case.

If the live cash-entry edge is not positive after costs over that sample, turn
the mode back to `off` and leave it there. The burden of proof is on enabling,
not on staying off.

### 10.4 Code-level gap

There is no `entries_only` mode today. `exits_only` is the opposite of what the
economics supports, and `guarded` mixes the positive entry subset with the
negative exit subset. Setting an unregistered string (for example
`entries_only`) in `SystemSettings.overnight_execution_mode` silently resolves
to `off`, because `resolve_config` rejects unknown modes. A future change should
either:

* add an `entries_only` mode — call it **`guarded_entries`** to match the
  execution-policy vocabulary — or
* make the service skip SELLs unless a risk flag says the exit is required.

`guarded_entries` must allow the **BUY and its funding SELL**; otherwise a
cash-only account cannot buy anything at 20:00. It must refuse a standalone
de-risking SELL (risk → cash or leverage-down) and keep the existing
`SELL_LEG_FAILED` discipline. That is an implementation change, not part of this
research note. The current default remains safe because it is `off`.

---

## 11. Limitations and what would change the conclusion

The conclusion is deliberately provisional. It would become more positive if:

* a live 23/5 pilot shows a positive cash-entry edge after real spreads,
  adverse selection and partial fills over at least 20-30 fills;
* the night spread for TQQQ/QLD stays near 4-8 bps rather than the Roll-proxy
  18/15 bps;
* the tolerance-filtered entries continue to avoid the large continuation
  moves seen in the 60-night sample.

It would become more negative if:

* the night spread is 2x-3x the point estimate;
* only half or less of the captured move is realised after fill;
* the entry edge continues the 2026 pattern (-45 bps for the one cash entry,
  -131 bps for the four beta-up entries);
* the live sample shows frequent partial fills or a sell leg that fails and
  leaves the book half-rotated.

The data itself has limits: 124 rebalance events over 16.8 years, 59-60
intraday nights, one pre-launch regime, no true 23/5 tape, and adjusted daily
bars. The bootstrap confidence intervals reflect event sampling noise, not model
uncertainty. A different spread model or a different capture-ratio definition
would move the point estimates.

None of this changes the locked V10.1 signal. It only decides whether the
optional execution leg is worth using.

---

## 12. Reproduction

All work was read-only: no database writes, no broker calls, no orders. The
analysis harness was kept in the ignored `tmp/` directory and is not committed.

The daily replay is the same construction used by `V10Feed` and
`generate_v10_decision`:

1. Load adjusted daily OHLC for QQQ/TQQQ/QLD/BIL.
2. Replay the locked state machine from 2010 to 2026.
3. For each target change, compare the next open with the decision close.
4. Aggregate by event, by transition, by ticker leg and by beta change.

The intraday calculation:

1. Keep the 15:55-16:00 bar close as `c16`.
2. Keep the last 19:55-20:00 bar close as `c20`.
3. Keep the next 09:30-09:35 bar open as `open`.
4. Compute `g_ah = c20/c16 - 1`, `g_night = open/c20 - 1`,
   `g_total = open/c16 - 1`.
5. Use `median(g_night/g_total)` per ticker as the capture ratio.

The net edge is

`net = sum_i dw_i * gap_i * r_i - sum_i |dw_i| * (s_night_i - s_open_i) / 2`.

The quality gate used for this worktree:

```text
python manage.py check                                  -> no issues
python manage.py makemigrations --check --dry-run       -> no changes
python manage.py test trading portfolio                 -> Ran 505 tests ... OK
```

(Use the exact interpreter that runs the project, for example
`.venv\Scripts\python.exe` on Windows. The test count reflects this branch at
the time of writing; rerun the command after any code change.)

---

## 13. Sources

Market-structure facts (sessions, 20:00-21:00 pause, limit-only, Alpaca night
book, liquidity) are sourced in [`docs/23-5-overnight.md`](23-5-overnight.md).
The primary sources used there, and relevant here, are:

1. SEC Release No. 34-105199; File No. SR-Nasdaq-2025-109; 91 FR 20222
   (April 15, 2026). Nasdaq 23/5 approval: Day/Night sessions, 20:00-21:00
   pause, Business Day definition, limit-only night session.
   <https://www.govinfo.gov/content/pkg/FR-2026-04-15/html/2026-07259.htm>
   (also <https://www.sec.gov/files/rules/sro/nasdaq/2026/34-105199.pdf>)
2. SEC Release No. 34-105532; File No. SR-NYSEARCA-2026-53; 91 FR 31509
   (May 27, 2026). NYSE Arca overnight session: 21:00-04:00, continuous open,
   price protection, IOC-only overnight.
   <https://www.govinfo.gov/content/pkg/FR-2026-05-27/html/2026-10450.htm>
3. Sullivan & Cromwell LLP, "Preparing for Nasdaq and NYSE Arca's 23/5
   Trading", November 6, 2026. Launch date, trade-date convention, official
   closing price, halt framework, 20% overnight bands.
   <https://www.sullcrom.com/insights/memo/2026/November/Preparing-Issuers-23-5-Trading>
4. WilmerHale, "23x5 Trading Comes to US Exchanges: What Firms Should Know
   Before Launch", September 29, 2026. Exchange approvals, SIP/NSCC/CAT dates,
   overnight volume share and growth, limit-only, circuit breakers.
   <https://www.wilmerhale.com/en/insights/client-alerts/20260929-23x5-trading-comes-to-us-exchanges-what-firms-should-know-before-launch>
5. NYSE Research, Steven W. Poser, "Night moves: What trades and when in the
   overnight market", June 11, 2025. Overnight volume/spread/liquidity
   statistics, ETP concentration, prior-day reporting.
   <https://www.nyse.com/data-insights/night-moves-what-trades-and-when-in--the-overnight-market>
6. Alpaca, "24/5 Trading", documentation updated 2026-11-24. 20:00-04:00
   BOATS session, limit-only, DAY/GTC, `extended_hours`, queueing rule, halts,
   trade date, buying power, overnight feeds.
   <https://docs.alpaca.markets/us/docs/245-trading-for-trading-api>
7. Yahoo Finance chart API, `QQQ`/`TQQQ`/`QLD`/`BIL`, `interval=1d` and
   `interval=5m&includePrePost=true`, retrieved 2026-12-01. Daily bars and the
   60-day intraday proxy.
   <https://query1.finance.yahoo.com/v8/finance/chart/QQQ>
8. Corwin, S. A., and Schultz, P. (2012), "A Simple Way to Estimate Bid-Ask
   Spreads from Daily High and Low Prices", *Journal of Finance* 67(2),
   719-760. The high-low spread estimator used as a sanity check.
   <https://doi.org/10.1111/j.1540-6261.2012.01729.x>
9. Roll, R. (1984), "A Simple Implicit Measure of the Effective Bid-Ask Spread
   in an Efficient Market", *Journal of Finance* 39(4), 1127-1139. The 5m
   serial-covariance spread proxy used in the microstructure table.
   <https://doi.org/10.1111/j.1540-6261.1984.tb03897.x>
10. Lou, T. C. G., Polk, C., and Skouras, S. (2019), "A tug of war: Overnight
    versus intraday expected returns", *Journal of Financial Economics*.
    Background on the positive overnight / weak intraday return pattern.
    <https://doi.org/10.1016/j.jfineco.2019.03.011>
11. Cliff, M. T., and Cooper, M. J. (2008), "Return Differences between Trading
    and Non-Trading Hours: Like Night and Day", SSRN Working Paper 1004081.
    Early evidence that the close-to-open window has a different return.
    <https://doi.org/10.2139/ssrn.1004081>
12. `docs/strategy_v10_scorecard.md` and `trading/services/strategy_v10.py` for
    the locked V10.1 rules and the 124-event replay definition; read-only
    `trading/services/overnight_policy.py` and `overnight_execution.py` for the
    mode enum, tolerance, spread caps, 20:00-20:30 window and 20:30 deadline.
11. Lou, T. C. G., Polk, C., and Skouras, S. (2019), "A tug of war: Overnight
    versus intraday expected returns," *Journal of Financial Economics* 134(1),
    192-213. The positive overnight / weak intraday return pattern that
    motivates the close-to-open measurement.
    <https://doi.org/10.1016/j.jfineco.2019.03.011>
12. Eaton, G. W., Shkilko, A., and Werner, I. M. (2025), "Nocturnal Trading,"
    SSRN Working Paper 5181159. The study behind NYSE Research's 28-vs-20 bps
    overnight/core spread comparison.
    <https://doi.org/10.2139/ssrn.5181159>

All URLs were retrieved on 2026-12-01. This is a research note; it does not
override the locked strategy, the scorecard, or the operator's risk policy.
