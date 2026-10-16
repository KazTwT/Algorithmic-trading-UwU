"""
Comprehensive Test Suite for Strategy V6:
Institutional Multi-Factor Trend & Runner Compounding Engine.

Testing all 4 core directive requirements:
1. Target holding capacity: 12-20 concurrent positions (target 15), never getting stuck at 6 positions.
2. Elimination of runaway order loops ([ANOMALY_RUNAWAY_ORDERS]), strict in-flight duplicate prevention, and slot budgeting.
3. Alpha engine: Wide noise-immune ATR stops [5.0%, 8.5%], break-even stop lock at +10%, partial scale-out at +25%,
   and V4 multi-bagger compounding runner ratchets up to +300%+.
4. Margin balances & live broker buying power accounting: buys are never blocked when equity > $100k.
"""

import math
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, PriceData, Stock, SystemSettings, TradingSignal
from trading.services.market_regime import MacroRegime, MarketRegimeResult, get_market_regime
from trading.services.order_router import get_order_router
from trading.services.strategy_v6 import (
    StrategyV6Engine,
    V6SetupArchetype,
    V6Candidate,
    allocate_v6_tranches,
    evaluate_v6_candidate,
    get_strategy_v6_engine,
    DEFAULT_V6_CONFIG,
)


class StrategyV6CoreTests(TestCase):
    """Deep unit testing for StrategyV6Engine logic and guardrails."""

    def setUp(self):
        cache.clear()
        self.today = date(2026, 10, 16)
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v6"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 15
        self.settings.max_portfolio_margin_ratio = Decimal("1.50")
        self.settings.save()

        self.portfolio = Portfolio.objects.create(
            name="Strategy V6 Primary Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings.target_portfolio = self.portfolio
        self.settings.save(update_fields=["target_portfolio"])

        self.engine = StrategyV6Engine(
            portfolio_or_settings=self.portfolio,
            settings=self.settings,
            target_positions=15,
            min_positions=12,
            max_positions=20,
        )

    def _create_synthetic_stock(self, ticker: str, base_price: float = 100.0, trend: float = 0.002, bars_count: int = 70) -> Stock:
        stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": f"{ticker} Inc", "is_active": True})
        stock.price_data.all().delete()
        bars = []
        p = base_price
        for i in range(bars_count):
            d = self.today - timedelta(days=(bars_count - i))
            p *= (1.0 + trend)
            h = p * 1.015
            l = p * 0.985
            bars.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=2000000,
                )
            )
        PriceData.objects.bulk_create(bars)
        stock.latest_close_price = Decimal(str(round(p, 4)))
        return stock

    # =========================================================================
    # REQUIREMENT 1: TARGET HOLDING CAPACITY (12-20 CONCURRENT, NEVER STUCK AT 6)
    # =========================================================================

    def test_never_stuck_at_6_positions_expands_to_target_15(self):
        """
        Verify that a portfolio holding 6 positions does NOT get stuck at 6.
        It generates open slots and buys up to target 15 concurrent positions.
        """
        # Create 6 existing positions
        existing_stocks = []
        for i in range(6):
            s = self._create_synthetic_stock(f"HELD{i}", base_price=50.0 + (i * 10))
            Position.objects.create(
                portfolio=self.portfolio,
                stock=s,
                quantity=100,
                average_cost=Decimal("50.00"),
                current_price=Decimal("50.00"),
                current_value=Decimal("5000.00"),
            )
            existing_stocks.append(s)

        # Portfolio has 6 positions worth $30,000 total. Cash is $70,000. Total value $100,000.
        self.portfolio.current_cash = Decimal("70000.00")
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])

        # Seed 12 candidate stocks available for screening
        for i in range(12):
            self._create_synthetic_stock(f"NEW{i}", base_price=40.0 + (i * 5), trend=0.003)

        buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)

        # Open slots should be target 15 - 6 existing = 9 open slots
        self.assertEqual(len(sell_sigs), 0)
        self.assertEqual(len(buy_sigs), 9)

        # Execute rebalance cycle
        res = self.engine.execute_v6_rebalance(self.portfolio, buy_sigs, sell_sigs)
        self.assertEqual(res["bought_count"], 9)

        # Portfolio should now hold 15 active positions (not 6!)
        active_positions_count = self.portfolio.positions.filter(quantity__gt=0).count()
        self.assertEqual(active_positions_count, 15)

    def test_max_capacity_budgeting_enforces_cap_at_20_positions(self):
        """
        Verify that slot budgeting caps at max_positions (20) and never exceeds the ceiling.
        """
        # Seed 20 existing positions
        for i in range(20):
            s = self._create_synthetic_stock(f"CAP{i}", base_price=50.0)
            Position.objects.create(
                portfolio=self.portfolio,
                stock=s,
                quantity=50,
                average_cost=Decimal("50.00"),
                current_price=Decimal("50.00"),
                current_value=Decimal("2500.00"),
            )

        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.current_cash = Decimal("50000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])

        # Seed an extra candidate
        self._create_synthetic_stock("EXTRA1", base_price=80.0, trend=0.005)

        buy_sigs, sell_sigs = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        self.assertEqual(len(buy_sigs), 0, "When 20 positions are held, no new buy signals should be emitted.")

    # =========================================================================
    # REQUIREMENT 2: ELIMINATE RUNAWAY ORDERS & DUPLICATE PREVENTION
    # =========================================================================

    def test_in_flight_duplicate_prevention_excludes_pending_buys(self):
        """
        Verify that stocks with in-flight pending BUY orders are strictly excluded from candidate screening.
        """
        stock_tsla = self._create_synthetic_stock("TSLA", base_price=250.0, trend=0.004)

        # Create in-flight pending BUY order
        Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=stock_tsla,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("250.00"),
            limit_price=Decimal("250.00"),
        )

        buy_sigs, _ = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        tsla_buys = [s for s in buy_sigs if s.stock == stock_tsla]
        self.assertEqual(len(tsla_buys), 0, "Stock with pending BUY order must not receive duplicate buy signals.")

    def test_in_flight_duplicate_prevention_excludes_active_holdings(self):
        """
        Verify that stocks with active open positions are strictly excluded from candidate screening.
        """
        stock_aapl = self._create_synthetic_stock("AAPL", base_price=180.0, trend=0.003)
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock_aapl,
            quantity=25,
            average_cost=Decimal("180.00"),
            current_price=Decimal("185.00"),
            current_value=Decimal("4625.00"),
        )

        buy_sigs, _ = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        aapl_buys = [s for s in buy_sigs if s.stock == stock_aapl]
        self.assertEqual(len(aapl_buys), 0, "Stock already held in portfolio must not be re-bought.")

    def test_rate_limiter_eliminates_runaway_order_loops(self):
        """
        Verify that if 25 orders have occurred in the last 60 seconds, Strategy V6 self-throttles
        and emits 0 additional orders, eliminating any possibility of tripping ANOMALY_RUNAWAY_ORDERS.
        """
        # Create 25 recent trades in the last 60 seconds
        now = timezone.now()
        dummy_stock = self._create_synthetic_stock("DUMMY", base_price=10.0)
        trades_to_create = [
            Trade(
                portfolio=self.portfolio,
                stock=dummy_stock,
                trade_type="BUY",
                status="FILLED",
                quantity=1,
                price=Decimal("10.00"),
                created_at=now - timedelta(seconds=20),
            )
            for _ in range(25)
        ]
        Trade.objects.bulk_create(trades_to_create)

        # Generate buy signals
        cand_stock = self._create_synthetic_stock("CAND1", base_price=50.0, trend=0.004)
        sig = TradingSignal.objects.create(
            stock=cand_stock,
            signal_date=self.today,
            signal_type="BUY",
            target_quantity=10,
            target_value=Decimal("500.00"),
        )

        res = self.engine.execute_v6_rebalance(self.portfolio, buy_signals=[sig], sell_signals=[])
        self.assertEqual(res["bought_count"], 0, "Execution must halt when rate limit is reached.")

    def test_partial_scale_out_at_25_pct_is_idempotent_no_churn_loop(self):
        """
        Verify that banking 30% profit at +25% gain is strictly idempotent.
        Subsequent cycles must NOT repeatedly sell 30% of the runner in a rapid-fire churn loop.
        """
        runner_stock = self._create_synthetic_stock("RUNNER", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=runner_stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("126.00"),  # +26% gain
            current_value=Decimal("1260.00"),
        )

        # First evaluation: Tranche 1 scale-out should trigger (selling 30% = 3 shares)
        eval1 = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval1)
        self.assertEqual(eval1["action"], "SELL")
        self.assertEqual(eval1["trigger_type"], "TRANCHE_1_PROFIT")
        self.assertEqual(eval1["shares_to_sell"], 3)

        # Simulate execution of the Tranche 1 sell
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=runner_stock,
            trade_type="SELL",
            status="FILLED",
            quantity=3,
            price=Decimal("126.00"),
            created_at=timezone.now(),
        )
        pos.quantity = 7
        pos.save(update_fields=["quantity"])

        # Second evaluation (next cycle 3 seconds later): must NOT sell again!
        eval2 = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval2, "Tranche 1 partial scale-out must be idempotent; runner must be preserved.")

    # =========================================================================
    # REQUIREMENT 3: ALPHA ENGINE - NOISE-IMMUNE ATR STOPS & MULTI-BAGGER RUNNERS
    # =========================================================================

    def test_noise_immune_atr_stop_loss_clamped_between_5_and_8_5_pct(self):
        """
        Verify that Strategy V6 candidate stops are strictly clamped in [5.0%, 8.5%].
        """
        # Low volatility series (raw ATR ~1.0%)
        closes_low_vol = [100.0 + (i * 0.1) for i in range(60)]
        highs_low_vol = [p + 0.2 for p in closes_low_vol]
        lows_low_vol = [p - 0.2 for p in closes_low_vol]
        vols = [100000] * 60

        cand_low = evaluate_v6_candidate(
            closes=closes_low_vol,
            highs=highs_low_vol,
            lows=lows_low_vol,
            volumes=vols,
            atr_14=0.4,
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertTrue(cand_low["is_eligible"])
        self.assertGreaterEqual(cand_low["stop_pct"], Decimal("0.050"))
        self.assertLessEqual(cand_low["stop_pct"], Decimal("0.085"))
        self.assertEqual(cand_low["stop_pct"], Decimal("0.050"), "Low vol stock stop must be clamped to 5.0% floor.")

        # High volatility series (raw ATR ~6.0%)
        cand_high = evaluate_v6_candidate(
            closes=closes_low_vol,
            highs=[p + 5.0 for p in closes_low_vol],
            lows=[p - 5.0 for p in closes_low_vol],
            volumes=vols,
            atr_14=6.0,
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertTrue(cand_high["is_eligible"])
        self.assertEqual(cand_high["stop_pct"], Decimal("0.085"), "High vol stock stop must be clamped to 8.5% ceiling.")

    def test_break_even_protection_lock_at_10_pct_gain(self):
        """
        Verify that when a position reaches >= +10.0% gain, stop is ratcheted to cost * 1.005.
        """
        stock = self._create_synthetic_stock("BE_STOCK", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.20"),  # Pulled back to near break-even
            current_value=Decimal("1002.00"),
        )
        pos.peak_price = Decimal("112.00")  # Peaked at +12% gain

        eval_res = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_res)
        self.assertEqual(eval_res["action"], "SELL")
        self.assertEqual(eval_res["trigger_type"], "BREAK_EVEN_PROTECTION")

    def test_multi_bagger_runner_compounds_without_premature_liquidation(self):
        """
        Verify that a 100%+ or 300%+ multi-bagger runner is NOT prematurely liquidated at +12% or +25%,
        and trails with asymmetric chandelier ratchets locking in compounding gains.
        """
        stock = self._create_synthetic_stock("BAGGER", base_price=50.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=20,
            average_cost=Decimal("50.00"),
            current_price=Decimal("200.00"),  # +300% 4x multi-bagger!
            current_value=Decimal("4000.00"),
        )
        pos.peak_price = Decimal("210.00")

        # Mark Tranche 1 as already scaled out at +25% so we are evaluating the remaining compounding moonbag runner
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # At $200 with peak $210 (trail is 16%, stop at $210 * 0.84 = $176.40, floor at $50 * 3 = $150)
        # $200 > $176.40 -> Position should HOLD and compound!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Multi-bagger runner at $200 above $176.40 stop must continue holding!")

        # Price pulls back below trailing stop ($170 < $176.40)
        pos.current_price = Decimal("170.00")
        pos.save(update_fields=["current_price"])
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "TRAILING_STOP")
        self.assertIn("Multi-Bagger Trailing Ratchet", eval_exit["reason"])

    # =========================================================================
    # REQUIREMENT 4: MARGIN BALANCES & BUYING POWER (NEVER BLOCKED WHEN > $100K)
    # =========================================================================

    def test_buys_never_blocked_when_equity_over_100k_even_with_zero_cash(self):
        """
        Verify that when equity >= $100k, even if cash is $0 (because capital is invested in holdings),
        available capital calculation utilizes margin balances and allows buying up to capacity.
        """
        # Portfolio with $120,000 equity, $0 cash, $120,000 in 6 stock positions
        self.portfolio.current_cash = Decimal("0.00")
        self.portfolio.total_value = Decimal("120000.00")
        self.portfolio.broker_buying_power = None
        self.portfolio.save(update_fields=["current_cash", "total_value", "broker_buying_power"])

        for i in range(6):
            s = self._create_synthetic_stock(f"STOCK_{i}", base_price=100.0)
            Position.objects.create(
                portfolio=self.portfolio,
                stock=s,
                quantity=200,
                average_cost=Decimal("100.00"),
                current_price=Decimal("100.00"),
                current_value=Decimal("20000.00"),
            )

        avail_cap, eff_cap = self.engine.calculate_available_capital(self.portfolio)

        # Margin ceiling is 1.50x ($180,000 allowable position value).
        # Existing positions = $120,000.
        # Purchasing power = $180,000 - $120,000 = $60,000 available margin purchasing power!
        self.assertGreater(eff_cap, Decimal("0.00"))
        self.assertGreaterEqual(eff_cap, Decimal("25000.00"), "When equity > $100k, purchasing power must not be zero.")

        # Seed candidate stocks
        for i in range(5):
            self._create_synthetic_stock(f"CAND_BUY_{i}", base_price=50.0, trend=0.004)

        buy_sigs, _ = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        self.assertGreater(len(buy_sigs), 0, "Buy signals must NEVER be blocked when equity > $100k.")

    def test_live_broker_buying_power_priority(self):
        """
        Verify that live broker buying power is prioritized when reported by broker integration.
        """
        self.portfolio.current_cash = Decimal("1000.00")
        self.portfolio.total_value = Decimal("50000.00")
        self.portfolio.broker_buying_power = Decimal("85000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value", "broker_buying_power"])

        avail_cap, eff_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("85000.00"))
        self.assertEqual(eff_cap, Decimal("85000.00"))

    def test_committed_pending_cash_properly_deducted(self):
        """
        Verify that cash committed to open pending orders is deducted so capital is not spent twice.
        """
        self.portfolio.current_cash = Decimal("10000.00")
        self.portfolio.total_value = Decimal("10000.00")
        self.portfolio.broker_buying_power = None
        self.settings.max_portfolio_margin_ratio = Decimal("1.00")  # Cash account
        self.settings.save(update_fields=["max_portfolio_margin_ratio"])
        self.portfolio.save(update_fields=["current_cash", "total_value", "broker_buying_power"])

        stock = self._create_synthetic_stock("PEND_STOCK", base_price=100.0)
        Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=40,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
        )  # Committed $4,000

        avail_cap, eff_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertEqual(avail_cap, Decimal("10000.00"))
        self.assertEqual(eff_cap, Decimal("6000.00"), "Effective capital must deduct $4,000 in pending orders.")

    # =========================================================================
    # END-TO-END AUTOTRADER CYCLE EXECUTION & INTEROPERABILITY
    # =========================================================================

    def test_execute_v6_cycle_integration(self):
        """
        Verify end-to-end execution of execute_v6_cycle() including logging and status output.
        """
        for i in range(5):
            self._create_synthetic_stock(f"CYCLE_{i}", base_price=50.0 + (i * 10), trend=0.003)

        res = self.engine.execute_v6_cycle(portfolio=self.portfolio, calculation_date=self.today, force=True)
        self.assertTrue(res["success"])
        self.assertEqual(res["strategy"], "V6")
        self.assertGreater(len(res["bought"]), 0)

        # Check AutomationLog was written
        log = AutomationLog.objects.filter(action="STRATEGY_V6").order_by("-id").first()
        self.assertIsNotNone(log)
        self.assertIn("V6 Cycle executed", log.details)

    def test_market_hours_only_guard_pauses_off_hours_buys(self):
        """
        Verify that when market_hours_only is True and market is closed,
        unforced automated cycles return gracefully without queueing orders.
        """
        self.settings.market_hours_only = True
        self.settings.save()

        from unittest.mock import patch
        with patch("trading.services.strategy_v6.is_market_open", return_value=False):
            res = self.engine.execute_v6_cycle(portfolio=self.portfolio, calculation_date=self.today, force=False)
            self.assertTrue(res["success"])
            self.assertTrue(res.get("market_closed"))
            self.assertEqual(len(res["bought"]), 0)
            self.assertEqual(len(res["sold"]), 0)

    # =========================================================================
    # RIGOROUS EDGE-CASE TESTS ADDED DURING CODE REVIEW
    # =========================================================================

    def test_persistent_peak_price_resolution_without_in_memory_mock(self):
        """
        Verify that peak price is correctly resolved from PriceData history and cached
        even when position.peak_price was not set in memory.
        """
        stock = self._create_synthetic_stock("HIST_PEAK", base_price=100.0, trend=0.002, bars_count=60)
        # Latest bar in DB has high around 100 * (1.005^80) * 1.015 ~ 151
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.20"),  # Dropped back to near break-even
            current_value=Decimal("1002.00"),
        )
        # Position was entered 60 days ago so subsequent price bars represent historical rally
        Position.objects.filter(id=pos.id).update(created_at=timezone.now() - timedelta(days=60))
        pos.refresh_from_db()
        self.assertIsNone(getattr(pos, "peak_price", None))

        eval_res = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_res)
        self.assertEqual(eval_res["action"], "SELL")
        self.assertEqual(eval_res["trigger_type"], "BREAK_EVEN_PROTECTION")
        self.assertIn("peak gain", eval_res["reason"])

    def test_low_broker_buying_power_does_not_block_buys_when_equity_over_100k(self):
        """
        Verify that even if live broker buying power is reported as a very low value ($50.00),
        when portfolio equity is > $100k, available capital uses margin/headroom and buys are NEVER blocked.
        """
        self.portfolio.current_cash = Decimal("0.00")
        self.portfolio.total_value = Decimal("150000.00")
        self.portfolio.broker_buying_power = Decimal("50.00")  # Artificially low broker report
        self.portfolio.save(update_fields=["current_cash", "total_value", "broker_buying_power"])

        avail_cap, eff_cap = self.engine.calculate_available_capital(self.portfolio)
        self.assertGreaterEqual(eff_cap, Decimal("25000.00"), "Buys must NEVER be blocked by low broker report when equity > $100k.")

    def test_zombie_signal_prevention_on_throttling(self):
        """
        Verify that when rate-limiting throttles the loop, all remaining buy signals
        are marked executed with a throttled reason and do not linger as zombie reservations.
        """
        now = timezone.now()
        dummy_stock = self._create_synthetic_stock("DUMMY_THROT", base_price=10.0)
        Trade.objects.bulk_create([
            Trade(
                portfolio=self.portfolio,
                stock=dummy_stock,
                trade_type="BUY",
                status="FILLED",
                quantity=1,
                price=Decimal("10.00"),
                created_at=now - timedelta(seconds=10),
            )
            for _ in range(25)
        ])

        s1 = self._create_synthetic_stock("THROT_S1", base_price=50.0)
        s2 = self._create_synthetic_stock("THROT_S2", base_price=60.0)
        sig1 = TradingSignal.objects.create(stock=s1, signal_date=self.today, signal_type="BUY", target_quantity=5, target_value=Decimal("250.00"))
        sig2 = TradingSignal.objects.create(stock=s2, signal_date=self.today, signal_type="BUY", target_quantity=5, target_value=Decimal("300.00"))

        res = self.engine.execute_v6_rebalance(self.portfolio, buy_signals=[sig1, sig2], sell_signals=[])
        self.assertEqual(res["bought_count"], 0)

        # Confirm all signals in the batch are marked is_executed=True
        sig1.refresh_from_db()
        sig2.refresh_from_db()
        self.assertTrue(sig1.is_executed)
        self.assertTrue(sig2.is_executed)
        self.assertIn("Throttled", sig1.reason)
        self.assertIn("Throttled", sig2.reason)

        # Confirm 0 unexecuted signals exist in DB
        unexecuted_count = TradingSignal.objects.filter(is_executed=False).count()
        self.assertEqual(unexecuted_count, 0)

    def test_concurrent_cycle_lock_prevents_race_conditions(self):
        """
        Verify that if a cycle is already active, a concurrent execution attempt
        is blocked by the cycle lock.
        """
        lock_key = f"v6_cycle_active_{self.portfolio.id}"
        cache.set(lock_key, True, timeout=60)

        res = self.engine.execute_v6_cycle(portfolio=self.portfolio, calculation_date=self.today)
        self.assertFalse(res["success"])
        self.assertIn("already in progress", res["message"])

        cache.delete(lock_key)

    def test_evaluate_candidate_computes_atr_when_zero_passed(self):
        """
        Verify that evaluate_v6_candidate computes real ATR from price bars when atr_14=0.
        """
        closes = [100.0 + (i * 0.5) for i in range(60)]
        highs = [p + 4.0 for p in closes]
        lows = [p - 4.0 for p in closes]
        vols = [1000000] * 60

        cand = evaluate_v6_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=vols,
            atr_14=Decimal("0.00"),  # Passed as 0 (e.g. from simulator)
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertTrue(cand["is_eligible"])
        # With high - low = 8.0, raw ATR pct ~ 8.0 / 129.5 ~ 6.17%. 2.25 * 6.17% ~ 13.9%, clamped to 8.5%
        self.assertEqual(cand["stop_pct"], Decimal("0.085"))

    def test_engine_init_with_explicit_portfolio_keyword(self):
        """
        Verify StrategyV6Engine can be instantiated with portfolio=... as a keyword argument.
        """
        eng = StrategyV6Engine(portfolio=self.portfolio, settings=self.settings)
        self.assertEqual(eng.portfolio.id, self.portfolio.id)
        self.assertEqual(eng.target_positions, 25)
