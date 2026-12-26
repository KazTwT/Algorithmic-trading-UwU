# Data-integrity report

`python manage.py data_integrity_report` prints a read-only reconciliation of the
live book: app ledger vs broker snapshot, fill completeness, audit-log coverage,
the stored V8 panel and the index-membership mask. It complements
`check_data_integrity` (the fast pre-deploy gate) with the slower cross-checks.
Nothing in the report writes a row.

## Usage

```
python manage.py data_integrity_report                 # one line per check + counts
python manage.py data_integrity_report --json          # full report as JSON
python manage.py data_integrity_report --fail-on-issues  # exit non-zero on WARN/FAIL
```

The command exits non-zero on any `FAIL` check; `--fail-on-issues` also fails on
`WARN`. The JSON payload is
`{"generated_at", "status", "counts": {"OK", "WARN", "FAIL"}, "checks": [...]}`
where each check is `{"name", "status", "detail", "data"}` and `status` is the
worst of its checks.

## Checks

| Check | What it compares | WARN / FAIL when |
|---|---|---|
| `app_vs_broker_equity` | App portfolio equity vs the broker snapshot | Any portfolio differs beyond tolerance (WARN). |
| `ledger_identity` | `cash + positions_value` vs `total_value` per portfolio | Any row does not add up (WARN). |
| `fills` | Filled trades carry a fill quantity and price; settled trades are filled | Missing fill data, overfilled, or settled-without-fill (WARN). |
| `audit_log` | Last `CYCLE_RUN` age, 24h `ERROR` rows, 30d `ORDER_EXEC` vs filled trades | Any `ERROR` in 24h or last cycle older than 72h (WARN). |
| `panel_freshness` | Last stored panel session vs the expected decision session | Panel behind the expected session (WARN). |
| `stale_prints` | Active index members whose newest bar is behind the last session | Any active member behind (WARN). |
| `universe_coverage` | Active index members with a bar on the last session | Coverage below 95% (WARN). |
| `adjusted_prices` | Null/non-positive `adjusted_close`; adjusted/close ratio jumps >5% over 30 sessions | Null adjusted close or a scale jump (WARN); non-positive adjusted close (FAIL). |
| `zero_quantity_positions` | Positions still stored with quantity 0 | Any flat row (WARN). |
| `leverage` | V8 target book gross exposure vs `V8Config().gross_ceiling` | Gross above the ceiling or non-positive equity (FAIL). |

## Related

- `trading/services/data_integrity.py` — the checks (`build_report`).
- `trading/management/commands/data_integrity_report.py` — the command.
- `check_data_integrity` — the fast ledger/settings audit run before deploys.
