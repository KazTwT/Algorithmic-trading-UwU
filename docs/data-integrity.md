# Data integrity: corporate actions, adjusted continuity, and fill reconciliation

Strategy V10.1 reads four adjusted daily closes (QQQ, TQQQ, QLD, BIL), computes
SMA200 and the 20-day volatility ladder, and sizes the next session's rotation.
A split or dividend that is present in the raw series but absent from the
adjusted series changes those indicators silently. A broker fill that never
reaches the local ledger changes cash and positions from the other side.

This document describes the read-only guards added in `trading/services/data_integrity.py`,
the management command `python manage.py data_integrity_report`, and the
fail-closed behavior wired into `V10Engine.plan()`.

The V10.1 signal rules are unchanged: RTH-close signals, SMA200 with the 1.25%
re-entry buffer, the 20/60-day volatility ladder, session-N close -> session-N+1
open, and cash-only 1.0x gross exposure. The 23/5 policy defaults are also
unchanged.

---

## 1. Price-history guard

### What is checked

For every adjacent pair of daily bars in the diagnostic window (350 calendar
days, the same window readiness already uses):

```
raw_return   = raw_close[t] / raw_close[t-1] - 1
adjusted_ret = adjusted_close[t] / adjusted_close[t-1] - 1
```

Only rows with positive raw and adjusted closes participate in pair-wise
detection. Missing or non-positive adjusted closes are still reported by the
existing readiness checks (`missing_adjusted`, `invalid_close`).

### Detection rules and thresholds

| Rule | Threshold | Finding | Blocks V10? |
| --- | --- | --- | --- |
| Raw split-sized move | `abs(raw_return) >= 30%` | corporate-action candidate | only if the adjusted series is not continuous |
| Adjusted continuity | `abs(adjusted_return) <= 20%` | the adjusted series is continuous through the event | no |
| Valid split | raw move >= 30%, adjusted move <= 20%, and adjusted return is not a statistical outlier | `split` (informational) | no |
| Broken / unapplied split | raw move >= 30% and adjusted move also >= 30% (same jump) | `discontinuity` | yes |
| Inconsistent adjustment | raw move >= 30% and adjusted move is large but not the same jump | `inconsistent_adjustment` | yes |
| Adjusted-only jump | adjusted move >= 30% with no raw split | `discontinuity` | yes |
| Statistical outlier | adjusted return more than `8` standard deviations from the prior `60` returns, with at least `30` prior samples, and at least `10%` in absolute size | `discontinuity` | yes |
| Dividend | adjusted return is 5 bps to 15% below the raw return, with no raw jump | `dividend` (informational) | no |
| Unexplained adjustment change | adjusted return is more than 25% above/below the raw return without a split | `adjustment_mismatch` | yes |

The constants are exported from `trading.services.data_integrity`:
`CORPORATE_ACTION_RAW_MOVE`, `SPLIT_ADJUSTED_MAX_MOVE`,
`DISCONTINUITY_ABS_MIN`, `DISCONTINUITY_SIGMA`, `RETURN_LOOKBACK`,
`MIN_SAMPLES`, `DIVIDEND_MIN_GAP`, `DIVIDEND_MAX_GAP`, and
`ADJUSTMENT_SUSPECT_GAP`.

### Interpreting the three corporate-action cases

1. **Valid 2-for-1 split.** Raw close falls about 50%; adjusted close continues
   normally. The detector emits an informational `split` finding with an
   implied adjustment factor of about 2.0. SMA200 and vol20 are computed from
   the continuous adjusted series and are unaffected.
2. **Unapplied/broken split.** Raw close falls about 50% and the adjusted close
   repeats the same 50% fall. From daily closes this is indistinguishable from
   an unexplained one-bar gap, so it is marked `discontinuity` and V10 refuses
   the ticker. The adjusted close is never repaired by copying the raw close.
3. **Dividend.** The raw close has no jump; the adjusted close is lower by the
   ex-dividend amount from the ex-date onward. The detector reports `dividend`,
   not `split`. The adjusted total-return series is allowed to continue.

### Fail-closed behavior

`V10Engine.plan()` runs the audit for `ASSET_TICKERS = (TQQQ, QLD, QQQ, BIL)`
before it computes the decision. If any ticker has a suspect finding, the plan
returns:

```python
{
    "ready": False,
    "data_ready": False,
    "decision_ready": False,
    "message": "suspect price history for QQQ: ...; refusing to rebalance (fail closed)",
    "allocations": {},
    "targets": [],
    ...
}
```

The host does not fall back to cash, does not drop the offending dates, and
does not substitute the raw close. A suspect ticker therefore blocks the whole
plan until the history is re-fetched correctly or an operator resolves it.
SPY is display-only and is not part of the V10 decision gate.

---

## 2. Fill reconciliation

### Sources

* **Alpaca:** closed orders returned by `AlpacaClient.list_orders()`; filled
  quantity and average fill price are normalised into `BrokerFill` records.
* **SnapTrade:** account orders returned by
  `account_information.get_user_account_orders_v2()`; filled quantity and
  execution price are normalised into `BrokerFill` records.

Both paths are read-only. Reconciliation never calls an order endpoint and
never creates or edits a `Trade` or `TradeFill`.

### Matching

Broker fills are grouped by broker order id and matched to local `Trade` rows by:

* `Trade.external_order_id`
* `Trade.snaptrade_order_id`
* `TradeFill.external_fill_id`

Execution slices under one broker order are aggregated (quantity-weighted
average price) before comparison.

### Findings

| Code | Meaning | Severity |
| --- | --- | --- |
| `missing_local_fill` | broker fill has no local Trade/TradeFill; no Trade is created | error |
| `missing_broker_fill` | local filled Trade has a broker id but the broker feed has no such order | warning |
| `missing_local_fill_row` | local Trade exists but has no `TradeFill` rows | warning |
| `quantity_mismatch` | local filled quantity differs from broker quantity | error |
| `fill_rows_quantity_mismatch` | `Trade.filled_quantity` differs from the sum of its `TradeFill` rows | error |
| `price_mismatch` | local price differs from broker fill price beyond the tolerance | error |
| `side_mismatch` | local BUY/SELL differs from broker side | error |
| `ticker_mismatch` | local ticker differs from broker fill ticker | error |
| `cash_drift` | local `Portfolio.current_cash` differs from broker cash | error |

Default tolerances:

* quantity: `0.000001` shares (fractional-share precision)
* price: `5` basis points
* cash: `$0.01`

Paper orders with locally generated ids (`ORD-...`, `PAPER-...`) are not
reported as missing at a broker. A broker fill is evidence only: the operator
must decide how to repair the ledger, and the repair is an explicit manual
action rather than an automatic "fix".

---

## 3. Running the report

The command opens the configured database but performs only reads. For a
production snapshot, copy `db.sqlite3` to a scratch file first and point the
process at the copy:

```powershell
Copy-Item db.sqlite3 scratch/db-integrity.sqlite3
$env:USE_SQLITE = "1"
$env:SQLITE_PATH = "scratch/db-integrity.sqlite3"
python manage.py data_integrity_report --date 2026-12-01
```

Common invocations:

```powershell
python manage.py data_integrity_report
python manage.py data_integrity_report --json
python manage.py data_integrity_report --tickers QQQ,TQQQ,QLD,BIL --date 2026-12-01
python manage.py data_integrity_report --portfolio "Paper" --broker snaptrade
python manage.py data_integrity_report --portfolio "Paper" --broker alpaca --since 2026-12-01
python manage.py data_integrity_report --portfolio "Paper" --broker snaptrade --broker-cash 250123.45
```

### Sample text output

```text
Data integrity report (read-only)
Suspect histories: QQQ
  QQQ: SUSPECT
    - 2026-11-20 discontinuity: raw and adjusted close both jumped (-40.00% / -40.00%) with no continuous adjusted series; unexplained gap or unadjusted split
  TQQQ: ok (corporate actions: 2026-11-10 split)
  QLD: ok
  BIL: ok

Fills (snaptrade): 3 broker fill(s), 2 local trade(s), 1 error(s), 1 warning(s)
  cash local=250000.00 broker=249995.00 drift=5.00
  [error] missing_local_fill: broker fill BRK-778 for TQQQ BUY 10 @ 52.10 has no matching local Trade or TradeFill; no Trade was created
  [warning] missing_broker_fill: local Trade #41 (QLD) is filled but broker feed has no order BRK-741
```

### Sample JSON (abridged)

```json
{
  "generated_at": "2026-12-01T21:15:00Z",
  "suspect_histories": ["QQQ"],
  "histories": {
    "QQQ": {
      "ticker": "QQQ",
      "suspect": true,
      "findings": [
        {
          "code": "discontinuity",
          "day": "2026-11-20",
          "severity": "error",
          "detail": "raw and adjusted close both jumped ..."
        }
      ],
      "corporate_actions": []
    }
  },
  "fills": {
    "broker": "snaptrade",
    "ok": false,
    "findings": [
      {
        "code": "missing_local_fill",
        "severity": "error",
        "message": "broker fill BRK-778 ... has no matching local Trade or TradeFill; no Trade was created"
      }
    ],
    "cash": {
      "local": "250000.00",
      "broker": "249995.00",
      "drift": "5.00"
    }
  }
}
```

---

## 4. Limitations

* Daily closes alone cannot distinguish a genuinely unadjusted split from an
  unexplained one-bar gap of the same magnitude. Both are marked suspect and
  fail closed.
* Splits smaller than the raw-move threshold (for example 6-for-5) may not be
  detected as corporate actions. A corresponding adjusted jump is still
  caught by the discontinuity guard when it is large enough.
* A reverse split produces a large upward raw move; it is treated the same way
  (adjusted must be continuous).
* Dividends are detected only as a difference between raw and adjusted returns.
  Special dividends larger than the configured dividend band are reported as
  adjustment mismatches. Return-of-capital and other distributions are not
  classified individually.
* The statistical guard uses a trailing 60-return window with at least 30
  samples. A structural market regime change can look like an outlier; V10
  fails closed rather than guessing.
* The guard cannot see intraday corporate-action announcements, symbol
  changes, mergers, or a broker's own corporate-action ledger.
* Broker reconciliation depends on the broker's order-history window. Use
  `--since` and a sufficiently long SnapTrade `--days` window to cover the
  ledger being audited.
* Fractional-share rounding and broker commission treatment can produce small
  differences. The tolerances above are configurable in `reconcile_fills()`.
* Reconciliation surfaces mismatches; it does not decide the accounting
  treatment. A missing fill is deliberately not inserted automatically.

---

## 5. Operator runbook: suspect history

1. **Do not trade the ticker.** A suspect history already makes
   `V10Engine.plan()` return `ready=False` with an empty allocation map. Do not
   bypass the gate by editing the database in place.
2. **Copy the database and run the report read-only.** Use
   `data_integrity_report --json` against the copy so no live write occurs.
3. **Identify the event.** Check the finding date, raw return, adjusted return,
   and implied factor. A valid split has a raw jump and a continuous adjusted
   series. A discontinuity has both series jumping, or an adjusted jump with no
   raw event.
4. **Re-fetch from a trusted provider.** Fetch both raw OHLC and the provider's
   adjusted close for the affected date range. Never fill an adjusted close by
   copying the raw close, and never hand-edit a single row to make the guard
   pass.
5. **Verify continuity.** Re-run the report. A repaired split should show an
   informational `split` finding (or no finding, depending on the provider's
   history) and `suspect=false`. SMA200 and vol20 must be computed from the
   repaired adjusted series.
6. **Resolve with a second person when the event is ambiguous.** If a large
   raw move cannot be tied to a documented split or dividend, leave the ticker
   blocked and escalate rather than trading through it.

## 6. Operator runbook: unreconciled fill

1. **Do not create the missing Trade by hand.** Capture the broker order id,
   ticker, side, quantity, price and timestamp from the report.
2. **Compare with the broker statement and the local order history.** A broker
   fill with no local row is a `missing_local_fill`; a local filled trade with
   no broker order is `missing_broker_fill`.
3. **Check cash separately.** A quantity/price mismatch usually explains a
   cash difference. If `cash_drift` remains after the fills are explained,
   escalate to the accounting owner.
4. **Repair only through the normal, audited reconciliation workflow.** The
   diagnostic command itself never writes. Record the operator decision and the
   evidence (order id, fill id, statement date) with the manual adjustment.
5. **Re-run reconciliation** until `ok=true` and the cash drift is explained,
   then run the V10 plan again. A price repair must go through the price-history
   re-fetch path, not through the fill ledger.
