"""#207: the global context processor must not compute the retired SPY regime."""

from types import SimpleNamespace
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio
from trading.context_processors import market_status
from trading.tests.support import AuthenticatedTestCase


class ContextProcessorRegimeTests(TestCase):
    def test_global_context_does_not_compute_the_retired_macro_regime(self):
        request = SimpleNamespace()

        with patch(
            "trading.services.market_regime.get_market_regime_service"
        ) as regime_service:
            context = market_status(request)

        regime_service.assert_not_called()
        # Each regime page supplies its own V10 payload; a global fallback would
        # render the retired SPY score on pages that never use it.
        self.assertNotIn("market_regime", context)
        self.assertNotIn("market_regime_data", context)
        # The rest of the shared context is still present.
        self.assertIn("system_settings", context)
        self.assertIn("sidebar_portfolios", context)
        self.assertIn("active_counts", context)


class RegimePageContextTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.portfolio = Portfolio.objects.create(
            name="Regime Context Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_regime_pages_still_supply_their_own_v10_payload(self):
        # The v12 pages carry the payload as ``regime``; the pre-v12 pages under
        # /legacy/ carry it as ``market_regime_data``.  No QQQ history is
        # seeded, so every page must show the honest V10 pending state, not the
        # removed legacy BULL fallback.
        for path in ("/", "/signals/", "/settings/"):
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                payload = response.context["regime"]
                self.assertEqual(payload["label"], "Data pending")
                self.assertEqual(payload["status"], "DATA_PENDING")

        for path in ("/legacy/", "/legacy/signals/", "/legacy/settings/"):
            with self.subTest(path=path):
                response = self.client.get(path)

                self.assertEqual(response.status_code, 200)
                payload = response.context["market_regime_data"]
                self.assertEqual(payload["label"], "Data pending")
                self.assertEqual(payload["status"], "DATA_PENDING")

        signals = self.client.get("/legacy/signals/")
        self.assertIn("market_regime", signals.context)
        self.assertEqual(signals.context["market_regime"], "Data pending")
