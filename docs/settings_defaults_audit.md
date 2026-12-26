# SystemSettings defaults audit (TASKS.md item 22)

Every `SystemSettings` field default checked against the live engine: V8
(cross-sectional momentum, the live book since 2026-12-21). Strategy V10.1 was
retired on 2026-12-25 ([v10_retirement.md](v10_retirement.md)); the V10.1-only
fields (`slot_*`, `overnight_*`) were removed with it. A default is "sane" when
a fresh install cannot trade by accident and the risk numbers are sized for a
3.5x-leveraged book.

## Fixed

### 1. V8 ran the retired V5 per-position exits intraday

`AutoTraderService.evaluate_rapid_fire_ticks` skipped the V5 ATR / trailing /
take-profit / momentum-death rules only when `strategy == "v10"`.  With the
live settings (`strategy='v8'`, `rapid_fire_enabled=True`) every V8 holding was
still evaluated by those rules every 3 seconds.  That is the source of the
2–3 share DIS/CBOE BUY/SELL churn in trades 37–46 (2026-12-22/23).

Fix: the live engine owns its exits (V8 the rebalance grid), so the V5 block
is skipped for `v8` (the `v10` branch was removed with the retirement).
Guard: `trading/tests/test_rapid_fire_v10_exits.py` covers the V8 engine
with a fixture that the V5 hard stop would liquidate (fails without the fix).

### 2. `circuit_breaker_drawdown_pct` default 5.00% → 10.00%

The breaker halts every BUY order for the rest of the day when the portfolio
drops that much from the prior close.  V8 headline series (`results/headline4_returns.csv`,
2260 sessions, 2.05% daily vol, worst day −12.78%):

| threshold | sessions | share |
|---|---|---|
| 5% | 34 | 1.50% |
| 6% | 18 | 0.80% |
| 8% | 5 | 0.22% |
| 10% | 2 | 0.09% |
| 15% | 0 | 0.00% |

5% is a 2.4-sigma day — ~4 trips a year, each blocking the buy legs of a
rebalance.  10% is 4.9-sigma and still catches a broken feed or a crash.  The
`check_circuit_breaker` docstring claimed 15%; corrected to the configured
threshold.  Migration `trading/0029_alter_circuit_breaker_default`.

Live row: `circuit_breaker_drawdown_pct` was still 5.00 (copied from the old
default when the row was created) — updated to 10.00 on 2026-12-24.

## Checked and left alone

| field | default | why it is fine |
|---|---|---|
| `auto_trading_enabled` | False | nothing trades on a fresh install |
| `rapid_fire_enabled` | False | opt-in |
| `kill_switch_active`, `circuit_breaker_triggered` | False | clean state |
| `short_selling_enabled` | False | shorts off; all `max_short_*` inert |
| `market_hours_only` | True | regular session only |
| `auto_kill_switch_on_anomaly` | True | runaway-order guard on |
| `execution_mode` | broker | safe because `auto_trading_enabled` is False and `AutoTraderService.__init__` downgrades to paper when no broker credentials exist |
| `strategy` | v8 | the only choice; the live row is v8 |
| `max_portfolio_margin_ratio` | 1.00 | generic ceiling; V8 defers to `V8Config.gross_ceiling` 3.50x via `RiskGuardrailService._v8_limits` |
| `max_position_pct_portfolio` | 30.00 | V8 per-name cap 0.875x comes from `V8Config` (top_n 4) |
| `max_capital_per_stock` | 300000 | not binding at the live $108k equity |
| `max_signals` | 10 | V8 holds 4 names |
| `stop_loss_pct` / `profit_target_pct` / `trailing_stop_pct` | 4.50 / 12.00 / 3.50 | retired V5 exits; after fix 1 the engine does not read them |
| `slippage_alert_cap_bps` | 25 | alert only |
| `low_bandwidth_mode` | True | cache-first |
| `developer_mode` | False | off |
| `execution_interval_minutes` | 15 | live row uses 5 |
| `rapid_fire_interval_seconds` / `rapid_fire_mode` | 3 / hybrid | fine |

## Tests

`trading/tests/test_settings_defaults.py` pins the money switches, the
session-only defaults, the 10.00% breaker default, and the 5%-does-not-trip /
10%-does-trip behaviour.  Full suite: 2032 tests OK.
