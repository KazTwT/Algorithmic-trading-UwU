"""#112: a failed --once overnight cutoff must exit non-zero, not report success."""

from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management.base import CommandError
from django.test import TestCase

from trading.management.commands.run_autotrader import Command


class MarketHoursOverrideGuardTests(TestCase):
    def test_ignore_flag_without_force_is_refused(self):
        command = Command()

        with self.assertRaises(CommandError) as ctx:
            command._guard_market_hours_override(
                {"ignore_market_hours": True, "force": False},
                SimpleNamespace(market_hours_only=True),
            )

        self.assertIn("--force", str(ctx.exception))

    def test_refusal_does_not_record_an_authorization(self):
        from trading.models import AutomationLog

        command = Command()
        with self.assertRaises(CommandError):
            command._guard_market_hours_override(
                {"ignore_market_hours": True, "force": False},
                SimpleNamespace(market_hours_only=True),
            )

        self.assertFalse(
            AutomationLog.objects.filter(
                details__contains="--ignore-market-hours"
            ).exists()
        )

    def test_force_records_an_auditable_override(self):
        from trading.models import AutomationLog

        command = Command()
        command._guard_market_hours_override(
            {"ignore_market_hours": True, "force": True},
            SimpleNamespace(market_hours_only=True),
        )

        log = AutomationLog.objects.filter(
            details__contains="--ignore-market-hours"
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.status, "WARNING")

    def test_force_alone_is_recorded_as_an_audited_override(self):
        from trading.models import AutomationLog

        command = Command()
        command._guard_market_hours_override(
            {"ignore_market_hours": False, "force": True},
            SimpleNamespace(market_hours_only=True),
        )

        log = AutomationLog.objects.filter(
            details__contains="--force"
        ).first()
        self.assertIsNotNone(log)
        self.assertIn("--force", log.details)
        self.assertNotIn("--ignore-market-hours", log.details)
        self.assertEqual(log.status, "WARNING")

    def test_market_hours_override_matrix(self):
        from trading.models import AutomationLog

        cases = (
            # (market_hours_only, ignore, force, raised, audited)
            (True, True, False, True, False),
            (True, False, True, False, True),
            (True, True, True, False, True),
            (False, True, False, False, False),
            (False, False, True, False, False),
        )
        for market_only, ignore, force, raised, audited in cases:
            with self.subTest(
                market_only=market_only, ignore=ignore, force=force
            ):
                AutomationLog.objects.all().delete()
                command = Command()
                kwargs = {
                    "ignore_market_hours": ignore,
                    "force": force,
                }
                if raised:
                    with self.assertRaises(CommandError):
                        command._guard_market_hours_override(
                            kwargs,
                            SimpleNamespace(market_hours_only=market_only),
                        )
                else:
                    command._guard_market_hours_override(
                        kwargs,
                        SimpleNamespace(market_hours_only=market_only),
                    )
                self.assertEqual(
                    AutomationLog.objects.filter(
                        details__contains="MarketGatekeeper"
                    ).exists(),
                    audited,
                )

    def test_flag_is_allowed_when_the_setting_is_already_off(self):
        command = Command()
        command._guard_market_hours_override(
            {"ignore_market_hours": True, "force": False},
            SimpleNamespace(market_hours_only=False),
        )


class MarketHoursGateIntegrationTests(TestCase):
    def test_supervised_start_refuses_a_silent_market_hours_override(self):
        service = MagicMock()
        service.settings = SimpleNamespace(
            market_hours_only=True,
            rapid_fire_enabled=False,
        )
        options = {
            "once": True,
            "force": False,
            "ignore_market_hours": True,
            "rapid_fire": False,
            "max_iterations": None,
            "interval": None,
            "stream_mode": None,
            "prune_logs": False,
        }

        with (
            patch.object(Command, "_ensure_schema", return_value=None),
            patch(
                "trading.management.commands.run_autotrader.prune_old_automation_logs",
                return_value=0,
            ),
            patch(
                "trading.services.portfolio_restorer.restore_connected_portfolio_if_missing",
                return_value=None,
            ),
            patch(
                "trading.services.market_regime.ensure_benchmark_history",
                return_value=0,
            ),
            patch(
                "trading.services.v10_history.refresh_v10_history_if_stale",
                return_value={"attempted": False},
            ),
            patch(
                "trading.services.v10_history.start_v10_history_refresh_thread",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.start_render_keep_alive",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.pulse_heartbeat",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.AutoTraderService",
                return_value=service,
            ),
        ):
            with self.assertRaises(CommandError) as ctx:
                Command()._execute_supervised(**options)

        self.assertIn("--force", str(ctx.exception))
        service.run_cycle.assert_not_called()


class RunAutotraderCutoffCommandTests(TestCase):
    def test_once_cutoff_failure_raises_command_error(self):
        service = MagicMock()
        service.settings = SimpleNamespace(
            market_hours_only=True,
            rapid_fire_enabled=False,
        )
        service.maintain_overnight_window.return_value = {
            "cancelled": 0,
            "failed": 1,
            "failed_ids": [7],
        }
        service.overnight_window_active.return_value = False
        service.overnight_maintenance_due.return_value = True

        out = StringIO()
        options = {
            "once": True,
            "force": True,
            "ignore_market_hours": True,
            "rapid_fire": False,
            "max_iterations": None,
            "interval": None,
            "stream_mode": None,
            "prune_logs": False,
        }

        with (
            patch(
                "trading.management.commands.run_autotrader.SingleInstanceLock"
            ) as lock_cls,
            patch.object(Command, "_ensure_schema", return_value=None),
            patch(
                "trading.management.commands.run_autotrader.prune_old_automation_logs",
                return_value=0,
            ),
            patch(
                "trading.services.portfolio_restorer.restore_connected_portfolio_if_missing",
                return_value=None,
            ),
            patch(
                "trading.services.market_regime.ensure_benchmark_history",
                return_value=0,
            ),
            patch(
                "trading.services.v10_history.refresh_v10_history_if_stale",
                return_value={"attempted": False},
            ),
            patch(
                "trading.services.v10_history.start_v10_history_refresh_thread",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.start_render_keep_alive",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.pulse_heartbeat",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.is_market_open",
                return_value=False,
            ),
            patch(
                "trading.management.commands.run_autotrader.AutoTraderService",
                return_value=service,
            ),
            patch(
                "trading.management.commands.run_autotrader.stop_render_keep_alive",
                return_value=None,
            ),
            patch(
                "trading.management.commands.run_autotrader.record_watchdog_stop",
                return_value=None,
            ),
            patch(
                "trading.services.backup.start_backup_thread",
                return_value=None,
            ),
        ):
            lock_cls.return_value.acquire.return_value = True
            with self.assertRaises(CommandError) as ctx:
                Command().handle(**options)
            lock_cls.return_value.release.assert_called_once()

        self.assertIn("20:30 ET overnight cutoff FAILED", str(ctx.exception))
        self.assertIn("night orders may still be open", str(ctx.exception))


class SupervisorSleepHeartbeatTests(TestCase):
    """A daemon waiting for the open must not be reported DEAD.

    The watchdog marks the daemon STALLED after 60s without a pulse and DEAD
    after 150s.  The supervisor's market-closed branch used to sleep 60s with no
    pulse, so a healthy daemon that was merely waiting for 09:30 ET reported
    ``status=DEAD`` on /api/health/.
    """

    def test_chunk_is_shorter_than_the_watchdog_stale_threshold(self):
        from trading.management.commands import run_autotrader as module

        self.assertLess(module._HEARTBEAT_SLEEP_CHUNK, 60.0)

    def test_sleep_pulses_often_enough_to_stay_healthy(self):
        from trading.management.commands import run_autotrader as module

        clock = {"now": 0.0}
        pulses = []

        def fake_sleep(seconds):
            clock["now"] += seconds

        def fake_pulse(**kwargs):
            pulses.append((clock["now"], kwargs["stage"], kwargs["status"]))

        with patch.object(module.time, "sleep", fake_sleep), patch.object(
            module, "pulse_heartbeat", fake_pulse
        ):
            module.sleep_with_heartbeat(60.0, "market_closed_sleep", "closed")

        self.assertEqual(clock["now"], 60.0)
        self.assertGreaterEqual(len(pulses), 2)
        self.assertEqual(pulses[0][0], 0.0)
        gaps = [b[0] - a[0] for a, b in zip(pulses, pulses[1:])]
        self.assertLessEqual(max(gaps), 60.0)
        self.assertTrue(all(status == "HEALTHY" for _, _, status in pulses))
        self.assertTrue(all(stage == "market_closed_sleep" for _, stage, _ in pulses))

    def test_macro_polling_mode_is_forwarded(self):
        from trading.management.commands import run_autotrader as module

        seen = []

        with patch.object(module.time, "sleep", lambda seconds: None), patch.object(
            module, "pulse_heartbeat", lambda **kwargs: seen.append(kwargs["mode"])
        ):
            module.sleep_with_heartbeat(30.0, "market_closed_sleep", mode="macro_polling")

        self.assertTrue(seen)
        self.assertTrue(all(mode == "macro_polling" for mode in seen))
