"""The dashboard must render without a market-data provider key."""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from portfolio.models import Portfolio


class DashboardWithoutProviderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username="dashboard-operator",
            email="ops@example.com",
            password="test-pass-12345",
        )
        self.client.force_login(self.user)
        Portfolio.objects.create(
            name="Dashboard Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_missing_massive_key_degrades_to_an_empty_panel(self):
        with patch(
            "trading.services.momentum_calculator.get_momentum_calculator",
            side_effect=ValueError("Massive API key is required"),
        ):
            response = self.client.get("/legacy/")
        self.assertEqual(response.status_code, 200)
