"""#233/#237: read-only diagnostics for the calendar and V10 readiness."""

import json
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase


class SystemHealthCommandTests(TestCase):
    """#251: shell health probe mirrors /health/ and fails non-zero when degraded."""

    def test_healthy_payload_is_printed_as_json_and_exits_zero(self):
        payload = {
            "status": "healthy",
            "http_status": 200,
            "database": {"connected": True},
        }
        out = StringIO()
        with patch(
            "trading.services.watchdog.check_system_health",
            return_value=dict(payload),
        ):
            call_command("system_health", stdout=out)

        report = json.loads(out.getvalue())
        self.assertEqual(report["status"], "healthy")
        # Transport-only detail belongs to the HTTP probe, not the JSON body.
        self.assertNotIn("http_status", report)
        self.assertEqual(report["database"], {"connected": True})

    def test_degraded_payload_exits_non_zero(self):
        payload = {
            "status": "degraded",
            "http_status": 503,
            "database": {"connected": True},
        }
        out = StringIO()
        with patch(
            "trading.services.watchdog.check_system_health",
            return_value=dict(payload),
        ):
            with self.assertRaises(SystemExit) as raised:
                call_command("system_health", stdout=out)

        self.assertEqual(raised.exception.code, 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report["status"], "degraded")


class DiagnosticCommandTests(TestCase):
    def test_market_calendar_reports_dec31_2021_as_a_trading_day(self):
        out = StringIO()
        call_command("market_calendar", "--date", "2021-12-31", stdout=out)
        text = out.getvalue()
        self.assertIn("Trading day: yes", text)
        self.assertIn("Regular session: 09:30 ET - 16:00 ET", text)
        self.assertIn("Next trading session: 2022-01-03", text)

    def test_market_calendar_rejects_a_malformed_date(self):
        with self.assertRaises(CommandError):
            call_command("market_calendar", "--date", "not-a-date", stdout=StringIO())

    def test_v10_readiness_reports_expected_session_window_and_tickers(self):
        out = StringIO()
        call_command("v10_readiness", "--json", stdout=out)
        report = json.loads(out.getvalue())

        self.assertIn("expected_decision_session", report)
        self.assertIn("start", report["fetch_window"])
        self.assertIn("end", report["fetch_window"])
        self.assertEqual(
            set(report["tickers"]), {"QQQ", "TQQQ", "QLD", "BIL"}
        )
