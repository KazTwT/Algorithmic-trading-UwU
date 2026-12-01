"""#121: JSON API contract matrix for method and error envelopes."""

from decimal import Decimal

from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase as TestCase


class PostOnlyAPIContractTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="API Contract Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def _urls(self):
        pid = self.portfolio.id
        return [
            ("execute_trade", [pid]),
            ("sync_portfolio", [pid]),
            ("liquidate_all_positions", [pid]),
            ("unpend_signal", [1]),
            ("execute_all_signals", []),
            ("execute_all_sells", []),
            ("execute_all_rebalance", []),
            ("generate_signals", []),
            ("delete_pending_signals", []),
            ("recalculate_momentum", []),
            ("add_custom_stock", []),
            ("refresh_all_stocks", []),
            ("toggle_stock_status", ["QQQ"]),
            ("delete_stock", ["QQQ"]),
            ("refresh_stock", ["QQQ"]),
            ("save_settings", []),
            ("trigger_autotrade_cycle", []),
            ("api_trigger_autotrade_cycle", []),
            ("api_trigger_rapid_fire_cycle", []),
            ("clear_automation_logs", []),
            ("api_reset_circuit_breaker", []),
            ("api_toggle_kill_switch", []),
            ("api_reset_kill_switch", []),
            ("api_run_simulation", []),
        ]

    def test_get_on_post_only_endpoints_is_json_405(self):
        for name, args in self._urls():
            with self.subTest(endpoint=name):
                response = self.client.get(
                    reverse(f"trading:{name}", args=args) if args else reverse(f"trading:{name}")
                )

                self.assertEqual(response.status_code, 405)
                self.assertTrue(
                    response.headers.get("Content-Type", "").startswith(
                        "application/json"
                    )
                )
                payload = response.json()
                self.assertFalse(payload["success"])
                self.assertIn("error", payload)
                body = response.content.decode("utf-8")
                self.assertNotIn("Traceback", body)
                self.assertNotIn('File "', body)
