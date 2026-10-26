## 2026-10-24T21:00:48Z
You are worker_m1, a teamwork_preview_worker.
Your working directory is: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\worker_m1
Your DISPATCH file is: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\worker_m1\DISPATCH.md
The authoritative user request is: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\ORIGINAL_REQUEST.md (entry dated 2026-10-24T20:39:49Z).
Project scope is in: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\orchestrator_4\PROJECT.md
Survey findings on R1 and R2 are in: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\explorer_v7_survey_1\handoff.md
The 66 flaws list is in: k:\Student\Documents\Algorithmic-trading-in-python\.agents\teamwork\spec_miner_v7_survey_3\raw_66_flaws.txt
Project root: k:\Student\Documents\Algorithmic-trading-in-python

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_preview_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Write ownership: You exclusively own portfolio/models.py, trading/services/strategy_v7.py (capital & waterline logic), and trading/services/autotrader.py (intraday floor check). You MUST NOT touch test files owned by other agents.

Your objective:
Implement Requirement R1 resolving Flaws 1, 9, 10, 11, 12, 13, 14, 16, 17, 23, 24:
1. 3-Tier Capital Allocation across $100,000.00 base:
   - Tranche 1 ($10,000 / 10%) Hyper-Lean Validation with bounded seed risk R_seed <= $1,500.00.
   - Tranche 2 ($30,000 / 30%) Controlled Pilot Scaling gated by milestone expectancy.
   - Tranche 3 ($60,000 / 60%) Sacred Capital Reserve strictly ring-fenced.
   - In trading/services/strategy_v7.py: calculate_available_capital() must ring-fence the $60,000 reserve by deducting it from total equity (active_trading_equity = max(Decimal('0.00'), total_equity - Decimal('60000.00'))) and capping initial active deployment to $10,000 until milestone expectancy is reached.
2. Waterline Invariant:
   - Distinguish Capital Impairment Risk: Risk_cap = sum(Q_i * max(0, P_avg_i - Stop_i)) from MtM Drawdown Risk: Risk_mtm = sum(Q_i * (P_t - Stop_i)).
   - Enforce continuous linear sizing throttle:
     theta(E_t) = clip((E_t - 100000.00) / 1500.00, 0.0, 1.0)
     approaching $0.00 at $100,000.00.
   - Real-time continuous intraday floor monitoring at $100,500.00 in autotrader.py / strategy_v7.py: halt new BUY submissions and trigger immediate defense if equity <= $100,500.00.
   - 120-minute execution noise tolerance buffer: newly entered trades (held < 120 mins) within max(1.0 * ATR, 1.2%) of entry are granted a noise grace window before negative pruning activates.
3. Risk Parity & Sizing Alignment:
   - Define Target_Risk = Decimal('0.005') in DEFAULT_V7_CONFIG.
   - Align sizer formula: W_i = Target_Risk / (M_stop * ATR_pct) with M_stop = 2.0.
   - Remove uncalibrated lower weight clips violating risk parity.
   - Define Half-Kelly mechanics: 60-trade rolling lookback, default f* = 0.10 during cold start, clamp to 0.0 on negative expectancy.
   - Subject all orders and pyramid triggers to Floor Guard pre-trade gating.
4. Structured Tranche Tracking Mechanism in portfolio/models.py:
   - Add tranche tracking to Position (structured data or JSON storing tranche index, quantity, entry price, peak price, chandelier stop, created_at) to prepare for R2 pyramiding and de-leveraging.
5. Verification:
   - Run Django test suite:
     .venv\Scripts\python manage.py test trading.tests_strategy_v7_mathematical_invariants trading.tests_strategy_v7
   - Verify all R1 invariant tests pass cleanly.
