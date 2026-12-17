"""#163: the simulation API must reject malformed input with HTTP 400."""

from datetime import date
from decimal import Decimal

from django.urls import reverse

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase


class SimulationValidationTests(TestCase):
    def _post(self, payload):
        return self.client.post(
            reverse("trading:api_run_simulation"),
            payload,
        )

    def test_missing_start_date_is_400(self):
        response = self._post({})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])
        self.assertIn("Start date", response.json()["error"])

    def test_invalid_start_date_is_400(self):
        response = self._post({"start_date": "not-a-date"})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])

    def test_non_positive_duration_is_400(self):
        response = self._post(
            {"start_date": "2026-01-01", "duration_days": "-5"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("duration_days", response.json()["error"])

    def test_non_positive_initial_capital_is_400(self):
        response = self._post(
            {
                "start_date": "2026-01-01",
                "duration_days": "30",
                "initial_capital": "-100",
            }
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("initial_capital", response.json()["error"])

    def test_no_stored_bars_says_load_price_data(self):
        response = self._post({"start_date": "2026-01-01", "duration_days": "30"})

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["success"])
        self.assertIn("No QQQ price history stored", response.json()["error"])

    def test_stored_but_unusable_bars_name_the_real_problem(self):
        """A NULL adjusted close makes every bar unusable; the error must say so.

        The old message told the operator to load price data, which sent them
        looking for rows that were already there.
        """
        stock = Stock.objects.create(ticker="QQQ", name="QQQ ETF", sector="ETF")
        PriceData.objects.create(
            stock=stock,
            date=date(2026, 1, 2),
            open_price=Decimal("100"),
            high=Decimal("101"),
            low=Decimal("99"),
            close=Decimal("100"),
            adjusted_close=None,
            volume=1000,
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=960,
        )

        response = self._post({"start_date": "2026-01-01", "duration_days": "30"})

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("1 QQQ bars are stored but none is usable", body["error"])
        self.assertNotIn("load price data", body["error"])
