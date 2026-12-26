"""#121: JSON API contract matrix for method and error envelopes."""

from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


class PostOnlyAPIContractTests(TestCase):
    def setUp(self):
        from trading.models import Stock, TradingSignal

        enable_dev_tool(self.client)
        self.portfolio = Portfolio.objects.create(
            name="API Contract Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        self.signal = TradingSignal.objects.create(
            stock=self.stock,
            signal_date="2026-11-25",
            signal_type="BUY",
            target_quantity=1,
        )

    def _urls(self):
        pid = self.portfolio.id
        sid = self.signal.id
        return [
            ("execute_trade", [pid]),
            ("sync_portfolio", [pid]),
            ("liquidate_all_positions", [pid]),
            ("unpend_signal", [sid]),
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
            ("api_run_v8_simulation", []),
        ]

    def test_every_post_endpoint_returns_a_json_envelope(self):
        # refresh_all_stocks launches a background thread and the trigger_*
        # endpoints run a full autotrader cycle (history refresh/provider calls);
        # those paths have their own contract coverage.
        skip = {
            "refresh_all_stocks",
            "trigger_autotrade_cycle",
            "api_trigger_autotrade_cycle",
            "api_trigger_rapid_fire_cycle",
            "add_custom_stock",
        }

        class _NoNetworkClient:
            def fetch_stock_data(self, *args, **kwargs):
                return []

        with (
            patch("threading.Thread.start", return_value=None),
            patch(
                "trading.services.massive_client.get_massive_client",
                return_value=_NoNetworkClient(),
            ),
            # recalculate_momentum reaches the provider directly; without these
            # stubs the offline guard turns each retry into minutes of backoff
            # and the full gate drifts past any sane timeout.
            patch(
                "trading.services.massive_client.MassiveAPIClient.fetch_bulk_momentum_data",
                return_value={},
            ),
            patch(
                "trading.services.massive_client.MassiveAPIClient.fetch_multiple_stocks",
                return_value={},
            ),
        ):
            for name, args in self._urls():
                if name in skip:
                    continue
                with self.subTest(endpoint=name):
                    url = (
                        reverse(f"trading:{name}", args=args)
                        if args
                        else reverse(f"trading:{name}")
                    )
                    response = self.client.post(
                        url, HTTP_X_REQUESTED_WITH="XMLHttpRequest"
                    )

                    self.assertIn(
                        response.status_code, (200, 400, 404, 409, 502)
                    )
                    self.assertTrue(
                        response.headers.get(
                            "Content-Type", ""
                        ).startswith("application/json")
                    )
                    payload = response.json()
                    self.assertIn("success", payload)
                    if not payload["success"]:
                        self.assertTrue(
                            "error" in payload or "message" in payload
                        )
                    body = response.content.decode("utf-8")
                    self.assertNotIn("Traceback", body)
                    self.assertNotIn('File "', body)

    def test_post_validation_failures_are_json_and_non_success(self):
        cases = [
            (
                "api_run_v8_simulation",
                {},
                400,
            ),
            (
                "api_run_v8_simulation",
                {"start_date": "not-a-date"},
                400,
            ),
            (
                "add_custom_stock",
                {"tickers": "$$$"},
                200,
            ),
            (
                "api_toggle_kill_switch",
                {},
                400,
            ),
        ]

        for name, payload, expected_status in cases:
            with self.subTest(endpoint=name, payload=payload):
                response = self.client.post(
                    reverse(f"trading:{name}"), payload
                )

                self.assertEqual(response.status_code, expected_status)
                self.assertTrue(
                    response.headers.get("Content-Type", "").startswith(
                        "application/json"
                    )
                )
                body = response.json()
                self.assertFalse(body["success"])
                self.assertIn("error", body)
                text = response.content.decode("utf-8")
                self.assertNotIn("Traceback", text)
                self.assertNotIn('File "', text)

    def test_recent_trades_is_bounded_and_returns_the_stream_envelope(self):
        from portfolio.models import Trade

        for _ in range(3):
            Trade.objects.create(
                portfolio=self.portfolio,
                stock=self.stock,
                trade_type="BUY",
                order_type="MARKET",
                quantity=1,
                price=Decimal("100.00"),
                status="FILLED",
            )

        response = self.client.get(
            reverse("trading:api_recent_trades"), {"limit": "9999"}
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            response.headers.get("Content-Type", "").startswith(
                "application/json"
            )
        )
        payload = response.json()
        self.assertLessEqual(len(payload["trades"]), 100)
        self.assertEqual(payload["count"], len(payload["trades"]))
        for key in ("success", "latest_id", "has_more", "trades", "count"):
            self.assertIn(key, payload)
        self.assertNotIn("Traceback", response.content.decode("utf-8"))

    def test_recent_trades_ignores_non_numeric_cursor_and_limit(self):
        response = self.client.get(
            reverse("trading:api_recent_trades"),
            {"since_id": "abc", "limit": "not-a-number"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(
            response.headers.get("Content-Type", "").startswith(
                "application/json"
            )
        )
        self.assertIn("trades", payload)
        self.assertNotIn("Traceback", response.content.decode("utf-8"))

    def test_maintenance_posts_return_a_json_success_envelope(self):
        for name in ("delete_pending_signals", "clear_automation_logs"):
            with self.subTest(endpoint=name):
                response = self.client.post(reverse(f"trading:{name}"))

                self.assertEqual(response.status_code, 200)
                self.assertTrue(
                    response.headers.get("Content-Type", "").startswith(
                        "application/json"
                    )
                )
                payload = response.json()
                self.assertIn("success", payload)
                self.assertNotIn("Traceback", response.content.decode("utf-8"))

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
