"""UI-C9: anonymous probes get liveness only; operator telemetry needs login.

Before this, ``/api/watchdog/status/`` answered 200 anonymously with watcher
internals (loop_count, stage, mode, last_pulse_timestamp) and ``/health/``
returned the full diagnostics payload — database vendor and latency, broker
sync ages, V10/V8 data readiness, audit-chain state and the position count.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db.utils import OperationalError
from django.test import Client, TestCase
from django.urls import reverse

from trading.models import SystemSettings
from trading.services.watchdog import public_health_payload

PUBLIC_KEYS = {"status", "timestamp", "database"}
PUBLIC_DB_KEYS = {"connected", "schema_ok"}


class AnonymousHealthProbeTests(TestCase):
    def setUp(self):
        self.anonymous = Client()

    def test_every_health_alias_returns_the_minimal_payload(self):
        for path in ("/health/", "/healthz/", "/api/health/"):
            with self.subTest(path=path):
                response = self.anonymous.get(path)
                self.assertIn(response.status_code, (200, 503))
                payload = response.json()
                self.assertEqual(set(payload), PUBLIC_KEYS)
                self.assertEqual(set(payload["database"]), PUBLIC_DB_KEYS)
                self.assertIsInstance(payload["database"]["connected"], bool)
                self.assertIsInstance(payload["database"]["schema_ok"], bool)

    def test_anonymous_payload_never_names_operator_detail(self):
        response = self.anonymous.get("/health/")
        serialized = response.content.decode("utf-8")
        for leaked in (
            "vendor",
            "latency_ms",
            "persistent",
            "autotrader",
            "broker_sync",
            "trade_sync",
            "order_cancels",
            "v10_data",
            "v10_history",
            "v8_panel",
            "audit_chain",
            "audit_lock_degraded",
            "portfolio",
            "positions_count",
        ):
            self.assertNotIn(leaked, serialized)

    def test_degraded_probe_still_returns_503_with_the_minimal_payload(self):
        # Schema/DB unreadable is a hard failure (not boot-safe) so it still returns 503.
        with patch.object(
            SystemSettings,
            "get_settings",
            side_effect=OperationalError("no such table: trading_systemsettings"),
        ):
            response = self.anonymous.get("/health/")
        self.assertEqual(response.status_code, 503)
        payload = response.json()
        self.assertEqual(set(payload), PUBLIC_KEYS)
        self.assertEqual(payload["status"], "degraded")
        self.assertFalse(payload["database"]["schema_ok"])


class OperatorHealthProbeTests(TestCase):
    def setUp(self):
        self.operator = get_user_model().objects.create_user(
            username="c9-operator", password=None
        )
        self.client = Client()
        self.client.force_login(self.operator)

    def test_authenticated_operator_gets_the_full_payload(self):
        response = self.client.get("/health/")
        self.assertIn(response.status_code, (200, 503))
        payload = response.json()
        self.assertIn("autotrader", payload)
        self.assertIn("portfolio", payload)
        self.assertIn("broker_sync", payload)
        self.assertIn("v8_panel", payload)
        self.assertIn("audit_chain", payload)
        self.assertIn("vendor", payload["database"])
        self.assertIn("latency_ms", payload["database"])


class WatchdogStatusAccessTests(TestCase):
    def setUp(self):
        self.anonymous = Client()
        self.operator = get_user_model().objects.create_user(
            username="c9-watchdog", password=None
        )

    def test_anonymous_watchdog_status_redirects_to_login(self):
        response = self.anonymous.get(reverse("trading:api_watchdog_status"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response["Location"])
        self.assertNotIn("watchdog", response.content.decode("utf-8"))

    def test_authenticated_operator_gets_watchdog_telemetry(self):
        client = Client()
        client.force_login(self.operator)
        response = client.get(reverse("trading:api_watchdog_status"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIn("watchdog", data)


class PublicHealthPayloadTests(TestCase):
    def test_none_and_empty_are_empty(self):
        self.assertEqual(public_health_payload(None), {})
        self.assertEqual(public_health_payload({}), {})

    def test_trims_to_liveness_fields(self):
        full = {
            "status": "degraded",
            "timestamp": "2026-12-23T00:00:00+00:00",
            "database": {
                "connected": True,
                "schema_ok": False,
                "vendor": "postgresql",
                "latency_ms": 57.2,
                "error": "OperationalError",
                "persistent": True,
            },
            "autotrader": {"status": "DEAD", "loop_count": 12},
            "broker_sync": {"fresh": False},
            "portfolio": {"positions_count": 4},
        }
        trimmed = public_health_payload(full)
        self.assertEqual(
            trimmed,
            {
                "status": "degraded",
                "timestamp": "2026-12-23T00:00:00+00:00",
                "database": {"connected": True, "schema_ok": False},
            },
        )
