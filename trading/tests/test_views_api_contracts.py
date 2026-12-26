"""Regression tests for dashboard/API/template contracts owned by the views layer.

These cover failures that surfaced after the V10.1 push: malformed query
parameters returning HTTP 500, a broken simulator response handoff, missing
simulator context, and UI actions that only mutated the DOM without persisting.
"""

from datetime import date
from decimal import Decimal

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings, TradingSignal
from trading.tests.support import enable_dev_tool


class ApiQueryParameterTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()
        enable_dev_tool(self.client)

    def test_momentum_data_invalid_days_falls_back_to_default(self):
        response = self.client.get(reverse("trading:api_momentum_data"), {"days": "abc"})
        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.json(), dict)

    def test_portfolio_performance_invalid_days_falls_back_to_default(self):
        portfolio = Portfolio.objects.create(
            name="API Contract Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        url = reverse("trading:api_portfolio_performance", args=[portfolio.id])
        response = self.client.get(url, {"days": "not-a-number"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("dates", data)
        self.assertIn("values", data)

    def test_bot_activity_invalid_limit_falls_back_and_clamps(self):
        for raw in ("abc", "-10", "99999"):
            with self.subTest(limit=raw):
                response = self.client.get(reverse("trading:api_bot_activity"), {"limit": raw})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["success"])

    def test_watchdog_status_invalid_threshold_falls_back(self):
        for raw in ("abc", "nan", "inf", "-5"):
            with self.subTest(threshold=raw):
                response = self.client.get(reverse("trading:api_watchdog_status"), {"threshold": raw})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["success"])

    def test_random_simulation_date_rejects_invalid_duration_without_500(self):
        for raw in ("abc", "0", "-30"):
            with self.subTest(duration=raw):
                response = self.client.get(
                    reverse("trading:api_random_simulation_date"), {"duration": raw}
                )
                self.assertEqual(response.status_code, 400)
                data = response.json()
                self.assertFalse(data["success"])
                self.assertIn("duration", data["error"].lower())


class BatchExecutionPortfolioIdTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()
        self.portfolio = Portfolio.objects.create(
            name="Batch Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(
            ticker="QQQ", name="Invesco QQQ Trust", is_active=True
        )
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date.today(),
            signal_type="BUY",
            target_value=Decimal("1000.00"),
            target_quantity=2,
        )

    def test_batch_endpoints_reject_malformed_portfolio_id_with_400(self):
        urls = (
            reverse("trading:execute_all_signals"),
            reverse("trading:execute_all_sells"),
            reverse("trading:execute_all_rebalance"),
            reverse("trading:execute_signal_trade", args=[self.signal.id]),
        )
        for url in urls:
            with self.subTest(url=url):
                response = self.client.post(url, {"portfolio_id": "not-an-id"})
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()["success"])


class DashboardDismissAndCopyTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()

    def test_dashboard_dismiss_button_persists_with_unpend_endpoint(self):
        stock = Stock.objects.create(
            ticker="TQQQ", name="ProShares UltraPro QQQ", is_active=True
        )
        TradingSignal.objects.create(
            stock=stock,
            signal_date=date.today(),
            signal_type="SELL",
            target_value=Decimal("1000.00"),
        )
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("/signal/${sigId}/unpend/", content)
        self.assertIn("dismissSignal", content)

    def test_auto_unpend_copy_describes_actual_v10_cycle_behavior(self):
        response = self.client.get(reverse("trading:settings"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Clear unexecuted signals at the start of each", content)
        self.assertNotIn("stock momentum score falls below cutoff quintile", content)

class ManualTradePriceGuardTests(TestCase):
    def test_trade_without_a_quote_is_refused_not_filled_at_a_fake_price(self):
        portfolio = Portfolio.objects.create(
            name="No Quote Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        resp = self.client.post(
            reverse("trading:execute_trade", args=[portfolio.id]),
            {"ticker": "NOQUOTE", "trade_type": "BUY", "quantity": "1"},
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.json()["success"])
        self.assertIn("No usable market price", resp.json()["error"])
        self.assertEqual(portfolio.trades.count(), 0)

class SettingsInputValidationTests(TestCase):
    def test_unknown_execution_mode_cannot_be_persisted(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {"execution_mode": "yolo", "format": "json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(SystemSettings.get_settings().execution_mode, "paper")

    def test_unknown_stream_mode_falls_back_to_hybrid(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {"rapid_fire_mode": "carrier-pigeon", "format": "json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SystemSettings.get_settings().rapid_fire_mode, "hybrid")

    def test_overnight_controls_are_gone_from_the_settings_screen(self):
        # V10.1 was retired on 2026-12-25: the overnight book and its caps no
        # longer exist, so the screen must not offer them.
        response = self.client.get(reverse("trading:settings"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        for field in (
            "overnight_execution_mode",
            "overnight_entry_tolerance_pct",
            "overnight_exit_tolerance_pct",
            "overnight_max_spread_bps",
            "overnight_exit_max_spread_bps",
        ):
            self.assertNotIn(f'name="{field}"', content)

    def test_slippage_alert_cap_persists_and_clamps(self):
        """The settings form posts slippage_alert_cap_bps; it must be saved.

        The field was rendered and posted but save_settings never read it, so
        every edit was silently discarded and the cap stayed at its default.
        """
        response = self.client.post(
            reverse("trading:save_settings"),
            {"slippage_alert_cap_bps": "40", "format": "json"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SystemSettings.get_settings().slippage_alert_cap_bps, 40)

        # Out-of-range clamps to the ceiling; malformed, empty and non-positive
        # values keep the last good value instead of resetting the cap.
        self.client.post(
            reverse("trading:save_settings"),
            {"slippage_alert_cap_bps": "99999", "format": "json"},
        )
        self.assertEqual(SystemSettings.get_settings().slippage_alert_cap_bps, 1000)

        for bad in ("not-a-number", "0", "-5", ""):
            self.client.post(
                reverse("trading:save_settings"),
                {"slippage_alert_cap_bps": bad, "format": "json"},
            )
            self.assertEqual(
                SystemSettings.get_settings().slippage_alert_cap_bps, 1000, bad
            )
