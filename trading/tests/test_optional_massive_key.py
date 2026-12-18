"""#217: the documented-optional MASSIVE_API_KEY must not crash startup."""

from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from portfolio.models import Portfolio
from trading.services import momentum_calculator
from trading.services.autotrader import AutoTraderService
from trading.services.massive_client import MassiveAPIClient
from trading.tests.support import AuthenticatedTestCase


class OptionalMassiveKeyStartupTests(TestCase):
    def setUp(self):
        momentum_calculator._calculator_instance = None
        cache.clear()

    def tearDown(self):
        momentum_calculator._calculator_instance = None

    @override_settings(MASSIVE_API_KEY="")
    def test_momentum_calculator_and_autotrader_boot_without_the_key(self):
        calculator = momentum_calculator.get_momentum_calculator()

        self.assertIsNone(calculator.massive_client.client)
        # This constructor raised ValueError before the fix, aborting the
        # dashboard request and the autotrader startup path.
        service = AutoTraderService()
        self.assertIs(service.momentum_calculator, calculator)

    @override_settings(MASSIVE_API_KEY="")
    def test_fetch_stock_data_without_key_never_reaches_a_paid_provider(self):
        client = MassiveAPIClient()

        with patch.object(client, "_fetch_from_yahoo_finance") as yahoo:
            rows = client.fetch_stock_data("QQQ", "2026-01-01", "2026-01-05")

        self.assertEqual(rows, [])
        yahoo.assert_not_called()

    @override_settings(MASSIVE_API_KEY="")
    def test_no_committed_fallback_key_is_used(self):
        client = MassiveAPIClient()

        self.assertEqual(client.api_key, "")
        self.assertIsNone(client.client)


class DashboardWithoutMassiveKeyTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        momentum_calculator._calculator_instance = None
        cache.clear()
        Portfolio.objects.create(
            name="No Massive Key",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    @override_settings(MASSIVE_API_KEY="")
    def test_dashboard_renders_without_the_optional_key(self):
        response = self.client.get("/legacy/")

        self.assertEqual(response.status_code, 200)
