"""#151/#198/#199: the public operator login is throttled, atomic, and audited."""

import threading

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import connection
from django.test import (
    Client,
    SimpleTestCase,
    TestCase,
    TransactionTestCase,
    override_settings,
)

from trading.auth_views import _reserve_attempt
from trading.models import AutomationLog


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


class LoginThrottleAtomicityTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_concurrent_reservations_count_every_attempt(self):
        workers = 8
        barrier = threading.Barrier(workers)
        results = []
        results_lock = threading.Lock()

        def worker():
            barrier.wait(timeout=10)
            attempt = _reserve_attempt("login_test:concurrent")
            with results_lock:
                results.append(attempt)

        threads = [threading.Thread(target=worker) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(sorted(results), list(range(1, workers + 1)))
        self.assertEqual(cache.get("login_test:concurrent"), workers)


@override_settings(
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]
)
class ConcurrentLoginThrottleTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="operator",
            password="correct-horse-battery",
        )

    def test_concurrent_wrong_passwords_are_all_counted(self):
        workers = 8
        barrier = threading.Barrier(workers)
        statuses = []
        statuses_lock = threading.Lock()

        def worker():
            client = Client()
            try:
                barrier.wait(timeout=10)
                response = client.post(
                    "/accounts/login/",
                    {"username": "operator", "password": "wrong"},
                )
                with statuses_lock:
                    statuses.append(response.status_code)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(statuses.count(200), 5)
        self.assertEqual(statuses.count(429), workers - 5)
        self.assertEqual(
            cache.get("login_fail:account:127.0.0.1:operator"), workers
        )


class LoginAuditTests(TestCase):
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

    def test_failed_login_audit_is_hashed_and_throttled(self):
        self._post("wrong-one")
        self._post("wrong-two")

        rows = AutomationLog.objects.filter(action="AUTH_SECURITY")
        self.assertEqual(rows.count(), 1)
        details = rows.get().details
        self.assertIn("login_failed", details)
        self.assertIn("hashed_address=", details)
        self.assertNotIn("127.0.0.1", details)

    def test_lockout_is_audited(self):
        for index in range(5):
            self.assertEqual(self._post(f"wrong-{index}").status_code, 200)
        self.assertEqual(self._post("wrong-final").status_code, 429)

        rows = AutomationLog.objects.filter(action="AUTH_SECURITY")
        lockouts = [row for row in rows if "login_lockout" in row.details]
        self.assertEqual(len(lockouts), 1)
        self.assertIn("account_attempts=6", lockouts[0].details)
