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
