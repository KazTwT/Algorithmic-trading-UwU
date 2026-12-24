"""The liveness probe must never touch the database.

Render's health check and the in-process keep-alive pinger both hit /api/ping/.
If that endpoint ran a query, a database outage would make the container look
dead and Render would restart it in a loop -- and on a scale-to-zero Postgres it
would also keep the instance awake around the clock, burning the monthly compute
allowance. /api/health/ stays DB-aware on purpose; /api/ping/ must not be.
"""

from unittest import mock

from django.test import TestCase
from django.urls import reverse


class PingEndpointTests(TestCase):
    def test_ping_returns_ok(self):
        response = self.client.get(reverse("trading:api_ping"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_ping_does_not_open_a_database_connection(self):
        with mock.patch(
            "django.db.backends.base.base.BaseDatabaseWrapper.cursor",
            side_effect=AssertionError("liveness probe touched the database"),
        ):
            response = self.client.get(reverse("trading:api_ping"))

        self.assertEqual(response.status_code, 200)

    def test_ping_is_reachable_without_authentication(self):
        response = self.client.get("/api/ping/")

        self.assertEqual(response.status_code, 200)
