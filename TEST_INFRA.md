# Strategy V7 Titan: Test Infrastructure & Verification Architecture (TEST_INFRA)

## 1. Overview & Test Philosophy
The **Strategy V7 Titan** algorithmic trading system requires institutional-grade verification to ensure zero mathematical contradictions, zero capital impairment below the $\$100,000.00$ baseline waterline, and robust execution safety across live, paper, and backtest environments.

The test infrastructure enforces a **Zero Dummy Assertion Policy**:
- Every test assertion verifies an exact mathematical property, operational invariant, state transition, or ledger balance.
- Dummy assertions (`assert True`, superficial string checks without quantitative verification) are strictly prohibited.
- Expected values are derived from primary authoritative sources: `ORIGINAL_REQUEST.md` (2026-10-24T20:39:49Z), `PROJECT.md` (orchestrator_4), and `raw_66_flaws.txt`.

---

## 2. The 4-Tier Verification Hierarchy

```
+-----------------------------------------------------------------------------------+
|                       TIER 4: REAL-WORLD MARKET SHOCK SCENARIOS                   |
| (Flash Crash, Overnight -15% Gap, 30d Choppy Grind, +250% Runner, Liquidity Freeze)|
+-----------------------------------------------------------------------------------+
                                         ^
                                         |
+-----------------------------------------------------------------------------------+
|                     TIER 3: CROSS-FEATURE PAIRWISE INTERACTIONS                   |
|  (Pyramid + Floor Defense, Bull Margin + Schmitt Drop, Short Alpha + Chop Clamp)  |
+-----------------------------------------------------------------------------------+
                                         ^
                                         |
+-----------------------------------------------------------------------------------+
|                     TIER 2: BOUNDARY & CORNER CASE MATRICES                       |
|   ($100k Floor, $100,500 Intraday Panic, $110k Margin Buffer, Zero Vol, Neg Cash) |
+-----------------------------------------------------------------------------------+
                                         ^
                                         |
+-----------------------------------------------------------------------------------+
|                        TIER 1: CORE FEATURE INVARIANTS                            |
|             (R1 Capital Architecture, R2 Pyramiding, R3 Margin/Regime, R4 Infra) |
+-----------------------------------------------------------------------------------+
```

### Tier 1: Feature Coverage (>= 5 Tests per Requirement R1-R4)
- **R1: Milestone-Gated Capital Architecture & Waterline Invariant**
  - Tranche 1 ($10,000 / 10%) Hyper-Lean Validation with bounded seed risk $R_{\text{seed}} \le \$1,500.00$.
  - Tranche 2 ($30,000 / 30%) Controlled Pilot Scaling gated by milestone expectancy.
  - Tranche 3 ($60,000 / 60%) Sacred Capital Reserve strictly ring-fenced.
  - Waterline Invariant: Capital Impairment Risk $Q_i \max(0, \bar{P}_i - \text{Stop}_i)$ vs MtM Drawdown Risk $Q_i(P_t - \text{Stop}_i)$.
  - Continuous linear sizing throttle $\theta(E_t) = \text{clip}\left(\frac{E_t - \$100k}{\$1.5k}, 0, 1\right)$.
  - Real-time continuous intraday floor monitoring at $\$100,500.00$.
  - 120-minute execution noise tolerance buffer ($\max(1.0\times\text{ATR}, 1.2\%)$) preventing premature whipsaw prunes.
- **R2: Hybrid Pyramiding Model (Blended Cost Anchor + Asymmetric Ratchet)**
  - Dynamic volume-weighted blended cost basis $\bar{P}_k = \frac{\sum N_i P_i}{\sum N_i}$.
  - Monotonic Global Floor Rule: $S_{\text{floor}}(k) = \max(S_{\text{floor}}(k-1), 1.01 \times \bar{P}_k)$ guaranteeing minimum $+1.0\%$ profit on deployed capital.
  - Asymmetric ATR Chandelier ratchets ($M_{1,2} = 3.0\times, M_3 = 2.5\times, M_{4,5} = 1.5-2.0\times\text{ATR}$).
  - Top-down de-leveraging on individual tranche breaches with $\bar{P}_{k-1}$ recalculation.
  - Full system liquidation signal on global floor breach.
  - Strict 30% single-stock mark-to-market concentration ceiling enforcement.
- **R3: Continuous Margin Schedule, Macro Regime & Short Alpha**
  - Continuous margin scaling $L(E_t) = 1.00 + 0.55\left[\frac{E_t - \$110k}{\$240k}\right]^{0.70}$ with 10% initial profit buffer ($1.00\times$ below $\$110k$).
  - 2% de-leveraging hysteresis band ($\Delta H = 0.02$) preventing thrashing on transient market dips.
  - Daily Reg T margin debit interest carry deduction (7.5% annual rate on net borrowed capital).
  - Dual-band Schmitt trigger hysteresis on RHI (Bull $\ge 75 / < 70$, Bear $< 45 / \ge 50$).
  - Explicit $S_{\text{Trend}}$ piecewise formula, parabolic breadth scaling, and volume RVOL.
  - Single-stock short alpha screener ($\text{MRS} < -5.0, \text{CMF} < -0.05$, half-notional sizing, $1.5\times\text{ATR}$ stops, locate verification).
  - Choppy regime clamp: max gross exposure clamped to $0.80\times$ (20% mandatory cash buffer).
- **R4: Backtesting Veracity, Settlement & Operational Infrastructure**
  - Elimination of artificial floor clamping (`max(100000, equity)`) in backtests and simulators.
  - Pessimistic intra-bar stop executions ($\min(\text{Open}, \text{Stop})$ on gap downs, Low evaluated before High).
  - Institutional cost modeling: 5.0 bps slippage, SEC/FINRA transaction fees, empirical $R_f = 4.50\%$.
  - Standalone daemon management command decoupled from `trading/apps.py` with OS-level exclusive file lock (`LOCK_EX`).
  - NYSE market calendar gating (sleep outside RTH 9:30 AM – 4:00 PM EST and holidays).
  - Automated rolling log rotation keeping `AutomationLog` under 10 MB bound.

### Tier 2: Boundary & Corner Cases (>= 5 Tests per Boundary)
Seven critical financial and computational boundary matrices:
1. **$100,000.00 Floor Limits**: Tests exact boundary conditions ($E_t = \$100k, \$99,999.99, \$100,000.01$, deep drawdown at $\$92k$, and recovery crossings).
2. **$100,500.00 Intraday Trigger**: Tests trigger sensitivity ($E_t = \$100,500.00, \$100,500.01, \$100,499.99$, mixed winner/loser behavior, and 120-minute noise grace interactions).
3. **$110,000.00 Margin Buffer**: Tests 10% buffer unlocking ($E_t = \$109,999.99, \$110,000.00, \$110,000.01$, micro-oscillations, and downward de-leveraging).
4. **Zero Volume & Illiquid Extremes**: Tests 0-volume bars, 1-share volume, zero expected volume in RVOL (zero-division safety), $100\times$ volume surges, and empty price series.
5. **Negative Cash & Margin Debit Balances**: Tests negative cash due to slippage/fees, margin debit interest deduction, order rejection under negative cash, and T+1 settlement reconciliation.
6. **Maximum Leverage 1.55x Ceiling**: Tests exact $\$350k$ boundary, $\$1M$ hyper-compounding, order size capping at 1.55x, market-surge rebalancing, and hysteresis preservation.
7. **30% Single-Stock Concentration Cap**: Tests exact 30.00% cap, rejection of orders exceeding 30%, passive capital appreciation handling, pyramid add clipping, and multi-position independence.

### Tier 3: Cross-Feature Interactions (Pairwise Combinations)
Tests multi-system interactions where features intersect:
1. **Pyramiding + Floor Defense**: Evaluates a multi-tranche winner alongside an underwater position when portfolio equity drops to $\$100,400$. Verifies that winners with positive locked returns are preserved while underwater positions are pruned.
2. **Bull Margin + Schmitt Trigger Drop**: Tests transition from Bull (1.55x leverage) through the Schmitt hysteresis band [70, 75] down to Choppy (< 70), verifying smooth de-escalation to 0.80x gross exposure without thrashing.
3. **Short Alpha + Choppy 0.80x Clamp**: Tests active short positions transitioning from Bear crash into Choppy consolidation, verifying total gross exposure clamps to 0.80x (20% cash) and rebound pause filters prevent squeeze traps.
4. **Sacred Capital Reserve + Margin Schedule + Sizing Throttle**: Verifies $60,000 Sacred Reserve isolation while margin schedule and risk throttle operate on total equity.
5. **Pyramiding + 30% Concentration Limit + Noise Grace**: Verifies pyramid additions are clipped to respect the 30% ceiling and newly added tranches inherit proper execution grace.

### Tier 4: Real-World Application Scenarios (Market Shocks)
End-to-end simulations under historical and synthetic extreme market stress:
1. **Scenario 1: 2020 Flash Crash / Circuit Breaker Whipsaw**: 3-day -12% index collapse, RHI drops below 45, volatility spikes to >45%, followed by a sharp single-day +4.2% bounce.
2. **Scenario 2: Overnight Black Swan Gap-Down (-15% Gap)**: Core holding gaps down 15% below Chandelier stop and Global Floor at the open; pessimistic execution fills at Open price, applies 5 bps slippage, and prevents cascade failure.
3. **Scenario 3: Prolonged High-Volatility Choppy Grind**: 30 consecutive trading days of choppy whipsaws with RHI fluctuating between 52 and 68; verifies 0.80x exposure clamp, 20% cash buffer, and zero churn loops.
4. **Scenario 4: Monster Momentum Runner Compounding (+250% Mega-Rally)**: A 5-tranche runner compounds from $100 to $350, verifying dynamic cost basis $\bar{P}_k$ recalculation, monotonic floor advancement, and 30% concentration clipping.
5. **Scenario 5: Multi-Asset Liquidity Freeze & Spread Blowout**: Extreme liquidity shock where daily volume dries up ($ADDV < \$5M$), spreads blow out to 0.75%, and prices collapse below $5.00; verifies screener rejection, rate limiting (25 orders/min), and graceful exits.

---

## 3. Test Suite Execution & Verification

### Running the E2E Test Suite
```powershell
.venv\Scripts\python manage.py test trading.tests_e2e_v7_titan
```

### Running the Full Regression Suite
```powershell
.venv\Scripts\python manage.py test trading portfolio
```

### Running the Adversarial Mutation Testing Engine
To verify that tests are sensitive and reject defective mathematical logic:
```powershell
.venv\Scripts\python scratch/verify_tests_not_lying.py
```

### Verification Criteria
- **Pass Rate**: 100% Green across all 353 test cases in the platform.
- **Failures / Errors**: 0 tolerance.
- **Mutation Sensitivity**: 10 / 10 deliberate adversarial mutations detected with 100% failure rate on defective code.
- **Isolation**: Each test case sets up its own SQLite database state, cleans up cache keys, and does not depend on test execution order.
- **Execution Speed**: Complete platform test suite executes in under 16 seconds.
