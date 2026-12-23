"""Trading views require login and broker secrets never reach the snapshot."""

import json
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from portfolio.models import Portfolio, Trade
from trading.models import AutomationLog
from trading.services import portfolio_restorer


class AnonymousAccessTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Protected Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.anonymous = Client()

    def test_anonymous_dashboard_redirects_to_login(self):
        response = self.anonymous.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response["Location"])

    def test_anonymous_cannot_place_an_order(self):
        response = self.anonymous.post(
            reverse("trading:execute_trade", args=[self.portfolio.id]),
            {"ticker": "QQQ", "trade_type": "BUY", "quantity": "1"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Trade.objects.exists())
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"))

    def test_anonymous_cannot_clear_the_audit_log(self):
        AutomationLog.objects.create(action="CYCLE_RUN", status="SUCCESS", details="keep me")
        response = self.anonymous.post(reverse("trading:clear_automation_logs"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AutomationLog.objects.exists())

    def test_health_probe_stays_public(self):
        response = self.anonymous.get("/health/")
        self.assertIn(response.status_code, (200, 503))

    def test_login_page_renders(self):
        response = self.anonymous.get("/accounts/login/")
        self.assertEqual(response.status_code, 200)
        # UI-C8: the form wears the Instrument shell, not the old QuantTrader one.
        self.assertContains(response, "Sign in")
        self.assertContains(response, "Instrument")

    def test_authenticated_operator_can_open_the_dashboard(self):
        operator = get_user_model().objects.create_user(
            username="dashboard-operator", password="test-password"
        )
        client = Client()
        client.force_login(operator)
        response = client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)


class SnapshotSecretTests(TestCase):
    def test_snapshot_never_contains_the_broker_secret(self):
        portfolio = Portfolio.objects.create(
            name="Snapshot Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
            snaptrade_user_id="snap-user",
            snaptrade_account_id="snap-account",
            snaptrade_user_secret="super-secret-value",
        )
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "saved_portfolio_snapshot.json"
            with patch.object(portfolio_restorer, "SNAPSHOT_PATH", snapshot):
                portfolio_restorer.save_portfolio_snapshot(portfolio)

            text = snapshot.read_text(encoding="utf-8")
            data = json.loads(text)
            self.assertNotIn("snaptrade_user_secret", data)
            self.assertNotIn("super-secret-value", text)
            self.assertEqual(data["snaptrade_user_id"], "snap-user")

    def test_restore_never_reads_a_secret_from_the_snapshot_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "saved_portfolio_snapshot.json"
            snapshot.write_text(
                json.dumps(
                    {
                        "name": "File Secret Portfolio",
                        "snaptrade_user_id": "file-user",
                        "snaptrade_account_id": "file-account",
                        "snaptrade_user_secret": "file-only-secret",
                    }
                ),
                encoding="utf-8",
            )
            blank_env = {
                "SAVED_SNAPTRADE_USER_ID": "",
                "SAVED_SNAPTRADE_USER_SECRET": "",
                "SAVED_SNAPTRADE_ACCOUNT_ID": "",
                "SNAPTRADE_USER_ID": "",
                "SNAPTRADE_USER_SECRET": "",
                "SNAPTRADE_ACCOUNT_ID": "",
            }
            with (
                patch.object(portfolio_restorer, "SNAPSHOT_PATH", snapshot),
                patch.dict(os.environ, blank_env),
                patch(
                    "trading.services.snaptrade_client.get_trading_executor"
                ) as executor,
            ):
                executor.return_value.sync_portfolio_positions.return_value = []
                restored = portfolio_restorer.restore_connected_portfolio_if_missing()

        self.assertIsNone(restored)
        self.assertFalse(
            Portfolio.objects.filter(
                snaptrade_user_secret="file-only-secret"
            ).exists()
        )
