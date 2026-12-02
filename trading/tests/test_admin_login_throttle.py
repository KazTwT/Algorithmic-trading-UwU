"""#244: the admin login must honour the operator login throttle."""

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase


class AdminLoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        get_user_model().objects.create_superuser(
            username="admin-operator", password="correct-horse-battery"
        )

    def tearDown(self):
        cache.clear()

    def _post(self, password):
        return self.client.post(
            "/admin/login/",
            {"username": "admin-operator", "password": password},
        )

    def test_repeated_wrong_passwords_are_locked_out(self):
        for _ in range(5):
            response = self._post("wrong-password")
            self.assertEqual(response.status_code, 200)

        blocked = self._post("wrong-password")
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Too many failed sign-in attempts", blocked.content.decode())

        # Even the correct password is refused while the lockout is active.
        self.assertEqual(self._post("correct-horse-battery").status_code, 429)

    def test_successful_admin_login_resets_the_counter(self):
        response = self._post("correct-horse-battery")
        self.assertEqual(response.status_code, 302)
        self.client.logout()

        # The counter was cleared; five more failures are allowed before the
        # sixth request locks the address/account again.
        for _ in range(5):
            self.assertEqual(self._post("wrong-password").status_code, 200)
        self.assertEqual(self._post("wrong-password").status_code, 429)
