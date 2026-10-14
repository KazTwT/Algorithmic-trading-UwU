# Project: Algorithmic Trading System Repair, Debug & Polish

## Architecture
The system is a Python/Django autonomous quantitative trading platform with local simulated execution and optional broker integration (SnapTrade / Alpaca paper trading).

### Architecture Boundaries & Data Flow
1. **Repository & Environment Layer**:
   - Project Root: `trading/`, `portfolio/`, `momentum_trader/`, `scratch/`, `manage.py`, `db.sqlite3`.
   - Runtime: Python 3.15.0 virtual environment (`.venv`) with pre-built binary wheels for Django 6.1, pandas, numpy, psycopg2-binary, massive, snaptrade-sdk.
   - Persistence: SQLite database containing 33,306 historical price records across 67 S&P 500 stocks.
2. **Trading Engine & Execution Layer**:
   - `trading/services/autotrader.py` (`AutoTraderService`): Background autonomous scanning, multi-factor momentum screening, position sizing, and order generation.
   - `trading/management/commands/run_autotrader.py`: Daemon CLI entrypoint with continuous execution, connection pooling, and error trapping.
   - `portfolio/models.py` (`Portfolio`, `Position`, `Trade`): Real-time portfolio ledger with cash debits/credits, cost basis updates, and valuation recalculation.
   - `trading/views.py`: Web API order routing supporting both simulated paper ledger execution and broker fallback.
3. **Risk Management & Quantitative Strategy**:
   - `trading/services/momentum_calculator.py`: Multi-horizon Trend Sharpe, linear regression $R^2$ exponential linearity, Wilder's ADX(14), and Volatility Contraction Pattern (VCP).
   - `trading/services/historical_simulator.py`: Mega V4 asymmetric Chandelier trailing ratchet stops (tightening to 20% on >=300% runners, 25% on >=100%, 30% on >=30%), intraday gap-down fill modeling, and dynamic slot allocation.
4. **User Interface & Visual Polish Layer**:
   - `trading/templates/trading/dashboard.html` & `portfolio_detail.html`: Clean, modern, responsive financial dashboard with real-time portfolio metrics (Holdings, Equity, PnL, Open Orders, Win Rate), Quick Trade Placement widget, Active Position Cards, and live Order History table.
   - `portfolio.html`: Standalone interactive dashboard preview matching the modern aesthetic with simulated live ticks and order interaction.
   - Access Control: Single-user, seamless direct local access without login/authentication hurdles.
5. **E2E & Stress Verification Layer**:
   - Automated End-to-End Trade Cycle Test: Web API trade submission -> DB balance deduction -> Autotrader cycle execution -> Web API trade sell -> DB balance restoration.
   - 25+ Window Strategy Stress-Testing: Repeated simulations across 25 diverse historical windows and market regimes verifying capital preservation, positive returns, and zero unhandled exceptions.

---

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| F01 | Repository Unpack to Root | Extract `trading/`, `portfolio/`, `momentum_trader/`, `scratch/` from `project-1/` directly into root working tree | M1 | R1, Survey E1 |
| F02 | Git Index Normalization | Clear dual-tree `Project-1/` / `project-1/` index collision, update `.gitignore` | M1 | R1, Survey E1 |
| F03 | Fresh Virtual Environment | Initialize clean `.venv` using Python 3.15, install all requirements from `requirements.txt` | M1 | R1, Survey E1 |
| F04 | Database Connectivity & Migrations | Deploy `db.sqlite3` with 33,306 price rows to root, verify migrations and seeds | M1 | R1, Survey E1 |
| F05 | Autotrader Daemon Loop Resilience | Fix `run_autotrader.py` and `autotrader.py` `while True` loop error trapping and connection health check | M2 | R2, Survey E2 |
| F06 | Empty Portfolio Deadlock Fix | Allow autotrader to execute cycles and auto-buy when portfolio has cash but 0 initial positions | M2 | R2, Survey E2 |
| F07 | Web Order Routing to Paper Ledger | Route `execute_trade`, signals, and sells to simulated paper ledger when in paper mode or broker offline | M2 | R2, Survey E2 |
| F08 | Execution Mode Overwrite Fix | Prevent `save_settings` from forcibly overriding user-selected paper mode to broker | M2 | R2, Survey E2 |
| F09 | Asymmetric Ratchet Stop Alignment | Align `autotrader.py` trailing stop with Mega V4 ratchet formula (tightening stops on big runners) | M2 | R2, Survey E2 |
| F10 | Dynamic Slot-Based Position Sizing | Divide available buying power across remaining open slots instead of 100% allocation to first stock | M2 | R2, Survey E2 |
| F11 | Dashboard Open Orders & Win Rate | Expose and render `open_orders_count`, `open_orders`, and realized `win_rate` on `dashboard.html` | M3 | R3, Survey E3 |
| F12 | Dashboard Quick Trade Placement Card | Interactive BUY/SELL order form on dashboard with ticker, shares, price estimate, and instant AJAX submit | M3 | R3, Survey E3 |
| F13 | Active Position Cards & Quick Actions | Render positions as modern cards with live P&L badges and 1-click Sell / Add buttons | M3 | R3, Survey E3 |
| F14 | Order History & Executed Trades Table | Render `recent_trades` on dashboard with timestamp, action badge, shares, price, and status | M3 | R3, Survey E3 |
| F15 | Standalone `portfolio.html` Overhaul | Overhaul root `portfolio.html` into interactive, responsive trading dashboard preview | M3 | R3, Survey E3 |
| F16 | Single-User / No Login Direct Access | Ensure all routes and views are accessible seamlessly without login/auth redirects | M3 | User Constraint |
| F17 | 25+ Window Strategy Stress Suite | Multi-window backtest harness running >=25 historical windows to confirm capital preservation & zero math crashes | M4 | User Constraint |
| F18 | Automated E2E Trade Cycle Test | Full simulated trade cycle test connecting Web API, Autotrader engine, and DB ledger assertions | M5 | Verification, Survey E3 |
| F19 | Full Django Test Suite Verification | Verify 100% pass across all Django unit and adversarial test suites | M5 | Verification |

---

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Repository & Environment Restoration | F01, F02, F03, F04: Unpack apps to root, normalize Git, fresh .venv, deploy db.sqlite3, verify check & migrations | none | DONE |
| M2 | Autotrader & Web Trading Execution Fixes | F05, F06, F07, F08, F09, F10: Fix daemon crash, empty portfolio deadlock, order routing, ratchet stops, slot sizing | M1 | DONE |
| M3 | Dashboard UI Overhaul & Single-User Access | F11, F12, F13, F14, F15, F16: Modern responsive dashboard, Quick Trade card, position cards, order history, no login | M2 | DONE |
| M4 | Strategy Stress-Testing (25+ Historical Windows) | F17: Run 25+ diverse backtest simulations, verify capital preservation, positive returns, zero math exceptions | M2 | DONE |
| M5 | E2E Verification & Test Suite Integration | F18, F19: Automated E2E trade cycle test and 100% passing Django test suite | M1, M2, M3, M4 | DONE |

---

## Interface Contracts

### 1. Web Trade Submission (`trading/views.py` ↔ `portfolio/models.py`)
- Endpoint: `POST /portfolio/<portfolio_id>/trade/`
- Request Parameters:
  - `ticker`: string (e.g. `"NVDA"`)
  - `trade_type`: string (`"BUY"` or `"SELL"`)
  - `quantity`: integer or decimal string (e.g. `"10"`)
- Response JSON:
  - `{"success": true, "message": "Successfully executed BUY 10 shares of NVDA at $120.00", "trade_id": 166}`
  - `{"success": false, "error": "Insufficient buying power..."}`
- Ledger Mutation:
  - `Trade.objects.create(status='FILLED', trade_type=..., quantity=..., price=..., filled_quantity=..., filled_price=..., filled_at=timezone.now())`
  - `trade.update_position()` immediately updates `Position.quantity`, `average_cost`, `Portfolio.current_cash`, and recalculates `Portfolio.total_value`.

### 2. Autotrader Background Daemon (`run_autotrader.py` ↔ `AutoTraderService`)
- Command: `python manage.py run_autotrader [--rapid-fire] [--interval <seconds>] [--max-iterations <int>]`
- Loop Invariants:
  - Inside `while True`: `connection.close_if_unusable_or_obsolete()` called at start of each cycle.
  - Comprehensive `try...except Exception as e:` wrapping cycle execution so transient errors never terminate the daemon.
  - Non-blocking execution: empty portfolios with cash (`current_cash >= 500.00`) trigger candidate screening and initial buy allocations.

### 3. Quantitative Risk & Trailing Ratchet Stops (`autotrader.py` ↔ `historical_simulator.py`)
- Trailing Stop Ratchet Specification:
  - Peak PnL $\ge 300\%$: $\min(20\%, \max(6\%, ATR\% \times 1.8 \times 100))$
  - Peak PnL $\ge 100\%$: $\min(25\%, \max(6\%, ATR\% \times 2.2 \times 100))$
  - Peak PnL $\ge 30\%$: $\min(30\%, \max(5\%, ATR\% \times 2.8 \times 100))$
  - Initial ($\text{PnL} < 30\%$): $\min(32\%, \max(4\%, ATR\% \times 3.0 \times 100))$
  - Ratchet Invariant: Trailing stops tighten strictly as unrealized profits compound.

---

## Code Layout
- Root: `K:\Student\Documents\Move everything\Algorithmic-trading-in-python\`
  - `manage.py`: Django management CLI with integrated autotrader support
  - `db.sqlite3`: Active SQLite database (33,306 price rows, 67 stocks)
  - `requirements.txt`: Python package dependencies
  - `portfolio.html`: Standalone interactive dashboard preview
  - `trading/`: Core trading app (views, models, autotrader, momentum calculator, templates)
  - `portfolio/`: Portfolio accounting app (views, models, ledger)
  - `momentum_trader/`: Django project settings, ASGI/WSGI configuration, URL routing
  - `scratch/`: Quantitative research, backtest runners, stress scripts, E2E test scripts
  - `.venv/`: Active Python 3.15 virtual environment
