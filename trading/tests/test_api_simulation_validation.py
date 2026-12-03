"""#163: the simulation API must reject malformed input with HTTP 400."""

from django.urls import reverse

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
