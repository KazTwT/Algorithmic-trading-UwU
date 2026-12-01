"""#151: the public operator login is throttled after repeated failures."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.user = get_user_model().objects.create_user(
            username="operator",
            password="correct-horse-battery",
        )

    def _post(self, password):
        return self.client.post(
            "/accounts/login/",
            {"username": "operator", "password": password},
        )

    def test_repeated_failures_lock_the_form(self):
        for index in range(5):
            response = self._post(f"wrong-{index}")
            self.assertEqual(response.status_code, 200)

        blocked = self._post("correct-horse-battery")

        self.assertEqual(blocked.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_successful_login_clears_the_counter(self):
        self.assertEqual(self._post("wrong").status_code, 200)

        success = self._post("correct-horse-battery")

        self.assertEqual(success.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)
