# Contributing

This repository runs two locked trading models: **V8** (cross-sectional momentum,
the live book) and **V10.1** (leveraged-ETF rotation, selectable). Contributions
are welcome when they preserve each model's auditability and do not silently
change its mathematics.

## Golden rules

1. **Do not change trading rules in a cleanup or UI branch.** V8's ranking,
   regime vote, vol target, beta caps and 3.50x ceiling are locked in
   `trading/services/strategy_v8.py`; V10.1's regime ladder, 200-day SMA
   buffer, 20-day volatility thresholds and 1.0x cash policy are locked in
   `trading/services/strategy_v10.py`.
2. **Do not mix issue fixes with documentation or formatting changes.** Keep
   reviewable concerns separate.
3. **Never commit secrets or runtime state.** `.env`, `db.sqlite3`, `tmp/`,
   `scratch/`, `.agents/`, `logs/`, and `data/` must stay untracked.
4. **Do not trust a green dashboard over the tests.** Run the canonical suite
   before and after changes.
5. **Preserve existing work.** Do not delete unfamiliar files unless you can
   prove they are dead or the owner asked for their removal.

## Development setup

```powershell
py -3.15 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.lock
Copy-Item .env.example .env
# Fill in local-only values. Never commit .env.
.venv\Scripts\python.exe manage.py migrate --noinput
.venv\Scripts\python.exe manage.py seed_v10_history
```

On macOS/Linux, replace `.venv\Scripts\python.exe` with `.venv/bin/python`.

## Required checks

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m ruff check trading portfolio momentum_trader
.venv\Scripts\python.exe -m mypy trading/services/process_lock.py trading/services/market_calendar.py
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test trading portfolio -v 1 --shuffle=1729
.venv\Scripts\pre-commit.exe run --all-files
```

`manage.py test trading portfolio` is the canonical suite: the `trading.tests`
package plus the root-level broker/UI regression modules. It covers the strategy
state machine, sizing, netting, broker sync gates, market calendar, data
readiness, signal hygiene, API contracts, security and template/CSS contracts.

Run both commands before opening a pull request; `manage.py check` must report
zero issues and the full suite must pass. To inspect the deployed runtime from
a shell without HTTP/TLS, `manage.py system_health` prints the `/health/`
payload and exits non-zero when the probe is degraded.

## Code standards

- Use `Decimal` for money, prices, quantities and portfolio values.
- Keep timezone handling explicit. Django stores UTC; market-session logic uses
  the New York calendar in `trading/services/market_calendar.py`.
- Keep strategy code pure where possible. Database reads belong in
  `engine_v8.py` / `engine_v10.py`, not in `strategy_v8.py` / `strategy_v10.py`.
- Route orders through `OrderRouter`; do not call broker clients directly from
  views.
- Do not add a new strategy selector. V8 (live) and V10.1 are the only
  selectable models.
- Keep module docstrings truthful. If a module is a legacy surface, mark it as
  such and link the relevant issue instead of implying it is the current model.

## Testing guidance

- Add regression tests to `trading/tests/` for canonical coverage.
- Use Django's test database; never point tests at the live `db.sqlite3`.
- Mock broker network calls. Tests must pass without live credentials.
- Treat the audit log as production data. Tests redirect audits to a temp
  runtime and must never append to `logs/trade_execution_audit.jsonl`.
- Do not assert on wall-clock times without controlling the clock or patching
  the relevant helper.

## Data and broker safety

- A broker-mode cycle must confirm position sync before sizing.
- A failed sync must skip the cycle; it must not fall back to local positions.
- A stale decision session or missing target quote must stop the cycle.
- Never place a live order from a test or a documentation script.
- Do not add live account numbers to fixtures, examples, screenshots or logs.

## Documentation standards

- Use relative links so the docs render correctly on GitHub and locally.
- Prefer current commands over historical commands.
- Mark historical documents clearly rather than deleting context silently.
- Do not paste real credentials, tokens, account IDs, or `.env` contents into
  Markdown.
- Update `README.md`, `PROJECT.md` and `docs/architecture.md` together when the
  system boundary changes.

## Issue workflow

Open issues use `critical`, `high`, and `medium` priority labels plus the
standard GitHub labels. Include:

- exact file path and line number;
- root cause;
- reproduction steps or failing scenario;
- expected versus actual behavior;
- the priority label.

Documentation must reflect the current code and test suite; do not leave fixed
issues listed as open.

## Review checklist

Before opening a pull request, confirm:

- [ ] `manage.py check` passes.
- [ ] `manage.py test trading portfolio -v 1 --shuffle=1729` passes.
- [ ] `git status` contains only the intended files.
- [ ] No `.env`, database, log, cache, `tmp/`, `scratch/`, or `.agents/` file is
      staged.
- [ ] V8 and V10.1 formulas and thresholds are unchanged unless explicitly in
      scope.
- [ ] Documentation links and commands are current.
- [ ] Secrets were not pasted into Markdown, fixtures or examples.
