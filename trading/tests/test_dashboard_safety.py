"""Dashboard GETs are read-only, backend-aware, and never 500 on bad input."""

import os
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import PriceData, Stock, SystemSettings


class DashboardDoesNotArmTradingTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = False
        self.settings.rapid_fire_enabled = False
        self.settings.target_portfolio = None
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="Connected Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
            snaptrade_user_id="user-1",
            snaptrade_account_id="account-1",
            snaptrade_user_secret="secret-1",
        )

    def test_dashboard_get_does_not_change_execution_settings(self):
        response = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(response.status_code, 200)

        self.settings.refresh_from_db()
        self.assertEqual(self.settings.execution_mode, "paper")
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertFalse(self.settings.rapid_fire_enabled)
        self.assertIsNone(self.settings.target_portfolio_id)


class DashboardEmptyStateTests(TestCase):
    def setUp(self):
        SystemSettings.get_settings()

    def test_dashboard_get_does_not_fabricate_a_portfolio(self):
        self.assertEqual(Portfolio.objects.count(), 0)

        response = self.client.get(reverse("trading:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Portfolio.objects.count(), 0)
        self.assertIsNone(response.context["main_portfolio"])
        self.assertIn("$0.00", response.content.decode("utf-8"))


class AlpacaDirectDashboardFlagTests(TestCase):
    def test_alpaca_direct_is_not_rendered_as_paper_mode(self):
        portfolio = Portfolio.objects.create(
            name="Alpaca Direct Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
            broker_is_paper=True,
        )

        env = {
            "ALPACA_DIRECT_EXECUTION": "true",
            "APCA_API_KEY_ID": "test-key",
            "APCA_API_SECRET_KEY": "test-secret",
        }
        with patch.dict(os.environ, env, clear=False):
            response = self.client.get(reverse("trading:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["is_broker_connected"])
        content = response.content.decode("utf-8")
        self.assertIn("Live Connected", content)
        # Backend-agnostic venue label; an Alpaca-direct paper account must
        # still render as connected (not as the offline paper ledger).
        self.assertIn("Broker (Paper)", content)
        self.assertNotIn("Paper Mode", content)


class MalformedNumericInputTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Input Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        PriceData.objects.create(
            stock=self.stock,
            date=date(2026, 11, 25),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=Decimal("100.00"),
            volume=1000,
        )

    def test_momentum_page_invalid_date_is_a_400_or_200_not_500(self):
        response = self.client.get("/momentum/?date=not-a-date")
        self.assertLess(response.status_code, 500)

    def test_trade_form_invalid_price_is_validation_error_not_500(self):
        response = self.client.post(
            reverse("trading:execute_trade", args=[self.portfolio.id]),
            {
                "ticker": "QQQ",
                "trade_type": "BUY",
                "order_type": "STOP",
                "quantity": "1",
                "stop_price": "not-a-number",
            },
        )
        self.assertLess(response.status_code, 500)
        self.assertFalse(response.json()["success"])
