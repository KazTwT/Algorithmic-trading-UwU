"""#166: operational hash-chain verification and cached health status."""

import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from trading.services.audit_logger import TradeAuditLogger
from trading.services.watchdog import check_system_health


class VerifyAuditTrailCommandTests(TestCase):
    def setUp(self):
        cache.clear()
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="audit-verify-")))
        self.path = directory / "audit.jsonl"
        logger = TradeAuditLogger(log_file=self.path)
        logger.log_event("ORDER_CREATED", trade=None, data={"trade_id": 1})
        logger.log_event("ORDER_FILLED", trade=None, data={"trade_id": 1})

    def tearDown(self):
        cache.clear()

    def _verify_default_path(self):
        with patch(
            "trading.management.commands.verify_audit_trail.settings."
            "TRADE_AUDIT_LOG_FILE",
            self.path,
        ):
            return call_command("verify_audit_trail", stdout=StringIO())

    def test_default_log_is_verified_and_cached(self):
        self._verify_default_path()

        status = cache.get("audit_chain_status")
        self.assertIsNotNone(status)
        self.assertTrue(status["valid"])
        self.assertTrue(status["initialized"])
        self.assertEqual(status["total_records"], 3)

    def test_default_status_is_visible_across_processes_via_disk(self):
        self._verify_default_path()
        cache.clear()

        with (
            patch(
                "trading.services.watchdog.settings.TRADE_AUDIT_LOG_FILE",
                self.path,
            ),
            patch(
                "trading.services.watchdog.get_watchdog_status",
                return_value={"status": "HEALTHY", "active": True},
            ),
        ):
            health = check_system_health()

        self.assertTrue(health["audit_chain"]["valid"])
        self.assertTrue(
            self.path.with_name("audit_chain_status.json").exists()
        )

    def test_custom_probe_does_not_write_a_health_status_sidecar(self):
        call_command(
            "verify_audit_trail",
            "--file",
            str(self.path),
            stdout=StringIO(),
        )

        self.assertFalse(
            self.path.with_name("audit_chain_status.json").exists()
        )

    def test_custom_file_probe_does_not_overwrite_the_health_cache(self):
        out = StringIO()

        call_command("verify_audit_trail", "--file", str(self.path), stdout=out)

        self.assertIn("[OK] audit_chain", out.getvalue())
        self.assertIn("Audit hash chain verified.", out.getvalue())
        self.assertIsNone(cache.get("audit_chain_status"))

    def test_missing_log_is_not_initialized_and_does_not_degrade_health(self):
        missing = self.path.with_name("does-not-exist.jsonl")
        out = StringIO()

        call_command(
            "verify_audit_trail",
            "--file",
            str(missing),
            stdout=out,
        )

        self.assertIn("[SKIP] audit_chain: not initialized", out.getvalue())
        self.assertIsNone(cache.get("audit_chain_status"))

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        self.assertEqual(health["status"], "healthy")
        self.assertIsNone(health["audit_chain"])

    def test_verification_is_read_only_for_a_torn_tail(self):
        self.path.write_bytes(
            self.path.read_bytes() + b'{"seq": 999, "broken": '
        )
        before = self.path.read_bytes()
        sidecar = self.path.with_name(self.path.name + ".corrupt")

        with self.assertRaises(CommandError):
            call_command(
                "verify_audit_trail",
                "--file",
                str(self.path),
                stdout=StringIO(),
            )

        # The operational verifier must never quarantine/truncate: that is the
        # logger constructor's repair behaviour, not a read-only audit.
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(sidecar.exists())
        self.assertIsNone(cache.get("audit_chain_status"))

    def test_tampered_chain_fails_and_cached_status_degrades_health(self):
        lines = self.path.read_text(encoding="utf-8").splitlines()
        last = json.loads(lines[-1])
        last["status"] = "TAMPERED"
        lines[-1] = json.dumps(last, sort_keys=True)
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with self.assertRaises(CommandError):
            call_command(
                "verify_audit_trail",
                "--file",
                str(self.path),
                stdout=StringIO(),
            )
        # A custom probe must not write the production health key.
        self.assertIsNone(cache.get("audit_chain_status"))

        cache.set(
            "audit_chain_status",
            {
                "valid": False,
                "initialized": True,
                "total_records": 3,
                "corrupted_records_count": 1,
                "head_seq": 2,
                "checked_at": "2026-12-01T00:00:00+00:00",
            },
            timeout=900,
        )
        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            health = check_system_health()

        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)
        self.assertFalse(health["audit_chain"]["valid"])
        self.assertNotIn("file", health["audit_chain"])
        self.assertNotIn("TAMPERED", str(health))

        with patch(
            "trading.services.watchdog.get_watchdog_status",
            return_value={"status": "HEALTHY", "active": True},
        ):
            strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)
