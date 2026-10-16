# Original User Request

## 2026-10-09T17:53:14Z

# Teamwork Project Prompt: The Orchestrator Returns
Working directory: c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1

## STRICT TOKEN & INTERNET RULES (CRITICAL)
Your token quota is strictly monitored. To avoid the RESOURCE_EXHAUSTED crash you suffered yesterday, you MUST follow these rules:
1. DO NOT scan the entire project directory or read heavy files.
2. Read `C:\Users\ka\.gemini\antigravity\brain\bd876166-a23f-403d-aded-7c074a4c3bce\architecture_map.md` FIRST to understand the exact file locations.
3. Be modest with your tool calls. Use targeted `grep` and PowerShell searches instead of `view_file` on 1,000-line files.
4. DO NOT do 50 infinite loops. Limit your optimization cycles to what is absolutely necessary.

## The Mission
Your previous Mega V3 strategy delivered exceptional returns. Your goal now is to coordinate your swarm to squeeze out even more Alpha and lower the Max Drawdown without ruining the 500% returns. 
1. Optimize the entry/exit logic in `historical_simulator.py` and `momentum_calculator.py`.
2. Find bugs and edge cases.
3. Rapidly prototype and run backtests using `scratch/run_sim.py` to verify your new Alpha.
4. Deliver the final, mathematically superior Mega V4 logic.

## 2026-10-09T17:57:24Z

# Teamwork Project Prompt: The Orchestrator Returns
Working directory: c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1

## STRICT TOKEN & INTERNET RULES (CRITICAL)
Your token quota is strictly monitored. To avoid the RESOURCE_EXHAUSTED crash you suffered yesterday, you MUST follow these rules:
1. DO NOT scan the entire project directory or read heavy files.
2. Read `C:\Users\ka\.gemini\antigravity\brain\bd876166-a23f-403d-aded-7c074a4c3bce\architecture_map.md` FIRST to understand the exact file locations.
3. Be modest with your tool calls. Use targeted `grep` and PowerShell searches instead of `view_file` on 1,000-line files.

## The Mission
Your previous Mega V3 strategy delivered exceptional returns. Your goal now is to coordinate your swarm to squeeze out even more Alpha and lower the Max Drawdown without ruining the 500% returns. 
1. Optimize the entry/exit logic in `historical_simulator.py` and `momentum_calculator.py`.
2. Find bugs and edge cases.
3. Rapidly prototype and run backtests using `scratch/run_sim.py` to verify your new Alpha.
4. Deliver the final, mathematically superior Mega V4 logic.

## 2026-10-14T15:46:37Z

Use a very large team of agents to repair, debug, and polish the Python/Django algorithmic trading system: unpack and synchronize the repository from the internal Git object store onto this new machine, fix the web trading interface and automated trading daemon (Alpaca paper trading / local execution), eliminate trading bugs and runtime crashes, and deliver a polished UI with verified trade execution.

Working directory: K:\Student\Documents\Move everything\Algorithmic-trading-in-python
Integrity mode: development

## Requirements

### R1. Repository & Environment Restoration
Extract the complete codebase from the repository git object store (`Project-1` tree containing `trading/`, `portfolio/`, `momentum_trader/`, `scratch/`), configure a fresh Python virtual environment on this machine, and establish working database connectivity.

### R2. Autotrader & Web Trading Execution
Ensure the autotrader background process (`manage.py run_autotrader`) starts cleanly and runs continuously without crashing. Fix trade submission and order routing in the web interface so buy and sell orders (via Alpaca paper trading / simulated ledger) execute immediately and persist to the database with accurate position sizing and risk controls.

### R3. Dashboard UI Overhaul & Polish
Overhaul and polish the frontend dashboard (`portfolio.html` / Django templates) to provide real-time portfolio metrics (holdings, equity, PnL, open orders, win rate) with clear trade confirmation feedback and responsive visual styling.

## Acceptance Criteria

### Environment & Repository
- [ ] Complete codebase (`trading/`, `portfolio/`, `momentum_trader/`, `scratch/`) is fully unpacked and active in the working tree.
- [ ] Python environment is initialized with all dependencies installed and runnable.
- [ ] Django database migrations and seeds run without error.

### Autotrader & Trading Execution
- [ ] Autotrader process (`manage.py run_autotrader`) executes continuously without unhandled exceptions.
- [ ] Web dashboard allows placing buy and sell orders, persisting trades to the database and adjusting portfolio balances immediately.
- [ ] Stop-loss, trailing ratchet stops, and position sizing logic execute properly during simulations and live/paper cycles.

### UI & Polish
- [ ] Web application runs on `localhost:8000` (or specified port) with no JavaScript or styling errors.
- [ ] UI provides real-time portfolio stats, interactive trade placement controls, order history, and active position cards.

### Verification
- [ ] Automated end-to-end test executes a simulated trade cycle through both the web API and autotrader engine, verifying account balance updates.
- [ ] Django test suite runs and passes.

## 2026-10-14T15:53:59Z

I dont see any other agents running

## 2026-10-14T15:57:30Z

CRITICAL USER REQUIREMENT UPDATE:
The user has provided high-priority specific constraints and acceptance criteria:
1. Target is ZERO BUGS across all components.
2. Strategy Stress-Testing: The user requires the trading strategy to be tested repeatedly — at least 25 backtests/simulations across diverse market windows, historical periods, and regimes — to empirically confirm that it protects capital, does not lose money, produces consistent positive returns, and handles all edge cases without unhandled exceptions or math crashes.
3. UI Polish & Sizing: Overhaul the frontend UI to make it look clean, modern, properly sized, responsive, and aesthetically pleasing.
4. Single-User / No Login: This is strictly a personal local app for the user, so ensure seamless direct access without requiring authentication/login hurdles.
5. All updates have been mirrored into prompt_draft.md. Ensure these requirements are incorporated into the Orchestrator's master plan and verification rubrics.

## 2026-10-14T16:28:34Z

The laptop restarted and the server resumed. Requirements installation in .venv is COMPLETE (all packages installed). Root codebase is unpacked and verified. Please resume orchestrator and worker operations immediately for Milestone 2 (Autotrader & Web Trading Execution), Milestone 3 (UI Polish & Single-User Access), and Milestone 4 (25x Strategy Stress Tests).

## 2026-10-14T16:30:47Z

MILESTONE 1 VERIFIED:
`python manage.py check` succeeded with exit code 0: "System check identified no issues (0 silenced)".
All dependencies (Django 6.1.2, snaptrade-python-sdk 13.0.37, pandas 3.0.6, numpy 2.5.4, massive 2.8.0, websockets 17.2, psycopg2-binary 2.9.13) are installed in `.venv`.
The root project structure is unified and verified.
Proceed immediately to Milestone 2 (Worker M2: Autotrader daemon resilience & Web trade routing) and Milestone 3 (Worker M3: UI Overhaul & Personal Single-User Mode).

## 2026-10-14T16:57:28Z

MILESTONE 4 STRESS-TEST RESULTS:
The 25-scenario strategy stress test suite (`scratch/stress_test_25.py`) was executed across the full 2-year historical database (33,426 price bars):
- Total Scenarios: 25 / 25 PASSED (0 FAILED).
- Full Year Baseline: +542.54% return, MaxDD 26.01%, Sharpe 2.99.
- Full Year with Slippage: +311.41% return, MaxDD 26.26%.
- Concentrated 3-Position Swarm: +400.49% return.
- Extended 200-Day Macro Trend: +447.24% return.
- Diverse windows (Q1/Q2/Q3/Q4, 30/60/90/120/180/252 days) all completed with 0 unhandled exceptions, zero math crashes, and confirmed capital protection.
Please inform the Project Orchestrator and Victory Auditor to incorporate these verified results into Milestone 4.

## 2026-10-14T17:18:24Z

Status check: Milestone 5 automated E2E trade cycle tests and all 46 test cases have completed with 100% pass rate. Please proceed with orchestrator victory claim and independent victory audit.

## 2026-10-16T17:18:02Z

Use a very large team of agents. An orchestrator coordinates ~30 subagents across ~10 verification and build stages. Each stage has strict objective testing gates; if any stage fails its criteria or regresses, the orchestrator rolls back, re-hypothesizes, and iterates until the solution is bulletproof.

Empower the agent team with full mathematical and quantitative freedom to discover, engineer, backtest, stress-test, and deploy **Strategy V6**: a next-generation autonomous trading engine designed to produce the highest possible net monetary return and compounding alpha across both short-term market fluctuations and multi-year macro trends.

The team has complete creative license to explore novel alpha factors, emergent signals, hybrid trend/momentum/mean-reversion mechanics, alternative volatility models, and innovative exit dynamics — whatever makes the most money through rigorous empirical testing, while eliminating the drawdown and noise vulnerabilities of prior iterations.

Working directory: `k:\Student\Documents\Move everything\Algorithmic-trading-in-python`
Integrity mode: development

---

## High-Level Objectives

### 1. Alpha Discovery & Core Trading Engine
- Explore and implement the most profitable quantitative edge: investigate momentum, multi-timeframe trend structures, volume dynamics, volatility expansion, statistical arbitrage, and novel emergent factors.
- Design position sizing and portfolio allocation models that dynamically adapt to market volatility and portfolio capital without arbitrary ticker limits.
- Develop exit strategies that solve the fundamental tension between protecting capital from noise and letting winning runners compound exponentially (capturing multi-bagger moves like V4's +12k gain while cutting losses cleanly).

### 2. Execution Safeguards & Anti-Churn Architecture
- Enforce rock-solid trade execution guardrails: eliminate rapid-fire churn loops on stopped-out symbols, prevent naked shorting, ensure atomic OCO order cancellation, and account accurately for in-flight orders and broker cash/margin debit balances.
- Ensure seamless interoperability with the existing Django architecture, background autotrader daemon, and SnapTrade Alpaca live/paper brokerage integration.

### 3. Iterative 10-Stage Build & Verification Pipeline
- Structure the workflow across ~10 distinct phases (Factor Discovery -> Architecture -> Exit Calibration -> OMS Guardrails -> Broker Sync -> Historical Backtesting -> Walk-Forward Optimization -> Adversarial Chaos Testing -> UI Telemetry -> Full Regression Certification).
- If any stage fails its verification tests or underperforms benchmarks, roll back changes to that stage and explore alternative quantitative hypotheses.

---

## Acceptance Criteria

### Profitability & Alpha Standards (Empirical Backtesting 2020–2026)
- [ ] Backtested across multi-year historical data, delivering superior compounding returns that beat the SPY benchmark by a significant alpha margin (>= 20% annual alpha).
- [ ] Profit Factor is >= 2.0 with a strong Win Rate (>= 55%).
- [ ] Maximum historical portfolio drawdown is strictly controlled (<= 12.0%) across all market regimes (bull, bear, sideways consolidation, and high-volatility shocks).
- [ ] High reward-to-risk ratio: Average winning trade significantly exceeds average losing trade (payoff ratio >= 2.0).

### Chaos & Adversarial Robustness
- [ ] Survives extreme market stress conditions (e.g., -10% overnight gaps, multi-day ticker halts, high-frequency intraday whipsaws, and small account capital constraints) without fatal errors or unhedged exposure.
- [ ] Zero runaway order loops or duplicate order bursts in rapid-fire mode.

### System & Engineering Integrity
- [ ] 100% pass rate across the complete Django test suite (`python manage.py test trading portfolio`).
- [ ] Zero database lockups or unhandled exceptions in the autotrader execution loop.
- [ ] Strategy V6 is cleanly integrated into the web UI, settings panel, and real-time telemetry dashboard.
- [ ] Production healthcheck endpoint on Render reports healthy with active autotrader monitoring.

## 2026-10-16T17:27:49Z

User Directive: Silence all intermediate status updates to the user. Proceed silently through all 10 stages without sending intermediate progress messages until the entire Strategy V6 project is 100% completed. At completion, produce comprehensive artifacts detailing the quantitative stats, performance metrics, and operational architecture, followed by a final summary.
