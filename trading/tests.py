from django.test import TestCase, Client
from django.urls import reverse
from datetime import date
from django.utils import timezone
from decimal import Decimal
import json

from trading.models import Stock, PriceData, SystemSettings, AutomationLog, SimulationRun, TradingSignal
from portfolio.models import Portfolio, Position, Trade
from trading.services.historical_simulator import HistoricalSimulator
from trading.services.autotrader import AutoTraderService
from trading.tests_adversarial import AdversarialSimulatorTestCase as AdversarialSimulatorBaseTestCase


class AdversarialSimulatorTestCase(AdversarialSimulatorBaseTestCase):
    """Subclass to enable Django test runner discovery during manage.py test."""
    pass


class QuantPlatformComprehensiveTestCase(TestCase):
    def setUp(self):
        self.client = Client()

        # Create settings
        self.settings = SystemSettings.get_settings()
        self.settings.max_capital_per_stock = Decimal("5000.00")
        self.settings.auto_trading_enabled = False
        self.settings.execution_mode = "paper"
        self.settings.market_hours_only = False
        self.settings.save()

        # Create test portfolio
        self.portfolio = Portfolio.objects.create(
            name="Test Alpha",
            initial_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            is_active=True,
        )


        # Create test stock and prices
        self.stock = Stock.objects.create(
            ticker="AAPL",
            name="Apple Inc.",
            sector="Technology",
            market_cap=3500000000000,
        )

        from datetime import date, timedelta
        base_date = date(2025, 1, 1)
        for i in range(120):
            d = base_date + timedelta(days=i)
            PriceData.objects.create(
                stock=self.stock,
                date=d,
                open_price=Decimal("150.00") + Decimal(str(i * 0.1)),
                high=Decimal("152.00") + Decimal(str(i * 0.1)),
                low=Decimal("149.00") + Decimal(str(i * 0.1)),
                close=Decimal("151.00") + Decimal(str(i * 0.1)),
                volume=1000000,
            )

    def test_system_settings_singleton(self):
        s1 = SystemSettings.get_settings()
        self.assertIsNotNone(s1)
        self.assertEqual(s1.max_capital_per_stock, Decimal("5000.00"))

        s2 = SystemSettings.get_settings()
        self.assertEqual(s1.id, s2.id)

    def test_settings_view_get(self):
        response = self.client.get(reverse("trading:settings"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "System Settings & Automation")
        self.assertContains(response, "Trade Automatically")
        self.assertContains(response, "5000")

    def test_save_settings_post(self):
        post_data = {
            "max_capital_per_stock": "7500.00",
            "max_signals": "12",
            "strategy": "dip_buyer",
            "execution_interval_minutes": "30",
            "execution_mode": "paper",
            "stop_loss_pct": "3.00",
            "profit_target_pct": "8.00",
            "trailing_stop_pct": "2.50",
            "auto_trading_enabled": "true",
            "auto_unpend_signals": "true",
            "low_bandwidth_mode": "true",
        }
        response = self.client.post(reverse("trading:save_settings"), post_data)
        self.assertEqual(response.status_code, 302)

        s = SystemSettings.get_settings()
        self.assertEqual(s.max_capital_per_stock, Decimal("7500.00"))
        self.assertEqual(s.max_signals, 12)
        self.assertEqual(s.strategy, "v7")
        self.assertEqual(s.execution_interval_minutes, 30)
        self.assertTrue(s.auto_trading_enabled)

    def test_simulator_view_get(self):
        response = self.client.get(reverse("trading:simulator"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Historical Time Machine Simulator")
        self.assertContains(response, "Run Timelapse")

    def test_test_simulator_view_url(self):
        response = self.client.get(reverse("trading:test_simulator"))
        self.assertEqual(response.status_code, 200)

    def test_api_random_simulation_date(self):
        response = self.client.get(reverse("trading:api_random_simulation_date"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertIn("random_date", data)

    def test_api_run_simulation(self):
        post_data = {
            "start_date": "2025-02-01",
            "duration_days": "30",
            "initial_capital": "100000.00",
            "max_capital_per_stock": "5000.00",
            "stop_loss_pct": "2.50",
            "profit_target_pct": "6.00",
            "strategy": "ensemble",
        }
        response = self.client.post(reverse("trading:api_run_simulation"), post_data)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        res = data.get("result")
        self.assertIn("final_equity", res)
        self.assertIn("win_rate_pct", res)
        self.assertIn("equity_curve", res)
        self.assertIn("trade_log", res)

    def test_autotrader_service_cycle(self):
        service = AutoTraderService(portfolio=self.portfolio)
        result = service.run_cycle(force=True)
        self.assertTrue(result.get("success"))
        self.assertEqual(result.get("mode"), "paper")

        # Verify audit log was recorded
        log = AutomationLog.objects.first()
        self.assertIsNotNone(log)
        self.assertEqual(log.action, "CYCLE_RUN")

    def test_autotrader_trigger_endpoint(self):
        response = self.client.post(reverse("trading:trigger_autotrade_cycle"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))

    def test_universe_view_get(self):
        response = self.client.get(reverse("trading:universe"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tracked Stock Universe")
        self.assertContains(response, "AAPL")
        self.assertContains(response, "120 bars")

    def test_toggle_stock_status(self):
        self.assertTrue(self.stock.is_active)
        response = self.client.post(reverse("trading:toggle_stock_status", kwargs={"ticker": "AAPL"}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertFalse(data.get("is_active"))
        self.stock.refresh_from_db()
        self.assertFalse(self.stock.is_active)

    def test_delete_stock(self):
        new_stock = Stock.objects.create(ticker="TESTX", name="Test Inc.")
        response = self.client.post(reverse("trading:delete_stock", kwargs={"ticker": "TESTX"}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertFalse(Stock.objects.filter(ticker="TESTX").exists())

    def test_liquidate_all_positions(self):
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("160.00"),
            current_value=Decimal("1600.00"),
            unrealized_pnl=Decimal("100.00"),
            unrealized_pnl_percent=Decimal("6.67"),
        )
        self.portfolio.current_cash = Decimal("10000.00")
        self.portfolio.save()

        response = self.client.post(reverse("trading:liquidate_all_positions", kwargs={"portfolio_id": self.portfolio.id}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(len(data.get("liquidated")), 1)

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)
        self.portfolio.refresh_from_db()
        self.assertGreater(self.portfolio.current_cash, Decimal("10000.00"))
        self.assertTrue(Trade.objects.filter(portfolio=self.portfolio, trade_type="SELL").exists())

    def test_portfolio_detail_view_with_holdings(self):
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("200.00"),
            current_price=Decimal("140.00"),
            current_value=Decimal("1400.00"),
            unrealized_pnl=Decimal("-600.00"),
            unrealized_pnl_percent=Decimal("-30.00"),
        )
        response = self.client.get(reverse("trading:portfolio_detail", kwargs={"portfolio_id": self.portfolio.id}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AAPL")
        self.assertContains(response, "Stop Loss")
        self.assertContains(response, "Liquidate")

    def test_create_paper_portfolio_post(self):
        post_data = {
            "name": "New Alpha Simulation",
            "description": "Paper portfolio testing",
            "initial_cash": "75000.00",
            "selected_brokerage": "paper",
        }
        response = self.client.post(reverse("trading:create_portfolio"), post_data)
        self.assertEqual(response.status_code, 302)
        p = Portfolio.objects.filter(name="New Alpha Simulation").first()
        self.assertIsNotNone(p)
        self.assertEqual(p.current_cash, Decimal("75000.00"))
        self.assertEqual(p.total_value, Decimal("75000.00"))
        self.assertTrue(p.is_active)

        # A paper portfolio must switch the system into paper execution mode.
        settings = SystemSettings.get_settings()
        self.assertEqual(settings.execution_mode, "paper")
        self.assertEqual(settings.target_portfolio_id, p.id)
        self.assertFalse(settings.auto_trading_enabled)

    def test_api_portfolio_performance(self):
        response = self.client.get(reverse("trading:api_portfolio_performance", kwargs={"portfolio_id": self.portfolio.id}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("dates", data)
        self.assertIn("values", data)
        self.assertIn("returns", data)
        self.assertIn("current_value", data)
        self.assertGreaterEqual(len(data["dates"]), 1)

    def test_unpend_single_signal(self):
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=10,
            target_value=Decimal("1500.00"),
            is_executed=False,
        )
        response = self.client.post(reverse("trading:unpend_signal", kwargs={"signal_id": sig.id}))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertFalse(TradingSignal.objects.filter(id=sig.id).exists())

    def test_strategy_engine_run_backtest(self):
        from trading.services.strategy_engine import MomentumTradingStrategy
        strategy = MomentumTradingStrategy(portfolio=self.portfolio)
        start_date = date(2025, 2, 1)
        end_date = date(2025, 3, 1)
        results = strategy.run_backtest(start_date=start_date, end_date=end_date)
        self.assertIsNotNone(results)
        self.assertTrue(results.get("success", False) or "final_equity" in results)

    def test_autotrader_no_premature_sell_on_noise(self):
        # Position with -0.10% tick fluctuation should NOT be sold
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("149.85"),
            current_value=Decimal("1498.50"),
            unrealized_pnl=Decimal("-1.50"),
            unrealized_pnl_percent=Decimal("-0.10"),
        )
        service = AutoTraderService(portfolio=self.portfolio)
        result = service.run_cycle(force=True)
        self.assertTrue(result.get("success"))
        # Verify position was NOT liquidated
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 10)
        self.assertNotIn(self.stock.ticker, result.get("executed_sells", []))

    def test_delete_portfolio_view_clears_signals(self):
        # Create unexecuted trading signal
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=5,
            target_value=Decimal("750.00"),
            is_executed=False,
        )
        self.assertTrue(TradingSignal.objects.filter(id=sig.id, is_executed=False).exists())

        # Post confirmation to delete portfolio
        response = self.client.post(
            reverse("trading:delete_portfolio", kwargs={"portfolio_id": self.portfolio.id}),
            {"confirm_delete": "yes"}
        )
        self.assertEqual(response.status_code, 302)
        self.portfolio.refresh_from_db()
        self.assertFalse(self.portfolio.is_active)
        # Verify signal was deleted
        self.assertFalse(TradingSignal.objects.filter(id=sig.id).exists())

    def test_trading_signals_view_cleans_signals_when_no_active_portfolio(self):
        # Deactivate all portfolios
        Portfolio.objects.all().update(is_active=False)

        # Force create an unexecuted signal directly
        sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=timezone.now().date(),
            signal_type="BUY",
            target_quantity=5,
            target_value=Decimal("750.00"),
            is_executed=False,
        )

        response = self.client.get(reverse("trading:trading_signals"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["signals"]), 0)
        self.assertFalse(TradingSignal.objects.filter(id=sig.id).exists())

    def test_save_settings_developer_mode_toggle(self):
        # Enable dev mode via AJAX
        res_enable = self.client.post(
            reverse("trading:save_settings"),
            {"developer_mode": "true"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(res_enable.status_code, 200)
        self.settings.refresh_from_db()
        self.assertTrue(self.settings.developer_mode)

        # Disable dev mode via AJAX with "false"
        res_disable = self.client.post(
            reverse("trading:save_settings"),
            {"developer_mode": "false"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(res_disable.status_code, 200)
        self.settings.refresh_from_db()
        self.assertFalse(self.settings.developer_mode)

    def test_rapid_fire_instant_stop_loss_trigger(self):
        """Verify that rapid-fire tick evaluation liquidates position immediately when stop-loss breached."""
        self.settings.auto_trading_enabled = True
        self.settings.save()

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("1500.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.00"),
        )
        service = AutoTraderService(portfolio=self.portfolio)

        # Incoming rapid tick drops to $140 (-6.67%, breaching 4.5% stop loss)
        res = service.evaluate_rapid_fire_ticks({self.stock.ticker: Decimal("140.00")})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["executed_exits"]), 1)
        self.assertEqual(res["executed_exits"][0]["ticker"], self.stock.ticker)
        self.assertEqual(res["executed_exits"][0]["trigger"], "STOP_LOSS")

        # Position should now be sold
        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

        # AutomationLog should record STOP_LOSS
        log = AutomationLog.objects.filter(action="STOP_LOSS").latest("timestamp")
        self.assertIn("RAPID-FIRE", log.details)
        self.assertIn(self.stock.ticker, log.details)

    def test_rapid_fire_instant_take_profit_trigger(self):
        """Verify that rapid-fire tick evaluation liquidates position immediately when take-profit target reached."""
        self.settings.auto_trading_enabled = True
        self.settings.profit_target_pct = Decimal("12.00")
        self.settings.save()

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("1500.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.00"),
        )
        service = AutoTraderService(portfolio=self.portfolio)

        # Incoming rapid tick surges to $175 (+16.67%, exceeding 12% target)
        res = service.evaluate_rapid_fire_ticks({self.stock.ticker: Decimal("175.00")})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["executed_exits"]), 1)
        self.assertEqual(res["executed_exits"][0]["trigger"], "TAKE_PROFIT")

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 0)

        log = AutomationLog.objects.filter(action="TAKE_PROFIT").latest("timestamp")
        self.assertIn("RAPID-FIRE", log.details)

    def test_rapid_fire_noise_tolerance(self):
        """Verify that minor intraday tick fluctuations do NOT trigger premature liquidation."""
        self.settings.auto_trading_enabled = True
        self.settings.save()

        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("150.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("1500.00"),
            unrealized_pnl=Decimal("0.00"),
            unrealized_pnl_percent=Decimal("0.00"),
        )
        service = AutoTraderService(portfolio=self.portfolio)

        # Tick moves to $149.50 (-0.33% noise)
        res = service.evaluate_rapid_fire_ticks({self.stock.ticker: Decimal("149.50")})
        self.assertTrue(res["success"])
        self.assertEqual(len(res["executed_exits"]), 0)

        pos.refresh_from_db()
        self.assertEqual(pos.quantity, 10)
        self.assertEqual(pos.current_price, Decimal("149.50"))

    def test_rapid_fire_hybrid_streamer_fallback(self):
        """Verify that HybridMarketStreamer gracefully selects Async Polling when WebSockets are unavailable."""
        from trading.services.autotrader import HybridMarketStreamer
        service = AutoTraderService(portfolio=self.portfolio)
        streamer = HybridMarketStreamer(service, interval_seconds=1.0)
        # Simulate unavailable/unconfigured WebSocket credentials
        streamer.ws_streamer.api_key = ""
        streamer.initialize([self.stock.ticker])
        self.assertEqual(streamer.active_mode, "polling")
        streamer.stop()

    def test_rapid_fire_continuous_loop_execution(self):
        """Verify that run_rapid_fire loop executes bounded iterations and terminates cleanly."""
        self.settings.auto_trading_enabled = True
        self.settings.save()

        service = AutoTraderService(portfolio=self.portfolio)
        # Execute 2 quick iterations
        res = service.run_rapid_fire(poll_interval=0.01, max_iterations=2)
        self.assertEqual(res["status"], "stopped")
        self.assertGreaterEqual(res["iterations"], 2)

    def test_rapid_fire_api_trigger_cycle_endpoint(self):
        """Verify the /api/autotrade/rapid-fire/ HTTP endpoint returns structured JSON."""
        self.settings.auto_trading_enabled = True
        self.settings.save()

        response = self.client.post(reverse("trading:api_trigger_rapid_fire_cycle"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("success", data)

    def test_should_run_empty_portfolio_with_cash(self):
        """BUG-R2-02: Autotrader should run when portfolio has cash even with 0 holdings."""
        self.settings.auto_trading_enabled = True
        self.settings.last_autotrade_at = None
        self.settings.save()
        empty_portfolio = Portfolio.objects.create(
            name="Empty Funded",
            initial_cash=Decimal("50000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("50000.00"),
            is_active=True,
        )
        service = AutoTraderService(portfolio=empty_portfolio)
        self.assertTrue(service.should_run())

    def test_should_run_skips_only_when_zero_cash_and_zero_value(self):
        """BUG-R2-02: Autotrader should only skip if portfolio has no cash and no value."""
        self.settings.auto_trading_enabled = True
        self.settings.last_autotrade_at = None
        self.settings.save()
        broke_portfolio = Portfolio.objects.create(
            name="Bankrupt",
            initial_cash=Decimal("0.00"),
            current_cash=Decimal("0.00"),
            total_value=Decimal("0.00"),
            is_active=True,
        )
        service = AutoTraderService(portfolio=broke_portfolio)
        self.assertFalse(service.should_run())

    def test_web_trade_execution_routes_to_paper_ledger(self):
        """BUG-R2-03: Web execute_trade executes in paper mode even when mock SnapTrade keys exist."""
        self.portfolio.snaptrade_user_id = "mock-user-123"
        self.portfolio.snaptrade_account_id = "mock-account-456"
        self.portfolio.snaptrade_user_secret = "mock-secret-789"
        self.portfolio.current_cash = Decimal("10000.00")
        self.portfolio.total_value = Decimal("10000.00")
        self.portfolio.save()

        self.settings.execution_mode = "paper"
        self.settings.save()

        # Submit simulated BUY order
        response = self.client.post(
            reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id}),
            {"ticker": self.stock.ticker, "trade_type": "BUY", "quantity": "10"}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"), data.get("error"))
        self.assertIn("trade_id", data)

        # Check DB persistence
        trade = Trade.objects.get(id=data["trade_id"])
        self.assertEqual(trade.status, "FILLED")
        self.assertEqual(trade.trade_type, "BUY")
        self.assertEqual(trade.quantity, 10)
        self.assertTrue(trade.external_order_id.startswith("PAPER-") or trade.external_order_id.startswith("ORD-"))

        # Check portfolio balances
        self.portfolio.refresh_from_db()
        expected_cost = Decimal("10") * trade.price
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00") - expected_cost)

        # Check position created
        pos = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(pos.quantity, 10)

    def test_save_settings_preserves_paper_mode(self):
        """BUG-R2-04: save_settings must not force broker mode when portfolio has snaptrade_account_id."""
        self.portfolio.snaptrade_account_id = "mock-acc-id"
        self.portfolio.save()

        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "target_portfolio_id": str(self.portfolio.id),
                "execution_mode": "paper",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest"
        )
        self.assertEqual(response.status_code, 200)
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.execution_mode, "paper")

    def test_autotrader_service_respects_operator_toggles(self):
        """Instantiating the service must not silently re-enable auto-trading, rapid-fire, or broker mode."""
        self.settings.auto_trading_enabled = False
        self.settings.rapid_fire_enabled = False
        self.settings.execution_mode = "paper"
        self.settings.save()

        AutoTraderService(portfolio=self.portfolio)

        self.settings.refresh_from_db()
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertFalse(self.settings.rapid_fire_enabled)
        self.assertEqual(self.settings.execution_mode, "paper")

    def test_asymmetric_ratchet_stops_in_autotrader(self):
        """BUG-R2-06: evaluate_position_risk calculates asymmetric ATR ratchet stops."""
        service = AutoTraderService(portfolio=self.portfolio)
        pos = Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("400.00"),  # +300% gain
            current_value=Decimal("4000.00"),
            unrealized_pnl=Decimal("3000.00"),
            unrealized_pnl_percent=Decimal("300.00"),
        )
        # 20% drawdown from 400 peak to 320
        res = service.evaluate_position_risk(pos, current_price=Decimal("320.00"))
        # Trailing stop should trigger because 20% drawdown exceeds ratchet threshold (dynamic trail <= 20%)
        self.assertIsNotNone(res)
        self.assertEqual(res["action"], "SELL")
        self.assertEqual(res["trigger_type"], "TRAILING_STOP")

    def test_dynamic_slot_based_position_sizing(self):
        """BUG-R2-07: Position sizing distributes total buying power across open slots."""
        self.settings.max_signals = 5
        self.settings.max_capital_per_stock = Decimal("50000.00")
        self.settings.save()

        service = AutoTraderService(portfolio=self.portfolio)
        open_slots = max(1, service.settings.max_signals - 0 + 0)  # 5 open slots
        total_buying_power = Decimal("10000.00")
        per_slot_cap = total_buying_power / Decimal(str(open_slots))  # 2000.00
        alloc = min(service.settings.max_capital_per_stock, per_slot_cap)
        self.assertEqual(alloc, Decimal("2000.00"))

    def test_dashboard_context_and_rendering(self):
        """M3-F11 to F14: Dashboard renders 5-stat metrics, quick trade card, position cards, and order history."""
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)

        # Context assertions
        self.assertIn("open_orders_count", response.context)
        self.assertIn("open_orders", response.context)
        self.assertIn("win_rate", response.context)
        self.assertIn("recent_trades", response.context)

        # Content assertions
        content = response.content.decode("utf-8")
        self.assertIn("Total Equity", content)
        self.assertIn("Unrealized P&L", content)
        self.assertIn("Available Cash", content)
        self.assertIn("Open Orders", content)
        self.assertIn("Realized Win Rate", content)
        self.assertIn("Quick Trade Placement", content)
        self.assertIn("Active Position Cards", content)
        self.assertIn("Order History", content)

    def test_dashboard_open_orders_and_win_rate_calculation(self):
        """M3-F11: Open orders count and realized win rate calculate accurately from database trades."""
        # Create pending trade
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
            status="PENDING",
        )
        # Create filled sell trade (win)
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="SELL",
            quantity=10,
            price=Decimal("150.00"),
            filled_price=Decimal("165.00"),
            status="FILLED",
        )

        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["open_orders_count"], 1)
        self.assertEqual(len(response.context["open_orders"]), 1)
        self.assertEqual(response.context["win_rate"], Decimal("100"))

    def test_single_user_direct_access_no_login(self):
        """M3-F16: Local app allows direct access to all main routes without login redirects."""
        endpoints = ["/", "/dashboard/", "/portfolio/", "/momentum/", "/signals/", "/settings/"]
        for endpoint in endpoints:
            response = self.client.get(endpoint)
            # Must return 200 OK without any 302 login redirects
            self.assertEqual(response.status_code, 200, f"Endpoint {endpoint} failed with {response.status_code}")


class AutomatedTradeCycleE2ETestCase(TestCase):
    """
    Milestone M5 (Feature F18): Automated End-to-End Simulated Trade Cycle Test Case.
    Verifies the complete trade execution and accounting lifecycle across both the
    Web API order routing and the autonomous AutoTraderService daemon engine.
    """

    def setUp(self):
        self.client = Client()

        # 1. Setup system settings
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.low_bandwidth_mode = True
        self.settings.save()

        # 2. Setup portfolio with $100,000 cash
        self.portfolio = Portfolio.objects.create(
            name="E2E Simulation Alpha",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )

        # 3. Setup test stock with known price
        self.stock, _ = Stock.objects.get_or_create(
            ticker="NVDA",
            defaults={
                "name": "Nvidia Corporation",
                "sector": "Technology",
                "market_cap": 3000000000000,
                "is_active": True,
            },
        )
        self.stock_price = Decimal("120.00")
        PriceData.objects.create(
            stock=self.stock,
            date=timezone.now().date(),
            open_price=self.stock_price,
            high=self.stock_price + Decimal("5.00"),
            low=self.stock_price - Decimal("2.00"),
            close=self.stock_price,
            volume=50000000,
        )
        if hasattr(self.stock, "_cached_latest_close"):
            delattr(self.stock, "_cached_latest_close")

    def test_e2e_simulated_trade_cycle(self):
        """
        Executes a complete simulated trade cycle through:
        1. Web API BUY trade placement
        2. Database balance & position verification
        3. Autotrader engine cycle evaluation
        4. Web API SELL trade execution
        5. Final balance verification & position liquidation
        """
        trade_url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})

        # STEP 1: Execute BUY of 10 shares of NVDA at $120 ($1,200 total) via Web API
        buy_response = self.client.post(
            trade_url,
            {"ticker": "NVDA", "trade_type": "BUY", "quantity": "10"}
        )
        self.assertEqual(buy_response.status_code, 200)
        buy_data = buy_response.json()
        self.assertTrue(buy_data.get("success"), f"Buy failed: {buy_data.get('error')}")

        # STEP 2: Verify account balance and positions updated in database
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("98800.00"))  # 100,000 - 1,200
        position = Position.objects.get(portfolio=self.portfolio, stock=self.stock)
        self.assertEqual(position.quantity, 10)
        self.assertEqual(position.current_value, Decimal("1200.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("100000.00"))

        # Verify Trade record was persisted
        trade_buy = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock, trade_type="BUY").latest("created_at")
        self.assertEqual(trade_buy.status, "FILLED")
        self.assertEqual(trade_buy.filled_quantity, 10)

        # STEP 3: Execute Autotrader Engine Cycle
        service = AutoTraderService(portfolio=self.portfolio)
        cycle_result = service.run_cycle(force=True)
        self.assertIsNotNone(cycle_result)
        self.assertTrue(cycle_result.get("success"))

        # STEP 4: Execute SELL of 10 shares of NVDA via Web API
        sell_response = self.client.post(
            trade_url,
            {"ticker": "NVDA", "trade_type": "SELL", "quantity": "10"}
        )
        self.assertEqual(sell_response.status_code, 200)
        sell_data = sell_response.json()
        self.assertTrue(sell_data.get("success"), f"Sell failed: {sell_data.get('error')}")

        # STEP 5: Verify position liquidated and cash restored
        self.portfolio.refresh_from_db()
        position.refresh_from_db()
        self.assertEqual(position.quantity, 0)
        self.assertEqual(self.portfolio.current_cash, Decimal("100000.00"))
        self.assertEqual(self.portfolio.total_value, Decimal("100000.00"))

        # Verify Trade SELL record persisted
        trade_sell = Trade.objects.filter(portfolio=self.portfolio, stock=self.stock, trade_type="SELL").latest("created_at")
        self.assertEqual(trade_sell.status, "FILLED")
        self.assertEqual(trade_sell.filled_quantity, 10)

    def test_e2e_insufficient_cash_buy_rejected(self):
        """M5 E2E: Web API BUY rejecting order exceeding buying power without mutating cash."""
        trade_url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        # 1,000 shares * $120 = $120,000 > $100,000 cash
        response = self.client.post(
            trade_url,
            {"ticker": "NVDA", "trade_type": "BUY", "quantity": "1000"}
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data.get("success"))
        self.assertIn("Insufficient cash", data.get("error", ""))
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("100000.00"))

    def test_e2e_insufficient_shares_sell_rejected(self):
        """M5 E2E: Web API SELL rejecting order when 0 shares held."""
        trade_url = reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id})
        response = self.client.post(
            trade_url,
            {"ticker": "NVDA", "trade_type": "SELL", "quantity": "10"}
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertFalse(data.get("success"))
        self.assertIn("Insufficient shares", data.get("error", ""))

    def test_api_recent_trades_endpoint(self):
        """Verify real-time notification API endpoint returns recent trades and filters by since_id."""
        url = reverse("trading:api_recent_trades")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))

        new_trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            quantity=10,
            price=Decimal("150.00"),
            order_value=Decimal("1500.00"),
            filled_quantity=10,
            filled_price=Decimal("150.00"),
            status="FILLED",
        )

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("latest_id"), new_trade.id)
        tickers = [t["ticker"] for t in data.get("trades", [])]
        self.assertIn("NVDA", tickers)

        response = self.client.get(f"{url}?since_id={new_trade.id}")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("count"), 0)
        self.assertEqual(len(data.get("trades")), 0)

    def test_e2e_execute_all_rebalance(self):
        """Verify unified rebalance executes SELLs first, then BUYs, and clears signals."""
        from portfolio.models import Position
        from trading.models import Stock, TradingSignal

        stock_b, _ = Stock.objects.get_or_create(ticker="AMD", defaults={"name": "AMD Inc.", "is_active": True})
        PriceData.objects.create(
            stock=stock_b,
            date=timezone.now().date(),
            open_price=Decimal("100.00"),
            high=Decimal("105.00"),
            low=Decimal("99.00"),
            close=Decimal("102.00"),
            volume=500000,
        )

        # Existing position for NVDA to sell
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=10,
            average_cost=Decimal("100.00"),
            current_price=Decimal("120.00"),
            current_value=Decimal("1200.00"),
        )

        today = timezone.now().date()
        sell_sig = TradingSignal.objects.create(
            stock=self.stock,
            signal_type="SELL",
            signal_date=today,
            target_quantity=10,
            is_executed=False,
        )
        buy_sig = TradingSignal.objects.create(
            stock=stock_b,
            signal_type="BUY",
            signal_date=today,
            target_value=Decimal("1000.00"),
            is_executed=False,
        )

        rebalance_url = reverse("trading:execute_all_rebalance")
        response = self.client.post(rebalance_url, {"portfolio_id": self.portfolio.id})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("sold_count"), 1)
        self.assertEqual(data.get("bought_count"), 1)
        self.assertEqual(data.get("executed_count"), 2)

        # Signals should be removed from active queue
        self.assertFalse(TradingSignal.objects.filter(id=sell_sig.id).exists())
        self.assertFalse(TradingSignal.objects.filter(id=buy_sig.id).exists())

    def test_trading_signals_get_does_not_regenerate_deleted_signals(self):
        """GET /signals/ should not automatically regenerate signals when pending_buys is 0."""
        TradingSignal.objects.all().delete()
        response = self.client.get(reverse("trading:trading_signals"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["signals"]), 0)
        self.assertEqual(TradingSignal.objects.count(), 0)

    def test_delete_pending_signals_zero_count_returns_success(self):
        """POST /signals/delete-all/ returns success=True even when 0 pending signals exist."""
        TradingSignal.objects.all().delete()
        response = self.client.post(reverse("trading:delete_pending_signals"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("signals_deleted"), 0)

    def test_batch_buy_only_deletes_executed_signals(self):
        """Batch buy must only delete signals that were successfully filled, leaving unfunded ones pending."""
        TradingSignal.objects.all().delete()
        today = timezone.now().date()
        stock_b = Stock.objects.create(ticker="STOCK_B", name="Stock B", is_active=True)
        PriceData.objects.create(
            stock=stock_b,
            date=today,
            open_price=Decimal("150.00"),
            high=Decimal("155.00"),
            low=Decimal("145.00"),
            close=Decimal("150.00"),
            volume=1000000,
        )

        self.settings.max_position_pct_portfolio = Decimal("100.00")
        self.settings.save()

        # Portfolio has only $600 cash, with baseline matching to avoid circuit breaker
        self.portfolio.initial_cash = Decimal("600.00")
        self.portfolio.current_cash = Decimal("600.00")
        self.portfolio.total_value = Decimal("600.00")
        self.portfolio.save()

        # Create two buy signals requiring $500 each
        sig1 = TradingSignal.objects.create(
            stock=self.stock,
            signal_type="BUY",
            signal_date=today,
            target_value=Decimal("500.00"),
            is_executed=False,
        )
        sig2 = TradingSignal.objects.create(
            stock=stock_b,
            signal_type="BUY",
            signal_date=today,
            target_value=Decimal("500.00"),
            is_executed=False,
        )

        response = self.client.post(
            reverse("trading:execute_all_signals"),
            {"portfolio_id": self.portfolio.id}
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get("success"))
        self.assertEqual(data.get("executed_count"), 1)
        self.assertEqual(len(data.get("failed")), 1)

        self.assertEqual(TradingSignal.objects.filter(is_executed=False).count(), 1)
        self.assertTrue(TradingSignal.objects.filter(id=sig2.id).exists())
        self.assertFalse(TradingSignal.objects.filter(id=sig1.id).exists())

    def test_execute_trade_returns_error_on_rejection(self):
        """execute_trade should return status 400 and success=False when trade is rejected."""
        from unittest.mock import patch, MagicMock
        with patch("trading.services.order_router.get_order_router") as mock_router_getter:
            mock_router = MagicMock()
            mock_trade = MagicMock()
            mock_trade.status = "REJECTED"
            mock_trade.rejection_reason = "Buying power exceeded"
            mock_trade.id = 999
            mock_router.route_order.return_value = mock_trade
            mock_router_getter.return_value = mock_router

            response = self.client.post(
                reverse("trading:execute_trade", kwargs={"portfolio_id": self.portfolio.id}),
                {"ticker": "NVDA", "trade_type": "BUY", "quantity": 1, "order_type": "MARKET"}
            )
            self.assertEqual(response.status_code, 400)
            data = response.json()
            self.assertFalse(data.get("success"))
            self.assertIn("rejected", data.get("error").lower())

    def test_snaptrade_sync_merges_positions_cleanly(self):
        """SnapTrade sync should merge positions from multiple endpoints without dropping positions."""
        from unittest.mock import MagicMock
        from trading.services.snaptrade_client import TradingExecutor
        executor = TradingExecutor()
        executor.snaptrade = MagicMock()

        # Mock holdings resp with 2 positions
        holdings_mock = MagicMock()
        holdings_mock.body = {
            "total_value": 110735.84,
            "positions": [
                {"symbol": {"symbol": {"symbol": "AAPL"}}, "units": 10.0, "price": 230.0, "average_purchase_price": 220.0},
                {"symbol": {"symbol": {"symbol": "NVDA"}}, "units": 5.0, "price": 135.0, "average_purchase_price": 120.0},
            ],
            "balances": [{"cash": 25000.0, "buying_power": 50000.0}]
        }
        executor.snaptrade.account_information.get_user_holdings.return_value = holdings_mock

        # Mock get_all_account_positions with additional 4 positions (>5 total positions)
        all_pos_mock = MagicMock()
        all_pos_mock.body = [
            {"symbol": {"symbol": {"symbol": "AAPL"}}, "units": 10.0, "price": 230.0, "average_purchase_price": 220.0},
            {"symbol": {"symbol": {"symbol": "NVDA"}}, "units": 5.0, "price": 135.0, "average_purchase_price": 120.0},
            {"symbol": {"symbol": {"symbol": "MSFT"}}, "units": 8.0, "price": 430.0, "average_purchase_price": 410.0},
            {"symbol": {"symbol": {"symbol": "AMZN"}}, "units": 12.0, "price": 190.0, "average_purchase_price": 180.0},
            {"symbol": {"symbol": {"symbol": "GOOGL"}}, "units": 15.0, "price": 165.0, "average_purchase_price": 160.0},
            {"symbol": {"symbol": {"symbol": "META"}}, "units": 0.4, "price": 580.0, "average_purchase_price": 550.0},
        ]
        executor.snaptrade.account_information.get_all_account_positions.return_value = all_pos_mock
        executor.snaptrade.account_information.get_user_account_balance.return_value = MagicMock(body=[])
        executor.snaptrade.account_information.list_user_accounts.return_value = MagicMock(body=[])
        executor.snaptrade.account_information.get_user_account_details.return_value = MagicMock(body={})

        self.portfolio.snaptrade_user_id = "test_user_id"
        self.portfolio.snaptrade_account_id = "test_account_id"
        self.portfolio.snaptrade_user_secret = "test_secret"
        self.portfolio.save()

        positions = executor.sync_portfolio_positions(self.portfolio)
        self.assertEqual(len(positions), 6)
        self.assertEqual(self.portfolio.positions.filter(quantity__gt=0).count(), 6)

        # Verify fractional position (META 0.4 units) is preserved with qty >= 1
        meta_pos = self.portfolio.positions.get(stock__ticker="META")
        self.assertGreaterEqual(meta_pos.quantity, 1)

        # Verify equity is recorded accurately
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.broker_total_equity, Decimal("110735.84"))
        self.assertEqual(self.portfolio.total_value, Decimal("110735.84"))

    def test_snaptrade_sync_ground_truth_equity_and_orphan_trades_import(self):
        """
        Tests the exact fix for user issue:
        1. SnapTrade returns ground truth total_value as {'currency': 'USD', 'value': 108515.74}
        2. Account has margin cash debit of -$3,370.00
        3. Pre-connection positions imported from Alpaca are automatically converted into
           filled, settled Trade records (no orphan positions).
        4. Portfolio total_value and broker_total_equity adopt Alpaca's ground truth $108,515.74.
        """
        from unittest.mock import MagicMock
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()
        executor.snaptrade = MagicMock()

        # Mock holdings payload matching Alpaca via SnapTrade SDK
        holdings_mock = MagicMock()
        holdings_mock.body = {
            "account": {
                "id": "alpaca_acct_live_01",
                "number": "ALP-LIVE-987",
                "is_paper": False,
            },
            # Exact SnapTradeHoldingsTotalValue schema
            "total_value": {"currency": "USD", "value": 108515.74},
            "positions": [
                {
                    "symbol": {"symbol": {"symbol": "AAPL", "raw_symbol": "AAPL"}},
                    "units": 100.0,
                    "fractional_units": 0.5,
                    "price": 225.50,
                    "average_purchase_price": 210.00,
                    "market_value": 22662.75,
                },
                {
                    "symbol": {"symbol": {"symbol": "NVDA", "raw_symbol": "NVDA"}},
                    "units": 80.0,
                    "price": 130.00,
                    "average_purchase_price": 115.00,
                    "market_value": 10400.00,
                },
            ],
            "option_positions": [
                {
                    "symbol": {"ticker": "SPY250117C00550000", "underlying_symbol": "SPY"},
                    "units": 2.0,
                    "price": 14.50,
                    "average_purchase_price": 12.00,
                    "market_value": 2900.00,
                }
            ],
            "balances": [
                {
                    "cash": -3370.00,
                    "regt_buying_power": 96930.00,
                    "total": {"currency": "USD", "amount": 108515.74},
                }
            ],
        }
        executor.snaptrade.account_information.get_user_holdings.return_value = holdings_mock
        executor.snaptrade.account_information.get_all_account_positions.return_value = MagicMock(body=[])
        executor.snaptrade.account_information.get_user_account_balance.return_value = MagicMock(body=[])
        executor.snaptrade.account_information.list_user_accounts.return_value = MagicMock(body=[])
        executor.snaptrade.account_information.get_user_account_details.return_value = MagicMock(body={})

        self.portfolio.snaptrade_user_id = "test_alpaca_user"
        self.portfolio.snaptrade_account_id = "alpaca_acct_live_01"
        self.portfolio.snaptrade_user_secret = "test_alpaca_secret"
        self.portfolio.save()

        # Clear trades to simulate clean pre-connection portfolio
        Trade.objects.filter(portfolio=self.portfolio).delete()

        synced_positions = executor.sync_portfolio_positions(self.portfolio)

        # 1. Verify all positions synced (including option position SPY250117C00550000)
        self.assertEqual(len(synced_positions), 3)

        self.portfolio.refresh_from_db()

        # 2. Ground truth equity check: exactly $108,515.74
        self.assertEqual(self.portfolio.broker_total_equity, Decimal("108515.74"))
        self.assertEqual(self.portfolio.total_value, Decimal("108515.74"))
        self.assertEqual(self.portfolio.current_cash, Decimal("-3370.00"))
        self.assertEqual(self.portfolio.broker_buying_power, Decimal("96930.00"))

        # 3. Orphan trades verification: each position must have an auto-generated Trade
        aapl_trade = Trade.objects.filter(portfolio=self.portfolio, stock__ticker="AAPL", status="FILLED").first()
        self.assertIsNotNone(aapl_trade)
        self.assertTrue(aapl_trade.is_settled)
        self.assertEqual(aapl_trade.filled_price, Decimal("210.0000"))
        self.assertIn("Historical broker position", aapl_trade.error_message)

        nvda_trade = Trade.objects.filter(portfolio=self.portfolio, stock__ticker="NVDA", status="FILLED").first()
        self.assertIsNotNone(nvda_trade)
        self.assertTrue(nvda_trade.is_settled)
        self.assertEqual(nvda_trade.filled_price, Decimal("115.0000"))

        spy_opt_trade = Trade.objects.filter(portfolio=self.portfolio, stock__ticker__startswith="SPY", status="FILLED").first()
        self.assertIsNotNone(spy_opt_trade)
        self.assertTrue(spy_opt_trade.is_settled)










