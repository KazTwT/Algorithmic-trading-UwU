# Strategy V16 — volatility risk premium on free daily data

**Status:** research only. **Not live, not paper-eligible, no orders placed.**
This track does not touch V10.1, the execution path, broker integration, live
settings or the locked V10.1 invariants. V10.1 remains the only live strategy.

**Bottom line:** the volatility risk premium is real but it is not a 40% CAGR
source in this data set. The exact builder proposal (contango + SVXY above its
200-session SMA, vol-targeted at 12.5%) earns **1.11% OOS CAGR with 21.60%
MaxDD**. The best honest construction the gatekeeper could build, after testing
the full weight frontier, earns **24.26% OOS CAGR with 24.95% MaxDD** and a
positive MC 5th-percentile CAGR. It still misses the 40% CAGR bar by **15.74
percentage points**. The closest 30%-DD row reaches 27.21%, and the highest
CAGR row reaches 29.91% at 36.50% MaxDD; neither is admissible.

---

## 1. Builder proposal

### 1.1 Data, exactly

Only real repository/Yahoo prices are used. No synthetic series, no back-filled
tickers, no reconstructed index returns.

| Input | Source | Use |
|---|---|---|
| `SVXY`, `VIXY`, `UVXY`, `VXX`, `SPY`, `QQQ`, `TLT`, `HYG`, `LQD`, `GLD` | `data/yahoo_vol/*.csv` | short-vol sleeve, hedge, carry proxies, regime |
| 17 ETFs (`SPY QQQ IWM EFA TLT GLD XLE XLF XLK XLV XLI XLP XLU XLB XLRE XLY XLC`) | `data/yahoo/*.csv` | 185-session / 8-name trend book |
| `^VIX`, `^VIX3M` | Yahoo chart API, fetched 2026-12-06 with shell `curl` | term-structure signal |
| `TQQQ`, `QLD`, `BIL` | Yahoo chart API, fetched 2026-12-06 | V10.1 reference reproduction only |

`load_yahoo_csv` is used for every OHLCV file. It repairs the repository's
swapped trailing `volume,adjclose` labels, applies `adjclose/close` to the whole
bar, and keeps the adjusted close. The VIX and VIX3M closes are index closes,
stored separately; they are not OHLC bars and are never back-filled.

The `^VIX`/`^VIX3M` snapshot ends **2026-09-21** while the ETP snapshot ends
2026-12-04. From 2026-09-22 onward the term-structure signal is unavailable, so
the short-vol sleeve is forced to cash. That is a live-data dependency, not a
return fill.

The `data/yahoo_vol` adjusted series contain extreme pre-split prices (UVXY
and VIXY in the hundreds of billions/ hundreds of thousands). Those are Yahoo's
split-adjusted prices for products that have had repeated reverse splits. All
P&L uses percentage returns, never raw price levels.

### 1.2 Short-vol carry sleeve

At each session `N` close:

```
contango(N) = ^VIX(N) < ^VIX3M(N)
trend(N)    = SVXY_close(N) > SMA200(SVXY)(N)
rv(N)       = annualised stdev(log returns of SVXY, last 20 sessions)

if contango(N) and trend(N):
    w_SVXY(N) = min(cap, target_vol / rv(N))
else:
    w_SVXY(N) = 0
```

The decision is formed at `N` close and executed at `N+1` open. The sleeve is
long-only, cash-only, no margin, no shorting. `target_vol` is a **portfolio
volatility contribution** (10%, 12.5% or 15%), so `w_SVXY` is roughly 0.15–0.25
for SVXY's 40–70% realised volatility. The `cap` is 0.50 for the specified
sleeve, so it cannot exceed half the book even if realised vol collapses.

### 1.3 Long-vol hedge

When the curve is inverted (`^VIX > ^VIX3M`), the short sleeve is already in
cash. A small VIXY hedge is allowed:

```
if not contango(N):
    w_VIXY(N) = min(0.10, hedge_vol / rv_VIXY(N))
```

The headline hedge test uses `hedge_vol = 3%` of portfolio volatility. A 6%
hedge is used only in the aggressive diagnostic sleeve. The hedge is sized
small on purpose: VIXY is a decaying product, not an investment.

### 1.4 Carry proxies

The carry-proxy hypotheses were tested separately, not mixed into the headline
book:

| Proxy | Rule | OOS CAGR | OOS Sharpe | OOS MaxDD |
|---|---|---:|---:|---:|
| HYG/LQD spread | hold HYG when `HYG/LQD` > its 200-session SMA and HYG > SMA200, else LQD | **-0.46%** | -0.01 | 34.54% |
| HYG only | hold HYG when HYG > SMA200, else cash | **4.67%** | 0.56 | 22.03% |
| TLT/GLD | hold the stronger of TLT/GLD over 126 sessions if its return is positive, else cash | **8.03%** | 0.54 | 30.63% |

`TIP` is not in the repository and is not in the allowed data list, so the
TLT/TIP real-rate proxy cannot be tested honestly here. TLT/GLD is the available
real-rate proxy. None of these carry sleeves is strong enough to rescue the
volatility sleeve, and the HYG/LQD spread is outright negative OOS.

### 1.5 Combination with the existing books

The study combines the volatility sleeve with the pre-existing **185-session /
8-ETF trend book** and **V10.1**. The trend book is the same rule documented in
`docs/strategy_v11_trend.md`: rank eligible ETFs by 185-session return, require
the return to be positive, hold the top 8, equal-weight across names actually
held, rebalance on the last session of each month, fill next open. V10.1 is the
existing locked engine and is reproduced with TQQQ/QLD/BIL real data through
2026-12-04. No V10.1 setting was changed.

The builder's a-priori allocation is:

```
25% V10.1 + 60% trend 185d/8 + 15% SV-12.5
```

This is a deliberately defensive blend. The gatekeeper then searched the full
0–100% weight frontier (1% steps, then 5% steps for the frontier table) to see
whether any admissible point reaches 40%. It does not.

### 1.6 Costs and execution

All sleeve simulations use the shared `trading.services.execution_costs.CostModel`:

- $0 commission;
- SEC/TAF on sales;
- 5–35 bps half-spread depending on ADV;
- square-root market impact, 10 bps coefficient;
- 5% of prior-session volume participation cap;
- $0.000001 price tick for split/dividend-adjusted quotes;
- no margin interest and no borrow: every sleeve is long-only and cash-only.

Signals use session `N` close; fills use session `N+1` open. The blend results
are fixed-weight daily rebalances of the sleeve return streams and are net of
each sleeve's own execution costs. They do **not** add a separate cross-sleeve
rebalance cost; at daily fixed weights that extra turnover is small but not
zero, so the blend numbers are slightly optimistic, not pessimistic.

---

## 2. Red-team attack

### 2.1 The exact 2018-02-05 failure date

The actual tape around the XIV termination:

| Session | ^VIX | ^VIX3M | SVXY open | SVXY close | SVXY close-to-close |
|---|---:|---:|---:|---:|---:|
| 2018-02-02 | 17.31 | 17.03 | 236.00 | **211.20** | -13.21% |
| 2018-02-05 | 37.32 | 28.13 | **200.00** | **143.64** | **-31.99%** |
| 2018-02-06 | 29.98 | 23.75 | **23.40** | **24.48** | **-82.96%** |

- From the 2018-02-02 close to the 2018-02-05 close, SVXY lost **31.99%**.
- From the 2018-02-02 close to the 2018-02-06 close, SVXY lost **88.41%**.
- From the 2018-02-02 close to the 2018-02-06 **open**, SVXY lost **88.92%**.

The specified rule was already in cash for the 2018-02-05 close-to-close crash:
on 2018-02-02 the VIX close (17.31) was above VIX3M (17.03), so the term signal
was inverted and the next fill (2018-02-05 open) sold SVXY at 200.00. The sleeve
therefore paid only the **-5.30% open gap**, not the -31.99% close or the -82.96%
second day. The SV-12.5 sleeve lost **-1.49%** on 2018-02-05 and **0.00%** on
2018-02-06; the aggressive 1.5x sleeve lost **-8.35%** and then 0.00%.

That is why the stress day is dangerous rather than fatal **only if the signal is
executed on time**. A one-session stale `^VIX3M` print, a weekly signal, a fund
halt, or a broker outage would have kept the sleeve long. In that failure the
two-session SVXY loss is **-88.41%**. The best 25%-DD blend holds a 19% SV-high
sleeve at 1.5x SVXY, i.e. **28.5% effective SVXY exposure**. An -88.41% move on
that exposure costs the book **-25.2% in two sessions**, which consumes the
entire 25% drawdown budget before any other sleeve moves. The specified 15%
SV-12.5 sleeve has only about 4.4% effective SVXY exposure, so the same stale
signal costs about -3.9%; the safety is bought with a very low return, not with a
robust crash hedge.

**Name the date:** 2018-02-05 after the close (the XIV termination), with the
second gap realised at the 2018-02-06 open. The rule's edge on that date depends
on the term-structure inversion being visible and executable at the 2018-02-05
open.

### 2.2 Contango decay and product decay

Long-vol products are not hedges you can hold; they are decay engines:

| Product | OOS 2019-2026 CAGR | OOS MaxDD | Comment |
|---|---:|---:|---|
| SVXY buy & hold | 12.40% | 62.19% | short-vol, still has two catastrophic gaps |
| VIXY buy & hold | -47.08% | 99.64% | long-vol decay |
| UVXY buy & hold | -68.75% | 99.99% | leveraged long-vol decay |
| VXX buy & hold | -46.60% | 99.62% | long-vol decay |

The long-vol-only hedge strategy (VIXY only when the curve is inverted,
vol-targeted at 5%) earns **0.04% OOS CAGR with 5.69% MaxDD**. It is a
loss-minimiser, not a return source. The hedge is also reactive: it enters after
the curve inverts, which is usually after the spike has begun. On 2018-02-05 it
did buy VIXY at the open and captured part of the +34.2% VIXY day, but over the
full OOS it gives the return back through decay.

Short-vol carries the opposite decay: SVXY harvested +12.4% OOS CAGR but with a
62.2% drawdown. After February 2018 SVXY's objective changed from -1x to -0.5x
short VIX futures, so the post-2018 product is not the pre-2018 product. A
backtest that treats the whole SVXY series as one constant carry vehicle is
already optimistic.

### 2.3 ETN closure, fund survival and reverse splits

The data set contains only funds that still exist today: SVXY, VIXY, UVXY and
VXX. XIV, the Credit Suisse ETN that terminated on 2018-02-05, is absent. TVIX
and other terminated vol products are absent. That is **survivorship bias in the
fund list**: the backtest cannot lose money in a fund that no longer exists.

Survivors also carry corporate-action risk. VXX, UVXY, VIXY and SVXY have had
multiple reverse splits; Yahoo's adjusted prices before those splits are
enormous (UVXY's first adjusted close is about 5.1e11). The loader handles the
splits, but the path is not a constant product. An ETN can also be redeemed or
accelerated; SVXY itself survived February 2018 only because ProShares changed
the fund's objective. A live allocation must price sponsor/closure risk, which a
daily backtest cannot.

### 2.4 Look-ahead and term-structure proxy risk

`^VIX` and `^VIX3M` are index closes, not the prices of a tradable VIX futures
position. The ETPs track short-term VIX futures with their own roll schedule,
fees and tracking error. Using the constant-maturity VIX3M index as the
"contango" signal is a proxy, not an executable arbitrage.

The same-close signal is point-in-time only if both VIX closes are known before
the next open. A one-session lag is enough to turn the 2018-02-05 result from
-5.3% (open gap) into -88.9% (held to the next open). On 2018-02-02 the
inversion was tiny — VIX 17.31 vs VIX3M 17.03, only 1.6% — so a different
settlement print, a rounding convention or a 1-day stale feed can flip the
signal. There is no hysteresis in the specified rule, so it also whipsaws around
the zero line.

The OOS blend weights were selected on the OOS window, so the headline 24.26%
is selection-optimistic. The gatekeeper therefore also selected weights on
2011-2018 only and ran them forward:

| IS-selected weights | IS CAGR / DD | OOS CAGR / DD |
|---|---:|---:|
| 36% V10 / 48% trend / 16% SV-high+hedge | 22.46% / 24.93% | **24.86% / 26.17%** |
| 32% V10 / 50% trend / 18% SV-high+hedge | 22.30% / 24.89% | **24.51% / 25.31%** |
| 42% V10 / 56% trend / 2% SV-12.5 | 18.13% / 24.53% | **23.37% / 28.62%** |

The IS-selected rows land in the same 24–25% OOS CAGR range, with DD at or just
above 25%. The 15+ percentage-point gap to 40% is structural, not a tuning
artifact. If anything, the OOS-optimal row is slightly flattering.

### 2.5 Costs, liquidity and the SMA200 filter

Execution costs are real for the aggressive sleeve because vol-targeting
rebalances often. Full-period 2011-2026 costs on $250,000 initial capital:

| Sleeve | Total cost | Final equity (full run) |
|---|---:|---:|
| SV-10 | $8,294 | $329,635 |
| SV-12.5 | $9,739 | $357,612 |
| SV-15 | $10,900 | $383,714 |
| SV-12.5 + 3% VIXY hedge | $10,779 | $362,611 |
| SV-noSMA 35% | $39,514 | $1,505,536 |
| SV-noSMA 100%/1.5x | $408,604 | $8,705,337 |
| Trend 185d/8 | $35,232 | $1,938,975 |

The 5–35 bps half-spread assumption is optimistic for VIXY/UVXY in a crisis,
when spreads widen and the 5% volume cap can bind. The aggressive SV-high sleeve
turns over enormous notional; a real implementation would face wider spreads and
capacity limits.

The SMA200 filter is a poor fit for a mean-reverting, decaying asset. At a 35%
vol target it cuts OOS CAGR from **9.55%** to **1.11%** while leaving MaxDD at
21–24%; it removes upside without removing the crash tail. The 2018 exit came
from the term-structure inversion, not from the SMA200 break, which happened
after the loss.

### 2.6 Data-window and signal-availability attack

The term signal is missing after 2026-09-21 because the Yahoo `^VIX`/`^VIX3M`
snapshot ends there. The SV sleeve is forced to cash for the last ~2.5 months of
the OOS window. That is honest but it means the short-vol OOS number is not a
full-sample claim. Any live implementation needs a second source for VIX term
structure and a defined fallback when the source is stale; the fallback should
be cash, not a guess.

---

## 3. Gatekeeper verdict

### 3.1 Gate

The gate is applied on the honest OOS window **2019-01-01 → 2026-12-04**:

1. CAGR >= **40.00%**
2. MaxDD <= **25.00%**
3. Monte Carlo 5th-percentile CAGR > **0%**
4. P(touch 50% DD) < **10%**

Monte Carlo is a moving-block bootstrap of the OOS daily returns: block length
20 sessions, 10,000 paths, deterministic seed **20180205**. `P(50% DD)` is the
fraction of paths whose running drawdown touches 50%.

### 3.2 Results table (OOS unless stated)

| # | Construction | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS day | MC 5th-pct CAGR | P(50% DD) | 2018-02-05 | 2018-02-05/06 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | V10.1 alone | 29.31% | 0.82 | 39.59% | -15.27% (2020-09-03) | 2.25% | 71.42% | n/a | n/a |
| 2 | Trend 185d / 8 ETF | 16.81% | 1.04 | 22.96% | -7.94% (2020-03-16) | 7.20% | 0.14% | n/a | n/a |
| 3 | **SV-10** contango+SMA200, 10% vol | 0.77% | 0.13 | 18.80% | -6.44% (2021-11-26) | -4.84% | 1.43% | -1.19% | -1.19% |
| 4 | **SV-12.5** contango+SMA200, 12.5% vol | 1.11% | 0.16 | 21.60% | -7.25% (2024-08-05) | -5.38% | 3.40% | -1.49% | -1.49% |
| 5 | **SV-15** contango+SMA200, 15% vol | 1.28% | 0.17 | 23.81% | -8.75% (2024-08-05) | -5.99% | 6.04% | -1.79% | -1.79% |
| 6 | **SV-12.5 + 3% VIXY hedge** | 1.07% | 0.15 | 22.00% | -7.28% (2024-08-05) | -5.52% | 3.78% | -0.14% | +0.59% |
| 7 | **SV-noSMA, 35% vol, 0.5 cap** | 9.55% | 0.65 | 23.52% | -9.64% (2024-08-05) | 0.33% | 1.58% | -2.33% | -2.33% |
| 8 | **SV-noSMA, 100% vol, 1.5 cap** | 22.68% | 0.69 | 59.84% | -33.37% (2024-08-05) | -5.93% | 84.21% | -8.35% | -8.35% |
| 9 | **SV-noSMA high + 6% VIXY hedge** | 22.58% | 0.68 | 60.10% | -33.41% (2024-08-05) | -6.17% | 84.15% | -5.81% | -4.23% |
| 10 | Long-vol only (VIXY, inverted, 5% vol) | 0.04% | 0.03 | 5.69% | -0.95% (2024-08-06) | -1.23% | 0.00% | n/a | n/a |
| 11 | **PROPOSAL 25/60/15** V10/Trend/SV-12.5 | 18.81% | 0.99 | 24.11% | -7.14% (2020-03-16) | 7.22% | 1.09% | -5.69% | -2.55% |
| 12 | **BEST <=25% DD** 29/52/19 V10/Trend/SV-high+hedge | **24.26%** | **0.99** | **24.95%** | **-11.02% (2020-06-11)** | **8.86%** | **5.00%** | **-6.69%** | **-3.17%** |
| 13 | Best <=30% DD: 55/30/15 V10/Trend/SV-high+hedge | 27.21% | 0.93 | 29.34% | -12.96% (2020-06-11) | 7.70% | 21.77% | -8.50% | -3.76% |
| 14 | Max CAGR: 80/0/20 V10/SV-high | 29.91% | 0.86 | 36.50% | -16.58% (2020-06-11) | 4.36% | 57.94% | -10.88% | -5.40% |

The `2018-02-05` column is the sleeve's actual return on that date under the
specified next-open execution. The `2018-02-05/06` column is the two-session
cumulative return. For the SV rows, the strategy was already out of SVXY for the
2018-02-05 close and only paid the open gap; the hypothetical stale-signal
-88.41% is discussed in §2.1.

For completeness, the in-sample window (2011-01-04 → 2018-12-31) confirms the
same ordering:

| Construction | IS CAGR | IS Sharpe | IS MaxDD |
|---|---:|---:|---:|
| V10.1 | 28.02% | 0.83 | 47.74% |
| Trend 185d/8 | 9.89% | 0.78 | 17.69% |
| SV-12.5 | 3.45% | 0.36 | 20.61% |
| SV-noSMA 35% | 14.43% | 0.72 | 29.23% |
| Proposal 25/60/15 | 14.26% | 0.84 | 19.23% |
| Best <=25% DD | 22.21% | 0.90 | 25.02% |
| Best <=30% DD | 25.81% | 0.90 | 30.80% |
| Max CAGR 80/0/20 | 31.08% | 0.89 | 41.82% |

### 3.3 Verdict

| Row | CAGR gate 40% | DD gate 25% | MC 5th > 0 | P(50% DD) < 10% | Accepted? |
|---|---|---|---|---|---|
| Builder proposal 25/60/15 | **NO: 18.81%** | yes: 24.11% | yes: 7.22% | yes: 1.09% | **NO** |
| Best <=25% DD 29/52/19 | **NO: 24.26%** | yes: 24.95% | yes: 8.86% | yes: 5.00% | **NO** |
| Best <=30% DD 55/30/15 | **NO: 27.21%** | **NO: 29.34%** | yes: 7.70% | **NO: 21.77%** | **NO** |
| Max CAGR 80/0/20 | **NO: 29.91%** | **NO: 36.50%** | yes: 4.36% | **NO: 57.94%** | **NO** |
| V10.1 alone | **NO: 29.31%** | **NO: 39.59%** | yes: 2.25% | **NO: 71.42%** | **NO** |

**The gate is closed.** The best honest construction is **24.26% CAGR / 24.95%
MaxDD**; it misses the 40% CAGR bar by **15.74 percentage points**. Its MC 5th
percentile is +8.86% and P(50% DD) is 5.00%, so it is a legitimate low-drawdown
book — just not a 40% book. The exact builder proposal is 18.81% / 24.11%, a
21.19-point CAGR shortfall.

Do not restate "impossible"; the mechanism was tested and the gap is measured.
The short-vol carry sleeve either earns almost nothing (when risk is controlled
by vol targeting and the SMA200 filter) or has a 60% drawdown (when sized to
matter). The blend cannot convert that into 40% at 25% DD because the only
near-40% return engine, V10.1, already runs a 39.6% drawdown on its own.

### 3.4 Next mechanism to try

The next test should not be another weight tweak on the same decaying ETPs. It
should attack the two things that cap this construction:

1. **A pre-emptive tail hedge with a real option price.** Buy a small VIX call
   spread or UVXY position *before* the inversion (when the VIX/VIX3M slope is
   near zero or falling), not after it. This requires option/futures data that is
   not in this repository, so it cannot be honestly backtested with the current
   free data. The 2018-02-05 tape says the hedge must be on before the signal
   flips, because the -88.9% move is an overnight gap.
2. **Harvest the roll directly in VIX futures, not through an ETN.** A systematic
   short front-month / long second-month VIX futures carry book avoids the
   -0.5x SVXY cap, the ETN closure risk and the daily-reset decay. This needs
   continuous VIX futures data; the repo only has ETP proxies. With that data,
   the test is: does a vol-targeted front/second-month roll book produce >20%
   CAGR at <25% DD before adding V10.1? If not, stop.
3. **If the 40% target is non-negotiable, the next return source must be a
   leveraged cross-asset carry/trend overlay, with an explicit 25%-DD budget and
   a hard crash overlay.** The current V10.1 + trend + vol blend is already the
   best honest combination of the three; adding more weight to V10.1 buys CAGR
   only by taking DD through the 25% limit (27.21% CAGR at 29.34% DD; 29.91% at
   36.50% DD).

---

## 4. Reproducibility notes

- IS: 2011-01-04 → 2018-12-31. OOS: 2019-01-01 → 2026-12-04. The OOS window was
  also used for the final weight search; §2.4 and §3.2 give the IS-only control.
- Signals at session `N` close, fills at `N+1` open. No same-day fill, no look-ahead.
- Vol target uses a 20-session realised volatility; the sleeve cap is 0.50
  (specified and best-25 rows) or 1.50 (aggressive diagnostic rows).
- Trend book uses 185 sessions, top 8, equal weight across names actually held,
  month-end rebalance, next-open fill.
- V10.1 is reproduced with `trading.services.v10_simulator` and the real
  TQQQ/QLD/BIL/QQQ bars. No V10.1 setting or test was modified.
- Monte Carlo: moving-block bootstrap, block length 20, 10,000 paths, seed
  20180205. It resamples the OOS daily returns, so it measures path risk
  conditional on the historical OOS distribution, not a new fundamental model.
- `^VIX` and `^VIX3M` were fetched with shell `curl` from the Yahoo chart API on
  2026-12-06; their last common close is 2026-09-21. `TQQQ`, `QLD` and `BIL`
  were fetched the same way for the V10.1 reference only.
- No credentials, orders, V10.1 settings, execution code, or tests were touched.
- Deterministic seeds only. No commit was made by this research run; the
  controller commits.
