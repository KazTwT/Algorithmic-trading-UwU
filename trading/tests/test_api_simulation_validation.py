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


class SimulationBoundsTests(TestCase):
    """Out-of-range dates and malformed JSON are 400s, not 500s.

    A start date outside the stored QQQ history used to reach ``V10Simulator.run``
    and raise ``no sessions between ...``, which the generic ``except Exception``
    turned into a 500 with "Simulation failed. The details were written to the
    server log."  The operator got no hint of the usable range.
    """

    def setUp(self):
        stock = Stock.objects.create(ticker="QQQ", name="QQQ ETF", sector="ETF")
        for day in (date(2026, 1, 2), date(2026, 1, 5)):
            PriceData.objects.create(
                stock=stock,
                date=day,
                open_price=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100"),
                adjusted_close=Decimal("100"),
                volume=1000,
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=960,
            )

    def _post(self, payload):
        return self.client.post(reverse("trading:api_run_simulation"), payload)

    def test_start_date_before_stored_history_is_400(self):
        response = self._post({"start_date": "1990-01-01", "duration_days": "30"})

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("2026-01-02", body["error"])
        self.assertIn("2026-01-05", body["error"])

    def test_start_date_after_stored_history_is_400(self):
        response = self._post({"start_date": "2030-01-01", "duration_days": "30"})

        self.assertEqual(response.status_code, 400)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("2026-01-02", body["error"])
        self.assertIn("2026-01-05", body["error"])

    def test_malformed_json_body_is_400(self):
        response = self.client.post(
            reverse("trading:api_run_simulation"),
            data="{",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Invalid JSON body.")

    def test_json_body_that_is_not_an_object_is_400(self):
        response = self.client.post(
            reverse("trading:api_run_simulation"),
            data="[]",
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Invalid JSON body.")


class SimulatorDateInputBoundsTests(TestCase):
    """The date picker carries the stored range so the browser blocks bad dates."""

    def test_date_input_has_min_and_max_from_stored_history(self):
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        stock = Stock.objects.create(ticker="QQQ", name="QQQ ETF", sector="ETF")
        for day in (date(2026, 1, 2), date(2026, 1, 5)):
            PriceData.objects.create(
                stock=stock,
                date=day,
                open_price=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100"),
                adjusted_close=Decimal("100"),
                volume=1000,
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=960,
            )

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn('min="2026-01-02"', html)
        self.assertIn('max="2026-01-05"', html)
