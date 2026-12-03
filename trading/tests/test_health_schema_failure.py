"""#249: a connected database with an unreadable schema is not healthy.

``SELECT 1`` can succeed against an un-migrated or corrupt database while every
ORM read fails.  The probe must not answer 200/healthy when it cannot read the
settings/portfolio state that drives trading.
"""

import json
from unittest.mock import patch

from django.db.utils import OperationalError
from django.test import TestCase

from trading.models import SystemSettings
from trading.services.watchdog import check_system_health


class HealthSchemaFailureTests(TestCase):
    def test_unreadable_settings_degrades_the_probe(self):
        driver_error = OperationalError("no such table: trading_systemsettings")
        with patch.object(
            SystemSettings, "get_settings", side_effect=driver_error
        ):
            health = check_system_health()

        # The raw connectivity check still succeeds, so this is exactly the
        # case the old code reported as 200/healthy.
        self.assertTrue(health["database"]["connected"])
        self.assertFalse(health["database"]["schema_ok"])
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 503)
        self.assertNotIn("no such table", json.dumps(health))

    def test_health_endpoint_returns_503_when_settings_table_is_missing(self):
        with patch.object(
            SystemSettings,
            "get_settings",
            side_effect=OperationalError("no such table: trading_systemsettings"),
        ):
            response = self.client.get("/health/")

        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["database"]["schema_ok"])

    def test_healthy_database_reports_schema_ok(self):
        health = check_system_health()

        self.assertTrue(health["database"]["connected"])
        self.assertTrue(health["database"]["schema_ok"])
