# V8 live book — decay monitoring and written kill criteria

The live book is the research book (TOP_N=4, four beta caps, 3.50x gross
ceiling) run on the paper account. The audit says what it should do; this
document says when to stop believing it.

The monitor is `trading/services/v8_decay.py`. It is **read-only**: it never
trades, never writes a row, and never changes a setting. A `kill` verdict is a
written instruction for the operator, not an automatic liquidation.

Run it with:

```text
python manage.py v8_decay_report
python manage.py v8_decay_report --json
python manage.py v8_decay_report --since 2026-12-21 --no-replay
```

The live window starts at the first live V8 cycle, **Monday 2026-12-21
09:30 ET** (`V8_LIVE_START`). Equity snapshots before that date belong to the
previous V10.1 book and are excluded.

## The four criteria

| Key | Axis | Watch | Kill | Minimum sample |
|---|---|---|---|---|
| K1 | Live drawdown | live max drawdown ≤ −28% | live max drawdown ≤ −35% | 2 daily equity points |
| K2 | Live vs backtest | excess gap ≤ −10pp | excess gap ≤ −20pp | 20 daily equity points |
| K3 | Slippage drift | mean exec cost > 2× model | mean exec cost > 3× model | 8 measured fills |
| K4 | Capacity | equity ≥ 80% of $10M | equity > $10M | one equity point |

Overall status is the worst of the four: `kill` > `watch` > `ok` >
`insufficient_data`. A criterion reports `insufficient_data` until its minimum
sample exists; the report never invents a number it cannot measure.

### K1 — Drawdown

Peak-to-trough drawdown of the live daily equity series since go-live. The
backtest's own worst drawdown is −25.85% (`BACKTEST_MAX_DD_PCT`); the watch
line sits just beyond it at −28% and the kill line at −35%.

### K2 — Tracking gap

Cumulative live return minus the replay's return over the same dates, minus
the gap the friction model predicts (`friction_at(nav)["drag_pp"]` per year).
The live book pays realistic financing and the cost curve; the backtest paid
2.5% financing and 2.5bp/side. The residual is the "excess gap":

```text
excess_gap_pp = (live_return_pct - backtest_return_pct) - (-drag_pp * years)
```

Watch at ≤ −10pp, kill at ≤ −20pp, after 20 daily equity points. If the replay
does not cover the live window, K2 stays `insufficient_data` with a reason.

### K3 — Slippage drift

Realized execution cost per side against `v8_friction.cost_bps_at(nav)`. The
stored `slippage_bps` is measured against the decision close, which includes
the overnight gap between the close and the next open — that gap is exposure,
not cost. The like-for-like number is the fill against the session open (the
arrival price): `exec_bps = slippage_bps - gap_bps`. Fills without an open bar
are counted as `no_open` and excluded from the mean, never folded in as zero.

Watch at > 2× the model, kill at > 3×, after 8 measured fills. If more than
half of the fills have no usable reference, the measurement itself is broken
and the criterion is at least `watch`.

### K4 — Capacity ceiling

Equity against the audit's $10M capacity ceiling (`CAPACITY_CEILING`). Watch at
≥ 80% of the ceiling, kill above it. The engine already fails closed above the
ceiling; this criterion is the written record of that boundary.

## What to do on a verdict

- **watch** — keep trading, re-read the criterion detail, and check the
  underlying data (equity snapshots, fills, replay) before the next cycle.
- **kill** — stop the V8 book (disable auto-trading on the target portfolio),
  record the date and the criterion that fired, and do not restart until the
  cause is understood and written down.

## Tests

`trading/tests/test_v8_decay.py` pins the thresholds, the status precedence,
the drawdown/tracking/slippage/capacity maths, the daily-equity collapse, the
end-to-end report and the management command.
