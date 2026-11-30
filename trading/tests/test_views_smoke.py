from django.test import TestCase
from django.urls import reverse


class V10ViewSmokeTests(TestCase):
    def test_dashboard_returns_200(self):
        resp = self.client.get(reverse("trading:dashboard"))
        self.assertEqual(resp.status_code, 200)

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
