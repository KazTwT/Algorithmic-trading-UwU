import json
import os
import time
import threading
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, Client
from django.urls import reverse
from django.utils import timezone

from trading.models import Stock, SystemSettings, AutomationLog
from portfolio.models import Portfolio
from trading.services.watchdog import (
    pulse_heartbeat,
    record_watchdog_error,
    record_watchdog_stop,
    get_watchdog_status,
    write_heartbeat_file,
    read_heartbeat_file,
    check_system_health,
    TradingWatchdogThread,
    HEARTBEAT_FILE,
    reset_watchdog_state,
)
from trading.services.autotrader import AutoTraderService


class AutoTradeSupervisorTests(TransactionTestCase):
    """The web process must keep the autotrader loop alive without a standalone daemon."""

    def setUp(self):
        from trading import middleware
        middleware._supervisor_started = False

    def tearDown(self):
        from trading import middleware
        middleware._supervisor_started = False

    def test_supervisor_thread_starts_only_once(self):
        from trading import middleware

        with patch("trading.middleware.threading.Thread") as thread_cls:
            self.assertTrue(middleware._start_autotrader_supervisor())
            self.assertTrue(middleware._start_autotrader_supervisor())

        self.assertEqual(thread_cls.call_count, 1)
        self.assertEqual(thread_cls.return_value.start.call_count, 1)

    def test_supervisor_runs_rapid_fire_under_the_os_lock(self):
        """The supervisor must hold the single-instance lock while it runs the loop."""
        from trading import middleware

        calls = []

        class FakeLock:
            def acquire(self):
                calls.append("acquire")
                return True

            def release(self):
                calls.append("release")

        class FakeService:
            def run_rapid_fire(self, **kwargs):
                calls.append(("run", kwargs))
                raise SystemExit(0)

        with patch("trading.middleware.threading.Thread") as thread_cls, \
             patch("trading.management.commands.run_autotrader.SingleInstanceLock", FakeLock), \
             patch("trading.services.market_regime.ensure_benchmark_history", return_value=0), \
             patch("trading.services.autotrader.AutoTraderService", FakeService):
            self.assertTrue(middleware._start_autotrader_supervisor())
            target = thread_cls.call_args.kwargs["target"]
            with self.assertRaises(SystemExit):
                target()

        self.assertEqual(calls[0], "acquire")
        self.assertEqual(calls[1][0], "run")
        self.assertEqual(calls[2], "release")
        self.assertIn("poll_interval", calls[1][1])


class WatchdogAndHealthcheckTestCase(TransactionTestCase):
    def setUp(self):
        reset_watchdog_state()
        self.client = Client()
        # UI-C9: the full health payload and /api/watchdog/status/ are operator
        # views; anonymous probes get the liveness-only payload.
        operator = get_user_model().objects.create_user(
            username="watchdog-operator", password=None
        )
        self.client.force_login(operator)
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.save()

        self.portfolio, _ = Portfolio.objects.get_or_create(
            name="Watchdog Test Portfolio",
            defaults={
                "initial_cash": Decimal("10000.00"),
                "current_cash": Decimal("10000.00"),
                "total_value": Decimal("10000.00"),
                "is_active": True,
            },
        )
        self.stock, _ = Stock.objects.get_or_create(
            ticker="NVDA",
            defaults={"name": "NVIDIA Corp", "is_active": True},
        )

        # #322: the health probe now degrades on a missing V10.1 decision
        # history.  These tests are about the watchdog/health contract, not
        # history readiness, so pretend the four-fund history is fresh.
        v10_patch = patch(
            "trading.services.watchdog._v10_history_health",
            return_value={
                "expected_session": "2026-12-16",
                "stale": False,
                "stale_tickers": [],
                "tickers": {},
            },
        )
        v10_patch.start()
        self.addCleanup(v10_patch.stop)

    def tearDown(self):
        from django.core.cache import cache
        from trading.services.watchdog import stop_watchdog
        stop_watchdog(timeout=2.0)
        reset_watchdog_state()
        cache.delete("system_settings_singleton")




    def test_pulse_heartbeat_atomic_write_and_read(self):
        """Verifies that pulse_heartbeat writes atomic JSON and is read correctly."""
        state = pulse_heartbeat(
            source="test_daemon",
            mode="rapid_fire",
            loop_count=42,
            stage="testing_stage",
            status="HEALTHY",
            details={"test_metric": 99.5},
            consecutive_errors=0,
        )

        self.assertEqual(state["source"], "test_daemon")
        self.assertEqual(state["loop_count"], 42)
        self.assertEqual(state["stage"], "testing_stage")
        self.assertTrue(state["active"])

        # Verify on-disk file
        file_data = read_heartbeat_file()
        self.assertIsNotNone(file_data)
        self.assertEqual(file_data["source"], "test_daemon")
        self.assertEqual(file_data["loop_count"], 42)
        self.assertEqual(file_data["details"]["test_metric"], 99.5)

        # Verify get_watchdog_status
        status = get_watchdog_status(stale_threshold_seconds=60.0)
        self.assertTrue(status["active"])
        self.assertEqual(status["status"], "HEALTHY")
        self.assertLess(status["age_seconds"], 5.0)

    def test_watchdog_stale_and_dead_detection(self):
        """Verifies stale and dead states when heartbeat exceeds thresholds."""
        past_time = time.time() - 100.0  # 100 seconds ago (>60s threshold)
        mock_state = {
            "source": "run_autotrader",
            "mode": "rapid_fire",
            "loop_count": 5,
            "status": "HEALTHY",
            "last_pulse_timestamp": past_time,
            "last_stage": "running",
            "details": {},
        }
        write_heartbeat_file(mock_state)

        # Check with 60s threshold: age 100s is between 60s and 150s -> STALLED
        status = get_watchdog_status(stale_threshold_seconds=60.0)
        self.assertFalse(status["active"])
        self.assertEqual(status["status"], "STALLED")
        self.assertGreaterEqual(status["age_seconds"], 99.0)

        # Injected past time 300s ago -> DEAD
        mock_state["last_pulse_timestamp"] = time.time() - 300.0
        write_heartbeat_file(mock_state)

        status_dead = get_watchdog_status(stale_threshold_seconds=60.0)
        self.assertFalse(status_dead["active"])
        self.assertEqual(status_dead["status"], "DEAD")

    def test_record_error_and_recovery(self):
        """Verifies error recording, degraded status, and recovery upon clean pulse."""
        record_watchdog_error("Simulated broker disconnect", loop_count=12)
        status = get_watchdog_status()
        self.assertEqual(status["status"], "DEGRADED")
        self.assertEqual(status["last_error"], "Simulated broker disconnect")
        self.assertGreaterEqual(status["consecutive_errors"], 1)

        # Pulse clean heartbeat
        pulse_heartbeat(
            source="run_autotrader",
            mode="rapid_fire",
            loop_count=13,
            status="HEALTHY",
            consecutive_errors=0,
        )
        recovered_status = get_watchdog_status()
        self.assertEqual(recovered_status["status"], "HEALTHY")
        self.assertEqual(recovered_status["consecutive_errors"], 0)

    def test_record_stop(self):
        """Verifies that record_watchdog_stop sets active to False and status to STOPPED."""
        record_watchdog_stop(reason="graceful_exit")
        status = get_watchdog_status()
        self.assertFalse(status["active"])
        self.assertEqual(status["status"], "STOPPED")

    def test_never_pulsed_daemon_is_not_reported_healthy(self):
        """#204: a daemon that never pulsed must not look freshly alive."""
        status = get_watchdog_status(stale_threshold_seconds=60.0)

        self.assertFalse(status["active"])
        self.assertEqual(status["status"], "OFFLINE")
        self.assertIsNone(status["age_seconds"])
        self.assertIsNone(status["last_pulse_timestamp"])

        response = self.client.get("/health/")

        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["autotrader"]["active"])
        self.assertEqual(body["autotrader"]["status"], "OFFLINE")

    def test_sustained_hang_alerts_once_per_episode(self):
        """#205: one CRITICAL/AutomationLog alert per hang, not one per sample."""
        from trading.services.watchdog import _GLOBAL_STATE

        recovery_ages = []
        watchdog = TradingWatchdogThread(
            hang_threshold_seconds=0.1,
            check_interval_seconds=999.0,
            recovery_callback=lambda **kwargs: recovery_ages.append(
                kwargs["silence_duration"]
            ),
        )
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE.last_pulse_timestamp = time.time() - 5.0

        self.assertTrue(watchdog._evaluate_hang(time.time()))
        self.assertTrue(watchdog._evaluate_hang(time.time() + 0.2))
        self.assertTrue(watchdog._evaluate_hang(time.time() + 0.4))

        # Recovery keeps running every sample, but the operator alert does not.
        self.assertEqual(len(recovery_ages), 3)
        self.assertEqual(
            AutomationLog.objects.filter(
                action="ERROR", status="ERROR"
            ).count(),
            1,
        )

        # A fresh pulse re-arms the alert for the next episode.
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE.last_pulse_timestamp = time.time()
        self.assertFalse(watchdog._evaluate_hang(time.time()))
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE.last_pulse_timestamp = time.time() - 5.0
        self.assertTrue(watchdog._evaluate_hang(time.time()))

        self.assertEqual(
            AutomationLog.objects.filter(
                action="ERROR", status="ERROR"
            ).count(),
            2,
        )

    def test_health_check_endpoint(self):
        """Verifies /health/ and /healthz/ endpoints return valid JSON and HTTP 200."""
        pulse_heartbeat(source="test", status="HEALTHY")

        for endpoint in ["/health/", "/healthz/", "/api/health/"]:
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertIn("status", data)
            self.assertTrue(data["database"]["connected"])
            self.assertEqual(data["database"]["vendor"], "sqlite")
            self.assertIn("latency_ms", data["database"])
            self.assertIn("autotrader", data)
            self.assertIn("portfolio", data)

    def test_health_check_strict_mode(self):
        """Verifies strict mode returns 503 if autotrader is DEAD while auto-trading is enabled."""
        # Inject dead heartbeat
        mock_state = {
            "source": "run_autotrader",
            "status": "HEALTHY",
            "last_pulse_timestamp": time.time() - 300.0,
            "details": {},
        }
        write_heartbeat_file(mock_state)

        # A dead autotrader with auto-trading enabled must fail a default
        # status-code-only probe, not only ?strict=true.
        res_lenient = self.client.get("/health/")
        self.assertEqual(res_lenient.status_code, 503)
        self.assertEqual(res_lenient.json()["status"], "degraded")

        res_strict = self.client.get("/health/?strict=true")
        self.assertEqual(res_strict.status_code, 503)
        self.assertEqual(res_strict.json()["status"], "degraded")

    def test_api_watchdog_status_endpoint(self):
        """Verifies /api/watchdog/status/ telemetry view."""
        pulse_heartbeat(source="unit_test", mode="rapid_fire", loop_count=77)
        response = self.client.get("/api/watchdog/status/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["watchdog"]["loop_count"], 77)

    def test_watchdog_thread_hang_detection(self):
        """Verifies that TradingWatchdogThread triggers alert and recovery callback on thread silence."""
        recovery_called = threading.Event()
        captured_args = {}

        def mock_recovery(**kwargs):
            captured_args.update(kwargs)
            recovery_called.set()

        watchdog = TradingWatchdogThread(
            hang_threshold_seconds=0.15,
            check_interval_seconds=0.05,
            recovery_callback=mock_recovery,
        )


        # Simulate stale timestamp
        from trading.services.watchdog import _GLOBAL_STATE
        with _GLOBAL_STATE.lock:
            _GLOBAL_STATE.last_pulse_timestamp = time.time() - 5.0

        watchdog.start()
        try:
            triggered = recovery_called.wait(timeout=2.0)
            self.assertTrue(triggered, "Watchdog should have triggered recovery callback on hang")
            self.assertIn("silence_duration", captured_args)
            self.assertGreater(captured_args["silence_duration"], 0.15)
            self.assertIn("stack_trace", captured_args)

            # Check that an AutomationLog ERROR was created
            log = AutomationLog.objects.filter(action="ERROR", status="ERROR").first()
            self.assertIsNotNone(log)
            self.assertIn("WATCHDOG WARNING", log.details)
        finally:
            watchdog.stop()
            watchdog.join(timeout=1.0)

    def test_autotrader_rapid_fire_with_watchdog_bounded(self):
        """Verifies that AutoTraderService.run_rapid_fire integrates cleanly with watchdog."""
        service = AutoTraderService()
        result = service.run_rapid_fire(
            poll_interval=0.01,
            max_iterations=3,
        )
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["iterations"], 3)

        # Watchdog status should reflect completion
        status = get_watchdog_status()
        self.assertEqual(status["status"], "STOPPED")
