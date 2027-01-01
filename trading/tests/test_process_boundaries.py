"""#320: daemon-side health counters must be visible to the web process.

The autotrader daemon and the gunicorn worker are separate processes.  A
counter kept only in a module global is invisible to ``/healthz`` when the
daemon is the one that fails, so the counters are mirrored to a sidecar file.
These tests drive a real child interpreter to prove the boundary is crossed.
"""

import os
import subprocess
import sys
import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio
from trading.models import Stock, SystemSettings
from trading.services import process_counters, trade_sync_status
from trading.services.audit_logger import reset_audit_lock_degraded_count
from trading.services.cancel_status import reset_cancel_status
from trading.services.trade_sync_status import (
    get_trade_sync_status,
    record_failure,
    reset_trade_sync_status,
)
from trading.services.watchdog import check_system_health

# A daemon that has failed three settlements, three cancellations and taken a
# degraded audit lock.  Runs in its own interpreter, sharing only the counter
# directory with the test process.
DAEMON_FAILURES = """
import os
from pathlib import Path
from unittest.mock import patch

from trading.services.trade_sync_status import record_failure

for index in range(3):
    record_failure(f"broker settle 503 #{index}")

from trading.services.cancel_status import record_unconfirmed

for index in range(3):
    record_unconfirmed(f"alp-{index}")

import trading.services.audit_logger as audit_module
from trading.services.audit_logger import FileLock

lock_path = Path(os.environ["HEALTH_COUNTER_DIR"]) / "probe.lock"
with patch.object(FileLock, "_acquire", side_effect=OSError("busy")), patch.object(
    audit_module.time, "sleep", return_value=None
):
    with FileLock(lock_path):
        pass
"""


def _run_child(body: str) -> None:
    """Run ``body`` in a fresh interpreter sharing this process's counter dir."""

    env = dict(os.environ)
    env["DJANGO_SETTINGS_MODULE"] = "momentum_trader.settings"
    env[process_counters.COUNTER_DIR_ENV] = str(process_counters.counter_dir())
    env["PYTHONPATH"] = os.pathsep.join(
        [str(settings.BASE_DIR), env.get("PYTHONPATH", "")]
    )
    result = subprocess.run(
        [sys.executable, "-c", body],
        cwd=str(settings.BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"child interpreter failed ({result.returncode}):\n{result.stderr}"
        )


class ProcessBoundaryCounterTests(TestCase):
    def setUp(self):
        reset_trade_sync_status()
        reset_cancel_status()
        reset_audit_lock_degraded_count()
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.save()
        Portfolio.objects.create(
            name="Process Boundary Health",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def tearDown(self):
        reset_trade_sync_status()
        reset_cancel_status()
        reset_audit_lock_degraded_count()

    def _health(self):
        with (
            patch(
                "trading.services.watchdog.get_watchdog_status",
                return_value={"status": "HEALTHY", "active": True},
            ),
            patch(
                "trading.services.watchdog._v8_panel_health",
                return_value={
                    "expected_session": "2026-12-16",
                    "last_session": "2026-12-16",
                    "stale": False,
                },
            ),
        ):
            return check_system_health()

    def test_daemon_side_counters_degrade_web_health(self):
        _run_child(DAEMON_FAILURES)

        # The web process never recorded anything itself: every number below
        # came from the sidecar the daemon wrote.
        self.assertEqual(trade_sync_status._consecutive_failures, 0)

        health = self._health()

        self.assertEqual(health["trade_sync"]["consecutive_failures"], 3)
        self.assertFalse(health["trade_sync"]["healthy"])
        self.assertEqual(health["order_cancels"]["consecutive_unconfirmed"], 3)
        self.assertFalse(health["order_cancels"]["healthy"])
        self.assertEqual(health["audit_lock_degraded"], 1)
        # Default liveness stays 200 when DB is up (boot-safe); degraded is in body.
        self.assertEqual(health["status"], "degraded")
        self.assertEqual(health["http_status"], 200)

        strict = check_system_health(strict=True)
        self.assertEqual(strict["http_status"], 503)

    def test_daemon_success_clears_the_shared_counter(self):
        _run_child(DAEMON_FAILURES)
        self.assertEqual(get_trade_sync_status()["consecutive_failures"], 3)

        _run_child(
            "from trading.services.trade_sync_status import record_success\n"
            "from trading.services.cancel_status import record_confirmed\n"
            "from trading.services.audit_logger import reset_audit_lock_degraded_count\n"
            "record_success()\n"
            "record_confirmed()\n"
            "reset_audit_lock_degraded_count()\n"
        )

        self.assertEqual(get_trade_sync_status()["consecutive_failures"], 0)
        self.assertEqual(self._health()["status"], "healthy")

    def test_sidecar_lives_in_the_shared_runtime_dir(self):
        _run_child(DAEMON_FAILURES)

        path = process_counters.counter_path("trade_sync_failures")
        self.assertTrue(path.exists())
        self.assertEqual(path.parent, process_counters.counter_dir())


class CounterFallbackTests(SimpleTestCase):
    def test_missing_sidecar_falls_back_to_the_in_process_value(self):
        with tempfile.TemporaryDirectory(prefix="health-counters-") as tmp:
            with patch.dict(
                os.environ, {process_counters.COUNTER_DIR_ENV: tmp}
            ):
                reset_trade_sync_status()
                record_failure("first")
                record_failure("second")
                self.assertEqual(
                    get_trade_sync_status()["consecutive_failures"], 2
                )

                process_counters.counter_path("trade_sync_failures").unlink()

                self.assertEqual(
                    get_trade_sync_status()["consecutive_failures"], 2
                )
                reset_trade_sync_status()

    def test_unreadable_sidecar_does_not_break_the_health_probe(self):
        with tempfile.TemporaryDirectory(prefix="health-counters-") as tmp:
            with patch.dict(
                os.environ, {process_counters.COUNTER_DIR_ENV: tmp}
            ):
                reset_trade_sync_status()
                process_counters.counter_path("trade_sync_failures").write_text(
                    "{not json", encoding="utf-8"
                )

                self.assertEqual(
                    get_trade_sync_status()["consecutive_failures"], 0
                )
                reset_trade_sync_status()
