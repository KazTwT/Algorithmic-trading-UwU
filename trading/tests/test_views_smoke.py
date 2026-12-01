from datetime import date
from decimal import Decimal
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from trading.models import PriceData, Stock


class V10ViewSmokeTests(TestCase):
    def test_dashboard_returns_200(self):
        resp = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(resp.status_code, 200)

    def test_dashboard_trade_estimate_uses_v10_prices_not_a_legacy_table(self):
        stock, _ = Stock.objects.get_or_create(
            ticker="BIL", defaults={"name": "BIL", "sector": "ETF"}
        )
        PriceData.objects.create(
            stock=stock,
            date=date(2026, 11, 27),
            open_price=Decimal("91.60"),
            high=Decimal("91.70"),
            low=Decimal("91.50"),
            close=Decimal("91.67"),
            volume=1000,
        )
        body = self.client.get(reverse("trading:dashboard")).content.decode("utf-8")
        self.assertIn('"BIL": 91.67', body)
        # The old hardcoded equity table would estimate a BIL buy at $150.
        self.assertNotIn("'NVDA': 128.50", body)

    def test_dashboard_v10_prices_use_the_latest_close_resolver(self):
        qqq, _ = Stock.objects.get_or_create(
            ticker="QQQ", defaults={"name": "QQQ", "sector": "ETF"}
        )

        with patch(
            "trading.views.get_latest_close_prices",
            return_value={qqq.id: Decimal("200.00")},
        ) as resolver:
            response = self.client.get(reverse("trading:dashboard"))

        self.assertEqual(response.status_code, 200)
        v10_calls = [
            call for call in resolver.call_args_list if qqq.id in call.args[0]
        ]
        self.assertTrue(v10_calls)
        self.assertIn(b'"QQQ": 200.0', response.content)

    def test_settings_returns_200(self):
        resp = self.client.get(reverse("trading:settings"))
        self.assertEqual(resp.status_code, 200)

    def test_simulator_returns_200(self):
        resp = self.client.get(reverse("trading:simulator"))
        self.assertEqual(resp.status_code, 200)

    def test_how_it_works_returns_200(self):
        resp = self.client.get(reverse("trading:how_it_works"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("reentry_buffer = 0.0125", body)
        self.assertIn("SMA200 * 1.0125", body)
        self.assertIn("https://paper-api.alpaca.markets", body)
        self.assertIn("ready: False", body)

    def test_how_it_works_math_alias_returns_200(self):
        resp = self.client.get(reverse("trading:how_it_works_math"))
        self.assertEqual(resp.status_code, 200)

class DisplayRegimeFreshnessTests(TestCase):
    def test_stale_replay_is_labelled_and_disables_entries(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from trading.services.market_regime import get_display_regime

        decision = SimpleNamespace(
            regime="CALM",
            targets=[SimpleNamespace(ticker="TQQQ", weight=1.0)],
            qqq_close=650.0,
            qqq_sma_slow=680.0,
            qqq_vol20=0.2,
            as_of=date(2026, 11, 20),
        )
        with (
            patch(
                "trading.services.engine_v10.V10Engine.decision",
                return_value=(decision, ""),
            ),
            patch(
                "trading.services.market_calendar.expected_decision_session",
                return_value=date(2026, 11, 27),
            ),
        ):
            payload = get_display_regime()

        self.assertTrue(payload["data_stale"])
        self.assertFalse(payload["long_entry_allowed"])
        self.assertIn("Data stale", payload["description"])
        self.assertEqual(payload["expected_session"], "2026-11-27")
