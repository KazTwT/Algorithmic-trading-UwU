# Execution quality: realized slippage

V10.1 decides at the completed regular-session (RTH) close and executes at the
next open. The strategy, the 23/5 policy defaults, the SMA200 + 1.25 % buffer,
the 20-day volatility ladder, and the 99.7 % cash sizing are unchanged. This
document covers the measurement added around that unchanged path: what
slippage means, where the prices are recorded, how to query the realized cost,
and what still cannot be measured.

## Definition

For every filled trade three prices are recorded:

| Price | Meaning |
| --- | --- |
| `decision_reference_price` | The price the signal decided against. For V10.1 this is the verified RTH close used for sizing and the target allocation. A caller may instead record the submit-time quote and must label it in `decision_reference_source`. |
| `submit_reference_price` | The limit price sent to the broker. For a market order this is the market reference the router handed to the executor. |
| `filled_price` | The broker's actual average fill for the trade. |

Realized slippage is signed and side-aware. **Positive always means cost**, so a
buy filling above its reference and a sell filling below its reference both
produce a positive number:

```
BUY : slippage_bps = (fill - reference) / reference * 10000
SELL: slippage_bps = (reference - fill) / reference * 10000
```

The three stored measures on each trade are:

* `decision_slippage_bps` — fill versus the decision reference,
* `submit_slippage_bps` — fill versus the submit reference,
* `slippage_bps` — the primary measure: `decision_slippage_bps` when a decision
  reference exists, otherwise `submit_slippage_bps`.

`slippage_source` records which reference produced the primary number:
`decision`, `submit`, or `unknown`. `slippage_session` records `regular` or
`overnight`.

### Missing references are `unknown`, never zero

If neither reference exists, `slippage_bps` is `NULL`,
`slippage_source` is `unknown`, and the trade still appears in every report as
an unknown count. No price is synthesized from `price`, the daily bar, the
previous fill, or a default. A genuinely measured 0 bps remains a real 0.

## Data path

### Regular session (RTH close -> next open)

1. `trading/services/engine_v10.py::V10Engine.plan()` sizes the target against
   the verified RTH closes from `latest_quotes()` and exposes each target price
   in `plan["targets"]`.
2. `trading/services/autotrader.py` builds `decision_references`
   (`ticker -> RTH close`) from the engine's verified `latest_quotes()` map, so
   a leg that sells an old holding is measured against the same session close,
   and passes it to `OrderRouterService.rebalance()`.
3. `OrderRouterService.rebalance()` sends each leg through
   `OrderRouterService.route_order(..., decision_reference_price=...)`. It
   stores that value on the ledger row together with the submit reference
   (`limit_price`, or the market reference when the order is a market order).
4. The broker executor reports the fill on the same `Trade` row
   (`filled_price`, `filled_quantity`). Paper-market fills go through
   `Trade.record_filled_trade()`.

If a caller does not supply a decision reference, `rebalance()` falls back to
the same canonical close it prices the order from (`latest_close_price`) and
still labels the source `rth_close`. If that close is missing, the row stays
unknown.

### Guarded 23/5 overnight window

`trading/services/overnight_execution.py` already receives the plan's verified
`prices` mapping (`ticker -> (session, RTH close)`). When it submits a night
leg it passes that close to `route_order` as `decision_reference_price` and
records the gated limit price as the submit reference. The fill then comes from
the broker's night-session reconciliation. `is_overnight=True` causes the
session to be stored as `overnight`, so overnight fills appear in their own
report bucket instead of being mixed with the 09:30 book.

### Persistence hook

`trading/signals.py` listens to `Trade` and `TradeFill` post-save events. When a
trade reaches `FILLED` or `PARTIALLY_FILLED`, or a broker slice fill is
appended, `trading/services/execution_quality.py::recompute_trade_quality()`
computes and persists the measures. This is the guarantee that every fill path
— paper ledger, broker sync, pending-order evaluator, and overnight
reconciliation — gets a quality record. The hook uses a queryset update, so it
cannot recurse.

For partial fills the actual average is the broker-reported `filled_price`;
when a broker only reports slices, the quantity-weighted average of the
`TradeFill` rows is used:

```
average_fill = sum(fill_price * fill_quantity) / sum(fill_quantity)
```

## Stored fields

Migration `portfolio/0011_trade_decision_reference_price_and_more.py` adds these
nullable columns to `Trade`:

* `decision_reference_price`, `decision_reference_source`
* `submit_reference_price`
* `decision_slippage_bps`, `submit_slippage_bps`, `slippage_bps`
* `slippage_source`, `slippage_session`, `slippage_alerted`

Migration `trading/0022_systemsettings_slippage_alert_cap_bps.py` adds the
configurable cap.

## Aggregate report and query

The Python API is
`trading.services.execution_quality.aggregate_execution_quality()`. It accepts
`portfolio`, `ticker`, `session` (`regular`/`overnight`), and `since` filters and
returns an overall bucket plus buckets by ticker, by session window, and by
ticker + session. Each bucket contains:

* `count` — measured fills,
* `unknown` — fills without a reference (counted, never folded in as zero),
* `mean_bps`, `median_bps`, `p95_bps`,
* `max_bps`, `min_bps`,
* `breaches` — fills above the configured cap,
* `cap_bps`.

The operator query is a management command:

```powershell
python manage.py execution_quality_report
python manage.py execution_quality_report --ticker TQQQ --session overnight
python manage.py execution_quality_report --since 2026-12-01 --json
```

Sample output from the synthetic test fixture in
`trading/tests/test_execution_quality.py` (two regular buys, one overnight sell,
one fill with no reference):

```
Execution quality (cap 25 bps; positive = cost)
overall: n=3 unknown=1 mean=20.00 median=20.00 p95=30.00 max=30.00 breaches=1

By session window:
  overnight: n=1 unknown=0 mean=10.00 median=10.00 p95=10.00 max=10.00 breaches=0
  regular: n=2 unknown=1 mean=25.00 median=25.00 p95=30.00 max=30.00 breaches=1

By ticker:
  BIL: n=1 unknown=0 mean=10.00 median=10.00 p95=10.00 max=10.00 breaches=0
  QQQ: n=0 unknown=1 mean=n/a median=n/a p95=n/a max=n/a breaches=0
  TQQQ: n=2 unknown=0 mean=25.00 median=25.00 p95=30.00 max=30.00 breaches=1
```

A synthetic per-trade record after the signal runs:

```
BUY TQQQ: decision_reference_price=100.0000 submit_reference_price=100.0000
          filled_price=100.2000 decision_slippage_bps=20.0000
          submit_slippage_bps=20.0000 slippage_bps=20.0000
          slippage_source=decision slippage_session=regular

BUY QQQ : decision_reference_price=None submit_reference_price=None
          filled_price=101.0000 slippage_bps=None
          slippage_source=unknown slippage_session=regular
```

`--json` emits the aggregate structure with Decimals as strings.

## Cap and alert behavior

`SystemSettings.slippage_alert_cap_bps` defaults to **25 bps** and is validated
by `resolve_alert_cap_bps()`; a missing or non-positive value falls back to 25.
It is editable in Settings → Execution → Slippage alert; `save_settings` clamps
the posted value to 1–1000 bps and keeps the stored value when the input is
empty, malformed or non-positive.

When the primary `slippage_bps` is strictly greater than the cap:

* a `WARNING` line is written to the `execution_quality` logger, and
* an `AutomationLog` row is created with `action="ORDER_EXEC"`,
  `status="WARNING"`, and a `[ExecutionQuality] SLIPPAGE CAP BREACH` message
  naming the side, ticker, fill, reference, bps, cap, and session window.

`slippage_alerted` makes the alert idempotent, so a broker reconciliation that
saves the same fill repeatedly does not spam the log. An unknown fill produces
no cap alert because there is no measured number to compare.

Missing references are marked in the durable record (`slippage_bps NULL`,
`slippage_source = unknown`) and counted as `unknown` in every report bucket. A
debug log line records the gap. No warning is raised at that moment because a
broker can persist a filled row before the router attaches its references; the
later reconciliation either makes the fill measurable or leaves the
`unknown` marker in place.

The cap is an observability threshold only. It does not block, resize, or
cancel an order, and it does not change any V10.1 or 23/5 default.

## Tests

`trading/tests/test_execution_quality.py` uses only synthetic venues and ledger
rows — no broker network call and no live order. It covers:

* a buy filling above its decision reference (positive cost),
* a sell filling below its decision reference (positive cost),
* a missing reference (stored `unknown`, `NULL`, not 0),
* partial fills using the quantity-weighted actual average,
* an end-to-end overnight fill measured against the night plan's RTH close,
* the RTH router recording the decision close and submit reference,
* cap-breach alerting and a configurable cap,
* the aggregate report's mean/median/p95, unknown count, ticker and session
  grouping.

## Limitations

* A broker reports an average fill per order. Without per-print venue data the
  measurement cannot separate spread, market impact, queue position, or a
  deliberate price improvement within one order.
* `TradeFill` slices are used for partial-fill averages, but most live paths
  only persist the broker's aggregate `filled_price`; slice-level venue
  timestamps and liquidity flags are not guaranteed.
* A decision reference is only as good as the verified close. Pre-23/5 legacy
  rows without provenance, and any session where the close is missing, are
  recorded as unknown rather than inferred.
* Trades created before this migration have no quality record. Historical
  backfill is intentionally not attempted because the original submit and fill
  references were never stored.
* Manual orders, bracket children, and stop/trailing orders do not have a
  V10.1 decision close. They are measured against the submit reference when the
  router recorded one, otherwise they remain unknown.
* The report is per trade, not per share-weighted portfolio cost. A very small
  fill and a very large fill carry the same weight in the mean/median.
* `p95` is a nearest-rank percentile. On small samples it is the largest or
  near-largest observation, not an interpolated estimate.
* Fees, commissions, borrow, and financing are already modelled separately by
  `trading/services/execution_costs.py`; "slippage" here is price only.
* The primary measure uses the decision reference when available. It therefore
  blends the overnight gap (decision close to submit) with the execution gap
  (submit to fill); the two components are retained in `decision_slippage_bps`
  and `submit_slippage_bps` for any further decomposition.
