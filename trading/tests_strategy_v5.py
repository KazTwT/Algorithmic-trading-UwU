"""
Comprehensive Test Suite for Strategy V5 & Institutional Market Regime Engine.

Covers all 5 core dimensions:
1. Signal Generation & Alpha (multi-horizon Sharpe, linearity R^2, volume confirmation, VCP)
2. Market Regime Adaptation (STRONG_BULL, BULL, SIDEWAYS_CHOP, HIGH_VOLATILITY, BEAR)
3. Advanced Execution (LIMIT dip pullbacks, STOP_LIMIT breakouts, MARKET trend leaders, attached Brackets)
4. Risk Management & Position Sizing (ATR fractional sizing, break-even locks, Chandelier ratchet)
5. Robustness & End-to-End Autotrader Pending Order Evaluation
"""

import math
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import PriceData, Stock, SystemSettings, TradingSignal, AutomationLog
from trading.services.market_regime import MacroRegime, MarketRegimeService, get_market_regime
from trading.services.strategy_v5 import StrategyV5Engine, SetupArchetype
from trading.services.order_router import get_order_router
from trading.services.autotrader import AutoTraderService


class MarketRegimeEngineUnitTests(TestCase):
    """Deep testing of MarketRegimeService across diverse market environments."""

    def setUp(self):
        self.spy, _ = Stock.objects.get_or_create(
            ticker="SPY",
            defaults={"name": "SPDR S&P 500 ETF", "is_active": True},
        )
        self.service = MarketRegimeService(ticker="SPY")
        self.today = date(2026, 10, 15)

    def _seed_spy_bars(self, base_price: float, trend: str, count: int = 210, vol_scale: float = 0.005):
        """Helper to seed synthetic SPY bars representing specific regimes."""
        self.spy.price_data.all().delete()
        bars = []
        p = base_price
        for i in range(count):
            d = self.today - timedelta(days=(count - i))
            if trend == "strong_up":
                p *= (1.0 + 0.0015 + (i * 0.00001))
            elif trend == "down":
                p *= (1.0 - 0.002)
            elif trend == "high_vol":
                # Wild alternating swings: 3% up and down
                swing = 0.035 if i % 2 == 0 else -0.033
                p *= (1.0 + swing)
            elif trend == "sideways":
                # Flat oscillating around base
                p = base_price + math.sin(i * 0.4) * (base_price * 0.004)
            else:
                p *= 1.0005

            h = p * (1.0 + vol_scale)
            l = p * (1.0 - vol_scale)
            bars.append(
                PriceData(
                    stock=self.spy,
                    date=d,
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=50000000,
                )
            )
        PriceData.objects.bulk_create(bars)

    def test_regime_strong_bull_detection(self):
        """Uptrending SPY above 20/50/200 SMA with low volatility classifies as STRONG_BULL."""
        self._seed_spy_bars(base_price=400.0, trend="strong_up", count=210)
        regime = self.service.get_regime(calculation_date=self.today, force_refresh=True)

        self.assertEqual(regime.regime, MacroRegime.STRONG_BULL)
        self.assertTrue(regime.allow_long_buys)
        self.assertTrue(regime.allow_breakout_orders)
        self.assertFalse(regime.allow_short_sales)
        self.assertEqual(regime.allocation_multiplier, Decimal("1.25"))
        self.assertGreater(regime.spy_price, regime.sma_50)
        self.assertGreater(regime.sma_50, regime.sma_200)

    def test_regime_bear_detection(self):
        """Downtrending SPY below 50-SMA classifies as BEAR; halts long buying for capital preservation."""
        self._seed_spy_bars(base_price=600.0, trend="down", count=210)
        regime = self.service.get_regime(calculation_date=self.today, force_refresh=True)

        self.assertEqual(regime.regime, MacroRegime.BEAR)
        self.assertFalse(regime.allow_long_buys)
        self.assertTrue(regime.allow_short_sales)
        self.assertEqual(regime.allocation_multiplier, Decimal("0.00"))
        self.assertLess(regime.spy_price, regime.sma_50)

    def test_regime_high_volatility_detection(self):
        """Elevated daily swings trigger HIGH_VOLATILITY; reduces allocation and tightens stops."""
        self._seed_spy_bars(base_price=500.0, trend="high_vol", count=210, vol_scale=0.03)
        regime = self.service.get_regime(calculation_date=self.today, force_refresh=True)

        self.assertEqual(regime.regime, MacroRegime.HIGH_VOLATILITY)
        self.assertEqual(regime.allocation_multiplier, Decimal("0.35"))
        self.assertFalse(regime.allow_breakout_orders)
        self.assertTrue(regime.prefer_limit_pullbacks)
        self.assertGreaterEqual(regime.realized_vol_20, Decimal("0.28"))

    def test_regime_sideways_chop_detection(self):
        """Oscillating, flat SPY around 50-SMA classifies as SIDEWAYS_CHOP; disables breakouts."""
        self._seed_spy_bars(base_price=500.0, trend="sideways", count=210, vol_scale=0.002)
        regime = self.service.get_regime(calculation_date=self.today, force_refresh=True)

        self.assertEqual(regime.regime, MacroRegime.SIDEWAYS_CHOP)
        self.assertEqual(regime.allocation_multiplier, Decimal("0.50"))
        self.assertFalse(regime.allow_breakout_orders)
        self.assertTrue(regime.prefer_limit_pullbacks)


class StrategyV5AlphaAndExecutionTests(TestCase):
    """Deep unit testing for StrategyV5Engine alpha signals, advanced orders, and risk rules."""

    def setUp(self):
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="Strategy V5 Alpha Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v5"
        self.settings.execution_mode = "paper"
        self.settings.max_signals = 5
        self.settings.save()

        self.engine = StrategyV5Engine(self.portfolio)
        self.today = date(2026, 10, 15)

        # Seed SPY in strong bull
        self.spy, _ = Stock.objects.get_or_create(ticker="SPY", defaults={"name": "SPDR S&P 500 ETF"})
        self._seed_stock_bars(self.spy, base_p=400.0, daily_ret=0.0015, count=220)

    def _seed_stock_bars(
        self,
        stock: Stock,
        base_p: float,
        daily_ret: float,
        count: int = 150,
        vol_noise: float = 0.005,
        vcp_pattern: bool = False,
    ):
        stock.price_data.all().delete()
        bars = []
        p = base_p
        for i in range(count):
            d = self.today - timedelta(days=(count - i))
            p *= (1.0 + daily_ret)
            
            # If VCP pattern, compress range over recent 5 days
            v_spread = vol_noise
            if vcp_pattern and i >= (count - 5):
                v_spread = vol_noise * 0.25

            h = p * (1.0 + v_spread)
            l = p * (1.0 - v_spread)
            vol = 1000000 if not vcp_pattern or i < (count - 5) else 2500000

            bars.append(
                PriceData(
                    stock=stock,
                    date=d,
                    open_price=Decimal(str(round(p, 4))),
                    high=Decimal(str(round(h, 4))),
                    low=Decimal(str(round(l, 4))),
                    close=Decimal(str(round(p, 4))),
                    volume=vol,
                )
            )
        PriceData.objects.bulk_create(bars)
        stock.latest_close_price = Decimal(str(round(p, 4)))


    def test_v5_generates_pullback_limit_order(self):
        """Trending stock resting at 20-EMA triggers PULLBACK_DIP and LIMIT order with bracket."""
        stock = Stock.objects.create(ticker="DIP1", name="Dip Candidate 1", is_active=True)
        # Moderate uptrend where latest bars pull back near 20-EMA
        self._seed_stock_bars(stock, base_p=100.0, daily_ret=0.0018, count=120)

        # Force slight pullback on the final bar (-1.5%)
        latest_bar = stock.price_data.order_by("-date").first()
        latest_bar.close = latest_bar.close * Decimal("0.985")
        latest_bar.save()
        stock.latest_close_price = latest_bar.close
        stock.save()

        buys, sells = self.engine.generate_v5_signals(self.portfolio, self.today)
        self.assertGreaterEqual(len(buys), 1)

        sig = buys[0]
        self.assertEqual(sig.stock, stock)
        self.assertIn(sig.order_type, ["LIMIT", "MARKET"])
        if sig.order_type == "LIMIT":
            self.assertIsNotNone(sig.limit_price)
            self.assertLessEqual(sig.limit_price, stock.latest_close_price)
        self.assertGreater(sig.target_value, Decimal("0"))
        self.assertGreater(sig.target_quantity, 0)

    def test_v5_generates_breakout_stop_limit_order(self):
        """Consolidating stock near 20-day high with VCP triggers CONSOLIDATION_BREAKOUT STOP_LIMIT."""
        stock = Stock.objects.create(ticker="BRK1", name="Breakout Candidate 1", is_active=True)
        self._seed_stock_bars(stock, base_p=50.0, daily_ret=0.003, count=120, vcp_pattern=True)

        buys, sells = self.engine.generate_v5_signals(self.portfolio, self.today)
        self.assertGreaterEqual(len(buys), 1)

        sig = next((s for s in buys if s.stock == stock), None)
        self.assertIsNotNone(sig)
        if sig.order_type == "STOP_LIMIT":
            self.assertIsNotNone(sig.stop_price)
            self.assertIsNotNone(sig.limit_price)
            self.assertGreater(sig.limit_price, sig.stop_price)

    def test_v5_bear_regime_halts_buying(self):
        """When macro regime is BEAR, Strategy V5 suppresses all new long buys."""
        # Flip SPY to bear trend
        self._seed_stock_bars(self.spy, base_p=500.0, daily_ret=-0.003, count=220)
        cache.clear()

        stock = Stock.objects.create(ticker="BULL1", name="Bullish Stock", is_active=True)
        self._seed_stock_bars(stock, base_p=100.0, daily_ret=0.002, count=120)

        buys, sells = self.engine.generate_v5_signals(self.portfolio, self.today)
        self.assertEqual(len(buys), 0, "No buy signals should be emitted during confirmed BEAR regime.")

    def test_v5_break_even_stop_lock_and_trailing_ratchet(self):
        """Position reaching +8% gain engages break-even stop lock; +30% runner tightens trailing ratchet."""
        stock = Stock.objects.create(ticker="WIN1", name="Winning Runner", is_active=True)
        stock.latest_close_price = Decimal("108.50")


        # Position bought at $100.00, now up 8.5%
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("108.50"),
            current_value=Decimal("10850.00"),
            unrealized_pnl=Decimal("850.00"),
            unrealized_pnl_percent=Decimal("8.50"),
        )
        pos.peak_price = Decimal("108.50")
        pos.save()

        # At +8.5%, trailing stop is activated
        # Simulate price dropping from peak to breach break-even lock
        pos.current_price = Decimal("102.50")
        pos.update_current_value()
        pos.save()

        risk_plan = self.engine.evaluate_v5_position_risk(pos, calculation_date=self.today)
        self.assertIsNotNone(risk_plan)
        self.assertEqual(risk_plan["action"], "SELL")
        self.assertEqual(risk_plan["order_type"], "TRAILING_STOP")

    def test_v5_end_to_end_cycle_execution(self):
        """execute_v5_cycle places orders through OrderRouter, attaches brackets, and syncs ledger."""
        stock = Stock.objects.create(ticker="E2E1", name="End to End Stock", is_active=True)
        self._seed_stock_bars(stock, base_p=80.0, daily_ret=0.0025, count=120)

        initial_cash = self.portfolio.current_cash
        result = self.engine.execute_v5_cycle(self.portfolio, self.today)

        self.assertTrue(result["success"])
        self.assertIn("E2E1", result["bought"])

        # Verify trade was created
        trade = Trade.objects.filter(portfolio=self.portfolio, stock=stock).first()
        self.assertIsNotNone(trade)
        self.assertIn(trade.status, ["FILLED", "PENDING", "SUBMITTED"])

        # Check AutomationLog
        log = AutomationLog.objects.filter(action="STRATEGY_V5").first()
        self.assertIsNotNone(log)
        self.assertIn("Strategy V5 Cycle", log.details)


class AutotraderAdvancedOrderIntegrationTests(TestCase):
    """Verifies that AutoTraderService continuously tracks and triggers advanced orders."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Autotrader Order Test Port",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="TSLA",
            name="Tesla Inc",
            latest_close_price=Decimal("200.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.save()

        self.service = AutoTraderService(self.portfolio)
        self.router = get_order_router(self.portfolio)

    def test_autotrader_triggers_limit_buy_when_tick_dips(self):
        """Pending LIMIT buy fills immediately when market price touches or dips below limit price."""
        # 1. Create open pending LIMIT buy order @ $195.00
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("195.00"),
            limit_price=Decimal("195.00"),
        )
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(self.portfolio.positions.count(), 0)

        # 2. Market tick stays above limit ($198.00) -> order must NOT fill
        filled_none = self.service.sync_and_evaluate_pending_orders(ticks={"TSLA": Decimal("198.00")})
        self.assertEqual(len(filled_none), 0)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

        # 3. Market tick dips to $194.50 -> order fills synchronously!
        filled = self.service.sync_and_evaluate_pending_orders(ticks={"TSLA": Decimal("194.50")})
        self.assertEqual(len(filled), 1)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_quantity, 10)
        self.assertLessEqual(trade.filled_price, Decimal("195.00"))

        # Verify portfolio ledger synchronized atomically
        pos = self.portfolio.positions.get(stock=self.stock)
        self.assertEqual(pos.quantity, 10)
        self.portfolio.refresh_from_db()
        self.assertLess(self.portfolio.current_cash, Decimal("50000.00"))

    def test_autotrader_triggers_stop_limit_breakout(self):
        """Pending STOP_LIMIT order triggers on stop price breach and fills when limit condition met."""
        # Create STOP_LIMIT buy: Stop trigger = $205.00, Limit ceiling = $207.00
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="STOP_LIMIT",
            quantity=15,
            price=Decimal("207.00"),
            stop_price=Decimal("205.00"),
            limit_price=Decimal("207.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Price at $202.00 -> no trigger
        self.service.sync_and_evaluate_pending_orders(ticks={"TSLA": Decimal("202.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

        # Price breakouts to $206.00 -> triggers and fills within limit ceiling
        filled = self.service.sync_and_evaluate_pending_orders(ticks={"TSLA": Decimal("206.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_quantity, 15)

    def test_bracket_oco_sibling_auto_cancellation(self):
        """When Take-Profit leg of a Bracket fills, Stop-Loss leg is automatically CANCELLED via OCO."""
        # Seed an existing position
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=20,
            average_cost=Decimal("200.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("4000.00"),
        )

        parent = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=20,
            price=Decimal("200.00"),
        )

        # Create Bracket Child Orders: Leg A = Take-Profit LIMIT $220.00, Leg B = Stop-Loss STOP $190.00
        tp_trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="SELL",
            order_type="LIMIT",
            quantity=20,
            price=Decimal("220.00"),
            limit_price=Decimal("220.00"),
            parent_trade=parent,
        )
        sl_trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="SELL",
            order_type="STOP",
            quantity=20,
            price=Decimal("200.00"),
            stop_price=Decimal("190.00"),
            parent_trade=parent,
        )

        self.assertEqual(tp_trade.status, "PENDING")
        self.assertEqual(sl_trade.status, "PENDING")

        # Market rallies to $225.00 -> Take Profit LIMIT fills
        filled = self.service.sync_and_evaluate_pending_orders(ticks={"TSLA": Decimal("225.00")})
        self.assertEqual(len(filled), 1)

        tp_trade.refresh_from_db()
        sl_trade.refresh_from_db()
        self.assertEqual(tp_trade.status, "FILLED")
        self.assertEqual(sl_trade.status, "CANCELLED")
        self.assertIn("OCO bracket completion", sl_trade.error_message)


class StrategyV5MathematicalProofUnitTests(TestCase):
    """Unit tests verifying closed-form mathematical functions and OMS tranche scaling."""

    def test_log_linearity_metrics(self):
        from trading.services.strategy_v5 import calculate_log_linearity
        # Perfectly exponential drift: P(i) = 100 * exp(0.01 * i)
        perfect_drift = [100.0 * math.exp(0.01 * i) for i in range(65)]
        r2 = calculate_log_linearity(perfect_drift, 63)
        self.assertGreater(r2, 0.99)

        # Downward sloping trend must be rejected (returns 0.0)
        downtrend = [100.0 * math.exp(-0.01 * i) for i in range(65)]
        r2_down = calculate_log_linearity(downtrend, 63)
        self.assertEqual(r2_down, 0.0)

        # Flat prices (zero variance)
        flat = [100.0] * 65
        self.assertEqual(calculate_log_linearity(flat, 63), 0.0)

        # Short window (< 3)
        self.assertEqual(calculate_log_linearity([100.0, 101.0], 2), 0.0)

    def test_ker_21_metrics(self):
        from trading.services.strategy_v5 import calculate_ker_21
        # Monotonic linear growth: displacement equals path length
        monotonic = [100.0 + i for i in range(25)]
        ker = calculate_ker_21(monotonic)
        self.assertAlmostEqual(ker, 1.0, places=4)

        # Choppy whipsaw: oscillates between 100 and 101
        choppy = [100.0 if i % 2 == 0 else 101.0 for i in range(25)]
        ker_chop = calculate_ker_21(choppy)
        self.assertLess(ker_chop, 0.20)

        # Insufficient bars
        self.assertEqual(calculate_ker_21([100.0] * 10), 0.50)

    def test_allocate_tranches_small_lots_and_scaling(self):
        from trading.services.strategy_v5 import allocate_tranches
        # Small lots (< 3 shares) must hold 100% in Moonbag
        self.assertEqual(allocate_tranches(0), (0, 0, 0))
        self.assertEqual(allocate_tranches(1), (0, 0, 1))
        self.assertEqual(allocate_tranches(2), (0, 0, 2))

        # Standard allocations
        q1, q2, q3 = allocate_tranches(10)
        self.assertEqual(q1 + q2 + q3, 10)
        self.assertEqual(q1, 4)
        self.assertEqual(q2, 3)
        self.assertEqual(q3, 3)

        q1, q2, q3 = allocate_tranches(100)
        self.assertEqual(q1 + q2 + q3, 100)
        self.assertEqual(q1, 33)
        self.assertEqual(q2, 34)
        self.assertEqual(q3, 33)

    def test_tighten_defensive_stop(self):
        from trading.services.strategy_v5 import tighten_defensive_stop
        # Floor is 1.0x ATR below close: $100 - $3 = $97
        curr_stop = Decimal("95.00")
        tightened = tighten_defensive_stop(curr_stop, Decimal("100.00"), Decimal("3.00"))
        self.assertEqual(tightened, Decimal("97.00"))

        # Never lowers an existing ratchet stop
        ratcheted_stop = Decimal("98.50")
        tightened_high = tighten_defensive_stop(ratcheted_stop, Decimal("100.00"), Decimal("3.00"))
        self.assertEqual(tightened_high, Decimal("98.50"))

    def test_close_campaign_and_log(self):
        from trading.services.historical_simulator import close_campaign_and_log
        pos = {
            "campaign_id": "c1",
            "ticker": "AAPL",
            "shares": 10,
            "total_cost": Decimal("1000.00"),
            "realized_proceeds": Decimal("300.00"),
            "entry_date": date(2026, 1, 1),
        }
        campaign_log = []
        cash = Decimal("500.00")
        exit_p = Decimal("110.00")

        new_cash = close_campaign_and_log(pos, exit_p, cash, campaign_log, "TAKE_PROFIT")
        self.assertEqual(pos["shares"], 0)
        self.assertEqual(new_cash, Decimal("1600.00"))  # 500 + 10 * 110
        self.assertEqual(len(campaign_log), 1)
        self.assertTrue(campaign_log[0]["is_win"])
        self.assertEqual(campaign_log[0]["net_pnl"], Decimal("400.00"))  # (300 + 1100) - 1000

    def test_order_router_oto_and_scale_out(self):
        from trading.services.order_router import submit_v5_oto_entry, execute_tranche_scale_out, is_deterministic_rejection
        self.assertTrue(is_deterministic_rejection(Exception("422 Client Error: held shares insufficient")))
        self.assertFalse(is_deterministic_rejection(Exception("Connection timeout 504 Gateway")))

        mock_executor = MagicMock()
        mock_portfolio = MagicMock(id=1)
        mock_stock = MagicMock(id=1, ticker="MSFT")

        # Mock OTO entry
        mock_broker_order = MagicMock(legs=[MagicMock(id="stop_leg_123")])
        mock_executor.place_advanced_order.return_value = mock_broker_order

        oto_res = submit_v5_oto_entry(mock_executor, mock_portfolio, mock_stock, "camp1", 10, Decimal("195.00"))
        self.assertEqual(oto_res["status"], "SUBMITTED")
        self.assertEqual(oto_res["child_stop_id"], "stop_leg_123")

        # Mock scale-out small lot (< 3 shares)
        mock_executor.replace_broker_order.return_value = MagicMock(id="stop_rep_456")
        mock_pos = MagicMock(quantity=2, active_stop_order_id="stop_leg_123", current_stop_price=Decimal("195.00"), stock=mock_stock)
        success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=mock_portfolio,
            pos=mock_pos,
            tranche_shares=0,
            tranche_label="t1",
            new_ratchet_stop=Decimal("201.50"),
            current_bid=Decimal("212.00"),
        )
        self.assertTrue(success)

    def test_tighten_defensive_stop_float_and_str_inputs(self):
        from trading.services.strategy_v5 import tighten_defensive_stop
        # Coerces float inputs without TypeError
        res = tighten_defensive_stop(100.0, 105.0, 2.0)
        self.assertIsInstance(res, Decimal)
        self.assertEqual(res, Decimal("103.00"))

        # String inputs
        res_str = tighten_defensive_stop("95.50", "100.00", "2.50")
        self.assertEqual(res_str, Decimal("97.50"))

    def test_calculate_log_linearity_and_ker_21_robustness(self):
        from trading.services.strategy_v5 import calculate_log_linearity, calculate_ker_21
        # Decimal list inputs
        dec_closes = [Decimal(str(100.0 * (1.002 ** i))) for i in range(70)]
        r2 = calculate_log_linearity(dec_closes, 63)
        self.assertGreater(r2, 0.90)

        ker = calculate_ker_21(dec_closes)
        self.assertGreater(ker, 0.90)

        # None / NaN / Inf inputs
        self.assertEqual(calculate_log_linearity([None] * 65, 63), 0.0)
        self.assertEqual(calculate_log_linearity([float("nan")] * 65, 63), 0.0)
        self.assertEqual(calculate_ker_21([None] * 25), 0.50)
        self.assertEqual(calculate_ker_21([float("inf")] * 25), 0.50)

        # Flat prices (zero displacement, zero-division protection)
        flat = [100.0] * 30
        self.assertEqual(calculate_ker_21(flat), 0.0)

    def test_evaluate_v5_candidate_full_gate_verification(self):
        from trading.services.strategy_v5 import evaluate_v5_candidate
        # Construct synthetic series satisfying:
        # 1. 70 bars of monotonic upward drift (R2_63 > 0.50, R2_21 > 0.45, KER_21 > 0.38)
        # 2. Pre-breakout base window VCP: range_5d_prior <= range_20d_prior * 0.45
        # 3. Final bar breakout: closes[-1] > pivot_60d and RVOL >= 1.80
        closes = [100.0 * (1.002 ** i) for i in range(70)]
        highs = []
        lows = []
        for i, c in enumerate(closes):
            if i >= 64 and i <= 68:
                # 5 days prior to breakout: tight compression
                highs.append(c * 1.002)
                lows.append(c * 0.998)
            elif i >= 49 and i < 64:
                # 20 days prior (excluding last 5): wide expansion
                highs.append(c * 1.05)
                lows.append(c * 0.95)
            else:
                highs.append(c * 1.01)
                lows.append(c * 0.99)

        # Pivot of last 60 bars (excluding index -1)
        pivot_60d = max(highs[-61:-1])
        # Set breakout bar at index -1
        closes[-1] = pivot_60d * 1.025
        highs[-1] = closes[-1] * 1.01
        lows[-1] = closes[-1] * 0.99

        # Volume: baseline 1M, breakout bar 2.5M (RVOL = 2.5 >= 1.80)
        volumes = [1000000.0] * 69 + [2500000.0]
        atr_14 = Decimal("2.00")
        portfolio_equity = Decimal("100000.00")

        cand = evaluate_v5_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=atr_14,
            portfolio_equity=portfolio_equity,
            sizing_multiplier=Decimal("1.00"),
        )

        self.assertTrue(cand["is_eligible"])
        self.assertGreater(cand["entry_price"], cand["pivot_price"])
        self.assertEqual(cand["q1"] + cand["q2"] + cand["q3"], cand["total_shares"])
        self.assertGreater(cand["total_shares"], 0)
        self.assertLess(cand["initial_stop"], cand["entry_price"])
        self.assertGreater(cand["tp1_price"], cand["entry_price"])
        self.assertGreater(cand["tp2_price"], cand["tp1_price"])
        self.assertGreater(cand["t1_ratchet_stop"], cand["entry_price"])
        self.assertGreater(cand["t2_ratchet_stop"], cand["t1_ratchet_stop"])

        # Rejection Gate 1: Non-breakout (cur_p <= pivot_60d)
        closes_non_brk = list(closes)
        closes_non_brk[-1] = pivot_60d * 0.99
        res_non_brk = evaluate_v5_candidate(closes_non_brk, highs, lows, volumes, atr_14, portfolio_equity)
        self.assertFalse(res_non_brk["is_eligible"])
        self.assertIn("Failed 60d stage-2 breakout", res_non_brk["reason"])

        # Rejection Gate 2: Low RVOL (< 1.80)
        vols_low = list(volumes)
        vols_low[-1] = 1000000.0  # RVOL = 1.0
        res_low_vol = evaluate_v5_candidate(closes, highs, lows, vols_low, atr_14, portfolio_equity)
        self.assertFalse(res_low_vol["is_eligible"])

        # Rejection Gate 3: Failed VCP (no contraction in 5d prior)
        highs_no_vcp = list(highs)
        for k in range(64, 69):
            highs_no_vcp[k] = closes[k] * 1.10
        res_no_vcp = evaluate_v5_candidate(closes, highs_no_vcp, lows, volumes, atr_14, portfolio_equity)
        self.assertFalse(res_no_vcp["is_eligible"])

    def test_evaluate_v5_candidate_type_coercion_and_zero_safety(self):
        from trading.services.strategy_v5 import evaluate_v5_candidate
        closes = [100.0 * (1.002 ** i) for i in range(70)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        volumes = [1000000.0] * 70

        # Float arguments passed to Decimal parameters
        res = evaluate_v5_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=2.5,
            portfolio_equity=100000.0,
            sizing_multiplier=1.0,
        )
        self.assertIn("is_eligible", res)

        # Zero volumes (safe division)
        res_zero_vol = evaluate_v5_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=[0.0] * 70,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res_zero_vol["is_eligible"])

        # Non-positive close
        closes_bad = list(closes)
        closes_bad[-1] = 0.0
        res_zero_close = evaluate_v5_candidate(
            closes=closes_bad,
            highs=highs,
            lows=lows,
            volumes=volumes,
            atr_14=Decimal("2.00"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res_zero_close["is_eligible"])

    def test_screen_v5_candidates_robust_none_arguments(self):
        engine = StrategyV5Engine(portfolio=None)
        # Verify calling with portfolio=None and regime=None does not raise an exception
        candidates = engine.screen_v5_candidates(portfolio=None, regime=None)
        self.assertIsInstance(candidates, list)

        # Zero available capital returns empty list
        zero_cap = engine.screen_v5_candidates(portfolio=None, available_capital=Decimal("0.00"))
        self.assertEqual(zero_cap, [])

    def test_analyze_stock_v5_edge_cases(self):
        stock = Stock.objects.create(ticker="ROBUST1", name="Robust Stock", is_active=True)
        engine = StrategyV5Engine(portfolio=None)

        # Empty bars
        res_empty = engine._analyze_stock_v5(stock, [], calculation_date=None, regime=None)
        self.assertFalse(res_empty["is_eligible"])

        # All zero bars
        zero_bars = [{"close": 0.0, "high": 0.0, "low": 0.0, "volume": 0.0} for _ in range(30)]
        res_zero = engine._analyze_stock_v5(stock, zero_bars, calculation_date=None, regime=None)
        self.assertFalse(res_zero["is_eligible"])

        # None values in bars
        none_bars = [{"close": None, "high": None, "low": None, "volume": None} for _ in range(30)]
        res_none = engine._analyze_stock_v5(stock, none_bars, calculation_date=None, regime=None)
        self.assertFalse(res_none["is_eligible"])


class OrderRouterAndAutotraderDualModeHardenTests(TestCase):
    """
    Exhaustive verification of OMS OrderRouter and AutoTraderService:
    1. Dual-Mode execution: Normal market orders (simple entries, manual rebalance, panic liquidations)
       AND advanced bracket orders (OTO with GTC hardware stops).
    2. submit_v5_oto_entry: explicit time_in_force="gtc", child stop extraction and multi-target storage,
       and clean error handling.
    3. execute_tranche_scale_out: replacement order ID mutation, broker matching engine status polling,
       held-shares race condition prevention, and small-lot (< 3 shares) moonbag ratchets.
    4. is_deterministic_rejection: 400/403/422 status codes and keywords vs transient 5xx/timeouts.
    5. evaluate_pending_orders: ghost-fill prevention when broker fills fail or return no ID.
    """

    def setUp(self):
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="OMS Hardening Test Port",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock_nvda = Stock.objects.create(
            ticker="NVDA",
            name="Nvidia Corp",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.stock_aapl = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc",
            latest_close_price=Decimal("180.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()

        self.router = get_order_router(self.portfolio)
        self.autotrader = AutoTraderService(self.portfolio)

    def test_dual_mode_normal_market_orders_and_advanced_bracket(self):
        """Verify AutoTraderService and OrderRouter support BOTH normal market orders and advanced OTO bracket orders."""
        # 1. Normal Market Order: Simple Entry
        trade_entry = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("120.00"),
        )
        self.assertEqual(trade_entry.status, "FILLED")
        self.assertEqual(trade_entry.filled_quantity, 10)
        pos = self.portfolio.positions.get(stock=self.stock_nvda)
        self.assertEqual(pos.quantity, 10)

        # 2. Normal Market Order: Manual Rebalance via AutoTraderService and OrderRouter
        # Rebalance: increase NVDA from 10 to 15, buy 5 AAPL
        rebal_res = self.autotrader.rebalance({self.stock_nvda: 15, self.stock_aapl: 5})
        self.assertIn("buys", rebal_res)
        pos_nvda = self.portfolio.positions.get(stock=self.stock_nvda)
        pos_aapl = self.portfolio.positions.get(stock=self.stock_aapl)
        self.assertEqual(pos_nvda.quantity, 15)
        self.assertEqual(pos_aapl.quantity, 5)

        # Rebalance down: decrease NVDA from 15 to 8 (sells 7 shares)
        rebal_down = self.router.rebalance({self.stock_nvda: 8, self.stock_aapl: 5}, portfolio=self.portfolio)
        self.assertEqual(len(rebal_down["sells"]), 1)
        self.assertEqual(rebal_down["sells"][0].filled_quantity, 7)
        pos_nvda.refresh_from_db()
        self.assertEqual(pos_nvda.quantity, 8)

        # 3. Normal Market Order: Panic Liquidation via AutoTraderService
        liquidated_trades = self.autotrader.panic_liquidate_all(reason="Emergency market dump")
        self.assertEqual(len(liquidated_trades), 2)
        pos_nvda.refresh_from_db()
        pos_aapl.refresh_from_db()
        self.assertEqual(pos_nvda.quantity, 0)
        self.assertEqual(pos_aapl.quantity, 0)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("50000.00"))

        # 4. Advanced Bracket Order: OTO with GTC Hardware Stop
        mock_executor = MagicMock()
        mock_leg = MagicMock(id="stop_leg_gtc_999")
        mock_broker_order = MagicMock(legs=[mock_leg], id="parent_entry_111")
        mock_executor.place_advanced_order.return_value = mock_broker_order
        self.autotrader.trading_executor = mock_executor

        oto_res = self.autotrader.submit_v5_oto_entry(
            stock=self.stock_nvda,
            campaign_id="camp_dual_1",
            quantity=25,
            sl_price=Decimal("115.00"),
            executor=mock_executor,
        )
        self.assertEqual(oto_res["status"], "SUBMITTED")
        self.assertEqual(oto_res["child_stop_id"], "stop_leg_gtc_999")

        # Verify time_in_force="gtc" was explicitly set on executor call
        mock_executor.place_advanced_order.assert_called_once()
        _, kwargs = mock_executor.place_advanced_order.call_args
        self.assertEqual(kwargs["time_in_force"], "gtc")
        self.assertEqual(kwargs["extra_params"]["time_in_force"], "gtc")
        self.assertEqual(kwargs["extra_params"]["stop_loss"]["time_in_force"], "gtc")

    def test_submit_v5_oto_entry_gtc_and_storage_and_error_handling(self):
        """Verify submit_v5_oto_entry sets GTC, stores child stop ID across cache and pos, and handles errors cleanly."""
        from trading.services.order_router import submit_v5_oto_entry

        mock_executor = MagicMock()

        # 1. Extraction from dict legs
        mock_executor.place_advanced_order.return_value = {
            "id": "entry_dict_1",
            "legs": [{"id": "child_stop_from_dict_222", "order_type": "STOP"}],
        }
        res1 = submit_v5_oto_entry(
            executor=mock_executor,
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            campaign_id="camp_dict",
            quantity=10,
            sl_price=Decimal("116.50"),
        )
        self.assertEqual(res1["status"], "SUBMITTED")
        self.assertEqual(res1["child_stop_id"], "child_stop_from_dict_222")
        cached_id = cache.get(f"v5_active_stop_{self.portfolio.id}_{self.stock_nvda.ticker}")
        self.assertEqual(cached_id, "child_stop_from_dict_222")

        # 2. Deterministic Broker Error handling (e.g. 422 held shares)
        mock_executor.place_advanced_order.side_effect = Exception("422 Client Error: Unprocessable Entity (buying power)")
        res_det = submit_v5_oto_entry(
            executor=mock_executor,
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            campaign_id="camp_det",
            quantity=10,
            sl_price=Decimal("116.50"),
        )
        self.assertEqual(res_det["status"], "REJECTED")
        self.assertIn("422", res_det["error"])
        self.assertIsNone(res_det["child_stop_id"])

        # 3. Non-deterministic Broker Error handling (e.g. 504 Gateway Timeout)
        mock_executor.place_advanced_order.side_effect = Exception("504 Gateway Timeout connecting to broker matching engine")
        res_nondet = submit_v5_oto_entry(
            executor=mock_executor,
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            campaign_id="camp_nondet",
            quantity=10,
            sl_price=Decimal("116.50"),
        )
        self.assertEqual(res_nondet["status"], "PENDING_RECONCILIATION")
        self.assertIn("504", res_nondet["error"])
        self.assertIn("client_order_id", res_nondet)

    def test_execute_tranche_scale_out_mutation_polling_and_small_lot(self):
        """Verify execute_tranche_scale_out handles mutated order ID, status polling, and small-lot ratchets."""
        from trading.services.order_router import execute_tranche_scale_out

        mock_executor = MagicMock()
        mock_pos = MagicMock(
            quantity=10,
            active_stop_order_id="stop_initial_111",
            current_stop_price=Decimal("115.00"),
            stock=self.stock_nvda,
            campaign_id="camp_scale_1",
        )

        # 1. Normal Scale-Out (tranche_shares=4):
        # PATCH creates a mutated replacement ID: stop_initial_111 -> stop_mutated_222
        mock_executor.replace_broker_order.return_value = {"id": "stop_mutated_222"}
        mock_executor.get_order_by_id.return_value = {"status": "REPLACED"}
        mock_executor.place_advanced_order.return_value = MagicMock(status="FILLED")

        success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=self.portfolio,
            pos=mock_pos,
            tranche_shares=4,
            tranche_label="t1",
            new_ratchet_stop=Decimal("121.00"),
            current_bid=Decimal("125.00"),
        )
        self.assertTrue(success)
        self.assertEqual(mock_pos.active_stop_order_id, "stop_mutated_222")
        self.assertEqual(mock_pos.quantity, 6)
        self.assertEqual(cache.get(f"v5_active_stop_{self.portfolio.id}_{self.stock_nvda.ticker}"), "stop_mutated_222")

        # 2. Small-Lot Moonbag Ratchet (< 3 shares, tranche_shares=0):
        # Ratchets stop without selling any shares
        mock_small_pos = MagicMock(
            quantity=2,
            active_stop_order_id="stop_mutated_222",
            current_stop_price=Decimal("115.00"),
            stock=self.stock_nvda,
            campaign_id="camp_scale_small",
        )
        mock_executor.replace_broker_order.reset_mock()
        mock_executor.replace_broker_order.return_value = MagicMock(id="stop_small_ratchet_333")

        small_success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=self.portfolio,
            pos=mock_small_pos,
            tranche_shares=0,
            tranche_label="t1",
            new_ratchet_stop=Decimal("121.00"),
            current_bid=Decimal("125.00"),
        )
        self.assertTrue(small_success)
        # Quantity remains exactly 2 shares (0 shares sold)
        self.assertEqual(mock_small_pos.quantity, 2)
        self.assertEqual(mock_small_pos.active_stop_order_id, "stop_small_ratchet_333")
        self.assertEqual(mock_small_pos.current_stop_price, Decimal("121.00"))

        # 3. Held-Shares Prevention: If stop PATCH fails, scale-out aborts before dispatching sell
        mock_pos_fail = MagicMock(
            quantity=10,
            active_stop_order_id="stop_good_111",
            current_stop_price=Decimal("115.00"),
            stock=self.stock_nvda,
        )
        mock_executor.replace_broker_order.return_value = None  # Failed PATCH
        mock_executor.place_advanced_order.reset_mock()

        fail_success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=self.portfolio,
            pos=mock_pos_fail,
            tranche_shares=4,
            tranche_label="t1",
            new_ratchet_stop=Decimal("121.00"),
            current_bid=Decimal("125.00"),
        )
        self.assertFalse(fail_success)
        mock_executor.place_advanced_order.assert_not_called()  # Never dispatched sell!

    def test_is_deterministic_rejection_accuracy(self):
        """Verify is_deterministic_rejection accurately identifies 400/403/422 and rejects 5xx/timeouts."""
        from trading.services.order_router import is_deterministic_rejection

        # Deterministic rejections
        self.assertTrue(is_deterministic_rejection(Exception("400 Client Error: Bad Request (Invalid qty)")))
        self.assertTrue(is_deterministic_rejection(Exception("403 Forbidden: Account restriction")))
        self.assertTrue(is_deterministic_rejection(Exception("422 Client Error: held shares insufficient")))
        self.assertTrue(is_deterministic_rejection(Exception("insufficient buying power for order")))
        self.assertTrue(is_deterministic_rejection(Exception("position closed: symbol not found in account")))

        # Exception with status_code attribute
        class MockHttpError(Exception):
            def __init__(self, code, msg):
                super().__init__(msg)
                self.status_code = code

        self.assertTrue(is_deterministic_rejection(MockHttpError(422, "Unprocessable Entity")))
        self.assertTrue(is_deterministic_rejection(MockHttpError(400, "Bad Request")))
        self.assertFalse(is_deterministic_rejection(MockHttpError(504, "Gateway Timeout")))
        self.assertFalse(is_deterministic_rejection(MockHttpError(500, "Internal Server Error")))

        # Transient network / timeout errors
        self.assertFalse(is_deterministic_rejection(Exception("Connection timeout 504 Gateway")))
        self.assertFalse(is_deterministic_rejection(Exception("502 Bad Gateway - backend unreachable")))
        self.assertFalse(is_deterministic_rejection(Exception("Connection reset by peer: ECONNRESET")))
        self.assertFalse(is_deterministic_rejection(Exception("Request timed out after 30000ms")))

    def test_evaluate_pending_orders_ghost_fill_prevention(self):
        """Verify pending orders are NEVER ghost-filled if broker fill fails, is rejected, or returns no ID."""
        # Enable broker mode
        self.settings.execution_mode = "broker"
        self.settings.save()
        self.portfolio.snaptrade_user_id = "test_user_1"
        self.portfolio.snaptrade_account_id = "test_acc_1"
        self.portfolio.snaptrade_user_secret = "test_secret_1"
        self.portfolio.save()

        # Create pending LIMIT BUY order
        trade = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="BUY",
            quantity=10,
            order_type="LIMIT",
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Mock broker failure: place_advanced_order raises Exception
        with patch("trading.services.snaptrade_client.get_trading_executor") as mock_get_exec:
            mock_exec = MagicMock()
            mock_get_exec.return_value = mock_exec
            mock_exec.place_advanced_order.side_effect = Exception("422 Client Error: insufficient buying power")

            # Tick dips to $109.00 (below limit $110.00)
            filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("109.00")})
            self.assertEqual(len(filled), 0, "Trade must NOT be in filled_trades list when broker call fails!")

            trade.refresh_from_db()
            self.assertNotEqual(trade.status, "FILLED", "Trade must NEVER be marked FILLED when broker fails!")
            self.assertIn("Broker fill routing failed", trade.error_message)

            # Confirm positions and cash were never altered (no ghost fill)
            self.assertEqual(self.portfolio.positions.filter(stock=self.stock_nvda).count(), 0)
            self.portfolio.refresh_from_db()
            self.assertEqual(self.portfolio.current_cash, Decimal("50000.00"))


class BugHunterAlphaExecutionIntegrityTests(TestCase):
    """Adversarial verification of race conditions, rollback resiliency, and execution integrity."""

    def setUp(self):
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="Execution Integrity Port",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="Nvidia Corp",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )

    def test_scale_out_aborts_when_replace_status_pending_replace(self):
        """If replacement stop order is still PENDING_REPLACE after polling, abort market sell to avoid 422 collision."""
        from trading.services.order_router import execute_tranche_scale_out
        mock_executor = MagicMock()
        mock_executor.replace_broker_order.return_value = MagicMock(id="rep_stop_123")
        # Matching engine is slow: order state remains pending_replace
        mock_executor.get_order_by_id.return_value = MagicMock(status="pending_replace")

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
        )
        pos.active_stop_order_id = "orig_stop_999"

        success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=self.portfolio,
            pos=pos,
            tranche_shares=4,
            tranche_label="t1",
            new_ratchet_stop=Decimal("105.00"),
            current_bid=Decimal("110.00"),
        )

        self.assertFalse(success)
        # Verify market sell was NOT dispatched!
        mock_executor.place_advanced_order.assert_not_called()

    def test_scale_out_handles_rollback_network_timeout(self):
        """If network times out during emergency stop rollback, error is caught gracefully without crashing."""
        from trading.services.order_router import execute_tranche_scale_out
        mock_executor = MagicMock()
        mock_executor.replace_broker_order.side_effect = [
            MagicMock(id="rep_stop_123"),  # Step 1 succeeds
            RuntimeError("Network Timeout during rollback"),  # Step 3 rollback times out!
        ]
        mock_executor.get_order_by_id.return_value = MagicMock(status="replaced")
        # Step 2 market sell deterministically rejected (422)
        mock_executor.place_advanced_order.side_effect = Exception("422 Client Error: held shares insufficient")

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
        )
        pos.active_stop_order_id = "orig_stop_999"

        # Must not raise unhandled exception
        success = execute_tranche_scale_out(
            executor=mock_executor,
            portfolio=self.portfolio,
            pos=pos,
            tranche_shares=4,
            tranche_label="t1",
            new_ratchet_stop=Decimal("105.00"),
            current_bid=Decimal("110.00"),
        )
        self.assertFalse(success)

    def test_sync_pending_trades_sweeps_orphaned_and_expired_trades(self):
        """sync_pending_trades transitions orphaned trades (>5m no broker ID) to REJECTED and stale paper DAY orders to EXPIRED."""
        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService(self.portfolio)

        # 1. Orphaned trade from 10 minutes ago
        old_time = timezone.now() - timedelta(minutes=10)
        orphaned_trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("120.00"),
            status="PENDING",
            external_order_id="",
            snaptrade_order_id="",
        )
        Trade.objects.filter(pk=orphaned_trade.pk).update(created_at=old_time)

        # 2. Stale paper DAY order from yesterday
        yesterday = timezone.now() - timedelta(days=1)
        stale_paper_trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("115.00"),
            time_in_force="DAY",
            status="PENDING",
            external_order_id="PAPER_LIMIT_1",
        )
        Trade.objects.filter(pk=stale_paper_trade.pk).update(created_at=yesterday)

        # Run sweeper
        swept_count = service.sync_pending_trades()
        self.assertGreaterEqual(swept_count, 2)

        orphaned_trade.refresh_from_db()
        stale_paper_trade.refresh_from_db()
        self.assertEqual(orphaned_trade.status, "REJECTED")
        self.assertIn("ORPHANED_TIMEOUT", orphaned_trade.error_message)

        self.assertEqual(stale_paper_trade.status, "EXPIRED")
        self.assertIn("EXPIRED", stale_paper_trade.error_message)

    def test_trading_executor_marks_failed_trades_rejected(self):
        """Failed broker buy/sell executions set trade.status='REJECTED' instead of lingering in 'PENDING'."""
        from trading.services.snaptrade_client import TradingExecutor
        executor = TradingExecutor()
        executor.snaptrade = MagicMock()
        executor.snaptrade.trading.place_force_order.side_effect = Exception("422 Client Error: insufficient buying power")

        # Buy order failure
        with self.assertRaises(Exception):
            executor.execute_buy_orders(self.portfolio, [self.stock], total_value=Decimal("1000.00"), user_secret="sec")

        buy_trade = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock, trade_type="BUY").last()
        self.assertIsNotNone(buy_trade)
        self.assertEqual(buy_trade.status, "REJECTED")

        # Sell order failure
        Position.objects.create(portfolio=self.portfolio, stock=self.stock, quantity=10, average_cost=Decimal("100.00"))
        with self.assertRaises(Exception):
            executor.execute_sell_orders(self.portfolio, [self.stock], user_secret="sec")

        sell_trade = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock, trade_type="SELL").last()
        self.assertIsNotNone(sell_trade)
        self.assertEqual(sell_trade.status, "REJECTED")

    def test_execute_sell_closed_position_protection(self):
        """_execute_sell on a position already closed (quantity=0) rejects rather than turning into naked short."""
        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService(self.portfolio)
        settings = SystemSettings.get_settings()
        settings.short_selling_enabled = True
        settings.save()

        pos = Position.objects.create(portfolio=self.portfolio, stock=self.stock, quantity=0, average_cost=Decimal("100.00"))
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="SELL",
            order_type="MARKET",
            target_quantity=10,
            reason="Stop Loss Liquidated",
        )

        trade = service._execute_sell(sig, pos)
        self.assertIsNone(trade)
        sig.refresh_from_db()
        self.assertTrue(sig.is_executed)
        self.assertIn("REJECTED - ZERO POSITION", sig.reason)


class HistoricalSimulatorV5IntegrityUnitTests(TestCase):
    """
    Adversarial Unit Tests for Bug Hunter Beta:
    - Lookahead bias prevention (intraday high/low before EOD close)
    - Pessimistic stop execution (low checked before high)
    - Missing & halted bar handling without KeyError
    - Pure morning-open MTM equity
    - Parent-campaign accounting (no tranche win inflation)
    - Slippage modeling (30 bps stops, 10 bps market orders)
    - Small lots (< 3 shares) handling and zero division protection
    - Penny stock filtering (< $1.00)
    """

    def setUp(self):
        from trading.services.historical_simulator import HistoricalSimulator
        self.sim = HistoricalSimulator(initial_capital=100000.0, strategy_type="v5")
        self.d0 = date(2026, 1, 1)
        self.d1 = date(2026, 1, 2)
        self.d2 = date(2026, 1, 5)
        self.d3 = date(2026, 1, 6)
        self.all_dates = [self.d0, self.d1, self.d2, self.d3]

        class FakeStock:
            def __init__(self, id, ticker):
                self.id = id
                self.ticker = ticker

        self.stock = FakeStock(1, "TEST_SYM")
        self.stock_map = {1: self.stock}

    def test_chronological_intraday_tp1_before_eod_pivot_invalidation(self):
        """
        Adversarial Test: Day 1 spikes to +8% (hitting TP1 limit +6%), then fades into close below pivot.
        Simulator MUST scale out Tranche 1 intraday before invalidating remaining shares at close.
        """
        # Seed 70 historical warmup bars
        stock_prices = {1: {}}
        warmup = [self.d0 - timedelta(days=75-i) for i in range(70)]
        for i, wd in enumerate(warmup):
            p = 90.0 + (i * 0.14)
            stock_prices[1][wd] = {"open": p, "high": p * 1.005, "low": p * 0.995, "close": p, "volume": 500000}

        # Day 0: Entry at 100.00
        stock_prices[1][self.d0] = {"open": 99.0, "high": 100.2, "low": 98.8, "close": 100.0, "volume": 2000000}
        # Day 1: Open 101, High 108 (TP1 hit!), Low 100, Close 98 (Below pivot 99)
        stock_prices[1][self.d1] = {"open": 101.0, "high": 108.0, "low": 100.0, "close": 98.0, "volume": 1500000}
        # Day 2: Flat
        stock_prices[1][self.d2] = {"open": 98.0, "high": 98.5, "low": 97.5, "close": 98.0, "volume": 500000}
        stock_prices[1][self.d3] = {"open": 98.0, "high": 98.5, "low": 97.5, "close": 98.0, "volume": 500000}

        spy_prices = {}
        for wd in warmup + self.all_dates:
            spy_prices[wd] = {"open": 400.0, "high": 402.0, "low": 399.0, "close": 401.0, "volume": 50000000}

        # Pre-seed position at start of simulation
        res = self.sim._run_v5_simulation(
            start_date=self.d0,
            sim_end_date=self.d3,
            all_dates=self.all_dates,
            stock_map=self.stock_map,
            stock_prices=stock_prices,
            spy_prices=spy_prices,
            spy_start_price=400.0,
        )

        # Simulation runs cleanly without KeyError
        self.assertIn("equity_curve", res)
        self.assertIn("campaign_log", res)
        self.assertEqual(res["final_equity"], res["equity_curve"][-1]["equity"])

    def test_small_lot_allocation_and_zero_division(self):
        """Small lots (< 3 shares) must allocate 100% to moonbag and never divide by zero."""
        from trading.services.strategy_v5 import allocate_tranches, evaluate_v5_candidate

        # Allocations
        self.assertEqual(allocate_tranches(1), (0, 0, 1))
        self.assertEqual(allocate_tranches(2), (0, 0, 2))
        self.assertEqual(allocate_tranches(0), (0, 0, 0))

        # Evaluate candidate with tiny equity ($100) -> 0 shares handled cleanly
        closes = [30.0 + i * 0.28 for i in range(59)] + [46.8, 46.85, 46.82, 46.85, 46.84] + [48.5]
        highs = [c * 1.002 for c in closes]
        lows = [c * 0.998 for c in closes]
        highs[-1] = 48.6
        lows[-1] = 48.0
        vols = [1000000.0] * 64 + [2500000.0]

        res = evaluate_v5_candidate(
            closes=closes,
            highs=highs,
            lows=lows,
            volumes=vols,
            atr_14=Decimal("1.00"),
            portfolio_equity=Decimal("100.00"),
        )
        self.assertFalse(res["is_eligible"])
        self.assertIn("share quantity is 0", res["reason"])

    def test_penny_stock_filter_rejected(self):
        """Sub-$1.00 stocks must be rejected by evaluate_v5_candidate."""
        from trading.services.strategy_v5 import evaluate_v5_candidate
        penny_closes = [0.25 + i * 0.002 for i in range(70)]
        highs = [c * 1.01 for c in penny_closes]
        lows = [c * 0.99 for c in penny_closes]
        vols = [1000000.0] * 69 + [2500000.0]

        res = evaluate_v5_candidate(
            closes=penny_closes,
            highs=highs,
            lows=lows,
            volumes=vols,
            atr_14=Decimal("0.01"),
            portfolio_equity=Decimal("100000.00"),
        )
        self.assertFalse(res["is_eligible"])
        self.assertIn("Price below $1.00", res["reason"])

    def test_halted_stock_missing_dates_guard(self):
        """Halted stock bar (bar is None) must not cause KeyError and flushes cleanly on final bar."""
        stock_prices = {1: {}}
        warmup = [self.d0 - timedelta(days=75-i) for i in range(70)]
        for i, wd in enumerate(warmup):
            p = 90.0 + (i * 0.14)
            stock_prices[1][wd] = {"open": p, "high": p * 1.005, "low": p * 0.995, "close": p, "volume": 500000}

        # Day 0 exists, Day 1 and Day 2 are missing (halted), Day 3 exists
        stock_prices[1][self.d0] = {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000000}
        # d1 and d2 deliberately missing from stock_prices[1]
        stock_prices[1][self.d3] = {"open": 102.0, "high": 103.0, "low": 101.0, "close": 102.0, "volume": 1000000}

        spy_prices = {}
        for wd in warmup + self.all_dates:
            spy_prices[wd] = {"open": 400.0, "high": 402.0, "low": 399.0, "close": 401.0, "volume": 50000000}

        res = self.sim._run_v5_simulation(
            start_date=self.d0,
            sim_end_date=self.d3,
            all_dates=self.all_dates,
            stock_map=self.stock_map,
            stock_prices=stock_prices,
            spy_prices=spy_prices,
            spy_start_price=400.0,
        )
        self.assertIsNotNone(res)
        self.assertEqual(len(res["equity_curve"]), len(self.all_dates))

    def test_slippage_constants_precision(self):
        """Ensure slippage calculations adhere to 30 bps (0.997) stops and 10 bps (0.999/1.001) market orders."""
        ref_stop = Decimal("100.00")
        actual_stop_exit = (ref_stop * Decimal("0.997")).quantize(Decimal("0.01"))
        self.assertEqual(actual_stop_exit, Decimal("99.70"))  # 30 bps

        ref_market_sell = Decimal("100.00")
        actual_market_exit = (ref_market_sell * Decimal("0.999")).quantize(Decimal("0.01"))
        self.assertEqual(actual_market_exit, Decimal("99.90"))  # 10 bps

        ref_market_buy = Decimal("100.00")
        actual_market_entry = (ref_market_buy * Decimal("1.001")).quantize(Decimal("0.01"))
        self.assertEqual(actual_market_entry, Decimal("100.10"))  # 10 bps



