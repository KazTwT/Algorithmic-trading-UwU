"""Test-mode network guard is active and the dashboard regime replay is cached."""

from datetime import date
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase

from trading.services.market_regime import get_display_regime
from trading.services.massive_client import MassiveAPIClient


class TestingGuardTests(TestCase):
    def test_testing_flag_is_defined(self):
        self.assertTrue(getattr(settings, "TESTING", False))

    def test_unpreloaded_ticker_does_not_reach_a_provider(self):
        client = MassiveAPIClient(api_key="test-key")

        with (
            patch.object(client, "_fetch_from_yahoo_finance") as yahoo,
            patch.object(client, "_rate_limit"),
        ):
            rows = client.fetch_stock_data(
                "NOSUCHTICKER", "2020-01-01", "2020-02-01"
            )

        self.assertEqual(rows, [])
        yahoo.assert_not_called()


class DisplayRegimeCacheTests(TestCase):
    def test_second_render_reuses_the_replay(self):
        cache.clear()
        calculation_date = date(2026, 11, 25)

        first = get_display_regime(calculation_date=calculation_date)

        with patch("trading.services.engine_v10.V10Engine.decision") as decision:
            second = get_display_regime(calculation_date=calculation_date)
            decision.assert_not_called()

        self.assertEqual(second, first)
