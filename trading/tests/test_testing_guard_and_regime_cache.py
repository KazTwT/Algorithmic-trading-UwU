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
        from trading.models import _display_regime_memo

        # The memo is armed per request by the request_started signal; arm it
        # here the way a real render does.
        _display_regime_memo.active = True
        _display_regime_memo.value = None
        self.addCleanup(setattr, _display_regime_memo, "active", False)
        self.addCleanup(setattr, _display_regime_memo, "value", None)

        first = get_display_regime(calculation_date=date(2026, 11, 25))

        with patch("trading.services.market_regime._v8_display_regime") as replay:
            second = get_display_regime(calculation_date=date(2026, 11, 25))
            replay.assert_not_called()

        self.assertEqual(second, first)
