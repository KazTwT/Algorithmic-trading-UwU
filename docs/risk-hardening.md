# Risk and drawdown hardening

Status: implemented and covered by
`trading/tests/test_risk_hardening.py` plus the existing partial-fill,
liquidation and breaker suites.

Everything in this track is synthetic. No live order is submitted, no write is
made to the production ledger, and no V10.1 signal threshold or 23/5 policy
default is changed. The contract under test is:

* V10.1 remains session-N RTH close -> session-N+1 open,
* SMA200 + 1.25 % re-entry buffer and the 20-day volatility ladder are intact,
* gross account exposure stays at or below **1.0x**,
* cash never goes negative and no margin is used,
* the 23/5 provenance and data-integrity guards from T3 stay in force.

---

## 1. Gap stress: what happens when the held fund gaps down

### 1.1 Setup and math

The stress fixture starts from:

```text
cash C                 = $5,000.00
shares S               = 1,000
pre-gap mark P         = $100.00
pre-gap equity E0      = C + S * P = $105,000.00
```

An overnight gap `g` (8 %, 15 %, 25 %) is applied to the held fund:

```text
gapped mark      P_g = P * (1 - g)
gapped equity    E_g = C + S * P_g
target weight    w   = 100 %
target price     P_t = $100.00  (the verified decision close)
order quantity   Q   = floor(E_g * 0.997 / P_t)
buy notional     B   = Q * P_t
post-trade cash      = E_g - B
gross exposure       = B / E_g
```

`0.997` is the existing `CASH_CUSHION`. Because the sale of the held fund
returns exactly `S * P_g` and the pre-existing cash is `C`, the buy is funded
from the gapped book itself:

```text
sale proceeds + cash = C + S * P_g = E_g
B <= 0.997 * E_g
cash after            = E_g - B >= 0.003 * E_g > 0
```

The held fund is rotated into a different target fund in these scenarios, so
each row produces one whole-position sell and one target buy. The same bound
holds when the target is the held fund: the plan only sells the excess.

### 1.2 Synthetic stress matrix

All prices are in dollars. Target weight is 100 % in every row.

| Held fund | Gap | Gapped mark | Gapped holding | Equity `E_g` | Target | Sell | Buy qty `Q` | Buy notional `B` | Post cash | Gross `B/E_g` |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| QQQ | -8 % | 92.00 | 92,000 | 97,000 | TQQQ | 1,000 | 967 | 96,700 | 300 | 0.9969 |
| QQQ | -15 % | 85.00 | 85,000 | 90,000 | TQQQ | 1,000 | 897 | 89,700 | 300 | 0.9967 |
| QQQ | -25 % | 75.00 | 75,000 | 80,000 | TQQQ | 1,000 | 797 | 79,700 | 300 | 0.9963 |
| QLD | -8 % | 92.00 | 92,000 | 97,000 | TQQQ | 1,000 | 967 | 96,700 | 300 | 0.9969 |
| QLD | -15 % | 85.00 | 85,000 | 90,000 | TQQQ | 1,000 | 897 | 89,700 | 300 | 0.9967 |
| QLD | -25 % | 75.00 | 75,000 | 80,000 | TQQQ | 1,000 | 797 | 79,700 | 300 | 0.9963 |
| TQQQ | -8 % | 92.00 | 92,000 | 97,000 | QQQ | 1,000 | 967 | 96,700 | 300 | 0.9969 |
| TQQQ | -15 % | 85.00 | 85,000 | 90,000 | QQQ | 1,000 | 897 | 89,700 | 300 | 0.9967 |
| TQQQ | -25 % | 75.00 | 75,000 | 80,000 | QQQ | 1,000 | 797 | 79,700 | 300 | 0.9963 |

Assertions in every row:

1. `plan["ready"]` is true and the regime/target are the expected V10.1 ones
   (`CALM` for QQQ/QLD -> TQQQ, `CHOPPY` for TQQQ -> QQQ).
2. Target weight is 100 %, but the **ordered** notional is below `0.997 * E_g`.
3. The held fund is sold to zero and the target quantity is exactly the
   whole-share floor above.
4. Post-trade cash is positive (`$300.00` in this fixture), never negative.
5. Gross exposure is at or below 1.0x both before and after the rebalance.
6. Rebuilding the post-gap, post-rebalance book and running `plan()` again
   returns `ready=True`; the next plan is still valid and still cash-only.

The key result is that a 25 % overnight gap on the held fund does not create a
margin call. It lowers equity and therefore lowers the next target order; the
cash cushion absorbs the sizing/fill difference. No new code was needed to
change the V10.1 signal or the cash-only invariant.

---

## 2. Daily drawdown breaker

The shared implementation is
`RiskGuardrailService.check_circuit_breaker()`. The AutoTrader has a second
entry point for the rapid-fire path, and both now follow the same state
machine.

### 2.1 State machine

`SystemSettings` stores two pieces of state:

* `circuit_breaker_triggered` — whether new BUY entries are currently halted,
* `circuit_breaker_triggered_at` — when the current trip began.

```text
                    baseline exists, drop < threshold
        +----------------------------------------------------+
        |                                                    |
        v                                                    |
     ARMED --(drop >= threshold)--> TRIPPED --(new date)-----+
        |
        +--(no usable baseline)--> BASELINE_MISSING
                                      |
                                      +--(new date, baseline exists, drop < threshold)--> ARMED
```

Exact rules:

| State | Entry condition | BUY gate | SELL / emergency exit | Re-arm |
| --- | --- | --- | --- | --- |
| `ARMED` | Baseline available and drawdown below threshold | allowed | allowed | n/a |
| `TRIPPED` | `drop_pct >= circuit_breaker_drawdown_pct` | blocked | allowed | New calculation date with drawdown below threshold; or explicit operator reset |
| `BASELINE_MISSING` | No previous-session metric and no local paper `initial_cash` fallback | blocked (fail closed) | allowed | New date with a usable baseline and drawdown below threshold; or explicit reset after the baseline is repaired |
| `COOLDOWN` (same day, flag still set) | Equity recovers after a trip on the same calculation date | blocked | allowed | Only on the next calculation date; a same-day bounce never clears the breach |
| Inactive | 100 % cash / no open positions, or non-positive valuation | allowed (nothing to protect) | allowed | n/a |

Important details:

* A missing baseline is **never** replaced by the current value. That made the
  calculated drop exactly 0 % and the breaker could silently never trip. The
  fail-closed state is returned as `triggered=True` with `baseline_missing=True`
  and an `AutomationLog` entry of action `CIRCUIT_BREAKER`, status `ERROR`.
* `check_circuit_breaker()` no longer creates today's `PerformanceMetric` row
  before comparing. A row written at today's already-drawn-down value is not a
  baseline. The next cycle/session records the daily metric, so the next
  calculation date can compare against a real previous session.
* During same-day cooldown the method returns `triggered=True` even if the
  numeric drawdown has recovered. This is deliberate: the pre-trade gate keys
  off `triggered`, so returning `False` on a bounce would re-open buying after a
  breach.
* The breaker blocks **entries**. It does not market-sell the book. The exit is
  owned by V10.1's next-session target, the emergency kill switch, or an
  operator liquidation. This prevents a price/feed outage from turning a
  drawdown brake into a blind market sell.
* A trip purges unexecuted BUY signals and cancels in-flight BUY orders at the
  broker/book. It does not cancel exits.

### 2.2 Audit and operator actions

| Event | Audit | Operator action |
| --- | --- | --- |
| Trip at threshold | `CIRCUIT_BREAKER`, `WARNING` | Do not override to force a buy. Verify equity/baseline, let exits work, wait for the next session or reset explicitly after investigation. |
| Same-day cooldown | No duplicate trip log | Keep new buys halted; a bounce is not proof the breach did not happen. |
| Re-arm on a new date | `CIRCUIT_BREAKER`, `SUCCESS` | Confirm the new baseline is genuine before trusting the first new BUY. |
| Missing baseline | `CIRCUIT_BREAKER`, `ERROR` | Treat as a data incident: restore/seed `PerformanceMetric`, verify the equity feed, then re-arm on the next date or reset explicitly. Do not lower the threshold to bypass it. |
| Explicit reset | `CIRCUIT_BREAKER`, `SUCCESS` | Only after the cause is understood and the baseline/feed is verified. |

---

## 3. Kill switch

The kill switch is multi-source and fails closed:

1. `TRADING_KILL_SWITCH` or `EMERGENCY_HALT` environment variable,
2. `KILL_SWITCH` file in `RUNTIME_DIR`,
3. `SystemSettings.kill_switch_active`.

A database read failure is treated as **active**, not as "off".

### 3.1 State machine

```text
OFF/ARMED --(trigger_kill_switch: manual/API/anomaly/sacred-reserve)--> ACTIVE
ACTIVE    --(reset_kill_switch: operator)-------------------------------> OFF/ARMED
```

| State | New entries | Regular exits | Emergency liquidation (`is_liquidation=True`) | Audit |
| --- | --- | --- | --- | --- |
| `ACTIVE` | blocked (`KILL_SWITCH_ACTIVE`) | blocked by the general gate | **allowed** | `KILL_SWITCH` ERROR on engage, `ORDER_EXEC` for the liquidation |
| `OFF/ARMED` | allowed subject to normal risk checks | allowed | allowed | `KILL_SWITCH` SUCCESS on reset |

The emergency path is explicitly exempted so the switch can actually protect
the book:

```python
if is_killed and not is_liquidation:
    return RiskValidationResult(..., risk_code=KILL_SWITCH_ACTIVE)
```

The tests prove:

* engaging the switch blocks a new BUY with `KILL_SWITCH_ACTIVE`,
* `panic_liquidate_all()` still closes the position while the switch is active,
* the audit trail contains the engage, the liquidation and the reset,
* after `reset_kill_switch()` a normal BUY is accepted again.

A failed emergency liquidation is **not** allowed to look like a flat book:
see section 4.

---

## 4. Liquidation failure modes: missing/stale quote and partial fills

### 4.1 Price resolution for an emergency exit

`OrderRouter.panic_liquidate()` now resolves the exit price in this order:

1. A positive, fresh position mark (`Position.current_price`, not older than
   `LIQUIDATION_MARK_MAX_AGE = 7 calendar days`).
2. The last **verified** RTH close from `PriceData` (the same provenance rule
   used by V10.1). The fallback is written to the trade as
   `[LIQUIDATION_PRICE_FALLBACK] ...` and logged.
3. If neither exists, the liquidation **fails loudly**. There is no default
   `$100`, no stale-close substitution, and no local "flat" row.

A stale position mark (last updated more than seven days ago) is treated the
same as a missing mark: the verified close is used with an explicit reason, or
the liquidation fails.

### 4.2 Failure matrix

| Failure | Detection | Behaviour | Operator-visible state |
| --- | --- | --- | --- |
| Missing position mark, verified close exists | `current_price` null/zero | Sell at the verified close; append `[LIQUIDATION_PRICE_FALLBACK]` to the trade | Trade + warning log with the source date and price |
| Stale position mark, verified close exists | `last_updated` older than 7 days | Sell at the verified close; append `[LIQUIDATION_PRICE_FALLBACK] ... stale ...` | Trade + warning log |
| Missing/stale mark and no verified close | both lookups fail | Do **not** route an order; leave the position open | `AutomationLog` action `ERROR`, status `ERROR`, details `[LIQUIDATION_FAILED] ... position remains open; no flat state was recorded` |
| Router rejects/raises during the liquidation | exception or terminal order status | Record `[LIQUIDATION_FAILED]`; continue liquidating the rest of the book | `ERROR` row plus an `ORDER_EXEC` summary with `FAILED for <tickers> ... require operator action` |
| Web/API manual liquidation has a failed ticker | `OrderRouter.last_liquidation_failures` | Return HTTP 500 with `success=False`, `failed_tickers`, and the positions still open | Response plus the `ERROR` audit row; it must not report a successful flat book |
| Partial exit still working | broker reports `PARTIALLY_FILLED` | Keep the order open (`is_settled=False`); poll it on the next pass | `Trade.status=PARTIALLY_FILLED`, remains in the pending/reconciliation set |
| Partial exit ends in cancel/expiry/rejection | terminal status with `filled_quantity > 0` | Apply only the filled slice once; leave the residual position and cash | `Trade.is_settled=True`; residual `Position` remains |
| Full exit completes | broker reports `FILLED` | Apply the final cumulative filled quantity once; never add each partial report | Position flat, cash updated once |

The liquidation summary distinguishes **closed**, **working** and **failed**
positions. It no longer reports "closed N" when a position is still open.

### 4.3 Partial-fill example

Sell 10 shares at `$100`:

* first broker report: `PARTIALLY_FILLED`, 4 filled,
* the row stays `PARTIALLY_FILLED`, `is_settled=False`, and is polled again;
* if the remainder fills at 10 total: position goes to 0, cash increases by
  `$1,000` once;
* if the order is cancelled after the 4-share slice: position becomes 6, cash
  increases by `$400` once, and the order is terminal.

This is the "retry/reconcile, not done" contract. A partial fill is never
silently marked flat and never double-settled.

---

## 5. Tests and gate

New regression suite: `trading/tests/test_risk_hardening.py`.

| Area | Tests |
| --- | --- |
| Gap stress | QQQ, QLD and TQQQ each at -8 %, -15 %, -25 %; exact equity, quantity, cash and gross assertions; next plan remains valid |
| Breaker baseline present | Trip at exactly 5 %, pending BUY cancelled, BUY signal purged, new BUY blocked, ordinary/forced SELL allowed |
| Breaker baseline missing | Fail closed (`triggered=True`, `baseline_missing=True`), audit `ERROR`, BUY blocked; both the shared risk manager and the AutoTrader path |
| Breaker cooldown/re-arm | Same-day recovery stays tripped; a new calculation date clears and allows a BUY again |
| Kill switch | Engage blocks entry, emergency liquidation still closes the position, audit is written, reset allows a new entry |
| Stale/missing liquidation quote | Verified-close fallback with explicit reason; no-quote case stays open with `[LIQUIDATION_FAILED]`; no false flat |
| Manual liquidation API | Failed ticker returns HTTP 500 with `success=False` and the position remains open |
| Partial exit | Partial remains working and is retried; full fill settles once; cancel leaves the correct residual position and cash |

Existing tests were extended, not weakened. The shared risk gate now cancels
in-flight buys at the broker as well as locally; the two breaker paths were
aligned; liquidation failures are explicit.

Gate run in this worktree:

```text
python manage.py check                                  -> no issues
python manage.py makemigrations --check --dry-run       -> No changes detected
python manage.py test trading portfolio                 -> Ran 787 tests ... OK
```

No new model field or migration was introduced.

---

## 6. Remaining limitations

* **A single daily bar cannot capture the intraday path.** It cannot show the
  sequence of gaps, a gap through a halt, or the spread paid at the open. The
  stress matrix applies the gap to the held mark and sizes the next target from
  the resulting equity; it is not a tick-by-tick liquidation simulation.
* **The target fund is not gapped in the matrix.** The specified stress is a
  down-gap in the held fund, financed by selling that fund. A simultaneous
  *upward* gap in the target between sizing and fill can exceed the 0.3 % cash
  cushion. The pre-trade cash/margin gate would reject or reduce that buy; it is
  not modeled as a guaranteed fill.
* **The verified-close fallback can be old.** It is explicit and audited, but
  using a close from an earlier session is not the same as a live quote. In a
  real halt/news event the operator must decide whether to accept that price or
  wait; the code does not invent a fresher one.
* **Liquidation is still an order, not a guarantee.** A broker can reject,
  delay, partially fill, or work an exit across sessions. The code keeps the
  residual position and reconciles it, but only the broker can prove a fill.
* **A failed liquidation leaves the position open by design.** The system
  surfaces `[LIQUIDATION_FAILED]` and does not mark flat; an operator or the
  next broker sync must resolve it.
* **Breaker cooldown is date-based.** A calculation date is the cycle's date,
  not an exchange-session timestamp. An operator running mixed time zones or
  manual cycles must treat the `triggered_at` and audit timestamps as
  authoritative.
* **The kill switch is not a substitute for broker-side stops.** When the
  process or network is down, no local switch can send an order. The existing
  broker/exchange protections and the 23/5 policy remain the outer layer.
* **Partial-fill tests use a synthetic executor.** They pin the local lifecycle
  (working, terminal partial, residual cash/position) but not a specific
  broker's fill granularity or fees.
