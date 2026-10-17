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
    normalize_v6_sector,
    DEFAULT_V6_CONFIG,
)


class StrategyV6CoreTests(TestCase):
    """Deep unit testing for StrategyV6Engine logic and guardrails."""

    def setUp(self):
        cache.clear()
        TradingSignal.objects.all().delete()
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

    # =========================================================================
    # 4-TIER TRAILING RATCHET & HIGH-BETA COMPOUNDING VERIFICATION
    # =========================================================================

    def test_tier_1_break_even_protection_and_8_pct_trail(self):
        """
        Verify Tier 1 (+10% to +25% peak):
        - Stop locks at max(cost * 1.005, peak_p * 0.92).
        - Holds above threshold, exits with BREAK_EVEN_PROTECTION when breached.
        """
        stock = self._create_synthetic_stock("TIER1_STK", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("108.00"),
            current_value=Decimal("1080.00"),
        )
        pos.peak_price = Decimal("115.00")  # +15% peak gain

        # Threshold = max(100 * 1.005, 115 * 0.92) = max(100.50, 105.80) = 105.80
        # At $108.00 > $105.80 -> Position HOLDS!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Position above 8% trail threshold ($105.80) must hold.")

        # Price pulls back to $105.00 <= $105.80 -> triggers BREAK_EVEN_PROTECTION
        pos.current_price = Decimal("105.00")
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "BREAK_EVEN_PROTECTION")
        self.assertEqual(eval_exit["shares_to_sell"], 10)

    def test_tier_2_chandelier_early_stage_runner_22_pct_trail(self):
        """
        Verify Early-Stage Runner (+25% to +50% peak):
        - Enjoys wide noise-immune breathing room (2.0x - 2.25x ATR, 22% trail floor)
        - Guaranteed floor is +10% (cost * 1.10).
        """
        stock = self._create_synthetic_stock("TIER2_STK", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("125.00"),
            current_value=Decimal("1250.00"),
        )
        pos.peak_price = Decimal("135.00")  # +35% peak gain
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # 22% trail from $135 = $135 * 0.78 = $105.30. Floor = $100 * 1.10 = $110.00.
        # Threshold = max(110.00, 105.30) = 110.00.
        # At $125.00 > $110.00 -> Position HOLDS!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Early-stage runner within 22% trailing room must hold.")

        # Price drops to $108.00 <= $110.00 -> exits with TRAILING_STOP
        pos.current_price = Decimal("108.00")
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "TRAILING_STOP")
        self.assertEqual(eval_exit["trail_percent"], Decimal("22.00"))
        self.assertEqual(eval_exit["shares_to_sell"], 10)

    def test_mid_stage_parabolic_acceleration_50_to_100_pct(self):
        """
        Verify Mid-Stage Parabolic Acceleration (+50% to +100% peak):
        - ATR trail tightens dynamically from 2.0x down to 1.5x ATR.
        - Blow-off tops are caught without surrendering massive gains.
        """
        stock = self._create_synthetic_stock("PARA_MID", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("170.00"),
            current_value=Decimal("1700.00"),
        )
        pos.peak_price = Decimal("185.00")  # +85% peak gain
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # At +85%: progress = (85 - 50) / 50 = 0.70.
        # atr_mult = 2.00 - (0.50 * 0.70) = 1.65x ATR.
        # With default 4.5% ATR: base_min_trail = 14.0 - (4.0 * 0.70) = 11.2%.
        # Guaranteed floor = 100 * (1.10 + 0.60 * 0.70) = $152.00.
        # Stop = max($152.00, $185 * (1 - 0.112) = $164.28) = $164.28.
        # At $170.00 > $164.28 -> Position HOLDS!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Mid-stage runner at $170 above $164.28 stop must hold.")

        # Reversal below $164.28 (e.g. to $160.00) -> exits and locks in profit!
        pos.current_price = Decimal("160.00")
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "TRAILING_STOP")
        self.assertIn("Multi-Bagger Trailing Ratchet", eval_exit["reason"])

    def test_parabolic_runner_at_100_pct_gain(self):
        """
        Verify Parabolic Runner (>= +100% peak):
        - Trails at max(10%, 1.25x ATR) with guaranteed +70% floor.
        """
        stock = self._create_synthetic_stock("PARA_100", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("235.00"),
            current_value=Decimal("2350.00"),
        )
        pos.peak_price = Decimal("250.00")  # +150% peak gain
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # max(10%, 1.25 * 4.5% = 5.625%) = 10.00% trail.
        # Floor = $100 * 1.70 = $170.00.
        # Stop = max($170.00, $250 * 0.90 = $225.00) = $225.00.
        # At $235.00 > $225.00 -> Position HOLDS!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Runner at $235 above $225 stop must hold.")

        # Price drops to $220.00 <= $225.00 -> exits with TRAILING_STOP
        pos.current_price = Decimal("220.00")
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "TRAILING_STOP")
        self.assertEqual(eval_exit["trail_percent"], Decimal("10.00"))

    def test_climax_runner_at_200_pct_gain(self):
        """
        Verify Multi-Bagger Climax Runner (>= +200% peak):
        - Trails at max(12%, 1.0x ATR) with guaranteed +160% floor.
        """
        stock = self._create_synthetic_stock("CLIMAX_200", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("320.00"),
            current_value=Decimal("3200.00"),
        )
        pos.peak_price = Decimal("350.00")  # +250% peak gain
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # max(12%, 1.0 * 4.5% = 4.5%) = 12.00% trail.
        # Floor = $100 * 2.60 = $260.00.
        # Stop = max($260.00, $350 * 0.88 = $308.00) = $308.00.
        # At $320.00 > $308.00 -> Position HOLDS!
        eval_hold = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_hold, "Climax runner at $320 above $308 stop must hold.")

        # Price drops to $305.00 <= $308.00 -> exits with TRAILING_STOP
        pos.current_price = Decimal("305.00")
        eval_exit = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_exit)
        self.assertEqual(eval_exit["action"], "SELL")
        self.assertEqual(eval_exit["trigger_type"], "TRAILING_STOP")
        self.assertEqual(eval_exit["trail_percent"], Decimal("12.00"))

    def test_tranche_1_scale_out_at_25_pct_with_2_shares(self):
        """
        Verify that a small position with 2 shares scales out 1 share at +25% gain
        and preserves 1 share as the moonbag compounding runner.
        """
        stock = self._create_synthetic_stock("TWO_SHR", base_price=200.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=2,
            average_cost=Decimal("200.00"),
            current_price=Decimal("255.00"),  # +27.5% gain
            current_value=Decimal("510.00"),
        )

        eval_res = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(eval_res)
        self.assertEqual(eval_res["action"], "SELL")
        self.assertEqual(eval_res["trigger_type"], "TRANCHE_1_PROFIT")
        self.assertEqual(eval_res["shares_to_sell"], 1)

    def test_high_beta_breathing_room_allows_multi_bagger_compounding(self):
        """
        Verify that high-beta stocks with 15-20% intra-trend pullbacks are NOT shaken out,
        allowing a runner to compound from +25% through +150% and beyond.
        """
        stock = self._create_synthetic_stock("HIGH_BETA", base_price=100.0)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("126.00"),  # +26% gain
            current_value=Decimal("1260.00"),
        )

        # Stage 1: Hits +26% -> Scale out 30% (3 shares)
        eval_stage1 = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertEqual(eval_stage1["trigger_type"], "TRANCHE_1_PROFIT")
        self.assertEqual(eval_stage1["shares_to_sell"], 3)

        # Simulate execution of scale out, leaving 7 moonbag runner shares
        pos.quantity = 7
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{stock.id}", True)

        # Stage 2: Early-stage runner (+10% to +40% gain) rallies to +38% ($138 peak), then experiences a sharp 18% pullback to $113.16
        pos.peak_price = Decimal("138.00")
        pos.current_price = Decimal("113.16")  # 18.0% pullback from $138
        # Under 2.0x - 2.25x ATR (22% trail), stop is $138 * 0.78 = $107.64, clamped to +10% floor ($110.00). $113.16 > $110.00.
        eval_stage2 = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_stage2, "Early-stage runner (+10% to +40%) must NOT be stopped out on healthy 18% pullback!")

        # Stage 3: Stock rebounds and surges into parabolic runner territory (+180% gain, $280 peak)
        pos.peak_price = Decimal("280.00")
        pos.current_price = Decimal("258.00")  # Pullback within max(10%, 1.25x ATR) trailing stop
        # Tier 3 (>= +100%): 10% trail -> stop is $280 * 0.90 = $252.00, floor is $170.00. $258.00 > $252.00.
        eval_stage3 = self.engine.evaluate_v6_position_risk(pos, calculation_date=self.today)
        self.assertIsNone(eval_stage3, "Parabolic runner must continue compounding above tightened 10% trailing stop!")

    # =========================================================================
    # SECTOR CONCENTRATION & CONVEX PYRAMIDING TESTS
    # =========================================================================

    def test_sector_concentration_caps_at_max_5_stocks_per_sector(self):
        """
        Verify that screening strictly caps sector holdings at max 5 per sector.
        """
        # Create 5 existing holdings in Technology
        for i in range(5):
            stk = self._create_synthetic_stock(f"TECH_HELD_{i}", base_price=100.0)
            stk.sector = "Technology"
            stk.save(update_fields=["sector"])
            Position.objects.create(
                portfolio=self.portfolio,
                stock=stk,
                quantity=10,
                average_cost=Decimal("100.00"),
                current_price=Decimal("100.00"),
                current_value=Decimal("1000.00"),
            )

        # Create 2 new candidates in Technology and 1 in Healthcare
        cand_tech1 = self._create_synthetic_stock("CAND_TECH1", base_price=110.0, trend=0.005)
        cand_tech1.sector = "Technology"
        cand_tech1.save(update_fields=["sector"])

        cand_health1 = self._create_synthetic_stock("CAND_HLTH1", base_price=90.0, trend=0.004)
        cand_health1.sector = "Healthcare"
        cand_health1.save(update_fields=["sector"])

        cands = self.engine.screen_v6_candidates(
            portfolio=self.portfolio,
            calculation_date=self.today,
            available_capital=Decimal("50000.00"),
            open_slots=5,
        )

        cand_tickers = [c.stock.ticker for c in cands]
        self.assertNotIn("CAND_TECH1", cand_tickers, "Candidate in saturated Technology sector must be excluded.")
        self.assertIn("CAND_HLTH1", cand_tickers, "Candidate in unsaturated Healthcare sector must be accepted.")

    def test_convex_pyramiding_generates_tranche_add_for_winner(self):
        """
        Verify that an existing position up +15% and holding above 20-SMA receives
        a convex pyramiding BUY signal to compound the runner.
        """
        winner_stock = self._create_synthetic_stock("WINNER1", base_price=100.0, trend=0.005)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=winner_stock,
            quantity=50,
            average_cost=Decimal("100.00"),
            current_price=Decimal("145.00"),  # +45.0% gain, holds above 20-SMA
            current_value=Decimal("7250.00"),
        )
        self.portfolio.current_cash = Decimal("25000.00")
        self.portfolio.total_value = Decimal("100000.00")
        self.portfolio.save(update_fields=["current_cash", "total_value"])
        cache.set(f"v6_scaled_out_{self.portfolio.id}_{winner_stock.id}", True)

        buy_sigs, _ = self.engine.generate_trading_signals(self.portfolio, calculation_date=self.today)
        pyr_sigs = [s for s in buy_sigs if s.stock == winner_stock]
        self.assertEqual(len(pyr_sigs), 1, "Working winner must receive 1 convex pyramiding BUY signal.")
        self.assertIn("Convex Pyramid", pyr_sigs[0].reason)
        self.assertIn("Tranche 1", pyr_sigs[0].reason)

    def test_tech_overconcentration_prevented_across_25_positions(self):
        """
        Verify that in a universe dominated by 20 tech/chip stocks (12 Tech + 8 Semis),
        the sector concentration gatekeeper strictly limits each sector to max 5 holdings,
        preventing tech over-concentration and ensuring the 25 positions are genuinely
        diversified across Healthcare, Financials, Consumer, and Energy.
        """
        # Create 12 high-momentum Technology stocks
        for i in range(12):
            stk = self._create_synthetic_stock(f"TECH_{i:02d}", base_price=100.0 + i, trend=0.008)
            stk.sector = "Technology"
            stk.save(update_fields=["sector"])

        # Create 8 high-momentum Semiconductor stocks
        for i in range(8):
            stk = self._create_synthetic_stock(f"SEMI_{i:02d}", base_price=120.0 + i, trend=0.007)
            stk.sector = "Semiconductors"
            stk.save(update_fields=["sector"])

        # Create 6 Healthcare stocks
        for i in range(6):
            stk = self._create_synthetic_stock(f"HLTH_{i:02d}", base_price=80.0 + i, trend=0.005)
            stk.sector = "Healthcare"
            stk.save(update_fields=["sector"])

        # Create 6 Financials stocks
        for i in range(6):
            stk = self._create_synthetic_stock(f"FIN_{i:02d}", base_price=90.0 + i, trend=0.004)
            stk.sector = "Financial Services"
            stk.save(update_fields=["sector"])

        # Create 4 Consumer Defensive stocks
        for i in range(4):
            stk = self._create_synthetic_stock(f"CONS_{i:02d}", base_price=70.0 + i, trend=0.003)
            stk.sector = "Consumer Defensive"
            stk.save(update_fields=["sector"])

        # Create 4 Energy stocks
        for i in range(4):
            stk = self._create_synthetic_stock(f"NRG_{i:02d}", base_price=60.0 + i, trend=0.002)
            stk.sector = "Energy"
            stk.save(update_fields=["sector"])

        # Run candidate screening for 25 open slots
        cands = self.engine.screen_v6_candidates(
            portfolio=self.portfolio,
            calculation_date=self.today,
            available_capital=Decimal("200000.00"),
            open_slots=25,
        )

        self.assertEqual(len(cands), 25, "Must screen exactly 25 diversified candidates.")

        # Group candidates by normalized sector
        sector_dist = {}
        for c in cands:
            sec = c.sector or normalize_v6_sector(c.stock.sector)
            sector_dist[sec] = sector_dist.get(sec, 0) + 1

        # Assert no single sector exceeds 5 stocks
        for sec, count in sector_dist.items():
            self.assertLessEqual(
                count, 5,
                f"Sector '{sec}' exceeded concentration limit of 5 (has {count} stocks)!"
            )

        # Confirm tech over-concentration is prevented:
        self.assertLessEqual(sector_dist.get("Technology", 0), 5, "Technology must not exceed 5 positions.")
        self.assertLessEqual(sector_dist.get("Semiconductors", 0), 5, "Semiconductors must not exceed 5 positions.")

        # Confirm cross-industry diversification across at least 5 distinct sectors
        self.assertGreaterEqual(
            len(sector_dist), 5,
            f"Holdings must be diversified across at least 5 distinct sectors. Got: {list(sector_dist.keys())}"
        )
        self.assertIn("Healthcare", sector_dist, "Healthcare must be represented.")
        self.assertIn("Financials", sector_dist, "Financials must be represented.")
        self.assertIn("Consumer Defensive", sector_dist, "Consumer must be represented.")
        self.assertIn("Energy", sector_dist, "Energy must be represented.")

    def test_sector_normalization_aliases(self):
        """
        Verify that normalize_v6_sector correctly resolves sector aliases, whitespace,
        ticker fallbacks, and broad grouping.
        """
        self.assertEqual(normalize_v6_sector("Technology"), "Technology")
        self.assertEqual(normalize_v6_sector("tech"), "Technology")
        self.assertEqual(normalize_v6_sector("Technology / Growth"), "Technology")
        self.assertEqual(normalize_v6_sector("information technology "), "Technology")

        self.assertEqual(normalize_v6_sector("Financial Services"), "Financials")
        self.assertEqual(normalize_v6_sector("financials"), "Financials")

        self.assertEqual(normalize_v6_sector("Health Care"), "Healthcare")
        self.assertEqual(normalize_v6_sector("healthcare"), "Healthcare")

        self.assertEqual(normalize_v6_sector("Consumer Defensive"), "Consumer Defensive")
        self.assertEqual(normalize_v6_sector("Consumer Cyclical"), "Consumer Cyclical")
        self.assertEqual(normalize_v6_sector("Consumer Defensive", broad_grouping=True), "Consumer")
        self.assertEqual(normalize_v6_sector("Semiconductors", broad_grouping=True), "Technology")

        # Ticker fallback
        self.assertEqual(normalize_v6_sector("", ticker="AAPL"), "Technology")
        self.assertEqual(normalize_v6_sector("", ticker="NVDA"), "Semiconductors")
        self.assertEqual(normalize_v6_sector("", ticker="XOM"), "Energy")
        self.assertEqual(normalize_v6_sector(None, ticker="JPM"), "Financials")
        self.assertEqual(normalize_v6_sector(None, ticker="UNKNOWN_XYZ"), "Unclassified")

    def test_in_flight_trades_and_pending_signals_enforce_sector_limit(self):
        """
        Verify that pending trades and unexecuted signals are counted toward sector quota,
        so in-flight orders prevent sector over-allocation.
        """
        # 3 existing positions in Financials
        for i in range(3):
            s = self._create_synthetic_stock(f"FIN_HELD_{i}", base_price=50.0)
            s.sector = "Financial Services"
            s.save(update_fields=["sector"])
            Position.objects.create(
                portfolio=self.portfolio,
                stock=s,
                quantity=10,
                average_cost=Decimal("50.00"),
                current_price=Decimal("50.00"),
                current_value=Decimal("500.00"),
            )

        # 1 pending trade in Financials
        pending_stock = self._create_synthetic_stock("FIN_PEND_TRD", base_price=60.0)
        pending_stock.sector = "Financial Services"
        pending_stock.save(update_fields=["sector"])
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=pending_stock,
            trade_type="BUY",
            status="PENDING",
            quantity=10,
            price=Decimal("60.00"),
        )

        # 1 unexecuted BUY signal in Financials
        signal_stock = self._create_synthetic_stock("FIN_PEND_SIG", base_price=70.0)
        signal_stock.sector = "Financial Services"
        signal_stock.save(update_fields=["sector"])
        TradingSignal.objects.create(
            stock=signal_stock,
            signal_date=self.today,
            signal_type="BUY",
            is_executed=False,
            target_quantity=10,
            target_value=Decimal("700.00"),
        )

        # Total committed in Financials is now 3 + 1 + 1 = 5 stocks (saturated!)

        # New candidate in Financials
        new_fin = self._create_synthetic_stock("FIN_NEW_CAND", base_price=80.0, trend=0.005)
        new_fin.sector = "Financial Services"
        new_fin.save(update_fields=["sector"])

        # New candidate in Energy (unsaturated)
        new_nrg = self._create_synthetic_stock("NRG_NEW_CAND", base_price=40.0, trend=0.004)
        new_nrg.sector = "Energy"
        new_nrg.save(update_fields=["sector"])

        cands = self.engine.screen_v6_candidates(
            portfolio=self.portfolio,
            calculation_date=self.today,
            available_capital=Decimal("50000.00"),
            open_slots=5,
        )

        tickers = [c.stock.ticker for c in cands]
        self.assertNotIn("FIN_NEW_CAND", tickers, "Financials candidate must be blocked by in-flight saturation (5/5).")
        self.assertIn("NRG_NEW_CAND", tickers, "Energy candidate must be accepted.")

    def test_custom_sector_limits(self):
        """
        Verify that custom sector limits passed to StrategyV6Engine are strictly respected.
        """
        custom_engine = StrategyV6Engine(
            portfolio=self.portfolio,
            settings=self.settings,
            max_stocks_per_sector=5,
            sector_limits={"Technology": 2, "Energy": 1},
        )

        for i in range(4):
            s = self._create_synthetic_stock(f"CUST_TECH_{i}", base_price=100.0 + i, trend=0.005)
            s.sector = "Technology"
            s.save(update_fields=["sector"])

        for i in range(3):
            s = self._create_synthetic_stock(f"CUST_NRG_{i}", base_price=50.0 + i, trend=0.004)
            s.sector = "Energy"
            s.save(update_fields=["sector"])

        cands = custom_engine.screen_v6_candidates(
            portfolio=self.portfolio,
            calculation_date=self.today,
            available_capital=Decimal("50000.00"),
            open_slots=10,
        )

        tech_cands = [c for c in cands if c.sector == "Technology"]
        nrg_cands = [c for c in cands if c.sector == "Energy"]

        self.assertEqual(len(tech_cands), 2, "Technology must be capped strictly at custom limit 2.")
        self.assertEqual(len(nrg_cands), 1, "Energy must be capped strictly at custom limit 1.")

    def test_evaluate_v6_candidate_pure_sector_gatekeeper(self):
        """
        Verify that the standalone evaluate_v6_candidate screener respects sector concentration.
        """
        closes = [100.0 + (i * 0.5) for i in range(60)]
        highs = [p + 2.0 for p in closes]
        lows = [p - 2.0 for p in closes]
        vols = [1000000] * 60

        # When Technology is at 5 holdings:
        res_blocked = evaluate_v6_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=vols,
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            sector="Technology",
            current_sector_counts={"Technology": 5},
            max_per_sector=5,
        )
        self.assertFalse(res_blocked["is_eligible"])
        self.assertIn("Sector concentration limit reached", res_blocked["reason"])
        self.assertEqual(res_blocked["sector"], "Technology")

        # When Healthcare is at 2 holdings:
        res_ok = evaluate_v6_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=vols,
            atr_14=Decimal("3.00"),
            portfolio_equity=Decimal("100000.00"),
            sector="Health Care",
            current_sector_counts={"Healthcare": 2},
            max_per_sector=5,
        )
        self.assertTrue(res_ok["is_eligible"])
        self.assertEqual(res_ok["sector"], "Healthcare")



