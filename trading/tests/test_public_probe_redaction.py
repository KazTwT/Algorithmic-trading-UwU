"""Public health/telemetry probes must not expose account or process data."""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from portfolio.models import Portfolio, Position
from trading.models import Stock


class PublicProbeRedactionTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Secret Portfolio",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("12345.67"),
            total_value=Decimal("250000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=1,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("100.00"),
        )
        self.client = Client()
        self.operator = get_user_model().objects.create_user(
            username="probe-operator", password=None
        )

    def _operator_client(self):
        client = Client()
        client.force_login(self.operator)
        return client

    def test_anonymous_health_probe_is_liveness_only(self):
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()

        # UI-C9: anonymous probes get the verdict and database liveness only.
        self.assertEqual(set(payload), {"status", "timestamp", "database"})
        self.assertEqual(set(payload["database"]), {"connected", "schema_ok"})
        serialized = str(payload)
        for leaked in (
            "250000",
            "12345.67",
            "auto_trading_enabled",
            "execution_mode",
            "vendor",
            "latency_ms",
            "autotrader",
            "broker_sync",
            "trade_sync",
            "order_cancels",
            "v10_data",
            "v10_history",
            "v8_panel",
            "audit_chain",
            "audit_lock_degraded",
            "portfolio",
            "positions_count",
        ):
            self.assertNotIn(leaked, serialized)

    def test_operator_health_probe_keeps_detail_but_no_money_or_process(self):
        response = self._operator_client().get("/health/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()

        serialized = str(payload)
        self.assertNotIn("250000", serialized)
        self.assertNotIn("12345.67", serialized)
        self.assertNotIn("auto_trading_enabled", serialized)
        self.assertNotIn("execution_mode", serialized)
        self.assertNotIn("pid", payload.get("process", {}))
        self.assertNotIn("process", payload)
        self.assertEqual(payload["portfolio"], {"positions_count": 1})
        self.assertIn("autotrader", payload)
        self.assertIn("vendor", payload["database"])

    def test_watchdog_probe_redacts_pid_and_raw_error_text(self):
        sensitive = {
            "source": "run_autotrader",
            "status": "ERROR",
            "active": False,
            "age_seconds": 1.0,
            "loop_count": 7,
            "pid": 4242,
            "python_version": "3.15.0",
            "last_error": 'password authentication failed for user "prod_admin"',
            "threads": ["stack trace"],
        }
        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value=sensitive,
        ):
            response = self._operator_client().get("/api/watchdog/status/")

        self.assertEqual(response.status_code, 200)
        status = response.json()["watchdog"]
        self.assertEqual(status["loop_count"], 7)
        self.assertNotIn("pid", status)
        self.assertNotIn("python_version", status)
        self.assertNotIn("last_error", status)
        self.assertNotIn("threads", status)
        self.assertNotIn("prod_admin", str(status))

    def test_anonymous_watchdog_probe_is_redirected_to_login(self):
        response = self.client.get("/api/watchdog/status/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response["Location"])
        self.assertNotIn("watchdog", response.content.decode("utf-8"))
