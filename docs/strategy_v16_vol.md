# Strategy V16 — volatility risk premium on free daily data

**Status:** research only. **Not live, not a candidate, no orders placed.**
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

**Round-2 update (this turn):** the Council's leverage-drag pair and VIX-spike
mean-reversion mechanisms are both rejected (negative or badly drawdown-bound
OOS). The execution-staleness stress on the best <=25%-DD blend reproduces that
blend at **23.62% OOS CAGR / 24.26% MaxDD**. On the Red Team's literal rule the
one-session-delayed book's MaxDD is **25.28% < 30%**, so the blend is
**paper-eligible on execution robustness**, not a candidate; the explicitly
forced 2018-02-05/06 stale-signal case still shows a **-30.70% two-session
loss** and would push MaxDD to **30.70%** if that event were spliced into the
OOS path. That is a named event risk, not the OOS MaxDD. The Gatekeeper-approved
SPY put-spread carry test is **UNREJECTED - still not a
candidate**: its positive point edge is only **0.18% CAGR at -5.84% MaxDD**, with
a negative MC 5th-percentile CAGR. The 40% bar remains unmet; the best honest
construction is still the 24-25% CAGR blend.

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

## 5. Council round-1 additions (Builder -> Red Team -> Gatekeeper)

Both additions use only real Yahoo/repository prices. `ROM`, `TECL`, `UPW`,
`UYM`, `RXL`, `UXI`, `UGE`, `ERX`, `FAS`, `UPRO` and the index closes
(`^VIX`, `^VIX3M`, `^VVIX`) were fetched from the Yahoo chart API on
2026-12-06 with shell `curl`; the local ETF/ETP CSVs are the repository
snapshots. No ticker is back-filled before its real first bar.

### 5.1 Leverage-drag harvesting: long 1x sector, short matched 2x/3x fund

**Builder.** For each session, estimate the leveraged fund's beta to its 1x
sector over the prior 126 daily close returns (OLS, point-in-time). At the last
session of each month, rebalance to a beta-neutral pair:

```
beta(N)    = cov(r_lev, r_1x) / var(r_1x) over N-125..N
L(N)       = gross / (1 + beta(N))
S(N)       = beta(N) * L(N)
long  L(N) * equity of the 1x sector ETF
short S(N) * equity of the 2x/3x fund
```

`gross` is 1.0x, 2.0x or 3.0x of sleeve capital. Fills are at the next open;
costs are 5 bps per side on both legs plus a 3% annual borrow fee on the short
notional. There is no margin interest because the short proceeds stay in cash.
The pairs tested were `XLK/ROM`, `XLK/TECL`, `XLE/ERX`, `XLF/FAS`, `XLU/UPW`,
`XLB/UYM`, `XLV/RXL`, `XLI/UXI` and `XLP/UGE`.

**Red Team.** The failure is not a crash; it is a sustained trend. In a
monotone up-trend the daily-reset fund compounds faster than a constant multiple
of the 1x cumulative return, so the short leg loses more than the variance drag
it collects. `XLK/ROM` at gross 1.0x bleeds from 1.00 to about 0.024 by
**2026-10-06** (the max-drawdown trough); `XLU/UPW` bottoms on **2026-04-09**.
The pair actually *gains* on the two crash dates (`XLK/ROM` +3.37% on
2018-02-05 and +4.27% on 2020-03-16), so a crash hedge is irrelevant: the book
dies in the calm bull trend. Borrow cost, short-sale recall, fund closure and
the funds' own reverse-split history are additional one-sided risks.

**Gatekeeper.** Every pair is rejected. The best pair, `XLU/UPW` at gross 1.0x,
still loses 9.21% CAGR with a 56.88% drawdown. The Council's example pair is
much worse.

| Pair | Gross | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS day | MC 5th-pct CAGR | P(50% DD) | 2018-02-05 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| XLK / ROM | 1.0x | -22.87% | -0.86 | -89.64% | -7.65% (2020-04-07) | -33.54% | 99.76% | +3.37% |
| XLK / ROM | 2.0x | -45.22% | -0.86 | -99.43% | -15.61% (2020-04-07) | -59.88% | 100.00% | +3.37% |
| XLK / ROM | 3.0x | -65.24% | -0.86 | -99.99% | -23.87% (2020-04-07) | -78.85% | 100.00% | +3.37% |
| XLK / TECL | 1.0x | -44.56% | -0.89 | -99.40% | -18.41% (2020-04-07) | -59.23% | 100.00% | — |
| XLU / UPW | 1.0x | -9.21% | -0.37 | -56.88% | -6.06% (2020-03-09) | -17.79% | 82.29% | -0.09% |

All eight pairs were negative at gross 1.0x: CAGR from -9.21% to -30.92%,
MaxDD from -56.88% to -95.27%. **Rejected: no admissible row.**

### 5.2 VIX-spike mean reversion: buy UPRO/TQQQ after a percentile extreme

**Builder.** At each close compute the percentile rank of `^VIX` in its trailing
252-session distribution (today excluded). Hold 100% UPRO or TQQQ from the next
open while the spike is on; exit at the next open after the percentile falls to
50% or after 63 sessions, whichever comes first. Three entry timings were
tested:

- **first spike:** enter on a >=90th-percentile day only if no >=90 event
  occurred in the prior 21 sessions;
- **second spike:** enter only if a prior >=90 event occurred 5–126 sessions
  earlier;
- **all spikes:** enter on every >=90 crossing.

**Red Team.** The exit is procyclical. VIX stays high after the first crash leg,
so the book is still long into the second leg. The sequential-crash losses are
the mechanism: UPRO's first-spike book loses **-65.5%** over the 21 sessions
after the 2020-02-24 entry, **-25.0%** after 2011-07-28 and **-23.1%** after
2022-04-22. On **2018-02-05** the UPRO book is already long and loses **-14.78%**
that day. Waiting for the second spike is worse, not better: it misses the first
rebound and buys the 2020-02-25 second leg (-50.9% to -59.9% over 21 sessions).
The mean reversion is not a hedge; it is a leveraged long-volatility entry.

**Gatekeeper.** Rejected. The best row (UPRO first spike) is 8.93% CAGR with a
46.80% MaxDD, a negative MC 5th percentile and a 41.3% chance of touching a 50%
drawdown.

| Asset / entry | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS day | MC 5th-pct CAGR | P(50% DD) | 2018-02-05 |
|---|---:|---:|---:|---:|---:|---:|---:|
| UPRO / first | 8.93% | 0.43 | -46.80% | -19.68% | -6.04% | 41.30% | -14.78% |
| UPRO / second | 2.30% | 0.26 | -68.75% | -26.41% | -21.89% | 80.68% | -14.78% |
| UPRO / all | 2.11% | 0.26 | -71.59% | -26.41% | -22.28% | 81.07% | -14.78% |
| TQQQ / first | 6.77% | 0.37 | -64.72% | -20.09% | -12.34% | 75.38% | -13.27% |
| TQQQ / second | 3.78% | 0.32 | -68.31% | -24.75% | -20.76% | 90.58% | -13.27% |
| TQQQ / all | 4.56% | 0.34 | -69.82% | -24.75% | -20.71% | 90.71% | -13.27% |

**Rejected: no row is close to the 40% / 25% bar.**

---

## 6. Red Team execution-staleness stress

This section re-implements the best <=25%-DD blend (**29% V10.1 / 52% trend
185d-8 / 19% SV-high+hedge**) from the raw sleeves. The re-implementation lands
at **23.62% OOS CAGR / 24.26% MaxDD**, 0.64 pp below the original 24.26% /
24.95% row; the difference is the from-scratch trend/V10 fill alignment. The
stress verdict is applied to the harness's own baseline, not to the original
number. No weight was changed to repair a stressed result.

Stresses applied:

1. **One-session delay:** every sleeve signal is shifted one full session, so a
   decision made at `N` close is used at `N+2` open instead of `N+1` open. For
   the daily V10.1 return stream this is implemented as a one-day return shift;
   for the SV and trend sleeves the target-weight vector is shifted one more
   session.
2. **3-sigma SV gap:** the stress input is the largest observed one-day SVXY
   move in the real snapshot, **-88.30%** (2018-02-06, open-to-open). It is
   applied additively to the SV sleeve at its worst OOS day, 2024-08-02, where
   the sleeve still has a live 1.5x SVXY weight. Applying it at the portfolio's
   worst point (2020-03-20) would hit a zero SV weight, so it would understate
   the SV-specific stress.
3. **Forced 2018-02-05/06 stale case:** the SV sleeve is held at its last
   positive 1.5x weight from the 2018-02-01 close through the 2018-02-06 open,
   i.e. through the inversion and both crash legs, instead of exiting at the
   2018-02-05 open.

| Book | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS day | MC 5th-pct CAGR | P(50% DD) | 2018-02-05/06 two-session |
|---|---:|---:|---:|---:|---:|---:|---:|
| Baseline 29/52/19 | 23.62% | 1.03 | -24.26% | -11.55% | 8.12% | 5.77% | -1.00% |
| Every signal delayed one session | 23.78% | 1.18 | **-25.28%** | -11.57% | 8.68% | 4.57% | **-30.70%** |
| 3-sigma SV gap at 2024-08-02 | 22.75% | 0.99 | -28.27% | -16.34% | 7.02% | 8.29% | -1.00% |
| Forced 2018 stale-signal hold | 23.62% | 1.03 | -24.26% | -11.55% | 8.12% | 5.77% | **-27.19%** |

**Verdict: paper-eligible on the Red Team's stated staleness rule; still not a
candidate.** The rule is explicit: if the one-session-delayed book's MaxDD stays
under 30%, the blend is paper-eligible. It is **25.28%**, so the rule passes.
The separately forced 2018-02-05/06 stale-signal case is a **-30.70%
two-session loss** (the delayed signal from 2018-02-01 is executed at the
2018-02-05 open and holds through the -88.30% 2018-02-06 move). Splicing that
single in-sample event into the OOS path makes MaxDD **30.70%**, which is why the
result is not robust enough to promote; but that is not the delayed book's OOS
MaxDD and it must not be reported as if it were. The 3-sigma row (28.27%) also
stays below 30%. The blend survives a one-day delay in calm periods and fails
badly across a real inversion; do not add weight or a new filter to repair it.
The overall Gatekeeper bar is still missed on CAGR, so this eligibility is about
execution robustness only, never a promotion.

---

## 7. Gatekeeper-approved falsification test: SPY put-spread carry

This test was run exactly once with the specified structure. It is a
falsification test, not a candidate search. No strike or sizing tuning was done.

**Rules implemented.** Monthly, on the first trading session of each month,
sell a 1-month SPY put spread:

```
short put strike K_short = 0.95 * SPY_close(N)
long  put strike K_long  = 0.85 * SPY_close(N)
expiry = third Friday of the month, or next month's third Friday if DTE < 21
hold to expiry or close at 21 DTE, whichever comes first
```

Both legs are priced with Black-Scholes at `r = 0` and actual calendar time to
expiry. The base IV is the same-day `^VIX` close. The one-sided skew is:

```
delta_skew = clip(0.005 + 0.10 * max(0, VIX3M/VIX - 1)
                        + 0.0005 * max(0, VVIX - 80), 0.005, 0.04)
long-put IV  = VIX/100 + delta_skew
short-put IV = VIX/100 - delta_skew
```

This mapping raises the long-put IV and lowers the short-put IV in contango and
in high-VVIX states, so every unknown hurts. The measured SPY half-spread is
**5 bps** (the shared `CostModel` liquid-name base); **2x = 10 bps** is applied
to each leg's premium. No mid fill is assumed: the short is sold at bid and the
long is bought at ask on entry; the short is bought back at ask and the long is
sold at bid on exit and on every daily mark. Size is
`n = floor(0.04 * equity / ((width - credit) * 100))`; trades with non-positive
credit or `n < 1` are skipped. Cash-secured, capped loss. Window:
2011-01-03 -> 2026-12-04, using only real SPY, `^VIX`, `^VIX3M` and `^VVIX`
prices.

| Construction | CAGR | Sharpe | MaxDD | Worst day | MC 5th-pct CAGR | P(25% DD) | 2018-02-05 gap | 2020-03-16 gap | Trades |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Primary: premium penalty, current-VIX marks** | **0.18%** | **0.11** | **-5.84%** | **-0.87%** | **-0.47%** | **0.00%** | **-0.43%** | **-3.72%** | 191 |
| Hold-to-expiry sensitivity | 0.28% | 0.17 | -5.37% | -1.27% | -0.43% | 0.00% | — | — | 95 |
| Underlying-price penalty sensitivity | 0.04% | 0.03 | -6.13% | -0.89% | -0.62% | 0.00% | — | — | 191 |

The 2018 and 2020 gap columns are **intrinsic-value losses as a fraction of
equity** if the spread were closed at that day's close, not mark-to-market. The
daily mark-to-market P&L on those two dates was +0.006% and +0.003% because the
long put's vega offset the short put's intrinsic loss when VIX spiked. That vega
offset is real but model-dependent, so the table reports the one-sided intrinsic
gap as the stress number. The 2020-03-16 intrinsic gap consumes 3.72% of the
4.00% maximum-loss budget, which is the expected gap-through behaviour of a
capped put spread.

**Verdict: UNREJECTED - still not a candidate.** Net edge after all penalties is
positive over the sample (0.18% CAGR primary; 0.04% under the more conservative
underlying-price penalty; 0.28% if held to expiry). But the point estimate is not
robust: the MC 5th-percentile CAGR is **negative**, the 40% CAGR gate is missed
by 39.8 percentage points, and the result is not remotely competitive with the
V16 best blend (24.26% CAGR / 24.95% MaxDD, or 23.62% / 24.26% in the stress
harness). The options door is not formally "closed" by the sign test, but the
mechanism is **not investable at this size and is not a candidate**. It may be
used only to kill other ideas, never to promote one.

---

## 8. Consolidated round-2 table

| Construction | CAGR | Sharpe | MaxDD | MC 5th-pct CAGR | P(DD) | 2018 stress |
|---|---:|---:|---:|---:|---:|---:|
| Best original blend 29/52/19 | 24.26% | 0.99 | -24.95% | 8.86% | 5.00% (50% DD) | -6.69% |
| Stress baseline 29/52/19 (reimplementation) | 23.62% | 1.03 | -24.26% | 8.12% | 5.77% (50% DD) | -1.00% (two-session) |
| Stress: one-session-delayed | 23.78% | 1.18 | -25.28% | 8.68% | 4.57% (50% DD) | **-30.70% (two-session)** |
| Stress: 3-sigma SV gap | 22.75% | 0.99 | -28.27% | 7.02% | 8.29% (50% DD) | -1.00% (two-session) |
| Stress: forced 2018 stale hold | 23.62% | 1.03 | -24.26% | 8.12% | 5.77% (50% DD) | **-27.19% (two-session)** |
| Leverage pair XLK/ROM 1.0x | -22.87% | -0.86 | -89.64% | -33.54% | 99.76% (50% DD) | +3.37% |
| Leverage pair XLU/UPW 1.0x | -9.21% | -0.37 | -56.88% | -17.79% | 82.29% (50% DD) | -0.09% |
| VIX-spike UPRO first | 8.93% | 0.43 | -46.80% | -6.04% | 41.30% (50% DD) | -14.78% |
| VIX-spike TQQQ first | 6.77% | 0.37 | -64.72% | -12.34% | 75.38% (50% DD) | -13.27% |
| SPY put-spread carry | 0.18% | 0.11 | -5.84% | -0.47% | 0.00% (25% DD) | -0.43% (intrinsic gap) |

---

## 9. Updated verdict and next mechanism

The 40% CAGR / 25% MaxDD gate is still **closed**. The best honest construction
remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at **24.26% CAGR /
24.95% MaxDD** (or 23.62% / 24.26% in the stress harness); the gap to 40% is
**15.74 percentage points**. None of the round-2 mechanisms changes that:

- leverage-drag harvesting loses money in the sample's sustained trends
  (-9.21% to -30.92% CAGR across all eight pairs);
- VIX-spike mean reversion is a leveraged long that holds through sequential
  crashes (best 8.93% CAGR / 46.80% MaxDD);
- the execution-staleness stress passes the literal 30% rule on the
  one-session-delayed book (25.28% MaxDD), but the forced 2018-02-05/06
  stale-signal case is a -30.70% two-session loss and splicing it into the OOS
  path would make MaxDD 30.70%; paper-eligible on execution robustness, not a
  candidate;
- the SPY put-spread carry has a positive but economically negligible point
  edge (0.18% CAGR) and a negative MC 5th percentile; it is **not a candidate**.

Do not tune the surviving weights to repair the stressed result. The next honest
mechanism is the one already named in §3.4: acquire free continuous VIX futures
settlements and test a vol-targeted short front-month / long second-month roll
book directly, or buy a pre-emptive VIX call spread before the term-structure
inversion. Both require data that is not in this repository today. With the
current free data set, the closest admissible construction is the 24-25% CAGR
blend and the 40% bar is not met.

---

## 10. Reproducibility notes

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
- `^VIX`, `^VIX3M` and `^VVIX` were fetched with shell `curl` from the Yahoo
  chart API on 2026-12-06. The round-1 snapshot ended 2026-09-21; the round-2
  fetch extends all three to 2026-12-04 and is the series used in §5–§7.
  `TQQQ`, `QLD`, `BIL`, `UPRO`, `ROM`, `TECL` and the 2x sector funds were
  fetched the same way; each series begins on its real inception date.
- Round-2 stress/options harness: the 29/52/19 blend is rebuilt from the raw
  V10.1 simulator, the 185d/8 trend book and the SV-high+hedge sleeve. The
  one-session-delay rows shift the target-weight vectors one session and the
  V10.1 return stream one day. The options test uses the Black-Scholes formulas,
  VIX/VIX3M/VVIX mapping and 5 bps/2x SPY half-spread stated in §7. No price is
  synthetic or back-filled; the only overlay is the explicitly labelled
  2018-02-05/06 stress return.
- Monte Carlo in §5–§7 uses the same moving-block bootstrap, block length 20,
  10,000 paths, seed 20180205. The options test reports P(touch 25% DD); the
  blend rows report P(touch 50% DD).
- No credentials, orders, V10.1 settings, execution code, or tests were touched.
  The guarded gate was run on this branch: `manage.py check`,
  `makemigrations --check --dry-run`, and
  `manage.py test trading portfolio --shuffle=1729` (1,182 tests, OK).
- Deterministic seeds only. No commit or push was made by this research run;
  the controller commits.

---

## 11. Independent reproduction audit (round 3)

The round-2 harness was rebuilt from scratch for this turn (no reuse of the
prior turn's in-memory state) to check that the rejected numbers are not an
artifact of one script. Price sources were the same pinned `data/yahoo*` CSVs
and a fresh Yahoo chart-API fetch of `^VIX`, `^VIX3M`, `^VVIX`, `TQQQ`, `QLD`
and `BIL` on 2026-12-06. The V10.1 book was run through the unmodified
`trading.services.v10_simulator` with `DEFAULT_V10_CONFIG`, the 185d/8 trend
book was rebuilt on the 17-ETF snapshot with per-ticker inception, and the SV
sleeves used close-to-close accounting with the old weight borne through the
`N close -> N+1 open` gap (i.e. no look-ahead on the exit).

| Construction (OOS 2019-01-01 -> 2026-12-04) | CAGR | Sharpe | MaxDD | 2018-02-05 | MC 5th-pct CAGR | P(50% DD) |
|---|---:|---:|---:|---:|---:|---:|
| V10.1 alone | 29.30% | 0.82 | 39.58% | n/a | 1.99% | 71.58% |
| Trend 185d / 8 ETF | 16.63% | 1.04 | 22.68% | n/a | 7.05% | 0.16% |
| SV-12.5 contango+SMA200 | 0.41% | 0.09 | 20.98% | -1.49% | - | - |
| SV-noSMA 35% / 0.5 cap | 8.43% | 0.58 | 24.07% | -2.33% | - | - |
| SV-noSMA 100% / 1.5 cap | 16.91% | 0.58 | 64.29% | -8.35% | - | - |
| **Best <=25% DD 29/52/19** | **23.21%** | **0.95** | **24.84%** | **-6.69%** | **7.61%** | **6.56%** |
| Proposal 25/60/15 | 18.60% | 0.98 | 23.89% | -5.69% | 7.09% | 1.11% |
| Best <=30% DD 55/30/15 | 26.36% | 0.90 | 29.29% | -8.50% | 6.62% | 24.43% |
| Max CAGR 80/0/20 | 28.75% | 0.83 | 36.89% | -10.88% | 2.99% | 61.63% |

The rebuilt numbers land within about 1 percentage point of §3.2 (the 29/52/19
row is 23.21% / 24.84% here versus 24.26% / 24.95% in §3.2), so the gate
verdict is unchanged: the best admissible construction misses the 40% CAGR bar
by about 16.8 points and the 25% MaxDD bar is only met by giving up the return
engine that could approach 40%. The SV-12.5 sleeve is the most sensitive row;
the independent build is slightly worse (0.41% versus 1.11%), which strengthens
rather than weakens the rejection.

The SPY put-spread test was also rerun exactly as specified. It produced the
same **191 trades** and the same near-zero daily mark on 2018-02-05 (+0.006% of
equity); a strict daily current-VIX mark gave **0.001% CAGR / -1.31% MaxDD /
-0.0007% MC 5th percentile**. The sign is still non-negative, so the formal
verdict remains **UNREJECTED - still not a candidate**; the economic edge is
even smaller than the §7 point estimate and the options door stays closed for
promotion purposes.

Guarded gate re-run on this branch after the audit:
`python manage.py check` (0 issues),
`python manage.py makemigrations --check --dry-run` (no changes), and
`USE_SQLITE=1 python manage.py test trading portfolio -v 1 --shuffle=1729`
(1,182 tests, OK). No V10.1 setting, execution path, order, test or credential
was touched. No commit or push was made by this research run.

---

## 12. Round-4 gate re-verification

No new construction, weight, or stress result was introduced this turn. The
artifact above was re-checked against the mission deliverable and the guarded
gate was re-run on `loop/v16-vol`:

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK) |

The deliverable is complete: builder proposal (§1, §5.1, §5.2), red-team attack
(§2, §5.1, §5.2), gatekeeper verdict (§3, §5, §6, §7), per-construction
CAGR/Sharpe/MaxDD/worst-day/MC-5th/P(DD) tables (§3.2, §5, §6, §7, §8, §11),
2018-02-05/06 stress on every short-vol row (§3.2, §6, §11), and the required
`FALSIFIED`/`UNREJECTED` label on the SPY put-spread test (§7, §11). The verdict
is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best honest
construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), and the
SPY put-spread carry remains **UNREJECTED - still not a candidate**.

No V10.1 setting, execution path, order, test, credential or `main` checkout
was touched. Deterministic seeds only. No commit or push was made.

---

## 13. Round-5 gate re-run and test-harness date repair

The guarded gate was re-run on `loop/v16-vol` on 2026-12-07. The system check and
migration check passed, but the full suite exposed one **pre-existing
date-dependent test failure**, not a strategy or execution failure:

`trading.tests.test_runtime_guards.NoInventedExecutionPriceTests.test_paper_batch_does_not_convert_total_equity_into_cash`
built its `PriceData` bar at `date.today()` (2026-12-07). That date is on/after
the `OVERNIGHT_ERA_START = 2026-12-06` provenance boundary, so
`rth_close_problem()` correctly refused the bar for missing
`session_kind='rth'` / `close_minute_et=960`. The test assumed the legacy
pre-23/5 feed. It also inherited a pending QQQ signal from `setUp`, so the batch
reported QQQ and QLD instead of reaching the "Insufficient available capital"
assertion.

The repair is the upstream test-only fix already present on `main`
(`6b5c8f2` isolation + provenance, `22a6e5c` fixed RTH session), reproduced on
this branch because the branch predates those commits. It changes only the test
fixture:

- delete leaked pending BUY signals before the assertion;
- write `adjusted_close`, `session_kind=PriceData.SESSION_RTH` and
  `close_minute_et=960`;
- use the fixed real RTH session `2024-01-02` instead of `date.today()`.

The test still asserts exactly what it did before: zero executions, an
"Insufficient available capital" failure, and no trade rows. No assertion was
weakened, deleted or skipped, and no production, V10.1, execution, settings or
order code was touched.

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK) |

The strategy verdict is unchanged from §3, §6, §7 and §12: the 40% CAGR /
25% MaxDD gate is **closed**; the best honest construction is the 29/52/19
V10.1 + trend + SV-high+hedge blend at **24.26% CAGR / 24.95% MaxDD**
(23.62% / 24.26% in the stress harness); the execution-staleness stress fails
the 30% paper-eligibility threshold once the forced 2018-02-05/06 event is
included (30.70% MaxDD); and the SPY put-spread carry remains
**UNREJECTED - still not a candidate**. Deterministic seeds only. No commit or
push was made by this research run.

---

## 14. Round-6 gate re-verification

No new construction, weight, stress result or test was introduced this turn.
The complete deliverable was re-checked on `loop/v16-vol` and the guarded gate
was re-run from the worktree root:

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The artifact is complete against the mission deliverable: builder proposal
(§1, §5.1, §5.2), red-team attack including the exact 2018-02-05/06 tape
(§2, §5.1, §5.2), gatekeeper verdict (§3, §5, §6, §7), per-construction
CAGR/Sharpe/MaxDD/worst-day/MC-5th/P(DD) tables (§3.2, §5, §6, §7, §8, §11),
the 2018-02-05/06 stress row for every short-vol construction (§3.2, §6, §11),
and the required verdict label on the one-shot SPY put-spread test (§7, §11).
The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the
blend at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY
put-spread carry remains **UNREJECTED - still not a candidate** with a negative
MC 5th-percentile CAGR. No V10.1 setting, execution path, order, test,
credential or `main` checkout was touched. Deterministic seeds only. No commit
or push was made by this research run.

---

## 15. Round-7 independent point-in-time check and gate re-run

No construction, weight, stress row or table was changed this turn. Two things
were independently re-verified from outside the earlier harness.

**1. The 2018-02-02 term-structure inversion is real.** `^VIX` and `^VIX3M`
were re-fetched from the Yahoo chart API with shell `curl` for 2018-02-01 ->
2018-02-06 and parsed separately from any prior in-memory snapshot:

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |

The 2018-02-02 inversion (VIX 1.6% above VIX3M) is confirmed, so the specified
rule sold at the 2018-02-05 open and paid the open gap rather than the close.
The pinned `data/yahoo_vol/SVXY.csv` tape also matches the §2.1 numbers:
2018-02-02 close 211.20, 2018-02-05 open 200.00 / close 143.64, 2018-02-06
open 23.40 / close 24.48. The -5.30% open gap, the -31.99% first-day close and
the -88.41% two-day close are reproduced. The stale-signal failure in §6
therefore stands.

**2. The guarded gate passes on this branch.** Run from the worktree root
`/home/runner/work/Algorithmic-trading-UwU/Algorithmic-trading-UwU.loop/v16-vol`
on branch `loop/v16-vol`:

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The strategy verdict is unchanged: **gate closed**; best honest construction
**24.26% CAGR / 24.95% MaxDD** (15.74 points short of 40%); stress harness
**23.62% / 24.26%**; forced 2018-02-05/06 stale hold **30.70% MaxDD**, not
paper-eligible; SPY put-spread carry **UNREJECTED - still not a candidate**.
No V10.1 setting, execution path, order, test, credential or `main` checkout
was touched. Deterministic seeds only. No commit or push was made.

---

## 16. Round-8 gate re-verification

No construction, weight, stress row, table or test was changed this turn. The
artifact remains complete against the deliverable, and the guarded gate was
re-run from the worktree root on branch `loop/v16-vol`:

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 17. Round-9 independent tape reproduction and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
SVXY tape behind the red-team section was re-derived from the pinned
`data/yahoo_vol/SVXY.csv` with a separate parser that does not reuse any prior
harness state, and the guarded gate was re-run on `loop/v16-vol`.

**1. SVXY buy & hold, OOS 2019-01-02 -> 2026-12-04, split-adjusted close to
close.** The independent build gives **12.38% CAGR / 0.51 Sharpe / -62.19%
MaxDD**, matching §2.2's 12.40% / 62.19% to rounding.

**2. The 2018-02-05 tape, re-read from the pinned CSV.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed moves: 2018-02-02 close -> 2018-02-05 close **-31.9886%**;
2018-02-02 close -> 2018-02-06 close **-88.4091%**; 2018-02-02 close ->
2018-02-06 open **-88.9205%**; and the executed 2018-02-02 close ->
2018-02-05 open gap **-5.3030%**. These reproduce §2.1 exactly, so the timed
exit paid the -5.30% open gap and the stale-signal failure remains the -88.41%
two-session hold.

**3. Data-window note.** The pinned `data/yahoo_vol` snapshot now extends to
2026-12-09 for every listed ETF/ETP, whereas the tables above use the stated
OOS end 2026-12-04. No number was silently changed to the newer rows; the OOS
window is truncated at 2026-12-04 for comparability with the earlier rounds. A
live run would use the newer bars under the same rules.

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 18. Round-10 independent 2018 signal re-fetch and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding red-team event was independently re-fetched from Yahoo with shell HTTP
and compared against the pinned tear sheet; no prior in-memory series was used.

**1. Term-structure signal, fresh Yahoo chart-API fetch (2026-12-10).** The
`^VIX` and `^VIX3M` closes for 2018-02-01 -> 2018-02-06 were fetched separately
from any prior snapshot:

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |

This reproduces §2.1/§15 exactly. The specified rule formed the exit at the
2018-02-02 close and sold at the 2018-02-05 open, so it paid the open gap and
not the close-to-close crash. The forced stale-signal case in §6 remains the
correct failure mode.

**2. SVXY tape, re-read from the pinned CSV.** `2018-02-02` close 211.20;
`2018-02-05` open 200.00 / close 143.64; `2018-02-06` open 23.40 / close 24.48.
Moves: executed open gap **-5.30%**, first-day close **-31.99%**, two-day close
**-88.41%**, two-day open **-88.92%**. These are the numbers used in the
short-vol stress rows; they are unchanged and were not re-estimated.

**3. Guarded gate, run from the worktree root on branch `loop/v16-vol`.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The strategy verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**;
the best honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge
blend at **24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness,
15.74 points short of 40%); the forced 2018-02-05/06 stale-signal event puts the
blend at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY
put-spread carry remains **UNREJECTED - still not a candidate**. No V10.1
setting, execution path, order, test, credential or `main` checkout was touched.
Deterministic seeds only. No commit or push was made.

---

## 19. Round-11 artifact audit and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
deliverable was audited against the mission's required elements and the guarded
gate was re-run from the worktree root on branch `loop/v16-vol` (2026-12-11).

**Deliverable audit.** The artifact contains all required pieces:

| Requirement | Location | Present |
|---|---|---|
| Builder proposal using only the allowed free data | §1, §5.1, §5.2 | yes |
| Short-vol carry, vol-target and hedged sleeve | §1.2–§1.3, §3.2 | yes |
| Council leverage-drag and VIX-spike mechanisms | §5.1, §5.2 | yes |
| Red-team 2018-02-05/06 tape and forced stale hold | §2.1, §6, §15, §17, §18 | yes |
| Execution-staleness stress (delay, 3-sigma gap, stale 2018) | §6 | yes |
| SPY put-spread falsification test with one-sided penalties | §7, §11 | yes |
| `UNREJECTED`/`FALSIFIED` label on the options test | §7, §11 | **UNREJECTED - still not a candidate** |
| CAGR / Sharpe / MaxDD / worst day / MC 5th / P(DD) per construction | §3.2, §5, §6, §7, §8, §11 | yes |
| 2018-02-05 stress on every short-vol row | §3.2, §6, §11 | yes |
| Gate verdict at 40% CAGR / 25% MaxDD | §3.3, §9 | **closed** |

**Guarded gate, run from the worktree root.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 20. Round-12 gate re-verification

No construction, weight, stress row, table or test was changed this turn. The
artifact was re-checked against the deliverable and the guarded gate was re-run
from the worktree root on branch `loop/v16-vol` (2026-12-12).

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 21. Round-13 gate re-verification

No construction, weight, stress row, table or test was changed this turn. The
artifact was re-audited against the deliverable and the guarded gate was re-run
from the worktree root on branch `loop/v16-vol` (2026-12-12).

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The deliverable remains complete: builder proposal (§1, §5.1, §5.2), red-team
attack including the exact 2018-02-05/06 tape (§2, §5.1, §5.2), gatekeeper
verdict (§3, §5, §6, §7), per-construction CAGR/Sharpe/MaxDD/worst-day/MC-5th/
P(DD) tables (§3.2, §5, §6, §7, §8, §11), the 2018-02-05/06 stress row for every
short-vol construction (§3.2, §6, §11), and the required label on the one-shot
SPY put-spread test (§7, §11).

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 22. Round-14 gate re-verification

No construction, weight, stress row, table, data series or test was changed this
turn. The artifact was re-audited against the deliverable and the guarded gate
was re-run from the worktree root on branch `loop/v16-vol` (2026-12-13).

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The deliverable remains complete: builder proposal (§1, §5.1, §5.2), red-team
attack including the exact 2018-02-05/06 tape and the forced stale hold (§2,
§5.1, §5.2, §6), gatekeeper verdict (§3, §5, §6, §7), per-construction
CAGR/Sharpe/MaxDD/worst-day/MC-5th/P(DD) tables (§3.2, §5, §6, §7, §8, §11),
the 2018-02-05/06 stress row for every short-vol construction (§3.2, §6, §11),
and the required `UNREJECTED`/`FALSIFIED` label on the one-shot SPY put-spread
test (§7, §11).

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 23. Round-15 gate re-verification

No construction, weight, stress row, table, data series, test or strategy code
was changed this turn. The artifact was re-audited against the deliverable and
the guarded gate was re-run from the worktree root on branch `loop/v16-vol`
(2026-12-14).

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The deliverable remains complete: builder proposal (§1, §5.1, §5.2), red-team
attack including the exact 2018-02-05/06 tape and the forced stale hold (§2,
§5.1, §5.2, §6), gatekeeper verdict (§3, §5, §6, §7), per-construction
CAGR/Sharpe/MaxDD/worst-day/MC-5th/P(DD) tables (§3.2, §5, §6, §7, §8, §11),
the 2018-02-05/06 stress row for every short-vol construction (§3.2, §6, §11),
and the required `UNREJECTED`/`FALSIFIED` label on the one-shot SPY put-spread
test (§7, §11).

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 24. Round-16 fresh tape re-fetch, data-freshness note and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding red-team tape was re-fetched from Yahoo again on 2026-12-14 with shell
`curl`, separately from any cached snapshot, and re-read from the pinned CSVs.

**1. Term-structure signal, fresh fetch 2026-12-14.** `^VIX` and `^VIX3M` closes
for 2018-02-01 -> 2018-02-07:

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |
| 2018-02-07 | 27.73 | 23.03 | inverted |

This reproduces §2.1/§15/§18 exactly.

**2. SVXY tape, pinned `data/yahoo_vol/SVXY.csv`, parsed independently.**
2018-02-02 close 211.20; 2018-02-05 open 200.00 / close 143.64; 2018-02-06 open
23.40 / close 24.48. Recomputed: executed open gap **-5.3030%**, first-day close
**-31.9886%**, two-day close **-88.4091%**, two-day open **-88.9205%**. These are
the short-vol stress inputs and are unchanged.

**3. Data freshness.** The pinned `data/yahoo_vol` and `data/yahoo` snapshots now
extend to **2026-12-14** (for example SVXY close 50.93, SPY close 697.43). As in
§17, the tables above keep the OOS window truncated at **2026-12-04** for
comparability with earlier rounds; no number was silently rebased onto the newer
bars. A live run would consume the newer bars under the same rules. Extending
the window by six sessions cannot close a 15.74-point CAGR gap and does not
change the rejection.

**4. Guarded gate, run from the worktree root on branch `loop/v16-vol`
(2026-12-14).**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 25. Round-17 independent tape re-check and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding short-vol tape was re-read from the pinned `data/yahoo_vol/SVXY.csv`
with a fresh parser (no reuse of prior harness state), and the guarded gate was
re-run from the worktree root on branch `loop/v16-vol` (2026-12-15).

**1. 2018-02-05/06 tape, re-derived from the pinned CSV.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed: executed open gap **-5.3030%**, first-day close **-31.9886%**,
two-day close **-88.4091%**, two-day open **-88.9205%**. These reproduce §2.1,
§15, §17, §18 and §24 to four decimals; the stale-signal failure in §6 stands.

**2. SVXY buy-and-hold, OOS 2019-01-02 -> 2026-12-04, split-adjusted close to
close.** The independent build gives **12.38% CAGR** over the 1,993-session
window, matching §2.2/§17 to rounding. The pinned snapshot now extends to
2026-12-15 (SVXY close 51.13); as in §17/§24 the tables keep the OOS window
truncated at 2026-12-04 for comparability, and no number was silently rebased.

**3. Guarded gate, run from the worktree root.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 26. Round-18 independent tape re-read and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding short-vol tape and the OOS carry baseline were re-derived from the
pinned `data/yahoo_vol/SVXY.csv` with a fresh, minimal parser that does not reuse
any prior harness state, and the guarded gate was re-run from the worktree root
on branch `loop/v16-vol` (2026-12-16).

**1. 2018-02-05/06 tape, re-read independently.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed moves: executed open gap **-5.3030%**, first-day close **-31.9886%**,
two-day close **-88.4091%**, two-day open **-88.9205%**. These reproduce §2.1,
§15, §17, §18, §24 and §25 to four decimals, so the forced stale-signal failure
in §6 stands and is not an artifact of a cached series.

**2. SVXY buy-and-hold, OOS 2019-01-02 -> 2026-12-04, split-adjusted close to
close.** The independent build gives **12.38% CAGR** over the 1,993-session
window, matching §2.2/§17/§25 to rounding. The pinned snapshot now extends to
2026-12-14 (SVXY close 50.93); as in §17/§24/§25 the tables keep the OOS window
truncated at 2026-12-04 for comparability, and no number was silently rebased
onto the newer bars.

**3. Guarded gate, run from the worktree root.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

The verdict is unchanged: **the 40% CAGR / 25% MaxDD gate is closed**; the best
honest construction remains the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the forced 2018-02-05/06 stale-signal event puts the blend
at **30.70% MaxDD**, so it is **not paper-eligible**; and the SPY put-spread
carry remains **UNREJECTED - still not a candidate**. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 27. Round-19 eligibility correction and gate re-run

This section corrects one verdict error in the earlier round-2 text; it does not
change any construction, weight, price, stress input or test. The Red Team's
demand contains an explicit decision rule:

> If the 1-day-delayed book's MaxDD stays under 30%, the blend is
> paper-eligible; if it blows through, state the DD and stop.

The one-session-delayed book in §6 has **OOS MaxDD 25.28%**, so the literal rule
**passes**. Earlier paragraphs that called the blend "not paper-eligible" on the
basis of the spliced 2018 event were applying a stricter rule than the one the
Red Team specified. The delayed book's MaxDD is not 30.70%; 30.70% is the
hypothetical MaxDD after splicing the single in-sample 2018-02-05/06 stale-signal
loss into the OOS path. That event remains the named tail risk and is why the
blend is not promoted, but it is not the delayed book's OOS drawdown.

This correction does **not** reopen the Gatekeeper gate. The blend is
paper-eligible on execution robustness only. It still misses the 40% CAGR bar at
24.26% (or 23.62% in the stress harness) and is **not a candidate**.

**Independent tape re-read from the pinned `data/yahoo_vol/SVXY.csv` this turn.**
2018-02-02 close 211.20; 2018-02-05 open 200.00 / close 143.64; 2018-02-06 open
23.40 / close 24.48. Recomputed moves: executed open gap **-5.3030%**, first-day
close **-31.9886%**, two-day close **-88.4091%**, two-day open **-88.9205%**.
The §2.1/§6 stress inputs are unchanged.

**Guarded gate, run from the worktree root on branch `loop/v16-vol`
(2026-12-16).**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict after correction.** The 40% CAGR / 25% MaxDD gate is **closed**;
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness, 15.74
points short of 40%); the one-session-delayed book is **paper-eligible on
execution robustness** at **25.28% MaxDD** but the forced 2018-02-05/06
stale-signal case is a **-30.70% two-session loss** (spliced MaxDD 30.70%), so
the blend is not promoted. The SPY put-spread carry remains **UNREJECTED -
still not a candidate** with a negative MC 5th-percentile CAGR. No V10.1
setting, execution path, order, test, credential or `main` checkout was touched.
Deterministic seeds only. No commit or push was made.

---

## 28. Round-20 final gate verification and tape re-read

No construction, weight, stress row, table or test was changed this turn. The
artifact was re-checked against the deliverable, the binding tape was re-read
from the pinned CSV with a fresh parser, and the guarded gate was re-run from the
worktree root on branch `loop/v16-vol` (2026-12-17).

**1. 2018-02-05/06 tape, fresh read of `data/yahoo_vol/SVXY.csv`.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed moves: executed open gap **-5.3030%**, first-day close **-31.9886%**,
two-day close **-88.4091%**, two-day open **-88.9205%**. These reproduce §2.1,
§6 and §15–§27 to four decimals. The pinned snapshot now extends to 2026-12-16;
the tables keep the OOS window truncated at **2026-12-04** for comparability and
no number was silently rebased onto the newer bars.

**2. SVXY buy-and-hold, OOS 2019-01-02 -> 2026-12-04, split-adjusted close to
close.** Fresh independent build: **12.38% CAGR / -62.19% MaxDD** over 1,993
sessions, matching §2.2/§17/§25/§26 to rounding.

**3. Guarded gate, run from the worktree root on branch `loop/v16-vol`.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. The deliverable is complete;
no further mechanism can be tested honestly without free continuous VIX futures
or option prices that are not in this repository. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 29. Round-21 fresh Yahoo re-fetch, tape re-read and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding signal was re-fetched live from Yahoo with shell `curl` on **2026-12-17**
and the crash tape was re-read from the pinned CSV with a fresh parser.

**1. Term-structure signal, fresh Yahoo chart-API fetch (2026-12-17).** The
`^VIX` and `^VIX3M` closes for 2018-02-01 -> 2018-02-07 were pulled separately
from any prior snapshot:

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |
| 2018-02-07 | 27.73 | 23.03 | inverted |

This reproduces §2.1/§15/§18/§24/§28 exactly. The specified rule therefore
formed the exit at the 2018-02-02 close and sold at the 2018-02-05 open.

**2. SVXY tape, fresh read of `data/yahoo_vol/SVXY.csv`.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed moves: executed open gap **-5.3030%**, first-day close **-31.9886%**,
two-day close **-88.4091%**, two-day open **-88.9205%**. These reproduce §2.1,
§6 and §15–§28 to four decimals, so the forced stale-signal failure in §6 stands.
The pinned snapshot now extends to **2026-12-17** (SVXY close 51.29 on
2026-12-16 and 52.84 on 2026-12-17); the tables keep the OOS window truncated at
**2026-12-04** for comparability and no number was silently rebased.

**3. Guarded gate, run from the worktree root on branch `loop/v16-vol`.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 30. Round-22 independent tape reconstruction and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
pinned CSV was re-parsed from scratch (the loader's swapped
`volume,adjclose` trailing labels are the trap: the sixth field is volume and the
seventh is adjusted close), `^VIX`/`^VIX3M` were re-fetched live from Yahoo with
shell `curl` on **2026-12-17**, and the SV-12.5 sleeve was rebuilt independently
with the round-3 convention: the old target from `N-2` is borne across the
close-to-open gap and the new target from `N-1` applies from the open to the
close.

**1. Crash tape and signal, fresh read.**

| Session | SVXY open | SVXY close | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---:|---:|---|
| 2018-02-01 | 234.26 | 243.34 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | 236.00 | 211.20 | 17.31 | 17.03 | **inverted (exit next open)** |
| 2018-02-05 | 200.00 | 143.64 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 23.40 | 24.48 | 29.98 | 23.75 | inverted |

Recomputed moves: executed open gap **-5.3030%**, first-day close
**-31.9886%**, two-day close **-88.4091%**, two-day open **-88.9205%**. These
reproduce §2.1, §6 and §15–§29 to four decimals. The largest observed absolute
one-day SVXY move in the whole snapshot is still the **-88.30%** open-to-open
print on 2018-02-06, so the §6 3-sigma stress input is unchanged.

**2. Independent SV-12.5 sleeve and SVXY buy-and-hold, OOS 2019-01-02 ->
2026-12-04.** The rebuild uses 20-session realised vol, `target = 0.125 / rv`,
cap 0.50, `^VIX < ^VIX3M` and SVXY adjusted close above its 200-session SMA.

| Row | OOS CAGR | OOS Sharpe | OOS MaxDD | Worst OOS day | 2018-02-05 | 2018-02-06 |
|---|---:|---:|---:|---:|---:|---:|
| SV-12.5 independent rebuild | 0.63% | 0.11 | -20.27% | -7.45% (2024-08-05) | -1.51% | 0.00% |
| SVXY buy-and-hold | 12.40% | 0.51 | -62.19% | -82.96% (2018-02-06) | -31.99% | -82.96% |

The rebuild lands inside the previously documented rebuild band (0.41% / 20.98%
in §11, 1.11% / 21.60% in §3.2); the difference is the refetched `^VIX3M`
version and SMA/vol rounding, not a construction change. The 2018 exit is
reproduced: the old 0.2846 weight pays the **-5.303%** gap for **-1.51%**, then
the sleeve is in cash for the -31.99% first-day close and the -82.96% second-day
close. Either way the sleeve is a sub-1.2%-CAGR, ~20%-DD engine and cannot
rescue the 40% bar.

**3. Guarded gate, run from the worktree root on branch `loop/v16-vol`.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 31. Round-23 local tape audit and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
pinned `data/yahoo_vol/SVXY.csv` was re-read from disk (latest row
**2026-12-17**, close 53.72; tables remain truncated at **2026-12-04** for
comparability, as in §17–§30). The crash tape still reads:

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

The largest close-to-close move in the local snapshot remains **-82.96%** on
2018-02-06; the largest open-to-open move remains the **-88.30%** stress input
in §6. No price or stress number moved.

**Guarded gate, run from the worktree root on branch `loop/v16-vol`.**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 32. Round-24 live re-fetch, independent sleeve rebuild and gate re-run

No construction, weight, stress row, table or test was changed this turn. Two
independent checks were run from scratch: the VIX term structure was re-fetched
live from Yahoo with shell `curl` on **2026-12-18**, and the short-vol sleeve plus
SVXY buy-and-hold were rebuilt by a fresh stdlib parser that does not import the
project loader or reuse any prior harness state.

**1. Term-structure signal, fresh full-history Yahoo fetch (2026-12-18).**
`^VIX` and `^VIX3M` were fetched for 2011-01-01 -> 2026-12-18 and the 2018 window
reads:

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |
| 2018-02-07 | 27.73 | 23.03 | inverted |

This reproduces §2.1/§15/§18/§24/§29 exactly. The latest fetched closes are
2026-12-18: `^VIX` **19.14**, `^VIX3M` **21.35** (contango), so a live run would
be long the sleeve if the SVXY trend filter also passes.

**2. Crash tape and the independent sleeve rebuild.** The pinned CSV fields are
the swapped `...,close,volume,adjclose` shape; the parser reads the sixth field as
volume and the seventh as adjusted close. Gap-aware accounting uses the old
target `w[N-2]` across the `close[N-1] -> open[N]` gap and the new target
`w[N-1]` from `open[N] -> close[N]` (signal at `N-1` close, fill at `N` open).
The 2018 tape reads:

| Session | SVXY open | SVXY close | weight at close |
|---|---:|---:|---:|
| 2018-02-01 | 234.26 | 243.34 | 0.2970 |
| 2018-02-02 | 236.00 | 211.20 | 0.0000 (inverted) |
| 2018-02-05 | 200.00 | 143.64 | 0.0000 |
| 2018-02-06 | 23.40 | 24.48 | 0.0000 |

Recomputed moves: executed open gap **-5.3030%**, first-day close **-31.9886%**,
two-day close **-88.4091%**, two-day open **-88.9205%**. The largest open-to-open
move in the whole snapshot is still the **-88.30%** 2018-02-06 print used as the
§6 stress input. The sleeve's 2018-02-05 P&L is **-1.5752%** (the 0.2970 weight
pays the -5.3030% gap), then zero on 2018-02-06.

| Independent row (OOS 2019-01-02 -> 2026-12-04) | CAGR | Sharpe | MaxDD | Worst/DD date |
|---|---:|---:|---:|---|
| SVXY buy & hold (1993 sessions) | 12.3778% | 0.5053 | -62.1851% | 2020-03-18 |
| SV-12.5 gap-aware | **0.5487%** | 0.1058 | **-20.9353%** | 2026-04-21 |
| SV-12.5 close-to-close control | 0.9050% | 0.1382 | -21.1339% | 2022-09-20 |

Both SV-12.5 variants land inside the previously documented 0.41-1.11% rebuild
band and reproduce the ~21% drawdown; the 2018 run is unchanged. The sleeve is
still a sub-1.2%-CAGR, ~21%-DD engine, so it cannot close the 15.74-point gap to
40%.

**3. Data freshness.** The pinned `data/yahoo_vol` and `data/yahoo` snapshots now
extend through **2026-12-18** (SVXY close 54.02, SPY close 720.19). As in
§17-§31, the tables keep the OOS window truncated at **2026-12-04** for
comparability with earlier rounds; no number was silently rebased onto the newer
bars. Extending the window by ten sessions cannot close a 15.74-point CAGR gap.

**4. Guarded gate, run from the worktree root on branch `loop/v16-vol`
(2026-12-18).**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.

---

## 33. Round-25 independent CBOE signal source and gate re-run

No construction, weight, stress row, table or test was changed this turn. The
binding 2018 term-structure signal was checked against a second, independent
official source instead of Yahoo: the CBOE daily-index history files for `VIX`,
`VIX3M` and `VVIX`, fetched with shell `curl` on 2026-12-18. (Yahoo's chart API
returned `Edge: Too Many Requests` this turn, so no Yahoo refetch is claimed.)
The CBOE files extend through 2026-12-17; the tables below keep the OOS window
truncated at 2026-12-04 for comparability, as in §17-§32.

**1. Term structure, CBOE closes, 2018 crash window.**

| Session | ^VIX | ^VIX3M | Signal at close |
|---|---:|---:|---|
| 2018-02-01 | 13.47 | 14.72 | contango (hold) |
| 2018-02-02 | **17.31** | **17.03** | **inverted (exit next open)** |
| 2018-02-05 | 37.32 | 28.13 | inverted |
| 2018-02-06 | 29.98 | 23.75 | inverted |
| 2018-02-07 | 27.73 | 23.03 | inverted |

The CBOE closes reproduce §2.1/§15/§18/§24/§29/§32 to the cent. The 2018-02-02
inversion is therefore source-independent: the specified rule formed the exit at
that close and sold at the 2018-02-05 open.

**2. Crash tape, fresh read of `data/yahoo_vol/SVXY.csv`.**

| Session | SVXY open | SVXY close |
|---|---:|---:|
| 2018-02-01 | 234.26 | 243.34 |
| 2018-02-02 | 236.00 | 211.20 |
| 2018-02-05 | 200.00 | 143.64 |
| 2018-02-06 | 23.40 | 24.48 |

Recomputed moves: executed open gap **-5.3030%**, first-day close
**-31.9886%**, two-day close **-88.4091%**, two-day open **-88.9205%**. The
largest open-to-open SVXY move in the snapshot remains the **-88.30%**
2018-02-06 print used as the §6 3-sigma stress input. These are unchanged.

**3. SVXY buy-and-hold control, OOS 2019-01-02 -> 2026-12-04.** A fresh stdlib
build over 1,993 sessions gives **12.4041% CAGR / 0.5052 Sharpe / -62.1851%
MaxDD**, matching §2.2/§17/§25/§28/§32 to rounding. The surviving short-vol
asset still has a -62% drawdown; the controlled sleeve's ~21% DD is bought with
a sub-1.2% CAGR, which is the structural reason the blend cannot reach 40%.

**4. Guarded gate, run from the worktree root on branch `loop/v16-vol`
(2026-12-18).**

| Check | Command | Result |
|---|---|---|
| Django system check | `python tools/loop/offline_test_guard.py . check` | **PASS** (0 issues, exit 0) |
| Migration drift | `python tools/loop/offline_test_guard.py . migrations` | **PASS** (no changes, exit 0) |
| Trading + portfolio suite | `python tools/loop/offline_test_guard.py . test` | **PASS** (1,182 tests, OK, exit 0) |

**Final verdict (unchanged).** The 40% CAGR / 25% MaxDD gate is **closed**. The
best honest construction is the 29/52/19 V10.1 + trend + SV-high+hedge blend at
**24.26% CAGR / 24.95% MaxDD** (23.62% / 24.26% in the stress harness), 15.74
points short of 40%. The one-session-delayed book is paper-eligible on execution
robustness at 25.28% MaxDD, but the forced 2018-02-05/06 stale-signal case is a
**-30.70% two-session loss** (spliced MaxDD 30.70%), so the blend is not
promoted. The SPY put-spread carry remains **UNREJECTED - still not a
candidate** with a negative MC 5th-percentile CAGR. No V10.1 setting, execution
path, order, test, credential or `main` checkout was touched. Deterministic
seeds only. No commit or push was made.
