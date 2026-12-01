# 23/5 overnight trading: sourced design and operating policy

Status: implemented in `trading/services/overnight_policy.py` and
`trading/services/overnight_execution.py`; default `SystemSettings.overnight_execution_mode = "off"`.

Strategy: V10.1 leverage-ETF rotation (`QQQ` / `TQQQ` / `QLD` / `BIL`).
The strategy is unchanged. This document covers only how its daily signal and
its execution are protected when Nasdaq and NYSE Arca begin 23-hour weekday
trading on **2026-12-06**.

---

## 1. Why the change is dangerous for a daily strategy

V10.1's evidence was produced on regular-session (RTH, 09:30-16:00 ET) daily
bars:

* SMA200 regime plus the 1.25 % re-entry buffer,
* the 20-day realised-volatility ladder,
* "session-N close decides the session-N+1 open" rotation,
* cash-only, 1.0x gross exposure.

The 23/5 build-out adds a second, much thinner trading day inside the calendar
date. If any of the following silently changes, the strategy is no longer the
strategy that was tested:

| Assumption | What 23/5 can break |
|---|---|
| A "daily bar" closes at 16:00 ET | A 24-hour aggregate can close at 20:00, 04:00, or when the vendor's window ends |
| "Today" is one trading day | The night session carries the **next** business day's trade date; a 21:00 Monday print belongs to Tuesday |
| "Close" is the official closing price | The official close remains the 16:00 Closing Cross, but a vendor may label the last night print as "close" |
| Orders fill at the next open | The broker's overnight ATS is open 20:00-04:00, with different hours from the exchange |
| A stop/bracket protects the position overnight | Exchanges accept **limit orders only** in the night session, and Alpaca rejects bracket/OCO when `extended_hours=true` |

The policy is therefore: **signal from the 16:00 RTH close only, and execute
overnight only through a bounded, guarded limit order - or not at all.**

---

## 2. What the venues actually changed

### 2.1 Nasdaq

SEC Release No. 34-105199 (File No. SR-Nasdaq-2025-109), 91 FR 20222,
**April 15, 2026** (order dated April 10, 2026) approved Nasdaq's 23/5
proposal. The filing defines:

* **Day Session** 04:00-20:00 ET, comprising the existing Pre-Market
  (04:00-09:30), Regular Market (09:30-16:00) and Post-Market (16:00-20:00)
  sessions. The Opening and Closing Crosses remain at 09:30 and 16:00.
* **Night Session** 21:00-04:00 ET the next calendar day, Sunday through
  Thursday (into a Friday), with **no trading 20:00-21:00 ET** for maintenance,
  testing and corporate-action processing.
* The trading week starts Sunday 21:00 ET and ends at the Friday Day-Session
  close. Holidays close the market effective 20:00 the prior evening; the
  market reopens 21:00 on the holiday (or Sunday 21:00 after a Friday holiday).
  An early-close day resumes at 21:00 the same day.
* A **Business Day** is a Monday-Friday that is not one of the listed U.S.
  holidays (New Year, MLK, Presidents, Good Friday, Memorial, Juneteenth,
  Independence, Labor, Thanksgiving, Christmas).
* In the Night Session, **only limit orders are permitted**; unpriced/pegged
  orders are rejected, Limit Order Protection applies, and MOO/LOO/MOC/LOC and
  related auction order types are unavailable.
* The Nasdaq Closing Cross continues to establish the official closing price.

### 2.2 NYSE Arca

SEC Release No. 34-105532 (File No. SR-NYSEARCA-2026-53), 91 FR 31509,
**May 27, 2026** (filed May 12, 2026, effective on filing) amended temporary
Rule 7.34-E(T):

* The exchange operates **21:00 ET Sunday through 20:00 ET Friday**, with a
  one-hour **20:00-21:00 ET pause Monday-Thursday** for technical refresh.
* Sessions: **Overnight 21:00-04:00**, Early 04:00-09:30, Core 09:30-16:00,
  Late 16:00-20:00 ET.
* The overnight session opens with **continuous trading**, not an auction, and
  the exchange begins accepting orders at **20:59 ET**.
* Limit Order Price Protection applies overnight; IOC limit orders are accepted
  only for the overnight session; non-displayed/MPL/tracking/RPI orders entered
  before the session are rejected.
* If the exchange is closed for a weekday holiday, the Late Session ends the
  evening before and the next Overnight Session starts 21:00 on the holiday.

NYSE Arca retains the 16:00 official closing price. NYSE's own 09:30-16:00
session is not being extended; NYSE-listed securities trade overnight on Arca
and other venues.

### 2.3 Trade date, halts and price bands

Sullivan & Cromwell's client memo, **November 6, 2026**, summarises the launch
and the operational rules:

* Launch **December 6, 2026**; 23 hours a day, 5 days a week; daily pause
  **20:00-21:00 ET**; week Sunday 21:00 through Friday 20:00.
* Trades executed **21:00-midnight carry the following calendar day's trade
  date**. The 09:30 opening and 16:00 closing auctions are unchanged; the
  Nasdaq Closing Cross remains the official close and NYSE Arca retains its
  16:00 official close.
* A new market-wide **overnight halt framework** covers eight corporate-action
  categories (symbol/CUSIP change, large dividend >= 25 % of the prior official
  close, splits, de-SPAC, spin-off, security-type change, mergers/mandatory
  exchanges, plus a discretionary category). The primary listing exchange
  initiates the halt in the 20:00-21:00 window before the effective date; the
  security stays halted through the night session and reopens at 08:00 ET
  (Nasdaq Halt Cross / Arca) or after 09:30 for NYSE-listed names.
* Overnight **LULD static bands of 20 %** apply 21:00-04:00, based on the
  official closing price and the consolidated last round-lot sale at 19:30 ET
  (the earlier proposal used 19:45; the October 2026 amendment moved it).
  Reaching a band does not automatically pause trading; the listing exchange
  may impose a regulatory halt, and a halted name does not reopen overnight.

WilmerHale's client alert, **September 29, 2026**, adds the market-structure
context:

* Five exchanges were conditionally approved: 24X, Cboe EDGX, MEMX, Nasdaq and
  NYSE Arca. The approvals were conditioned on SIP readiness; the SIPs set
  **December 6, 2026** as the launch date.
* NSCC extended clearing to 24x5 and went live **June 29, 2026**; FINRA TRFs
  extend to 21:00 Sunday-20:00 Friday with the same 20:00-21:00 pause.
* CAT redefines **Trade Date** for Industry Members as the period from 20:00 ET
  on the calendar day before Regular Trading Hours to 20:00 ET on the RTH day.
* Overnight volume was about **0.9 % of total NMS share volume** on an average
  trade date and growing ~359 % year over year (SEC staff memo, August 2026).
  Four ATSs already trade overnight: Blue Ocean, Bruce, IBKR Eos and MOON.
* All five exchanges plan to allow **only limit-priced orders** overnight.
* Market-wide circuit breakers keep the existing 4:00 AM ET resumption after a
  Level 3 decline; there is no overnight reopening before 04:00.

### 2.4 How thin is the night book?

NYSE Research (Steven W. Poser), **June 11, 2025**, measured the pre-23/5
overnight market:

* Overnight was **~0.11 % of total share volume and ~0.15 % of notional** in
  2025; even the busiest month was ~0.14 % of shares.
* The busiest overnight hour (21:00 ET, coinciding with Asian opens) averaged
  **2.94 million shares/day**, versus **43.22 million** in the last extended
  hour and **113.30 million** in the first pre-core hour.
* Only 1,403 symbols traded overnight in June 2025 (vs 9,711 in extended hours).
* ETPs are **61 % of overnight volume** (vs 21 % in core), and leveraged ETPs
  swing between 7 % and 45 % of weekly overnight volume. That is favourable for
  a QQQ/TQQQ/QLD strategy, but also means the overnight book is concentrated and
  top-heavy.
* Volume-weighted spreads were **28 bps for frequently traded stocks vs 20 bps
  in core**, and **89 bps for all non-sub-dollar stocks**.
* Prints from 20:00-midnight were historically not in most data feeds until the
  next day (they were reported as "prior day" messages), which is another reason
  not to treat an overnight print as a daily close.

The conclusion for V10.1 is not "never trade overnight" but "trade only where
the book proves it can absorb a bounded order". Most nights it will not, and the
09:30 plan will execute unchanged.

---

## 3. Broker behaviour

### 3.1 Alpaca (the direct-execution path in this repo)

Alpaca's "24/5 Trading" documentation, **updated 2026-11-24**:

* Overnight session **20:00-04:00 ET**, Sunday-Friday, executed on the **Blue
  Ocean ATS (BOATS)**, not on the exchanges. Pre-market 04:00-09:30, regular
  09:30-16:00, after-hours 16:00-20:00.
* **Only `limit` orders** are supported overnight. TIF is `day` or `gtc`.
  A `day` order placed overnight remains active through the next day's
  pre-market, regular and after-hours sessions until 20:00 ET.
* `extended_hours=true` must be set. **"Orders not designated for extended hours
  execution will be queued for the next trading session."**
* The overnight session follows the NYSE holiday calendar and does **not** run
  on the evening before a holiday; it does run a full 8 hours on half-days.
* A halted security's order is accepted but held pending; it may fill when the
  halt lifts in the next session.
* Overnight marks the start of a new trading day: a 21:00 Monday trade gets
  Tuesday's trade date and settles T+1 (Wednesday). Day-trading buying power
  does not apply; overnight margin is capped at 2x.
* Assets expose `overnight_tradable` and `overnight_halted`; the tradable list
  is refreshed 19:05-19:45 and should be read at ~19:55 ET.
* Overnight quotes come from `feed=boats` (paid) or `feed=overnight` (free,
  real-time indicative; trades 15-minute delayed).

Alpaca support's older extended-hours note (**December 2022**) confirms the
pre/after-hours windows and the queueing rule.

**Important mismatch:** Alpaca's overnight ATS opens at **20:00 ET**, while the
exchanges are in their **20:00-21:00 maintenance pause**. The guarded window in
issue #38 is 20:00-20:30 ET precisely because that is when the broker's night
book is available after the RTH close. V10.1 does not need the exchange night
session; it needs a bounded early print. Orders are cancelled at 20:30, before
the 21:00 exchange reopen, so nothing sits blind through the night.

### 3.2 Contrast: other venues

* **IBKR Eos ATS** is one of the four ATSs already trading overnight (WilmerHale,
  Sept 29, 2026). Like the others, it is an ATS outside exchange hours, not the
  exchange night session.
* **Exchanges**: limit-only, no unpriced orders, no MOO/MOC/auction orders
  (Nasdaq 34-105199; NYSE Arca 34-105532).
* **SnapTrade** in this repo has no extended-hours capability flag. The order
  router refuses `extended_hours=True` through an executor without
  `supports_extended_hours`; only the Alpaca adapter declares it. This is a
  deliberate fail-closed default.

### 3.3 What practitioners do with daily strategies

The public guidance converges on the same split this code implements:

* keep the signal on the official 16:00 close (S&C: plans and policies tied to
  "closing price" should keep using the Closing Cross; "last sale" or an
  undefined session close is a different benchmark);
* if trading overnight, use **limit orders** and accept partial/no fills
  (exchanges and Alpaca both restrict the session to limit orders);
* treat overnight liquidity as a separate, much smaller market (NYSE Research:
  ~0.1 % of volume, wider spreads);
* do not rely on overnight prints for end-of-day marks, NAV, or trade-date
  accounting (CAT's redefined Trade Date; NYSE's prior-day reporting).

---

## 4. Data-vendor daily-bar semantics

### 4.1 Massive / Polygon

The Custom Bars endpoint (`/v2/aggs/ticker/{ticker}/range/{multiplier}/{timespan}/{from}/{to}`)
documents that aggregates "cover pre-market, regular market, and after-hours
sessions". A `1 day` aggregate is a **time window**, and the response has no
session label: `t` is the start of the window and there is no field saying
"this bar is RTH". The Daily Market Summary endpoint is more explicit in its
sample: `t` is the **end** of the aggregate window and the sample value
`1602705600000` is 2020-10-14 16:00 ET (the RTH close).

Consequence: a vendor daily bar cannot be assumed to be an RTH close merely
because it is dated correctly. The app records provenance (`session_kind`,
`close_minute_et`) and refuses to use a bar it cannot prove.

### 4.2 Yahoo Finance

The chart API `interval=1d` returns bars timestamped at **09:30 ET** (verified
on 2026-12-01: QQQ 1d timestamps were 14:30 UTC, i.e. 09:30 EST). The daily
window therefore starts at the RTH open and ends at the official close; the bar
is an RTH aggregate. That remains the primary daily source for the V10 basket
(`seed_v10_history`, `v10_history._upsert`), and those writes stamp
`session_kind="rth"` and the matching 16:00/13:00 close minute for dates on or
after the launch **when the fetched bar is stamped 09:30 ET**. If the vendor
changes the window (an overnight or 24-hour aggregate), the stamp is not 09:30
and the row is stored as `unknown`; the engine then refuses it rather than
silently replaying the wrong session.

### 4.3 Alpaca

Alpaca's overnight bars come from BOATS/overnight feeds (20:00-04:00) and are
explicitly a different session from the daily bar. The app must never feed an
`feed=boats`/`feed=overnight` bar into `PriceData` as a daily close. The
provenance columns make that a data-layer rule, not a reviewer checklist.

---

## 5. Signal-fidelity policy (fail closed)

Implemented in `overnight_policy.rth_close_problem()` and enforced in
`V10Engine.load_bars()`, `V10Engine.latest_quotes()` and `V10Engine.plan()`.

A stored bar is a usable daily close only if **all** of the following hold:

1. The date is an NYSE/Nasdaq business day (not a weekend or holiday).
2. `session_kind` is `rth` or `unknown` (legacy).
3. If `close_minute_et` is present, it equals the official close minute for
   that date: **960** (16:00) or **780** (13:00 early close).
4. On/after **2026-12-06**, the row must carry `session_kind="rth"` **and** a
   non-null `close_minute_et`. A new-era row with `unknown`, `extended`,
   `overnight`, `partial`, or no close minute is not a daily close.

Pre-launch legacy rows (`unknown`, null close minute) stay usable: they came
from Yahoo/Polygon daily feeds, whose windows end at the official close. This
avoids retroactively invalidating 16 years of history while making the new era
strict.

Effects:

* `load_bars()` skips any unprovable bar; the replay never sees it.
* `latest_quotes()` skips it too; sizing can never use a 20:00 or 03:00 print.
* `plan()` pre-checks the **expected** session for every V10 ticker. If a
  23/5 aggregate overwrote the date, the plan is `ready=False` with
  `bar_provenance="unverified"` and a message naming the tickers. It does not
  fall back to the newest bar.
* A missing expected session already fails the freshness check
  (`decision.as_of != expected`), so the system sits in cash - it does not
  liquidate on an outage.

The ingestion paths stamp provenance from the bar itself: `seed_v10_history`
classifies a Yahoo bar by its timestamp, and `v10_history._upsert` preserves
that classification. A bar stamped 09:30 ET is written as `session_kind="rth"`
with `close_minute_et=get_market_close_minute(day)` (960, or 780 on an early
close). Any other timestamp, and any row from a legacy 7-field fetcher on/after
the launch, is written as `unknown` with no close minute and is excluded. A
future 23/5 ingest must either prove `rth` with the real close minute or stamp
the non-RTH kind and be excluded.

---

## 6. Guarded execution policy (issue #38)

Implemented in `overnight_policy.assess_order()` and
`overnight_execution.OvernightExecutionService`.

### 6.1 Modes

`SystemSettings.overnight_execution_mode`:

| Mode | Entries (BUY) | Exits (SELL) | Use |
|---|---|---|---|
| `off` (default) | no | no | Regular session only |
| `exits_only` | no | yes, guarded | Risk reduction before 09:30 |
| `guarded` | yes, guarded | yes, guarded | Both, with entry gates |

Unknown values resolve to `off`. Invalid tolerances/spreads fall back to the
audited defaults rather than silently widening the gates.

### 6.2 Window

* Entry/exit only **20:00-20:30 ET**, on the evening before a business day
  (Sunday-Thursday, skipping holiday eves).
* At **20:30** every remaining `is_overnight` order is cancelled.
* The daemon stays awake only through the **20:30-21:00** cleanup window, then
  re-arms for **09:30**.
* The regular market-order rebalance is never allowed to run in this window.
  The guard takes precedence over `--ignore-market-hours` and rapid-fire, so
  those flags cannot turn 20:00-20:30 ET into a market-order path.
* The after-20:30 wake-up returns an `OVERNIGHT_CUTOFF` result after cancelling;
  the 20:30-21:00 cleanup window does not run a rapid-fire risk cycle either.

### 6.3 Order shape

Every accepted order is:

* `order_type = LIMIT`
* `time_in_force = DAY`
* `extended_hours = True`
* **no** take-profit, stop-loss, trailing-stop, bracket, OCO or OTO attachment
* tagged `Trade.is_overnight = True` for the 20:30 sweep

The order router enforces this locally (`OVERNIGHT_LIMIT_ONLY`,
`OVERNIGHT_BRACKET_PROHIBITED`, `OVERNIGHT_BROKER_UNSUPPORTED`) and the Alpaca
adapter re-checks it before creating a trade row, so a broker 422 is not the
first line of defence.

### 6.4 Gates (per order)

| Gate | Code | Rule |
|---|---|---|
| Mode | `OVERNIGHT_DISABLED` / `OVERNIGHT_EXITS_ONLY` | no entries in `exits_only` |
| Window | `OUTSIDE_OVERNIGHT_WINDOW` | 20:00 <= t < 20:30 |
| Proven close | `UNVERIFIED_RTH_CLOSE` | last close proved RTH; positive |
| Quote present | `NO_OVERNIGHT_QUOTE` | two-sided bid/ask |
| Quote fresh | `STALE_OVERNIGHT_QUOTE` | <= 60 s old, <= 5 s in the future |
| Quote sane | `MALFORMED_OVERNIGHT_QUOTE` | bid/ask > 0, ask >= bid, timezone-aware |
| Spread | `OVERNIGHT_SPREAD_TOO_WIDE` | 75 bps entry/normal exit, 300 bps risk exit |
| Top of book | `OVERNIGHT_TOP_OF_BOOK_TOO_THIN` | >= min(qty, 100) shares at the touch |
| Price bound | `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE` | BUY limit <= RTH close + 0.5 %; SELL limit >= RTH close - 0.5 %; risk exit 2.0 % |
| Quantity | `INVALID_OVERNIGHT_QUANTITY` | >= 1 share |
| Bracket | `OVERNIGHT_BRACKET_PROHIBITED` | never |

Limit-price construction is deliberately conservative: a BUY uses
`min(ask, cap)` rounded **down** to the cent; a SELL uses `max(bid, floor)`
rounded **up**. The order is never priced through the tolerance.

### 6.5 Leg sequencing

Sells are placed first, then buys. If a sell leg is skipped, rejected, or the
router returns no trade, **all buys in that cycle are skipped**
(`SELL_LEG_FAILED`) because the buy was funded by the sell. A broker/quote
failure on one symbol never cascades into a half-rotation.

### 6.6 Mode/venue preconditions

The service submits only when:

* `execution_mode == "broker"` and the broker is connected;
* the executor declares `supports_extended_hours = True` (Alpaca does;
  SnapTrade does not);
* a quote provider exists (Alpaca data feed via `ALPACA_OVERNIGHT_QUOTE_FEED`,
  default `overnight`, or `boats` on a paid plan).

Paper accounts are a documented **dry run**: no night order is created because
there is no real night book to gate on. The 09:30 paper cycle is unchanged.

### 6.7 Reconciliation

`evaluate_pending_orders()` and `AutoTraderService.sync_and_evaluate_pending_orders()`
exclude `is_overnight=True`. A night limit order must be reconciled from the
broker's order status, never filled locally against a stale RTH print. This
prevents phantom fills at the 16:00 price.

---

## 7. Profit logic

V10.1 rotates at most a few times a year. The overnight leg is optional and
exists for one reason: when the night book is deep enough, starting the
rotation at 20:00-20:30 can capture a favourable print before the 09:30 open,
and it reduces the chance that a large rotation is forced into the opening
auction gap. The strategy's edge does not depend on it; the default is off.

The expected value calculation is asymmetric:

* **Upside**: fill at or better than the RTH close, within 0.5 %, on a night
  where the book shows a round lot and a tight spread. For a risk exit the
  budget widens to 2.0 % and 300 bps so a deteriorating position can be
  reduced before the open.
* **Downside is bounded by construction**: the order is a DAY limit, never a
  market order, and is cancelled at 20:30. The worst case is no fill or a fill
  at the limit price. There is no bracket, so the position is unprotected
  overnight either way - which is why the mode must be explicitly enabled and
  why the default is `off`.

If the gates fail, the unchanged target executes at 09:30. Doing nothing is a
valid outcome, not an error.

---

## 8. Failure modes and what the code does

| Failure | Detection | Code behaviour |
|---|---|---|
| Thin book at the touch | top-of-book size < 100 (or < order) | `OVERNIGHT_TOP_OF_BOOK_TOO_THIN`; no order; 09:30 plan |
| Wide spread | quoted spread > 75/300 bps | `OVERNIGHT_SPREAD_TOO_WIDE`; no order |
| Stale/one-sided quote | quote age > 60 s, > 5 s in the future, bid/ask missing or crossed | `STALE_OVERNIGHT_QUOTE` / `MALFORMED_OVERNIGHT_QUOTE` / `NO_OVERNIGHT_QUOTE`; no order |
| Price gap away from the RTH close | ask > close+0.5 % (or bid < close-0.5 % for a normal exit) | `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE`; do not chase; 09:30 plan |
| 23/5 vendor bar labelled as a daily close | `session_kind` not `rth`, wrong close minute, or new-era row without provenance | bar dropped; expected session is missing; `plan()` returns `ready=False`, `bar_provenance="unverified"`; no trade |
| Partial same-day bar | same provenance rule / freshness cutoff | never stored as a close (`completed_sessions_only`); never replayed |
| Night order still open after 20:30 | `maintain()` on every daemon tick | broker cancel; `Trade.status=CANCELLED`; logged; re-armed for 09:30 |
| Overnight halt / corporate action | broker order stays `accepted`/pending; exchange halt | no local fill; order is cancelled at 20:30; the 09:30 cycle re-evaluates |
| Maintenance pause 20:00-21:00 | exchange session rules | the app uses the broker ATS window 20:00-20:30 and cancels before 21:00 |
| Sell leg cannot be placed | router rejection / policy gate | `SELL_LEG_FAILED`; all buys skipped |
| Broker lacks overnight support | `supports_extended_hours` flag | `OVERNIGHT_BROKER_UNSUPPORTED`; no order |
| Paper account | `execution_mode != broker` | `DRY_RUN`; no order |
| Daemon wakes after 21:00 | window phase `after_entry` (or `closed` on a weekend/holiday) | maintenance still cancels any `is_overnight` order; no cycle |
| Kill switch / circuit breaker | existing risk layer | unchanged: the cycle stops before the overnight branch |

---

## 9. Configuration and operations

`SystemSettings` fields (all editable on the Settings screen):

| Field | Default | Meaning |
|---|---|---|
| `overnight_execution_mode` | `off` | `off` / `exits_only` / `guarded` |
| `overnight_entry_tolerance_pct` | `0.50` | max BUY premium over the RTH close |
| `overnight_exit_tolerance_pct` | `2.00` | max exit discount for a risk exit |
| `overnight_max_spread_bps` | `75` | entry/normal-exit spread cap |
| `overnight_exit_max_spread_bps` | `300` | risk-exit spread cap |

The Settings screen labels the default honestly as **Off (RTH only)** and exposes
all five values. Invalid or non-positive submissions keep the previous value;
the policy also revalidates them at runtime and falls back to the audited
defaults for unparseable or non-positive values.
The screen caps entry tolerance at 5.00 %, risk-exit tolerance at 10.00 %,
entry/normal spread at 1,000 bps, and risk-exit spread at 2,000 bps.

Environment:

* `ALPACA_OVERNIGHT_QUOTE_FEED` - `overnight` (default, free plan, indicative)
  or `boats` (paid plan).
* `TRADING_SESSION_MODE` remains `regular` for V10.1. The 23/5 path is not the
  `twenty_three_hour` test session; it is a separate execution policy.

Audit trail: every guarded run writes an `AutomationLog` with
`[Overnight] ...` and the gate codes; the 20:30 cancel writes an `ORDER_EXEC`
entry with the count. `Trade.is_overnight` makes night orders visible to
reconciliation and the dashboard.

Suggested rollout:

1. Leave `off` through the 2026-12-06 launch and verify that the daily feed
   stamps `rth` + 960/780. Any `unverified` plan message means the feed is still
   producing ambiguous bars.
2. Enable `exits_only` for a week; review the skip-code mix. A high
   `OVERNIGHT_SPREAD_TOO_WIDE` rate is expected and healthy.
3. Enable `guarded` only if the observed fills are at or inside the RTH
   tolerance and the 20:30 sweep leaves no open night orders.

---

## 10. Tests

`trading/tests/test_overnight_23_5.py` adds synthetic fixtures for the new
regime (there is no historical 23/5 data yet):

* window boundaries, Friday/holiday-eve closures, Sunday->Monday;
* RTH provenance: legacy accepted, new-era unstamped refused, 20:00 close
  refused, night/partial refused, 13:00 early close;
* every gate and the risk-exit widening;
* the engine refuses an overnight/stale expected bar and cannot size from it;
* guarded SELL+BUY legs carry `LIMIT`/`DAY`/`extended_hours`, no bracket, and
  do not bypass the router's duplicate-order guard;
* plan-not-ready, a missing quote, a wide spread, or a failed sell leg all skip
  the buy leg; a `RISK_OFF` exit uses the wider caps while `CALM` refuses it;
* an open (including partially filled) night order blocks a second buy leg;
* paper is a dry run; 20:30 cancels only `is_overnight` orders;
* the pending-order evaluator never fills a night order;
* `should_run` wakes for the guarded window and stays closed when mode is off;
* the Settings screen labels `off` as "Off (RTH only)", exposes all five fields,
  clamps out-of-range caps, and never persists an unknown mode.

Existing suites were extended, not weakened: `trading/tests/test_overnight_policy.py`,
`test_overnight_execution.py`, `test_overnight_order_transport.py` and
`test_v10_rth_engine_gate.py` pin the same contract from the outside.
`test_v10_adjusted_integrity.py` adds the ingestion check: a Yahoo bar stamped
09:30 ET becomes `rth` + the official close minute, and any other stamp stays
`unknown` and is refused by the engine.

Gate run (2026-12-01, this worktree):

```text
python manage.py check                                  -> no issues
python manage.py makemigrations --check --dry-run       -> no changes
python manage.py test trading portfolio                 -> Ran 512 tests ... OK
```

---

## 11. Sources

All URLs were retrieved on **2026-12-01**. Dates are the publication or
effective dates shown by the source.

1. **SEC Release No. 34-105199; File No. SR-Nasdaq-2025-109; 91 FR 20222
   (April 15, 2026).** "Self-Regulatory Organizations; The Nasdaq Stock Market
   LLC; Notice of Filing of Amendment Nos. 2 and 3 and Order Granting
   Accelerated Approval ... To Extend the Exchange's Trading Hours to 23 Hours
   a Day, Five Days a Week." Order dated April 10, 2026.
   <https://www.sec.gov/files/rules/sro/nasdaq/2026/34-105199.pdf> and
   <https://www.govinfo.gov/content/pkg/FR-2026-04-15/html/2026-07259.htm>
   (Day/Night sessions, 20:00-21:00 pause, Business Day, limit-only,
   holiday/early-close reopening).

2. **SEC Release No. 34-105532; File No. SR-NYSEARCA-2026-53; 91 FR 31509
   (May 27, 2026).** "Self-Regulatory Organizations; NYSE Arca, Inc.; Notice of
   Filing and Immediate Effectiveness ... To Provide for an Overnight Trading
   Session ..." Filed May 12, 2026.
   <https://www.govinfo.gov/content/pkg/FR-2026-05-27/html/2026-10450.htm>
   (21:00 Sunday-20:00 Friday, 20:00-21:00 pause, continuous overnight,
   price protection, IOC-only-overnight).

3. **NYSE Arca, "Extended Hours Trading"** (accessed 2026-12-01).
   <https://www.nyse.com/trade/equities/extended-hours-trading>
   (Overnight 21:00-04:00, Early 04:00-09:30, Core 09:30-16:00, Late
   16:00-20:00 ET).

4. **Sullivan & Cromwell LLP, "Preparing for Nasdaq and NYSE Arca's 23/5
   Trading", November 6, 2026.**
   <https://www.sullcrom.com/insights/memo/2026/November/Preparing-Issuers-23-5-Trading>
   (December 6 launch, trade-date convention, official closing price, halt
   framework, 20 % overnight bands, reference prices).

5. **WilmerHale, "23x5 Trading Comes to US Exchanges: What Firms Should Know
   Before Launch", September 29, 2026.**
   <https://www.wilmerhale.com/en/insights/client-alerts/20260929-23x5-trading-comes-to-us-exchanges-what-firms-should-know-before-launch>
   (five exchanges, SIP/NSCC/CAT dates, overnight volume share and growth,
   IBKR Eos ATS, limit-only, market-wide circuit breakers).

6. **NYSE Research, Steven W. Poser, "Night moves: What trades and when in the
   overnight market", June 11, 2025.**
   <https://www.nyse.com/data-insights/night-moves-what-trades-and-when-in--the-overnight-market>
   (overnight volume/spread/liquidity statistics, ETP concentration, prior-day
   reporting).

7. **Alpaca, "24/5 Trading", documentation updated 2026-11-24.**
   <https://docs.alpaca.markets/us/docs/245-trading-for-trading-api>
   (20:00-04:00 BOATS session, limit-only, DAY/GTC, `extended_hours`,
   queueing rule, halts, trade date, buying power, overnight feeds).

8. **Alpaca Support, "How do you trade in extended hours with Alpaca?",
   December 2022.**
   <https://alpaca.markets/support/extended-hours-trading>
   (pre-market 04:00-09:30, after-hours 16:00-20:00, non-extended orders queued
   for the next session).

9. **Massive/Polygon, "Custom Bars (OHLC)"** (accessed 2026-12-01).
   <https://polygon.io/docs/rest/stocks/aggregates/custom-bars>
   (aggregates cover pre-market, regular and after-hours; daily bar is a time
   window with no session label).

10. **Massive/Polygon, "Daily Market Summary (OHLC)"** (accessed 2026-12-01).
    <https://massive.com/docs/rest/stocks/aggregates/daily-market-summary>
    (`t` is the end of the aggregate window; sample is 16:00 ET).

11. **Yahoo Finance chart API, `QQQ` interval=1d** (empirical check
    2026-12-01). <https://query1.finance.yahoo.com/v8/finance/chart/QQQ?range=5d&interval=1d>
    (daily bars are timestamped 09:30 ET, i.e. the window starts at the RTH
    open).

12. **SEC Release No. 34-106042; 91 FR 51515 (August 10, 2026)** - LULD Plan
    amendment establishing the 20 % overnight static bands (cited in sources 4
    and 5). <https://www.govinfo.gov/content/pkg/FR-2026-08-10/pdf/2026-16201.pdf>

13. **CAT Alert 2026-02, September 23, 2026** - redefinition of Trade Date for
    Industry Members (cited in source 5).
    <https://www.catnmsplan.com/sites/default/files/2026-09/09.23.26-CAT-Alert-2026-02.pdf>
