# 23/5 asymmetry: buy the overnight drift, never sell a rotation into a dip

Status: **opt-in execution policy, pending live measurement.** This document
describes the fourth overnight mode, `guarded_entries`, and the tightened
rotation-sell floor in the existing `guarded` mode. It does not change the V10.1
signal, sizing, the cash-only (`$0` margin) rule, or the execution-quality
measurement. The production default remains `overnight_execution_mode = "off"`.

See [`docs/23-5-execution-economics.md`](23-5-execution-economics.md) (T1) for
the break-even analysis behind this policy, and
[`docs/23-5-overnight.md`](23-5-overnight.md) for the market-structure facts
(20:00-20:30 ET window, 20:00-21:00 maintenance pause, limit-only night book).

---

## 1. What changed

The 23/5 policy now has four modes. `guarded_entries` is the asymmetric pilot
the T1 evidence pointed at: it takes the **entry** side of the overnight drift
and leaves the **exit** side for the regular session.

| Mode | Entries (BUY) | Rotation SELL | RISK_OFF SELL | Default |
|---|---|---|---|---|
| `off` | no | no | no | **yes** |
| `exits_only` | no | yes (0.50 % floor) | yes (2.00 % / 300 bps) | no |
| `guarded` | yes (0.50 % cap) | yes, but only at/above the RTH close (0.00 % floor) | yes (2.00 % / 300 bps) | no |
| `guarded_entries` | yes (0.50 % cap) | **deferred to 09:30** | yes (2.00 % / 300 bps) | no |

`off` and `exits_only` are unchanged. The only change to `guarded` is the
rotation-sell floor: it used to accept a bid up to 0.50 % below the last RTH
close; it now requires the bid (and therefore the limit) to be **at or above**
the last RTH close. A dip below the close must not fill; cancel/re-arm at 09:30
is the correct outcome.

`guarded_entries` additionally refuses every non-risk rotation SELL before any
quote or router work. A RISK_OFF SELL is not a rotation sell in this vocabulary:
it is a risk decision and keeps the wide exit budget.

---

## 2. Limit-price table

Let `C` be the last verified regular-session (RTH) close. All prices are
limit-only, `DAY`, `extended_hours=True`; no bracket, OCO, OTO, stop, or
trailing stop is ever sent.

| Leg | Mode | Limit price | Rejection rule |
|---|---|---|---|
| BUY entry | `guarded`, `guarded_entries` | `min(ask, C x 1.005)` rounded down to the cent | `ask > C x 1.005` → `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE` |
| BUY entry | `exits_only`, `off` | none | `OVERNIGHT_EXITS_ONLY` / `OVERNIGHT_DISABLED` |
| BUY risk cover | any enabled mode | `min(ask, C x 1.02)` | uses the risk-exit budget (V10.1 never sends this) |
| Rotation SELL | `guarded` | `max(bid, C)` rounded up to the cent | `bid < C` → `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE` |
| Rotation SELL | `guarded_entries` | none (deferred) | `OVERNIGHT_EXIT_DEFERRED`; no router call |
| Rotation SELL | `exits_only` | `max(bid, C x 0.995)` rounded up | `bid < C x 0.995` → `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE` |
| RISK_OFF SELL | `exits_only`, `guarded`, `guarded_entries` | `max(bid, C x 0.98)` rounded up | `bid < C x 0.98` → `OVERNIGHT_PRICE_OUTSIDE_TOLERANCE` |

Other gates apply to every accepted leg (unchanged):

* mode must be enabled and the window must be the 20:00-20:30 ET entry window;
* the close must be a *proven* RTH close;
* the quote must be two-sided, sane, timezone-aware, and at most 60 s old;
* the spread must be ≤ 75 bps for an entry/normal exit, or ≤ 300 bps for a
  RISK_OFF exit;
* top of book must show at least `min(qty, 100)` shares on the touch side;
* quantity must be a positive integer.

The 0.00 % rotation floor is deliberately not the entry tolerance. Buying a
small premium to the close is the point of the entry gate; selling a small
discount to the close is exactly the dip the owner does not want to take. The
two sides are asymmetric because T1 found the economics are asymmetric.

---

## 3. Exact configuration keys

`SystemSettings` fields (all already present; no new numeric keys are required):

| Key | Default | Meaning |
|---|---|---|
| `overnight_execution_mode` | `"off"` | `off`, `exits_only`, `guarded`, or `guarded_entries` |
| `overnight_entry_tolerance_pct` | `0.50` | BUY cap above the last RTH close |
| `overnight_exit_tolerance_pct` | `2.00` | RISK_OFF SELL floor below the last RTH close |
| `overnight_max_spread_bps` | `75` | Entry / normal-exit spread cap |
| `overnight_exit_max_spread_bps` | `300` | RISK_OFF exit spread cap |

Enable the asymmetric pilot with:

```text
overnight_execution_mode = "guarded_entries"
overnight_entry_tolerance_pct = 0.50
overnight_exit_tolerance_pct = 2.00
overnight_max_spread_bps = 75          # T1 pilot suggestion: 25
overnight_exit_max_spread_bps = 300
```

The settings screen exposes the new value as **“Guarded entries (buy only)”**
and shows the short explanation that rotation sells are deferred to 09:30 while
RISK_OFF exits keep the wide budget. `resolve_config()` accepts the new mode;
an unknown string still resolves to `off`.

The window constants are unchanged: entry 20:00-20:30 ET, cancel at 20:30 ET,
re-arm for 09:30 ET.

---

## 4. Execution-service behaviour

`OvernightExecutionService` derives `is_risk_exit` from the plan regime
(`regime == "RISK_OFF"`). With `guarded_entries` it checks a rotation SELL
**before** fetching a quote, calling `assess_order()`, or calling the router:

1. Non-risk SELL → skip with `OVERNIGHT_EXIT_DEFERRED`; no order is left
   working overnight.
2. RISK_OFF SELL → continue to the wide exit gates (2.00 % / 300 bps).
3. BUY with no deferred funding sell → continue to the normal entry gates.

Because V10.1 is cash-only with `$0` margin, a BUY whose funding SELL was
deferred is then skipped by the existing `SELL_LEG_FAILED` rule. A standalone
BUY that is already funded by available cash is still routed. This preserves
the existing fail-closed funding discipline instead of inventing night leverage.

At 20:30 the normal `maintain()` reconcile runs. A deferred sell created no
trade, so there is nothing new to cancel; any unrelated night order is still
cancelled exactly as before. The policy is re-armed for the 09:30 regular cycle,
which executes the unchanged V10.1 target.

---

## 5. Expected effect on a dip-recovery night

Suppose the RTH close is `$100.00`, the plan would sell a position into that
rotation, and the night bid is `$99.70` at 20:05 but the price recovers to
`$100.10` by the 09:30 open.

| Mode | Night result | Morning result |
|---|---|---|
| `off` | no night order | sell at the open |
| `exits_only` | **fills** at ~`$99.70` (inside the old 0.50 % floor) | already sold at the low |
| `guarded` (old floor) | **fills** at ~`$99.70` | already sold at the low |
| `guarded` (new floor) | refused; cancel/re-arm at 09:30 | sell near the recovered open |
| `guarded_entries` | rotation sell deferred before the router | sell near the recovered open |

The avoided loss is the difference between the night print and the recovered
open, net of the spread the morning order would have paid anyway. In the table
that is about `$0.40` per share before costs. On the other side, if the night
move continues lower and never recovers, deferring the exit gives up the chance
to sell at the night price. That is the deliberate trade: T1 measured the
exit/de-risking subset as the worst overnight subset (mean net −10.6 bps,
median −24.6 bps), while the entry-from-cash subset was the only one with a
positive mean, positive median, and a confidence interval excluding zero
(+57.3 bps mean net, +34.5 bps median, 70 % win rate, 20 observations).

T1's break-even analysis is the reason the policy is asymmetric rather than
“trade every rotation early”:

* Single entry legs break even at quoted night spreads of roughly 39-47 bps for
  TQQQ/QLD entry days, versus modelled 6-8 bps spreads.
* Half of all switches do not cover even a 2 bps spread after cost.
* De-risking sells have a negative mean and a worse median; they need a risk
  justification, not an expected-return one.
* A 0.50 % entry tolerance keeps 63-80 % of entry events and most of the
  conditional edge. Loosening it to 1.00 % lowers the conditional edge, and
  tightening to 0.25 % rejects too many entries for a low-frequency rotation.
* The 75 bps entry cap is a broken-market circuit breaker, not an economic
  threshold. The T1 pilot suggestion is 25 bps; that remains an operator choice
  and is not changed by this work.

This mode is **opt-in pending measurement**. The production default stays
`off`. Before any default change, collect at least 20-30 live night fills per
leg and compare the realised night price with the 16:00 RTH close and the next
open, including fill rate, partial fills, skip-code mix, and any order still
open at 20:30. If the live cash-entry edge is not positive after real spreads,
adverse selection, and partial fills, leave the mode `off`. The burden of proof
is on enabling, not on staying off.

---

## 6. Tests

Synthetic quotes and a fake router; no broker calls. New coverage lives in
`trading/tests/test_overnight_asymmetry.py`, with existing policy/execution
fixtures updated only where the new 0.00 % guarded sell floor intentionally
changes the expected fill.

| Test | Asserts |
|---|---|
| `GuardedEntriesModeTests` | mode is in `OVERNIGHT_MODES`; `enabled`, `allows_entries`, `defers_rotation_sells`, `allows_risk_exits`; `resolve_config` accepts it |
| `test_buy_at_plus_030_pct_is_allowed` | BUY at close +0.3 % is a bounded LIMIT with `extended_hours=True` |
| `test_rotation_sell_is_deferred_even_with_a_perfect_quote` | rotation SELL → `OVERNIGHT_EXIT_DEFERRED`, no limit |
| `test_risk_off_sell_still_uses_the_wide_exit_budget` | RISK_OFF SELL at −1.5 % is allowed |
| `test_buy_still_refuses_a_chase` | BUY above +0.50 % is refused |
| `test_bracket_is_still_prohibited` | bracket/OCO refused with `extended_hours=True` |
| `GuardedSellFloorTests` | `guarded` rotation SELL at −0.3 % refused; at +0.1 % allowed; RISK_OFF keeps 2.00 % / 300 bps |
| `ExistingModeBehaviourTests` | `off` refuses everything; `exits_only` keeps its original 0.50 % sell floor and still refuses BUYs |
| `test_deferred_rotation_sell_never_reaches_the_router` | no router call when deferred; 20:30 reconcile cancels nothing new; window is re-armed |
| `test_guarded_entries_still_routes_a_standalone_buy` | a funded standalone BUY is still routed |
| `test_risk_off_sell_is_routed_with_the_wide_cap` | RISK_OFF SELL reaches the router at the wide floor |
| existing `test_bracket_with_extended_hours_is_rejected` / `test_bracket_with_extended_hours_is_refused_locally` | router and Alpaca adapter still refuse bracket with `extended_hours=True` |

Quality gate for this change:

```text
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test trading portfolio
```

---

## 7. Non-goals

* No change to the V10.1 RTH-close signal, SMA200 + 1.25 % buffer, 20-day
  volatility ladder, or session-N close → N+1 open timing.
* No change to sizing, the 25-slot ladder, or the cash-only `$0` margin rule.
* No change to `Trade.is_overnight`, the slippage fields, or the
  execution-quality measurement.
* No change to the production default (`off`), the 20:00-20:30 window, the
  20:30 cancel, or the 09:30 re-arm.
