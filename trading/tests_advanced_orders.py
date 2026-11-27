"""
Comprehensive Test Suite for Advanced Order Types, Order Router, Risk Guardrails,
Short Alpha Strategy Integration, and Web Order Management.

Guarantees:
- 100% Mock / Local Database Fixtures: ZERO live external network calls (No Massive API / SnapTrade leaks).
- Covers all order types: MARKET, LIMIT, STOP, STOP_LIMIT, TRAILING_STOP, BRACKET/OCO.
- Tests edge cases: Price gaps below limit, trailing stop ratchet dynamics, OCO auto-cancellation,
  and risk guardrails.
"""

from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch, MagicMock
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, PriceData, SystemSettings, TradingSignal, AutomationLog
from trading.services.order_router import OrderRouterService, get_order_router
from trading.services.risk_manager import get_risk_manager, RiskViolationError
from trading.services.autotrader import AutoTraderService


class AdvancedOrderRouterUnitTests(TestCase):
    """Deep unit testing for OrderRouterService across all order execution paths."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Advanced Order Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock_nvda = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.stock_aapl = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("150.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.short_selling_enabled = False
        self.settings.save()
        self.router = get_order_router(self.portfolio)

    def test_market_buy_and_sell_paper_fill(self):
        """MARKET orders must fill immediately at nominal price with exact cash & position synchronization."""
        # 1. Market BUY
        trade_buy = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("120.00"),
        )
        self.assertEqual(trade_buy.status, "FILLED")
        self.assertEqual(trade_buy.filled_quantity, 10)
        self.assertEqual(trade_buy.filled_price, Decimal("120.00"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("48800.00"))

        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_nvda)
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.average_cost, Decimal("120.00"))

        # 2. Market SELL
        trade_sell = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="SELL",
            order_type="MARKET",
            quantity=4,
            price=Decimal("130.00"),
        )
        self.assertEqual(trade_sell.status, "FILLED")
        self.assertEqual(trade_sell.filled_quantity, 4)
        self.assertEqual(trade_sell.filled_price, Decimal("130.00"))
        self.portfolio.refresh_from_db()
        # 48800 + (4 * 130 = 520) = 49320.00
        self.assertEqual(self.portfolio.current_cash, Decimal("49320.00"))

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 6)

    def test_limit_buy_execution_criteria(self):
        """LIMIT BUY orders must remain PENDING until market tick drops to or below the limit price."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            limit_price=Decimal("145.00"),
            price=Decimal("145.00"),
        )
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.limit_price, Decimal("145.00"))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("50000.00"))  # Unchanged until fill

        # Tick at $148 (Above limit): Should NOT fill
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"AAPL": Decimal("148.00")})
        self.assertEqual(len(filled), 0)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

        # Tick at $144.50 (Below limit): FILLS at best price
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"AAPL": Decimal("144.50")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("144.50"))
        self.assertEqual(trade.filled_quantity, 10)

        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("48555.00"))  # 50,000 - 1,445.00

    def test_limit_sell_execution_criteria(self):
        """LIMIT SELL orders must remain PENDING until market tick rises to or above the limit price."""
        # Establish initial position
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            quantity=10,
            average_cost=Decimal("140.00"),
            current_price=Decimal("140.00"),
            current_value=Decimal("1400.00"),
        )

        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="SELL",
            order_type="LIMIT",
            quantity=10,
            limit_price=Decimal("155.00"),
            price=Decimal("155.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Tick at $152: Should NOT fill
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"AAPL": Decimal("152.00")})
        self.assertEqual(len(filled), 0)

        # Tick at $156: FILLS at $156
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"AAPL": Decimal("156.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("156.00"))

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("51560.00"))  # 50,000 + 1,560

    def test_stop_loss_sell_execution(self):
        """STOP SELL order must trigger market execution when tick price breaches stop threshold downwards."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=20,
            average_cost=Decimal("120.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("2400.00"),
        )

        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="SELL",
            order_type="STOP",
            quantity=20,
            stop_price=Decimal("110.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Price holds at $112: No trigger
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("112.00")})
        self.assertEqual(len(filled), 0)

        # Price dips to $109.50 (Breaches $110): Triggers and fills at $109.50
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("109.50")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("109.50"))

        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_nvda)
        self.assertEqual(pos.quantity, 0)

    def test_stop_buy_breakout_execution(self):
        """STOP BUY orders (e.g. momentum breakout) trigger when market tick rises to or above stop_price."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="STOP",
            quantity=10,
            stop_price=Decimal("130.00"),
            price=Decimal("120.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Price at $125: Below $130, does not fill
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("125.00")})
        self.assertEqual(len(filled), 0)

        # Price surges to $132: Breaches $130 upwards -> Triggers and fills at $132
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("132.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("132.00"))

    def test_stop_limit_buy_execution(self):
        """STOP_LIMIT BUY triggers when stop breached, but fills only when price <= limit_price."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="STOP_LIMIT",
            quantity=10,
            stop_price=Decimal("130.00"),
            limit_price=Decimal("133.00"),
            price=Decimal("120.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Price gaps above limit to $135: Stop breached ($135 >= $130), status becomes TRIGGERED,
        # but price ($135) > limit ($133), so does NOT fill!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("135.00")})
        self.assertEqual(len(filled), 0)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "TRIGGERED")

        # Price pulls back into limit range to $132: Now it FILLS!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("132.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("132.00"))

    def test_stop_limit_sell_with_gap_down(self):
        """STOP_LIMIT SELL triggers when stop is breached, but fills ONLY if price satisfies limit price."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=15,
            average_cost=Decimal("120.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("1800.00"),
        )

        # Stop at $115, Limit at $113 (Willing to sell between 113 and 115, but not below 113)
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="SELL",
            order_type="STOP_LIMIT",
            quantity=15,
            stop_price=Decimal("115.00"),
            limit_price=Decimal("113.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Gap down to $110: Stop is breached ($110 <= $115), status becomes TRIGGERED,
        # but price ($110) is below limit ($113), so it must NOT fill!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("110.00")})
        self.assertEqual(len(filled), 0)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "TRIGGERED")

        # Next tick recovers to $114 (Between limit and stop): Now it FILLS!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("114.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("114.00"))

    def test_trailing_stop_sell_ratchets_and_triggers(self):
        """TRAILING_STOP SELL ratchets dynamic stop upward as peak watermark rises, then fills when drop exceeds trail %."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("1000.00"),
        )

        # 5.0% trailing stop on NVDA starting at $100 (initial stop = $95)
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="SELL",
            order_type="TRAILING_STOP",
            quantity=10,
            price=Decimal("100.00"),
            trail_percent=Decimal("5.00"),
        )
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.peak_price, Decimal("100.00"))

        # Price climbs to $110: Stop ratchets to $110 * 0.95 = $104.50
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("110.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.peak_price, Decimal("110.00"))
        self.assertEqual(trade.stop_price, Decimal("104.50"))

        # Price climbs to $120: Stop ratchets to $120 * 0.95 = $114.00
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("120.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.peak_price, Decimal("120.00"))
        self.assertEqual(trade.stop_price, Decimal("114.00"))

        # Price pulls back to $116: Above $114.00, does NOT trigger
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("116.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.peak_price, Decimal("120.00"))
        self.assertEqual(trade.stop_price, Decimal("114.00"))

        # Price drops to $113.50 (Breaches $114.00): TRIGGERS AND FILLS!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("113.50")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("113.50"))

    def test_trailing_stop_buy_short_cover_ratchet(self):
        """TRAILING_STOP BUY ratchets dynamic stop downward as trough decreases, then fills when bounce exceeds trail %."""
        self.settings.short_selling_enabled = True
        self.settings.save()

        # Short position: 10 shares short @ $200
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=-10,
            average_cost=Decimal("200.00"),
            current_price=Decimal("200.00"),
            current_value=Decimal("-2000.00"),
        )

        # 4.0% trailing stop cover starting at $200
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="TRAILING_STOP",
            quantity=10,
            price=Decimal("200.00"),
            trail_percent=Decimal("4.00"),
            is_short_authorized=True,
        )
        self.assertEqual(trade.status, "PENDING")

        # Price drops to $180: Trough updates to $180, stop ratchets down to $180 * 1.04 = $187.20
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("180.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.peak_price, Decimal("180.00"))
        self.assertEqual(trade.stop_price, Decimal("187.20"))

        # Price drops to $160: Trough updates to $160, stop ratchets down to $160 * 1.04 = $166.40
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("160.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.peak_price, Decimal("160.00"))
        self.assertEqual(trade.stop_price, Decimal("166.40"))

        # Price bounces to $164: Below $166.40, does not trigger
        self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("164.00")})
        trade.refresh_from_db()
        self.assertEqual(trade.status, "PENDING")

        # Price bounces to $167.00: Breaches $166.40 upwards -> FILLS to cover short!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("167.00")})
        self.assertEqual(len(filled), 1)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("167.00"))

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

    def test_oco_bracket_order_cancellation(self):
        """When an OCO bracket child order fills (e.g. Take-Profit), its sibling (Stop-Loss) must be automatically CANCELLED."""
        # Entry order: BUY 10 shares NVDA @ $100
        parent_trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("100.00"),
            take_profit_price=Decimal("115.00"),
            stop_loss_price=Decimal("92.00"),
        )
        self.assertEqual(parent_trade.status, "FILLED")

        # Verify 2 child orders created
        children = list(Trade.objects.filter(parent_trade=parent_trade))
        self.assertEqual(len(children), 2)

        tp_order = next(c for c in children if c.order_type == "LIMIT")
        sl_order = next(c for c in children if c.order_type == "STOP")

        self.assertEqual(tp_order.status, "PENDING")
        self.assertEqual(tp_order.limit_price, Decimal("115.00"))
        self.assertEqual(sl_order.status, "PENDING")
        self.assertEqual(sl_order.stop_price, Decimal("92.00"))

        # Market rallies to $116: Take-Profit triggers and fills
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("116.00")})
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0].id, tp_order.id)

        tp_order.refresh_from_db()
        sl_order.refresh_from_db()

        self.assertEqual(tp_order.status, "FILLED")
        # Sibling stop-loss must be CANCELLED by OCO logic!
        self.assertEqual(sl_order.status, "CANCELLED")
        self.assertIn("OCO bracket completion", sl_order.error_message)

    def test_cancel_order_removes_from_order_book(self):
        """Cancelling an order sets status to CANCELLED and prevents future execution."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            order_type="LIMIT",
            quantity=5,
            limit_price=Decimal("140.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        success = self.router.cancel_order(trade.id, reason="User cancelled via dashboard")
        self.assertTrue(success)
        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")

        # Tick at $135: Should NOT fill cancelled trade
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"AAPL": Decimal("135.00")})
        self.assertEqual(len(filled), 0)

    def test_risk_manager_validations(self):
        """Risk guardrail rejects invalid parameters before creating any trade record."""
        # Negative quantity
        with self.assertRaises(RiskViolationError):
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="MARKET",
                quantity=-5,
            )

        # LIMIT order with limit_price <= 0
        with self.assertRaises(RiskViolationError):
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="LIMIT",
                quantity=5,
                limit_price=Decimal("0.00"),
                price=Decimal("0.00"),
            )

        # STOP order without stop_price
        with self.assertRaises(RiskViolationError):
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="SELL",
                order_type="STOP",
                quantity=5,
                stop_price=None,
            )

        # TRAILING_STOP with trail_percent > 50%
        with self.assertRaises(RiskViolationError):
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="SELL",
                order_type="TRAILING_STOP",
                quantity=5,
                trail_percent=Decimal("55.00"),
            )

        # Unauthorized naked short sell
        with self.assertRaises(RiskViolationError):
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="SELL",
                order_type="MARKET",
                quantity=10,
                is_short_authorized=False,
            )


class AdvancedOrderAutotraderIntegrationTests(TestCase):
    """Integration testing between AutoTraderService tick evaluation and advanced order router."""

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Autotrader Integration Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="MSFT",
            name="Microsoft Corp.",
            latest_close_price=Decimal("300.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()
        self.autotrader = AutoTraderService(portfolio=self.portfolio)

    def test_autotrader_rapid_fire_fills_pending_orders(self):
        """AutoTrader rapid-fire tick evaluation evaluates pending orders and executes fills."""
        # Create a pending limit order
        router = get_order_router(self.portfolio)
        trade = router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            limit_price=Decimal("295.00"),
            price=Decimal("295.00"),
        )
        self.assertEqual(trade.status, "PENDING")

        # Autotrader evaluates ticks with MSFT @ $292.00
        ticks = {"MSFT": Decimal("292.00")}
        self.autotrader.evaluate_rapid_fire_ticks(ticks)

        trade.refresh_from_db()
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("292.00"))

    def test_autotrader_evaluates_short_position_risk_and_covers(self):
        """AutoTrader delegates short position evaluation to ShortStrategyEngine and covers via _execute_sell."""
        self.settings.short_selling_enabled = True
        self.settings.save()

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=-10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("-1000.00"),
        )

        # Risk check: price surges to $110 (10% rise against short, breaches stop loss)
        risk = self.autotrader.evaluate_position_risk(pos, current_price=Decimal("110.00"))
        self.assertIsNotNone(risk)
        self.assertEqual(risk["action"], "COVER_SHORT")
        self.assertEqual(risk.get("trigger_type") or risk.get("trigger"), "STOP_LOSS")

        # Execute cover sell
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=10,
            target_value=Decimal("1100.00"),
            reason="Stop Loss Cover",
        )
        trade = self.autotrader._execute_sell(sig, pos, price=Decimal("110.00"))
        self.assertIsNotNone(trade)
        self.assertEqual(trade.trade_type, "BUY")
        self.assertEqual(trade.quantity, 10)
        self.assertEqual(trade.status, "FILLED")

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

    def test_mega_momentum_routes_orders_with_brackets(self):
        """Mega momentum mode routes orders via OrderRouter with attached TP and Trailing-Stop brackets."""
        router = get_order_router(self.portfolio)
        trade = router.route_order(
            portfolio=self.portfolio,
            stock=self.stock,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("300.00"),
            take_profit_price=Decimal("336.00"),  # +12%
            trailing_stop_pct=Decimal("3.50"),   # 3.5% trailing stop
        )
        self.assertEqual(trade.status, "FILLED")

        # Check bracket child orders
        children = list(Trade.objects.filter(parent_trade=trade).order_by("order_type"))
        self.assertEqual(len(children), 2)
        tp_order = next(c for c in children if c.order_type == "LIMIT")
        ts_order = next(c for c in children if c.order_type == "TRAILING_STOP")

        self.assertEqual(tp_order.limit_price, Decimal("336.00"))
        self.assertEqual(ts_order.trail_percent, Decimal("3.50"))


class AdvancedOrderWebViewsTests(TestCase):
    """Web views and JSON API testing for advanced order placement and cancellation."""

    def setUp(self):
        self.client = Client()
        self.portfolio = Portfolio.objects.create(
            name="Web Order Portfolio",
            initial_cash=Decimal("25000.00"),
            current_cash=Decimal("25000.00"),
            total_value=Decimal("25000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()

    def test_execute_trade_view_market_order(self):
        """POST /portfolio/<id>/trade/ with MARKET order executes immediately."""
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(url, {
            "ticker": "NVDA",
            "trade_type": "BUY",
            "quantity": "5",
            "order_type": "MARKET",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))
        self.assertEqual(data.get("status"), "FILLED")

        trade = Trade.objects.get(id=data["trade_id"])
        self.assertEqual(trade.order_type, "MARKET")
        self.assertEqual(trade.status, "FILLED")

    def test_paper_mode_ignores_stale_broker_buying_power(self):
        """Paper execution must use ledger cash, not a stale broker balance."""
        self.portfolio.snaptrade_user_id = "stale-user"
        self.portfolio.snaptrade_account_id = "stale-account"
        self.portfolio.snaptrade_user_secret = "stale-secret"
        self.portfolio.broker_buying_power = Decimal("10.00")
        self.portfolio.save(update_fields=[
            "snaptrade_user_id", "snaptrade_account_id",
            "snaptrade_user_secret", "broker_buying_power",
        ])
        # execution_mode is "paper"; a $600 buy is affordable from $25,000 cash
        # even though the stale broker buying power is only $10.
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(url, {
            "ticker": "NVDA",
            "trade_type": "BUY",
            "quantity": "5",
            "order_type": "MARKET",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))
        self.assertEqual(data.get("status"), "FILLED")

    def test_execute_trade_view_limit_order(self):
        """POST /portfolio/<id>/trade/ with LIMIT order creates pending order."""
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(url, {
            "ticker": "NVDA",
            "trade_type": "BUY",
            "quantity": "10",
            "order_type": "LIMIT",
            "limit_price": "115.00",
            "time_in_force": "GTC",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))
        self.assertEqual(data.get("status"), "PENDING")

        trade = Trade.objects.get(id=data["trade_id"])
        self.assertEqual(trade.order_type, "LIMIT")
        self.assertEqual(trade.limit_price, Decimal("115.00"))
        self.assertEqual(trade.time_in_force, "GTC")
        self.assertEqual(trade.status, "PENDING")

    def test_execute_trade_view_stop_order(self):
        """POST /portfolio/<id>/trade/ with STOP order creates pending stop order."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("120.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("1200.00"),
        )
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(url, {
            "ticker": "NVDA",
            "trade_type": "SELL",
            "quantity": "10",
            "order_type": "STOP",
            "stop_price": "110.00",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))
        self.assertEqual(data.get("status"), "PENDING")

        trade = Trade.objects.get(id=data["trade_id"])
        self.assertEqual(trade.order_type, "STOP")
        self.assertEqual(trade.stop_price, Decimal("110.00"))

    def test_execute_trade_view_trailing_stop(self):
        """POST /portfolio/<id>/trade/ with TRAILING_STOP order creates pending trailing stop."""
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("120.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("1200.00"),
        )
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(url, {
            "ticker": "NVDA",
            "trade_type": "SELL",
            "quantity": "10",
            "order_type": "TRAILING_STOP",
            "trail_percent": "3.5",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        trade = Trade.objects.get(id=data["trade_id"])
        self.assertEqual(trade.order_type, "TRAILING_STOP")
        self.assertEqual(trade.trail_percent, Decimal("3.5"))

    def test_cancel_order_view(self):
        """POST /portfolio/<portfolio_id>/order/<trade_id>/cancel/ cancels pending trade."""
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            status="PENDING",
        )

        url = reverse("trading:cancel_order", kwargs={"portfolio_id": self.portfolio.id, "trade_id": trade.id})
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        trade.refresh_from_db()
        self.assertEqual(trade.status, "CANCELLED")

        # Attempting to cancel already cancelled order returns error
        response2 = self.client.post(url)
        self.assertEqual(response2.status_code, 200)
        data2 = response2.json()
        self.assertFalse(data2.get("success"))
        self.assertIn("cannot be cancelled", data2.get("error"))

    def test_portfolio_detail_renders_open_orders_and_short_positions(self):
        """GET /portfolio/<portfolio_id>/ renders open orders and short positions."""
        # Create a pending order
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            status="PENDING",
        )
        # Create a short position
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=-5,
            average_cost=Decimal("120.00"),
            current_price=Decimal("115.00"),
            current_value=Decimal("-575.00"),
        )

        url = reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("open_orders", response.context)
        self.assertEqual(len(response.context["open_orders"]), 1)
        self.assertEqual(len(response.context["positions"]), 1)
        self.assertContains(response, "Open Orders")
        self.assertContains(response, "LIMIT")


class AdvancedOrdersHardIntegrationTests(TestCase):
    """
    Hard integration test suite testing all order types, strategies, and risk controls:
    1. SnapTradeTradingExecutor execute_buy_orders and place_advanced_order
    2. MomentumTradingStrategy multi-strategy advanced order types and rebalance execution
    3. ShortStrategyEngine breakdown & squeeze stop orders and cycle execution
    4. OrderRouterService pending entry bracket attachment upon fill and OCO auto-cancellation
    5. OCO sibling bracket in-flight risk accounting
    6. Database persistence of short authorization for pending orders
    7. Web views for manual and signal execution with advanced order types
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Hard Test Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock_nvda = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.stock_aapl = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            latest_close_price=Decimal("150.00"),
            is_active=True,
        )
        self.stock_tsla = Stock.objects.create(
            ticker="TSLA",
            name="Tesla Inc.",
            latest_close_price=Decimal("200.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.short_selling_enabled = True
        self.settings.profit_target_pct = Decimal("12.00")
        self.settings.stop_loss_pct = Decimal("4.50")
        self.settings.trailing_stop_pct = Decimal("3.00")
        self.settings.circuit_breaker_triggered = False
        self.settings.kill_switch_active = False
        self.settings.save()
        from trading.services.risk_manager import get_risk_manager
        get_risk_manager().reset_kill_switch(cleared_by="test_setup")
        get_risk_manager().reset_circuit_breaker()
        self.router = get_order_router(self.portfolio)

    def test_snaptrade_execute_buy_orders_success(self):
        """SnapTradeTradingExecutor.execute_buy_orders calculates est_qty correctly and places orders."""
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()

        # Mock snaptrade client
        mock_response = MagicMock()
        mock_response.body = {
            "id": "SNAP-ORD-001",
            "brokerage_order_id": "BROKER-ORD-001",
            "status": "FILLED",
            "units": 10,
            "executed_price": 120.0,
        }
        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_response):
            trades = executor.execute_buy_orders(
                portfolio=self.portfolio,
                buy_list=[self.stock_nvda],
                total_value=Decimal("1200.00"),
                user_secret="dummy_secret",
            )
            self.assertEqual(len(trades), 1)
            self.assertEqual(trades[0].status, "FILLED")
            self.assertEqual(trades[0].trade_type, "BUY")
            self.assertEqual(trades[0].filled_quantity, 10)
            self.assertEqual(trades[0].stock, self.stock_nvda)

    def test_snaptrade_place_advanced_order_trailing_stop_fallback(self):
        """Trailing stop in broker mode is managed locally in OMS to avoid SchemaValidationError."""
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()

        # Set broker mode with mock credentials
        self.portfolio.snaptrade_user_id = "test_user_id"
        self.portfolio.snaptrade_account_id = "test_acc_id"
        self.portfolio.snaptrade_user_secret = "test_secret"
        self.portfolio.save()
        self.settings.execution_mode = "broker"
        self.settings.save()

        trade = executor.place_advanced_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="SELL",
            order_type="TRAILING_STOP",
            quantity=10,
            price=Decimal("120.00"),
            trail_percent=Decimal("3.00"),
        )
        self.assertEqual(trade.order_type, "TRAILING_STOP")
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.trail_percent, Decimal("3.00"))

    def test_strategy_engine_multi_order_types_and_rebalance(self):
        """MomentumTradingStrategy assigns advanced order types based on multi-strategy classification."""
        from trading.services.strategy_engine import MomentumTradingStrategy
        from trading.models import MomentumScore

        # Create momentum scores
        today = timezone.now().date()
        past = today - timezone.timedelta(days=90)
        MomentumScore.objects.create(
            stock=self.stock_nvda,
            calculation_date=today,
            period_start=past,
            period_end=today,
            momentum_score=Decimal("85.50"),
            quintile=1,
            rank=1,
        )
        MomentumScore.objects.create(
            stock=self.stock_aapl,
            calculation_date=today,
            period_start=past,
            period_end=today,
            momentum_score=Decimal("75.20"),
            quintile=1,
            rank=2,
        )

        strategy = MomentumTradingStrategy(self.portfolio)

        # Mock multi-strategy momentum return: NVDA is breakout, AAPL is dip buy
        def mock_multi_strat(stock, date):
            if stock.ticker == "NVDA":
                return {"is_breakout": True, "is_dip_buy": False, "score": 85.5, "trend_bullish": True}
            elif stock.ticker == "AAPL":
                return {"is_breakout": False, "is_dip_buy": True, "score": 75.2, "trend_bullish": True}
            return {}

        with patch.object(strategy.momentum_calculator, "calculate_multi_strategy_momentum_for_stock", side_effect=mock_multi_strat):
            with patch.object(strategy.momentum_calculator, "get_top_quintile_stocks", return_value=[self.stock_nvda, self.stock_aapl]):
                buy_signals, sell_signals = strategy.generate_trading_signals(today)

                self.assertEqual(len(buy_signals), 2)
                nvda_sig = next(s for s in buy_signals if s.stock == self.stock_nvda)
                aapl_sig = next(s for s in buy_signals if s.stock == self.stock_aapl)

                self.assertEqual(nvda_sig.order_type, "STOP_LIMIT")
                self.assertIsNotNone(nvda_sig.stop_price)
                self.assertIsNotNone(nvda_sig.limit_price)

                self.assertEqual(aapl_sig.order_type, "LIMIT")
                self.assertIsNotNone(aapl_sig.limit_price)

                # Test execution of rebalance
                from trading.models import RebalanceEvent
                rebal = RebalanceEvent.objects.create(date=today, total_stocks_analyzed=2, buy_signals_generated=2, sell_signals_generated=0)
                strategy.execute_trading_signals(buy_signals, sell_signals, rebal)

                nvda_sig.refresh_from_db()
                aapl_sig.refresh_from_db()
                self.assertTrue(nvda_sig.is_executed)
                self.assertTrue(aapl_sig.is_executed)

    def test_short_strategy_generates_and_executes_advanced_orders(self):
        """ShortStrategyEngine generates squeeze stops and executes short cycles via OrderRouter."""
        from trading.services.short_strategy import ShortStrategyEngine

        short_engine = ShortStrategyEngine(self.portfolio)

        # Mock SPY as neutral market regime so shorting is allowed
        with patch.object(short_engine, "check_macro_regime", return_value={"regime": "NEUTRAL", "shorting_allowed": True}):
            with patch.object(short_engine, "screen_breakdown_candidates", return_value=[
                (self.stock_tsla, {"price": Decimal("200.00")}, Decimal("90.0"), "[BEAR BREAKDOWN]")
            ]):
                cover_sigs, short_sigs = short_engine.generate_short_signals(self.portfolio)
                self.assertEqual(len(short_sigs), 1)
                sig = short_sigs[0]
                self.assertEqual(sig.stock, self.stock_tsla)
                self.assertEqual(sig.signal_type, "SELL")
                self.assertIsNotNone(sig.stop_price)
                self.assertEqual(sig.stop_price, Decimal("208.00"))  # +4% squeeze stop

                # Execute short cycle
                res = short_engine.execute_short_cycle(self.portfolio)
                self.assertTrue(res["success"])
                self.assertIn("TSLA", res["shorted"])

                # Verify short position created
                pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_tsla)
                self.assertLess(pos.quantity, 0)

                # Verify attached bracket orders exist for short position (Take-Profit & Stop-Loss)
                short_trade = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock_tsla, trade_type="SELL", status="FILLED").first()
                child_trades = list(short_trade.child_trades.all())
                self.assertGreaterEqual(len(child_trades), 1)
                child_types = [ct.order_type for ct in child_trades]
                self.assertIn("LIMIT", child_types)

    def test_pending_entry_order_attaches_brackets_upon_fill(self):
        """When a pending LIMIT BUY order fills on a market tick, bracket orders are attached automatically."""
        # 1. Place a LIMIT BUY order below current price with attached bracket specifications
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("140.00"),
            limit_price=Decimal("140.00"),
            take_profit_price=Decimal("165.00"),
            stop_loss_price=Decimal("130.00"),
            trailing_stop_pct=Decimal("3.00"),
        )
        self.assertEqual(trade.status, "PENDING")
        self.assertIn("[ATTACH_BRACKET:", trade.error_message)

        # 2. Market tick drops to $138, triggering the LIMIT BUY fill
        filled_trades = self.router.evaluate_pending_orders(
            portfolio=self.portfolio,
            ticks={"AAPL": Decimal("138.00")},
        )
        self.assertEqual(len(filled_trades), 1)
        self.assertEqual(filled_trades[0].id, trade.id)
        self.assertEqual(filled_trades[0].status, "FILLED")
        self.assertEqual(filled_trades[0].filled_price, Decimal("138.00"))

        # 3. Verify child bracket orders were automatically attached
        trade.refresh_from_db()
        child_trades = list(trade.child_trades.all())
        self.assertGreaterEqual(len(child_trades), 2)

        tp_order = next((c for c in child_trades if c.order_type == "LIMIT"), None)
        ts_order = next((c for c in child_trades if c.order_type == "TRAILING_STOP"), None)

        self.assertIsNotNone(tp_order)
        self.assertEqual(tp_order.limit_price, Decimal("165.00"))
        self.assertEqual(tp_order.status, "PENDING")

        self.assertIsNotNone(ts_order)
        self.assertEqual(ts_order.trail_percent, Decimal("3.00"))
        self.assertEqual(ts_order.status, "PENDING")

        # 4. Market surges to $166, filling the Take-Profit order and auto-cancelling the Trailing Stop (OCO)
        filled_brackets = self.router.evaluate_pending_orders(
            portfolio=self.portfolio,
            ticks={"AAPL": Decimal("166.00")},
        )
        self.assertEqual(len(filled_brackets), 1)
        self.assertEqual(filled_brackets[0].id, tp_order.id)
        self.assertEqual(filled_brackets[0].status, "FILLED")

        ts_order.refresh_from_db()
        self.assertEqual(ts_order.status, "CANCELLED")
        self.assertIn("OCO bracket completion", ts_order.error_message)

    def test_oco_bracket_in_flight_sells_capacity(self):
        """OCO sibling orders under the same parent trade do not double-count in-flight sell capacity."""
        # Buy 10 shares of NVDA
        entry_trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=10,
            price=Decimal("120.00"),
        )
        self.assertEqual(entry_trade.status, "FILLED")

        # Manually create two sibling pending SELL orders under parent_trade (OCO bracket)
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("140.00"),
            limit_price=Decimal("140.00"),
            parent_trade=entry_trade,
            status="PENDING",
        )
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="SELL",
            order_type="STOP",
            quantity=10,
            price=Decimal("110.00"),
            stop_price=Decimal("110.00"),
            parent_trade=entry_trade,
            status="PENDING",
        )

        risk_mgr = get_risk_manager()
        # Even with two 10-share sell orders pending, the in-flight sell capacity is 10 (not 20)
        # Checking with parent_trade should exclude sibling orders
        result = risk_mgr.validate_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            order_type="MARKET",
            quantity=10,
            price=Decimal("120.00"),
            action="SELL",
            parent_trade=entry_trade,
        )
        self.assertTrue(result.is_approved)

    def test_pending_short_order_persists_authorization_across_db_queries(self):
        """Trade.create_pending_order preserves short authorization across database reloads."""
        trade = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_tsla,
            trade_type="SELL",
            quantity=5,
            order_type="LIMIT",
            price=Decimal("200.00"),
            limit_price=Decimal("200.00"),
            is_short_authorized=True,
        )
        self.assertEqual(trade.status, "PENDING")
        self.assertIn("[SHORT]", trade.error_message)

        # Reload fresh trade from DB in new query
        trade_db = Trade.objects.get(pk=trade.pk)

        # Evaluate tick at $205 (satisfying SELL LIMIT >= $200)
        filled = self.router.evaluate_pending_orders(
            portfolio=self.portfolio,
            ticks={"TSLA": Decimal("205.00")},
        )
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0].status, "FILLED")

        # Verify short position is successfully established (negative quantity)
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_tsla)
        self.assertEqual(pos.quantity, -5)

    def test_web_execute_trade_authorized_short_sale(self):
        """POST /portfolio/<id>/trade/ allows short selling when short_selling_enabled is True."""
        client = Client()
        url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})

        response = client.post(url, {
            "ticker": "TSLA",
            "trade_type": "SELL",
            "order_type": "MARKET",
            "quantity": "5",
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_tsla)
        self.assertEqual(pos.quantity, -5)

    def test_web_execute_signal_trade_routes_advanced_orders(self):
        """POST /signal/<id>/trade/ routes advanced order signals through OrderRouterService."""
        sig = TradingSignal.objects.create(
            stock=self.stock_nvda,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            order_type="LIMIT",
            limit_price=Decimal("110.00"),
            target_quantity=10,
            target_value=Decimal("1100.00"),
            reason="[Dip Buyer] (LIMIT) Rank #1",
        )
        client = Client()
        url = reverse("trading:execute_signal_trade", kwargs={"signal_id": sig.id})

        response = client.post(url, {"portfolio_id": self.portfolio.id})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))

        # Verify pending LIMIT order was created in DB
        trade = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock_nvda, order_type="LIMIT").first()
        self.assertIsNotNone(trade)
        self.assertEqual(trade.status, "PENDING")
        self.assertEqual(trade.limit_price, Decimal("110.00"))


class OrderExecutionAuditorTests(TestCase):
    """
    Dedicated Audit Test Suite verifying order duplication prevention,
    bracket / OCO mutual exclusivity, and naked short prevention.
    """

    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Auditor Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock_tsla = Stock.objects.create(
            ticker="TSLA",
            name="Tesla Inc.",
            latest_close_price=Decimal("380.00"),
            is_active=True,
        )
        self.stock_meta = Stock.objects.create(
            ticker="META",
            name="Meta Platforms Inc.",
            latest_close_price=Decimal("740.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.short_selling_enabled = False
        self.settings.save()
        self.router = get_order_router(self.portfolio)

    def test_bracket_oco_never_double_fills_or_naked_shorts(self):
        """
        When an entry order creates both a 100% quantity Limit order and 100% quantity Stop order,
        OCO mutual exclusivity ensures only ONE executes, never double-filling or naked shorting.
        """
        # Entry: Buy 11 shares TSLA @ $378.73 with bracket
        buy_trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_tsla,
            action="BUY",
            order_type="MARKET",
            quantity=11,
            price=Decimal("378.73"),
            take_profit_price=Decimal("424.18"),
            stop_loss_price=Decimal("361.69"),
            trailing_stop_pct=Decimal("3.50"),
        )
        self.assertEqual(buy_trade.status, "FILLED")
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_tsla)
        self.assertEqual(pos.quantity, 11)

        # Verify two attached child trades under parent_trade
        children = list(Trade.objects.filter(parent_trade=buy_trade, status="PENDING"))
        self.assertEqual(len(children), 2)
        tp_trade = next(c for c in children if c.order_type == "LIMIT")
        sl_trade = next(c for c in children if c.order_type in ("STOP", "TRAILING_STOP"))
        self.assertEqual(tp_trade.quantity, 11)
        self.assertEqual(sl_trade.quantity, 11)

        # Market surges to $425: Take-Profit fills
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"TSLA": Decimal("425.00")})
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0].id, tp_trade.id)
        self.assertEqual(filled[0].status, "FILLED")

        # Sibling order must be CANCELLED, not filled
        sl_trade.refresh_from_db()
        self.assertEqual(sl_trade.status, "CANCELLED")
        self.assertIn("OCO bracket completion", sl_trade.error_message)

        # Position must be exactly 0, NEVER negative
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

        # Second tick at stop-loss level ($350) must NOT fill the cancelled order
        second_eval = self.router.evaluate_pending_orders(self.portfolio, ticks={"TSLA": Decimal("350.00")})
        self.assertEqual(len(second_eval), 0)
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

    def test_pre_fill_naked_short_guardrail_blocks_oversell(self):
        """
        If an open SELL order has quantity greater than owned shares,
        evaluate_pending_orders blocks the fill and cancels the order.
        """
        # Create a pending sell order for 10 shares of META with 0 owned
        sell_order = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_meta,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("800.00"),
            limit_price=Decimal("800.00"),
        )
        self.assertEqual(sell_order.status, "PENDING")

        # Tick at $810
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"META": Decimal("810.00")})
        self.assertEqual(len(filled), 0)

        sell_order.refresh_from_db()
        self.assertEqual(sell_order.status, "CANCELLED")
        self.assertIn("Insufficient shares owned", sell_order.error_message)

    def test_risk_gatekeeper_blocks_duplicate_pending_buy(self):
        """Risk Gatekeeper blocks a second BUY order when one is already pending."""
        # 1. First BUY order
        t1 = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_tsla,
            action="BUY",
            order_type="LIMIT",
            quantity=5,
            limit_price=Decimal("350.00"),
            price=Decimal("350.00"),
        )
        self.assertEqual(t1.status, "PENDING")

        # 2. Second BUY order for TSLA must be blocked
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_tsla,
                action="BUY",
                order_type="LIMIT",
                quantity=5,
                limit_price=Decimal("345.00"),
                price=Decimal("345.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "DUPLICATE_ORDER")

    def test_strategy_v5_prevents_duplicate_signals_on_pending_stocks(self):
        """Strategy V5 excludes stocks that already have pending BUY orders from candidate screening."""
        from trading.services.strategy_v5 import StrategyV5Engine

        # Create a pending buy order for TSLA
        Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_tsla,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("350.00"),
            limit_price=Decimal("350.00"),
        )

        engine = StrategyV5Engine(self.portfolio)
        buy_sigs, sell_sigs = engine.generate_v5_signals(self.portfolio)
        tsla_buys = [s for s in buy_sigs if s.stock == self.stock_tsla]
        self.assertEqual(len(tsla_buys), 0)

    def test_strategy_v5_respects_committed_cash_without_fake_override(self):
        """Strategy V5 does not invent fake cash (20% equity override) when real cash is committed."""
        from trading.services.strategy_v5 import StrategyV5Engine

        # Set cash to $1,000 and commit $900 in a pending buy
        self.portfolio.current_cash = Decimal("1000.00")
        self.portfolio.save(update_fields=["current_cash"])

        Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_tsla,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=2,
            price=Decimal("450.00"),
            limit_price=Decimal("450.00"),
        )

        engine = StrategyV5Engine(self.portfolio)
        buy_sigs, sell_sigs = engine.generate_v5_signals(self.portfolio)
        # Effective cash = $1000 - $900 = $100 < $300 -> No new buy signals!
        self.assertEqual(len(buy_sigs), 0)


class SmartOrderRouterOptimizationTests(TestCase):
    """
    Dedicated Test Suite for Smart Order Router (SOR) Execution Fill Optimization:
    1. Breakout setups: use MARKET or aggressive LIMIT at ask.
    2. Pullback dips at 21-EMA: use LIMIT orders.
    3. Order time-in-force (DAY vs GTC) routing to Alpaca.
    4. Anti-duplicate order and check-then-act race prevention.
    """

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="SOR Optimization Portfolio",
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
            latest_close_price=Decimal("150.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.router = get_order_router(self.portfolio)

    def test_breakout_setup_uses_aggressive_limit_at_ask_when_available(self):
        """Breakout setup with ask_price uses aggressive LIMIT at ask to guarantee fill with slippage protection."""
        trade = self.router.route_breakout_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=10,
            ask_price=Decimal("121.25"),
        )
        self.assertEqual(trade.order_type, "LIMIT")
        self.assertEqual(trade.limit_price, Decimal("121.25"))
        self.assertEqual(trade.time_in_force, "DAY")
        self.assertEqual(trade.status, "PENDING")

    def test_breakout_setup_uses_market_when_ask_price_not_provided(self):
        """Breakout setup without ask quote uses MARKET order for immediate execution."""
        trade = self.router.route_breakout_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=10,
            price=Decimal("120.00"),
        )
        self.assertEqual(trade.order_type, "MARKET")
        self.assertEqual(trade.time_in_force, "DAY")
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.filled_price, Decimal("120.00"))

    def test_breakout_setup_via_route_order_setup_type(self):
        """route_order with setup_type='BREAKOUT' optimizes order type based on ask price."""
        # With ask price -> LIMIT at ask
        trade1 = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            setup_type="BREAKOUT",
            ask_price=Decimal("151.10"),
            quantity=5,
        )
        self.assertEqual(trade1.order_type, "LIMIT")
        self.assertEqual(trade1.limit_price, Decimal("151.10"))

    def test_pullback_dip_at_21_ema_uses_limit_order(self):
        """Pullback dip at 21-EMA must use a LIMIT order placed at the 21-EMA level."""
        trade = self.router.route_pullback_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            quantity=10,
            ema_21=Decimal("118.50"),
        )
        self.assertEqual(trade.order_type, "LIMIT")
        self.assertEqual(trade.limit_price, Decimal("118.50"))
        self.assertEqual(trade.time_in_force, "GTC")
        self.assertEqual(trade.status, "PENDING")

    def test_pullback_dip_via_route_order_setup_type(self):
        """route_order with setup_type='PULLBACK_DIP' routes as LIMIT order at 21-EMA."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            setup_type="PULLBACK_DIP",
            ema_21=Decimal("148.00"),
            quantity=5,
            time_in_force="GTC",
        )
        self.assertEqual(trade.order_type, "LIMIT")
        self.assertEqual(trade.limit_price, Decimal("148.00"))
        self.assertEqual(trade.time_in_force, "GTC")

    def test_alpaca_tif_market_orders_normalized_to_day(self):
        """Standalone MARKET orders with GTC requested are normalized to DAY for Alpaca compatibility."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="MARKET",
            quantity=5,
            price=Decimal("120.00"),
            time_in_force="GTC",
        )
        # Standalone market order must be normalized to DAY
        self.assertEqual(trade.time_in_force, "DAY")
        self.assertEqual(trade.status, "FILLED")

    def test_alpaca_tif_limit_and_stop_orders_preserve_gtc(self):
        """LIMIT and STOP orders preserve GTC time-in-force so they remain open across sessions."""
        trade = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="LIMIT",
            quantity=5,
            limit_price=Decimal("115.00"),
            time_in_force="GTC",
        )
        self.assertEqual(trade.time_in_force, "GTC")
        self.assertEqual(trade.status, "PENDING")

    def test_alpaca_tif_stale_paper_day_orders_expire_in_evaluator(self):
        """Paper DAY orders created on a prior date expire when evaluated rather than ghost-filling."""
        yesterday = timezone.now() - timedelta(days=1)
        stale_order = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("110.00"),
            limit_price=Decimal("110.00"),
            time_in_force="DAY",
        )
        Trade.objects.filter(pk=stale_order.pk).update(created_at=yesterday)

        # Price drops to $105 (below limit $110), but order is from yesterday: must expire, NOT fill!
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("105.00")})
        self.assertEqual(len(filled), 0)
        stale_order.refresh_from_db()
        self.assertEqual(stale_order.status, "CANCELLED")
        self.assertIn("Expired", stale_order.error_message)

    def test_concurrency_lock_blocks_duplicate_in_flight_buys(self):
        """In-flight atomic lock and duplicate check prevents duplicate order submission."""
        # 1. First BUY order succeeds
        t1 = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            action="BUY",
            order_type="LIMIT",
            quantity=5,
            limit_price=Decimal("115.00"),
        )
        self.assertEqual(t1.status, "PENDING")

        # 2. Second BUY order for same stock while t1 is in-flight is immediately blocked
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="LIMIT",
                quantity=5,
                limit_price=Decimal("114.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "DUPLICATE_ORDER")

    def test_snaptrade_units_parameter_decimal_typing_enforced(self):
        """Ensure float or int typing is enforced on all order endpoints (market, limit, stop, bracket, replacement) to prevent Decimal serialization failures."""
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()

        self.portfolio.snaptrade_user_id = "test_user"
        self.portfolio.snaptrade_account_id = "test_account"
        self.portfolio.snaptrade_user_secret = "test_secret"
        self.portfolio.save()
        self.settings.execution_mode = "broker"
        self.settings.save()

        # 1. Market order
        mock_resp = MagicMock()
        mock_resp.body = {"id": "ord-1", "status": "SUBMITTED"}
        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo:
            executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="MARKET",
                quantity=10,
            )
            body = mock_pfo.call_args[1]["body"]
            self.assertIn(type(body["units"]), (int, float))
            self.assertEqual(body["units"], 10)
            self.assertFalse(isinstance(body["units"], Decimal))

        # 2. Limit order
        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo:
            executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="LIMIT",
                quantity=15,
                price=Decimal("110.00"),
            )
            body = mock_pfo.call_args[1]["body"]
            self.assertIn(type(body["units"]), (int, float))
            self.assertEqual(body["units"], 15)
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertIsInstance(body["price"], float)
            self.assertEqual(body["price"], 110.0)

        # 3. Stop order (GTC Hardware Stop)
        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo:
            executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="SELL",
                order_type="STOP",
                quantity=8,
                stop_price=Decimal("95.00"),
            )
            body = mock_pfo.call_args[1]["body"]
            self.assertIn(type(body["units"]), (int, float))
            self.assertEqual(body["units"], 8)
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertEqual(body["time_in_force"], "GTC")
            self.assertIsInstance(body["stop"], float)
            self.assertEqual(body["stop"], 95.0)

        # 4. Bracket order with extra_params
        with patch.object(executor.snaptrade.trading, "place_force_order", return_value=mock_resp) as mock_pfo:
            executor.place_advanced_order(
                portfolio=self.portfolio,
                stock=self.stock_nvda,
                action="BUY",
                order_type="MARKET",
                quantity=5,
                extra_params={
                    "units": 5,
                    "stop_loss": {"stop_price": "90.00", "units": 5},
                },
            )
            body = mock_pfo.call_args[1]["body"]
            self.assertIn(type(body["units"]), (int, float))
            self.assertIn(type(body["stop_loss"]["units"]), (int, float))
            self.assertEqual(body["units"], 5)
            self.assertFalse(isinstance(body["units"], Decimal))
            self.assertFalse(isinstance(body["stop_loss"]["units"], Decimal))

        # 5. Replacement order
        mock_rep = MagicMock()
        mock_rep.body = {"id": "rep-1", "status": "SUBMITTED"}
        with patch.object(executor.snaptrade.trading, "replace_order", return_value=mock_rep) as mock_ro:
            executor.replace_broker_order(
                order_id="ord-old-1",
                new_quantity=12,
                new_stop_price=Decimal("92.00"),
                portfolio=self.portfolio,
            )
            kwargs = mock_ro.call_args[1]
            self.assertIn(type(kwargs["units"]), (int, float))
            self.assertEqual(kwargs["units"], 12)
            self.assertFalse(isinstance(kwargs["units"], Decimal))
            self.assertIsInstance(kwargs["stop"], float)
            self.assertEqual(kwargs["stop"], 92.0)

    def test_oco_bracket_prevents_simultaneous_double_fill(self):
        """Ensure OCO and Bracket order handling prevents double-fill risk where limit and stop both fill."""
        # Create a parent entry trade
        parent = Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_nvda)
        self.assertEqual(pos.quantity, 10)

        # Create OCO bracket child orders: Take-Profit Limit and Stop-Loss
        tp_trade = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("120.00"),
            limit_price=Decimal("120.00"),
            time_in_force="GTC",
            parent_trade=parent,
        )
        sl_trade = Trade.create_pending_order(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="SELL",
            order_type="STOP",
            quantity=10,
            price=Decimal("90.00"),
            stop_price=Decimal("90.00"),
            time_in_force="GTC",
            parent_trade=parent,
        )

        # Ticks breach Take-Profit ($125.00 >= $120.00 limit)
        filled = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("125.00")})
        self.assertEqual(len(filled), 1)
        self.assertEqual(filled[0].pk, tp_trade.pk)

        tp_trade.refresh_from_db()
        sl_trade.refresh_from_db()
        pos.refresh_from_db()

        self.assertEqual(tp_trade.status, "FILLED")
        self.assertEqual(sl_trade.status, "CANCELLED")
        self.assertIn("OCO bracket completion", sl_trade.error_message)
        self.assertEqual(pos.quantity, 0)

        # Even if price now crashes to $80.00, sl_trade is CANCELLED and will never double fill
        filled_after = self.router.evaluate_pending_orders(self.portfolio, ticks={"NVDA": Decimal("80.00")})
        self.assertEqual(len(filled_after), 0)
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

    def test_in_flight_buy_deduplication_60_second_window(self):
        """Ensure duplicate BUY orders cannot be submitted for the same ticker within 60s."""
        t1 = self.router.route_order(
            portfolio=self.portfolio,
            stock=self.stock_aapl,
            action="BUY",
            order_type="MARKET",
            quantity=2,
            price=Decimal("150.00"),
        )
        self.assertEqual(t1.status, "FILLED")

        # Second BUY order within 60-second window must be rejected
        with self.assertRaises(RiskViolationError) as ctx:
            self.router.route_order(
                portfolio=self.portfolio,
                stock=self.stock_aapl,
                action="BUY",
                order_type="MARKET",
                quantity=2,
                price=Decimal("150.00"),
            )
        self.assertEqual(ctx.exception.risk_code, "DUPLICATE_ORDER")

    def test_software_shadow_stop_triggers_reliably_in_autotrader(self):
        """Verify software shadow-stops trigger reliably in autotrader.py when position stop price is breached."""
        from trading.services.autotrader import AutoTraderService
        # Setup position with an explicit shadow stop price
        Trade.record_filled_trade(
            portfolio=self.portfolio,
            stock=self.stock_nvda,
            trade_type="BUY",
            quantity=10,
            price=Decimal("100.00"),
        )
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock_nvda)
        setattr(pos, "current_stop_price", Decimal("95.00"))

        autotrader = AutoTraderService(self.portfolio)
        # Price drops to $94.00, breaching shadow stop of $95.00
        risk_res = autotrader.evaluate_position_risk(pos, current_price=Decimal("94.00"))
        self.assertIsNotNone(risk_res)
        self.assertEqual(risk_res["action"], "SELL")
        self.assertEqual(risk_res["trigger_type"], "STOP_LOSS")
        self.assertIn("Shadow Stop Loss", risk_res["reason"])


class AlpacaAdvancedOrderExecutionTests(TestCase):
    """Proves LIMIT / STOP / STOP_LIMIT / TRAILING_STOP actually reach the
    Alpaca executor from OrderRouter.route_order in live-broker mode, and that
    the executor maps each type onto the correct Alpaca payload."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.portfolio = Portfolio.objects.create(
            name="Alpaca Advanced Portfolio",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="NVDA",
            name="NVIDIA Corporation",
            latest_close_price=Decimal("120.00"),
            is_active=True,
        )
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "broker"
        self.settings.short_selling_enabled = True
        self.settings.kill_switch_active = False
        self.settings.circuit_breaker_triggered = False
        self.settings.save()
        from trading.services.risk_manager import get_risk_manager
        get_risk_manager().reset_kill_switch(cleared_by="test_setup")
        get_risk_manager().reset_circuit_breaker()
        self.router = get_order_router(self.portfolio)

    def _fake_executor(self):
        executor = MagicMock()

        def _place(**kwargs):
            return Trade.objects.create(
                portfolio=kwargs["portfolio"],
                stock=kwargs["stock"],
                trade_type=kwargs["action"],
                order_type=kwargs["order_type"],
                quantity=kwargs["quantity"],
                price=kwargs.get("price") or Decimal("120.00"),
                stop_price=kwargs.get("stop_price"),
                trail_percent=kwargs.get("trail_percent"),
                status="SUBMITTED",
            )

        executor.place_advanced_order.side_effect = _place
        return executor

    def test_route_order_dispatches_every_advanced_type_to_broker(self):
        executor = self._fake_executor()
        cases = [
            dict(order_type="LIMIT", limit_price=Decimal("115.00")),
            dict(order_type="STOP", stop_price=Decimal("110.00")),
            dict(order_type="STOP_LIMIT", stop_price=Decimal("110.00"), limit_price=Decimal("109.00")),
            dict(order_type="TRAILING_STOP", trailing_stop_pct=Decimal("3.00")),
        ]
        with patch("trading.services.order_router._is_broker_connected", return_value=True), \
             patch("trading.services.order_router._get_broker_executor", return_value=executor):
            for index, case in enumerate(cases):
                with self.subTest(order_type=case["order_type"]):
                    # Fresh ticker per case: the 60-second duplicate-buy guard
                    # would otherwise block the second order in this loop.
                    stock = Stock.objects.create(
                        ticker=f"ADV{index}",
                        name=f"Advanced Co {index}",
                        latest_close_price=Decimal("120.00"),
                        is_active=True,
                    )
                    trade = self.router.route_order(
                        portfolio=self.portfolio,
                        stock=stock,
                        action="BUY",
                        quantity=5,
                        price=Decimal("120.00"),
                        allow_duplicate=True,
                        **case,
                    )
                    self.assertEqual(trade.order_type, case["order_type"])
                    sent = executor.place_advanced_order.call_args.kwargs
                    self.assertEqual(sent["order_type"], case["order_type"])
                    self.assertEqual(sent["quantity"], 5)
                    if "limit_price" in case:
                        self.assertEqual(sent["price"], case["limit_price"])
                    if "stop_price" in case:
                        self.assertEqual(sent["stop_price"], case["stop_price"])
                    if "trailing_stop_pct" in case:
                        self.assertEqual(sent["trail_percent"], case["trailing_stop_pct"])

        self.assertEqual(executor.place_advanced_order.call_count, 4)

    def test_alpaca_executor_builds_correct_payload_for_each_type(self):
        from trading.services.alpaca_client import AlpacaExecutionService

        client = MagicMock()
        client.submit_order.return_value = {"id": "alp-1", "status": "accepted"}
        executor = AlpacaExecutionService(client=client)

        scenarios = [
            ("LIMIT", dict(price=Decimal("115.00")), {"type": "limit", "limit_price": Decimal("115.00")}),
            ("STOP", dict(stop_price=Decimal("110.00")), {"type": "stop", "stop_price": Decimal("110.00")}),
            (
                "STOP_LIMIT",
                dict(stop_price=Decimal("110.00"), price=Decimal("109.00")),
                {"type": "stop_limit", "stop_price": Decimal("110.00"), "limit_price": Decimal("109.00")},
            ),
            (
                "TRAILING_STOP",
                dict(price=Decimal("120.00"), trail_percent=Decimal("3.00")),
                {"type": "trailing_stop", "trail_percent": Decimal("3.00")},
            ),
        ]
        for order_type, kwargs, expected in scenarios:
            with self.subTest(order_type=order_type):
                client.submit_order.reset_mock()
                executor.place_advanced_order(
                    portfolio=self.portfolio,
                    stock=self.stock,
                    action="SELL",
                    order_type=order_type,
                    quantity=5,
                    **kwargs,
                )
                sent = client.submit_order.call_args.kwargs
                self.assertEqual(sent["side"], "sell")
                self.assertEqual(sent["qty"], 5)
                for key, value in expected.items():
                    self.assertEqual(sent[key], value)
                if order_type in ("STOP", "STOP_LIMIT", "TRAILING_STOP"):
                    self.assertEqual(sent["time_in_force"], "gtc")
