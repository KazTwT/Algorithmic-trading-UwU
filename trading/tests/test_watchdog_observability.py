"""Watchdog observability: a live daemon must not look healthy when it is not.

Three holes this pins:

* ``pulse_heartbeat`` reset ``consecutive_errors`` to 0 on every call, so the
  ERROR status raised after five consecutive cycle failures was erased by the
  next iteration's pulse.
* ``write_heartbeat_file`` swallowed write failures at DEBUG, so a daemon that
  could not persist its heartbeat believed it was healthy while the web
  process (which reads the file) reported OFFLINE.
* ``Command._lock_is_stale`` parsed the float ``last_pulse_timestamp`` with
  ``parse_datetime``, which raises TypeError, so the ``except`` returned False
  and a stale singleton lock was never reclaimed.
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from trading.management.commands.run_autotrader import Command
from trading.services import watchdog
from trading.services.watchdog import (
    get_watchdog_status,
    heartbeat_write_failures,
    public_watchdog_status,
    pulse_heartbeat,
    pulse_if_active,
    record_watchdog_error,
    reset_watchdog_state,
    write_heartbeat_file,
)


class ErrorStreakSurvivesPulseTests(SimpleTestCase):
    def setUp(self):
        reset_watchdog_state()

    def tearDown(self):
        reset_watchdog_state()

    def test_five_errors_stay_error_across_the_next_pulse(self):
        for index in range(5):
            record_watchdog_error(error="broker down", loop_count=index)

        self.assertEqual(get_watchdog_status()["status"], "ERROR")

        # The next iteration pulses HEALTHY with the accumulated streak.
        pulse_heartbeat(
            source="run_autotrader",
            mode="rapid_fire",
            loop_count=6,
            stage="cycle_start",
            status="HEALTHY",
            consecutive_errors=5,
        )

        status = get_watchdog_status()
        self.assertEqual(status["status"], "ERROR")
        self.assertEqual(status["consecutive_errors"], 5)
        self.assertFalse(status["active"])

    def test_a_pulse_without_a_streak_keeps_the_current_one(self):
        record_watchdog_error(error="broker down")
        record_watchdog_error(error="broker down")

        # Mid-iteration pulses (evaluating_stops, macro_cycle, sleep) do not
        # pass consecutive_errors; they must not clear the streak.
        pulse_heartbeat(stage="evaluating_stops", status="HEALTHY")

        status = get_watchdog_status()
        self.assertEqual(status["status"], "DEGRADED")
        self.assertEqual(status["consecutive_errors"], 2)

    def test_a_clean_cycle_clears_the_streak(self):
        for _ in range(5):
            record_watchdog_error(error="broker down")

        pulse_heartbeat(stage="sleeping", status="HEALTHY", consecutive_errors=0)

        status = get_watchdog_status()
        self.assertEqual(status["status"], "HEALTHY")
        self.assertEqual(status["consecutive_errors"], 0)

    def test_public_payload_exposes_the_error_streak(self):
        for _ in range(5):
            record_watchdog_error(error="broker down")

        payload = public_watchdog_status(get_watchdog_status())

        self.assertEqual(payload["status"], "ERROR")
        self.assertEqual(payload["consecutive_errors"], 5)
        self.assertNotIn("last_error", payload)


class HeartbeatWriteFailureTests(SimpleTestCase):
    def setUp(self):
        reset_watchdog_state()

    def tearDown(self):
        reset_watchdog_state()

    def _blocked_heartbeat_path(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        blocker = Path(tmp.name) / "not_a_dir"
        blocker.write_text("x", encoding="utf-8")
        return blocker / ".autotrader_heartbeat.json"

    def test_write_failure_is_logged_at_warning_and_counted(self):
        blocked = self._blocked_heartbeat_path()
        with patch.object(watchdog, "HEARTBEAT_FILE", blocked):
            with self.assertLogs("trading.services.watchdog", level="WARNING") as logs:
                persisted = write_heartbeat_file({"source": "run_autotrader"})

        self.assertFalse(persisted)
        self.assertEqual(heartbeat_write_failures(), 1)
        self.assertIn("Heartbeat file write failed", "\n".join(logs.output))

    def test_pulse_reports_that_the_heartbeat_was_not_persisted(self):
        blocked = self._blocked_heartbeat_path()
        with patch.object(watchdog, "HEARTBEAT_FILE", blocked):
            with self.assertLogs("trading.services.watchdog", level="WARNING"):
                state = pulse_heartbeat(source="run_autotrader", stage="executing")

        self.assertFalse(state["heartbeat_persisted"])
        self.assertEqual(heartbeat_write_failures(), 1)

    def test_successful_pulse_reports_persisted(self):
        state = pulse_heartbeat(source="run_autotrader", stage="executing")

        self.assertTrue(state["heartbeat_persisted"])
        self.assertEqual(heartbeat_write_failures(), 0)


class ProgressPulseTests(SimpleTestCase):
    """A long but healthy V8 plan must not look like a hung worker.

    A cold panel load plus replay on the 0.1-CPU Render container runs past
    the 90s hang threshold, so the watchdog logged a false "thread frozen"
    alert on every rebalance.  The engine now refreshes the heartbeat while it
    works -- but only in a process that is already pulsing, so a backtest can
    never invent a heartbeat file.
    """

    def setUp(self):
        reset_watchdog_state()

    def tearDown(self):
        reset_watchdog_state()

    def test_no_pulse_ever_means_no_heartbeat_is_invented(self):
        self.assertFalse(pulse_if_active("v8_panel_load"))

        status = get_watchdog_status()
        self.assertIsNone(status["last_pulse_timestamp"])
        self.assertEqual(status["status"], "OFFLINE")
        self.assertFalse(watchdog.HEARTBEAT_FILE.exists())

    def test_a_live_daemon_gets_its_heartbeat_refreshed(self):
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="macro_cycle")
        before = watchdog._GLOBAL_STATE.last_pulse_timestamp

        self.assertTrue(pulse_if_active("v8_panel_load"))

        status = get_watchdog_status()
        self.assertGreaterEqual(status["last_pulse_timestamp"], before)
        self.assertEqual(status["stage"], "v8_panel_load")
        self.assertTrue(status["active"])

    def test_the_progress_pulse_keeps_an_error_streak(self):
        pulse_heartbeat(source="run_autotrader", mode="rapid_fire", stage="cycle_start")
        record_watchdog_error(error="broker down")
        record_watchdog_error(error="broker down")

        pulse_if_active("v8_panel_load")

        status = get_watchdog_status()
        self.assertEqual(status["consecutive_errors"], 2)
        self.assertEqual(status["status"], "DEGRADED")


class StaleLockReclaimTests(SimpleTestCase):
    def setUp(self):
        reset_watchdog_state()

    def tearDown(self):
        reset_watchdog_state()

    def _write_pulse(self, age_seconds: float) -> None:
        write_heartbeat_file(
            {
                "source": "run_autotrader",
                "status": "HEALTHY",
                "active": True,
                "pid": 999999,
                "mode": "rapid_fire",
                "loop_count": 5,
                "stage": "sleeping",
                "consecutive_errors": 0,
                "last_pulse_timestamp": time.time() - age_seconds,
                "age_seconds": age_seconds,
                "details": {},
            }
        )

    def test_old_heartbeat_makes_the_lock_stale(self):
        self._write_pulse(7200.0)

        self.assertTrue(Command._lock_is_stale())

    def test_fresh_heartbeat_keeps_the_lock(self):
        self._write_pulse(5.0)

        self.assertFalse(Command._lock_is_stale())

    def test_no_heartbeat_at_all_is_not_stale(self):
        # A daemon that just took the lock has not pulsed yet.
        self.assertFalse(Command._lock_is_stale())
