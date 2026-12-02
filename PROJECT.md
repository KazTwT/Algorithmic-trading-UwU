# Project Charter: Strategy V10.1

## Status

**Active production model:** Strategy V10.1, a cash-only leveraged-ETF
rotation over QQQ, TQQQ, QLD, and BIL.

**Locked:** the V10.1 mathematical rules, target ladder, and risk policy.

**Not active:** the retired V5/V6/V7 multi-stock momentum scanner, the S&P 500
universe roadmap, and the removed scratch research suite.

This document is the project charter. It explains what the repository is for,
where the boundaries are, and which modules own which responsibilities. It is
not a strategy backtest and it does not override the locked rules in
`trading/services/strategy_v10.py`.

## Mission

Run one auditable ETF rotation model that:

- makes a decision from a completed QQQ session close;
- executes the resulting target at the next session open;
- holds at most one of QQQ/TQQQ/QLD/BIL at a time;
- never borrows against the brokerage account;
- refuses to trade on stale prices, unconfirmed broker positions, or missing
  history;
- keeps a local, inspectable ledger and an append-only trade audit trail.

## Non-goals

- Cross-sectional stock screening or a multi-stock momentum book.
- Short selling, pairs trading, options, or account-level margin.
- Per-name discretion layered on top of the V10.1 regime.
- Backtest-driven threshold changes without a documented audit.
- A multi-tenant SaaS product. The current UI is a single-operator desktop
  dashboard.

## System boundaries

| Boundary | Responsibility |
|---|---|
| `trading/services/strategy_v10.py` | Pure regime state machine and target weights. Locked rules. |
| `trading/services/engine_v10.py` | Read stored bars, replay the state machine, size whole-share targets, expose `plan()`. |
| `trading/services/autotrader.py` | Cycle orchestration, sync gates, rebalance, risk checks, automation logs. |
| `trading/services/order_router.py` | Order validation, netting, broker/paper routing and open-order lockout. |
| `trading/services/v10_history.py` | V10 data readiness, diagnostics and on-demand backfill. |
| `trading/services/risk_manager.py` | Cash/margin ceiling, concentration, duplicate-order and kill-switch gates. |
| `trading/services/snaptrade_client.py` | SnapTrade connection, portfolio sync and order execution. |
| `trading/services/alpaca_client.py` | Alpaca account/position sync and order execution. |
| `portfolio/models.py` | Portfolio, Position, Trade, fills, snapshots and ledger accounting. |
| `trading/views.py` | Dashboard, signals, settings, broker sync and operational APIs. |
| `trading/templates/trading/` | Bootstrap dashboard and operator pages. |
| `momentum_trader/` | Django settings, URL routing, WSGI/ASGI and deployment hooks. |
| `trading/tests/` | Canonical regression suite. |

## Data flow

```text
Yahoo daily bars / seed_v10_history
              |
              v
     trading_pricedata (PriceData)
              |
              v
  V10Feed / regime replay (engine_v10)
              |
              v
   plan(): one target allocation + whole shares
              |
              v
 AutoTraderService.rebalance()
              |
       sells first, then buys
              |
              v
 OrderRouter -> paper ledger or Alpaca/SnapTrade
              |
              v
 Portfolio / Position / Trade / TradeFill
              |
              v
 Dashboard, AutomationLog, audit JSONL
```

## Locked operating invariants

1. **One target.** The strategy output is a target allocation, not a ranked
   list of stocks.
2. **No account margin.** Gross target is capped at 1.0x. TQQQ/QLD provide fund
   leverage; the account does not borrow.
3. **Completed sessions only.** A live partial bar must not be stored or used
   as a close.
4. **Fresh decision session only.** If the latest stored QQQ session is not the
   expected completed session, the cycle refuses to rebalance.
5. **Confirmed broker state only.** A broker-mode cycle must sync positions
   before sizing. A failed sync is not permission to trade on local values.
6. **One net order per ticker.** The router collapses duplicate ticker rows,
   sells before buying, and skips sub-threshold deltas.
7. **Open orders lock the symbol.** A pending, submitted, triggered or
   partially filled order prevents a second order for that ticker.
8. **No secrets or runtime state in Git.** `.env`, `db.sqlite3`, `tmp/`,
   `scratch/`, `.agents/`, `logs/`, and `data/` remain untracked.

## Runtime environments

| Environment | Purpose |
|---|---|
| Local paper | Django development server plus `run_autotrader`; local SQLite ledger. |
| Local tests | Django test database, mocked broker/network paths, canonical `trading.tests`. |
| Broker-connected | Alpaca or SnapTrade portfolio sync and order routing. Requires explicit credentials and operator confirmation. |
| Render | Gunicorn + WhiteNoise + optional PostgreSQL or persistent SQLite disk. |

## Quality gates

Every change must pass:

```powershell
.venv\Scripts\python.exe manage.py check
.venv\Scripts\python.exe manage.py test trading portfolio -v 1 --shuffle=1729
```

Documentation-only changes should leave `manage.py check` clean. Trading-rule
changes additionally require a scorecard update and explicit operator review.

## Retained legacy surfaces

The repository still contains a few legacy surfaces that are intentionally not
removed by documentation work:

- S&P 500 universe seeding/hydration at daemon boot (issue #3).
- Signals page momentum columns and legacy labels (issue #8).
- Root-level `trading/tests_*.py` broker/UI regression modules outside the
  canonical `trading.tests` package.
- `trading-ui-ux-spec.md`, retained as a historical design reference.

These are tracked. They are not evidence that the retired scanner is the
current product model.

## Open operational risks

Cross-process rebalance locking is enforced on every rebalance, batch and
pending-order path. Audit-log isolation, legacy universe hydration, history
backfill gaps, post-close readiness, buying-power display, sync freshness and
legacy UI items are tracked separately in GitHub. Cross-process locking is no
longer an open operational risk.

Do not mix issue fixes into documentation-only changes.

## Change policy

- Preserve V10.1 formulas and thresholds unless a separate strategy review
  explicitly approves a change.
- Keep strategy, execution, data and UI responsibilities in their current
  modules.
- Prefer small, test-backed changes over broad rewrites.
- Never add a credential, live account number, or real `.env` value to a
  tracked file.
- Update this charter and the README when architecture or operating policy
  changes.
