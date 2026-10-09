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


class QuantPlatformComprehensiveTestCase(TestCase):
    def setUp(self):
        self.client = Client()

        # Create settings
        self.settings = SystemSettings.get_settings()
        self.settings.max_capital_per_stock = Decimal("5000.00")
        self.settings.auto_trading_enabled = False
        self.settings.execution_mode = "paper"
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
        self.assertEqual(s.strategy, "dip_buyer")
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




