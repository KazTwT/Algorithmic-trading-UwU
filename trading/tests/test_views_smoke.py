from datetime import date
from decimal import Decimal

from django.test import TestCase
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
