"""Regression tests for dashboard/API/template contracts owned by the views layer.

These cover failures that surfaced after the V10.1 push: malformed query
parameters returning HTTP 500, a broken simulator response handoff, missing
simulator context, and UI actions that only mutated the DOM without persisting.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings, TradingSignal


class ApiQueryParameterTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()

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

    @patch("trading.views._v10_sim_bounds")
    def test_random_simulation_date_rejects_invalid_duration_without_500(self, bounds):
        bounds.return_value = {"min": date(2024, 1, 1), "max": date(2025, 1, 1)}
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


class SimulatorContractTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()

    @patch("trading.views._v10_sim_bounds")
    def test_simulator_context_exposes_template_bounds(self, bounds):
        bounds.return_value = {"min": date(2024, 1, 2), "max": date(2024, 12, 31)}
        response = self.client.get(reverse("trading:simulator"))
        self.assertEqual(response.status_code, 200)
        bounds_context = response.context["bounds"]
        self.assertEqual(bounds_context["min_date"], date(2024, 1, 2))
        self.assertEqual(bounds_context["max_date"], date(2024, 12, 31))

    def test_simulation_payload_matches_simulator_template_contract(self):
        from trading.views import _v10_simulation_payload

        result = SimpleNamespace(
            initial_capital=Decimal("100000.00"),
            final_equity=Decimal("110000.00"),
            sessions=60,
            end=date(2024, 6, 30),
            metrics={
                "total_return_pct": 10.0,
                "win_rate_pct": 50.0,
                "trades": 2,
                "wins": 1,
                "losses": 1,
                "max_drawdown_pct": 4.5,
                "cagr_pct": 20.0,
                "sharpe": 1.25,
                "sortino": 1.5,
                "profit_factor": 2.0,
            },
            benchmark={"SPY": {"total_return_pct": 6.0}},
            equity_curve=[
                {
                    "date": date(2024, 5, 1),
                    "equity": 101000.0,
                    "spy": 100500.0,
                    "drawdown": 0.0,
                    "regime": "BULL",
                    "positions": 1,
                }
            ],
            closed_trades=[
                {
                    "ticker": "TQQQ",
                    "entry_date": date(2024, 5, 1),
                    "exit_date": date(2024, 5, 20),
                    "quantity": 10,
                    "entry_price": 50.0,
                    "exit_price": 55.0,
                    "pnl": 50.0,
                    "pnl_pct": 0.10,
                    "reason": "Regime change",
                },
                {
                    "ticker": "QLD",
                    "entry_date": date(2024, 5, 2),
                    "exit_date": date(2024, 5, 21),
                    "quantity": 10,
                    "entry_price": 50.0,
                    "exit_price": 45.0,
                    "pnl": -50.0,
                    "pnl_pct": -0.10,
                    "reason": "Regime change",
                },
            ],
            regime_attribution={"BULL": 1},
        )

        payload = _v10_simulation_payload(result)

        # Keys consumed directly by simulator.html's renderResults().
        for key in (
            "total_return_usd",
            "alpha_pct",
            "profit_factor",
            "sharpe_ratio",
            "sortino_ratio",
            "expectancy_usd",
            "avg_win_usd",
            "avg_loss_usd",
            "avg_win_pct",
            "avg_loss_pct",
        ):
            with self.subTest(key=key):
                self.assertIn(key, payload)

        self.assertEqual(payload["total_return_usd"], 10000.0)
        self.assertEqual(payload["alpha_pct"], 4.0)
        self.assertEqual(payload["equity_curve"][0]["open_positions"], 1)

        trade = payload["trade_log"][0]
        for key in ("entry_date", "exit_date", "shares", "buy_price", "sell_price", "pnl_pct", "is_win"):
            with self.subTest(trade_key=key):
                self.assertIn(key, trade)
        self.assertTrue(trade["is_win"])
        self.assertEqual(trade["pnl_pct"], 10.0)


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

    def test_overnight_screen_defaults_off_and_exposes_caps(self):
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.overnight_execution_mode, "off")

        response = self.client.get(reverse("trading:settings"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Off (RTH only)", content)
        for field in (
            "overnight_execution_mode",
            "overnight_entry_tolerance_pct",
            "overnight_exit_tolerance_pct",
            "overnight_max_spread_bps",
            "overnight_exit_max_spread_bps",
        ):
            self.assertIn(f'name="{field}"', content)

    def test_overnight_caps_persist_and_clamp(self):
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "overnight_execution_mode": "exits_only",
                "overnight_entry_tolerance_pct": "1.25",
                "overnight_exit_tolerance_pct": "3.50",
                "overnight_max_spread_bps": "100",
                "overnight_exit_max_spread_bps": "450",
                "format": "json",
            },
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.overnight_execution_mode, "exits_only")
        self.assertEqual(
            settings_obj.overnight_entry_tolerance_pct, Decimal("1.25")
        )
        self.assertEqual(
            settings_obj.overnight_exit_tolerance_pct, Decimal("3.50")
        )
        self.assertEqual(settings_obj.overnight_max_spread_bps, 100)
        self.assertEqual(settings_obj.overnight_exit_max_spread_bps, 450)

        # Out-of-range values are clamped, malformed ones keep the last value,
        # and an unknown mode can never enable overnight trading.
        response = self.client.post(
            reverse("trading:save_settings"),
            {
                "overnight_execution_mode": "turbo",
                "overnight_entry_tolerance_pct": "99",
                "overnight_exit_tolerance_pct": "-1",
                "overnight_max_spread_bps": "99999",
                "overnight_exit_max_spread_bps": "not-a-number",
                "format": "json",
            },
        )
        self.assertEqual(response.status_code, 200)
        settings_obj = SystemSettings.get_settings()
        self.assertEqual(settings_obj.overnight_execution_mode, "off")
        self.assertEqual(
            settings_obj.overnight_entry_tolerance_pct, Decimal("5.00")
        )
        self.assertEqual(
            settings_obj.overnight_exit_tolerance_pct, Decimal("3.50")
        )
        self.assertEqual(settings_obj.overnight_max_spread_bps, 1000)
        self.assertEqual(settings_obj.overnight_exit_max_spread_bps, 450)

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
