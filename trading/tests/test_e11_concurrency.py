"""E11: concurrency, idempotency and the bounded soak harness.

Covers the race surfaces the queue item names:

* rebalance daemon vs manual UI actions -- the 409 lock tests live in
  ``test_runtime_guards.py`` (``CrossProcessRebalanceLockTests``);
* rebalance daemon vs settings saves -- a settings POST loads the singleton at
  the top of the request and writes the whole row at the end, so a daemon
  write that lands in between used to be silently undone;
* two instances -- the OS singleton lock must stop a second daemon before it
  runs a cycle;
* DB lock handling -- ``tests_db_concurrency.py``;
* soak -- a bounded loop harness (``manage.py soak_autotrader``) that measures
  memory growth, heartbeat files and the session guard.
"""

import datetime
import io
import json
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from portfolio.models import Portfolio
from trading.models import AutomationLog, SystemSettings
from trading.services.risk_manager import get_risk_manager
from trading.tests.support import AuthenticatedTestCase


class SettingsSaveDoesNotClobberDaemonFieldsTests(AuthenticatedTestCase):
    """A settings save must not write back the daemon's own columns."""

    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.save()
        self.risk = get_risk_manager()
        self.addCleanup(lambda: self.risk.reset_kill_switch(cleared_by="test_cleanup"))

    def _post_with_stale_instance(self, stale, **data):
        data.setdefault("format", "json")
        with patch.object(
            SystemSettings, "get_settings", return_value=stale
        ):
            return self.client.post(reverse("trading:save_settings"), data)

    def test_settings_save_keeps_the_daemon_rebalance_session(self):
        stale = SystemSettings.get_settings()
        session = datetime.date(2026, 12, 29)
        # The daemon records the decision session while the settings request
        # is in flight (it writes with update_fields, so the row moves on).
        SystemSettings.objects.filter(pk=stale.pk).update(
            v8_last_rebalance_session=session,
            updated_at=timezone.now(),
        )

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertEqual(row.v8_last_rebalance_session, session)
        self.assertEqual(row.max_signals, 17)

    def test_settings_save_keeps_the_v9_rebalance_session_and_forward_start(self):
        stale = SystemSettings.get_settings()
        session = datetime.date(2026, 12, 29)
        SystemSettings.objects.filter(pk=stale.pk).update(
            v9_last_rebalance_session=session,
            v9_forward_start=session,
            updated_at=timezone.now(),
        )

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertEqual(row.v9_last_rebalance_session, session)
        self.assertEqual(row.v9_forward_start, session)

    def test_settings_save_keeps_last_autotrade_at(self):
        stale = SystemSettings.get_settings()
        ran_at = timezone.now() - datetime.timedelta(minutes=3)
        SystemSettings.objects.filter(pk=stale.pk).update(
            last_autotrade_at=ran_at, updated_at=timezone.now()
        )

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertEqual(row.last_autotrade_at, ran_at)

    def test_settings_save_keeps_a_tripped_circuit_breaker(self):
        stale = SystemSettings.get_settings()
        tripped_at = timezone.now()
        SystemSettings.objects.filter(pk=stale.pk).update(
            circuit_breaker_triggered=True,
            circuit_breaker_triggered_at=tripped_at,
            updated_at=timezone.now(),
        )

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertTrue(row.circuit_breaker_triggered)
        self.assertEqual(row.circuit_breaker_triggered_at, tripped_at)

    def test_settings_save_keeps_a_kill_switch_engaged_mid_request(self):
        stale = SystemSettings.get_settings()
        self.assertFalse(stale.kill_switch_active)
        self.risk.trigger_kill_switch("mid-request", anomaly_type="TEST")

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertTrue(row.kill_switch_active)
        self.assertTrue(self.risk.is_kill_switch_active()[0])

    def test_settings_save_keeps_a_manual_liquidation_timestamp(self):
        stale = SystemSettings.get_settings()
        liquidated_at = timezone.now() - datetime.timedelta(minutes=1)
        SystemSettings.objects.filter(pk=stale.pk).update(
            manual_liquidation_at=liquidated_at, updated_at=timezone.now()
        )

        response = self._post_with_stale_instance(stale, max_signals="17")

        self.assertEqual(response.status_code, 200)
        row = SystemSettings.objects.get(pk=stale.pk)
        self.assertEqual(row.manual_liquidation_at, liquidated_at)

    def test_daemon_owned_fields_cover_every_daemon_write(self):
        """Contract: the refresh list names every column the daemon writes."""
        expected = {
            "last_autotrade_at",
            "v8_last_rebalance_session",
            "v9_last_rebalance_session",
            "v9_forward_start",
            "circuit_breaker_triggered",
            "circuit_breaker_triggered_at",
            "manual_liquidation_at",
            "short_circuit_breaker_active",
            "kill_switch_active",
            "kill_switch_reason",
            "kill_switch_activated_at",
        }
        self.assertTrue(expected.issubset(set(SystemSettings.DAEMON_OWNED_FIELDS)))
        # Every name must be a real column, or refresh_from_db raises.
        field_names = {f.name for f in SystemSettings._meta.get_fields()}
        self.assertTrue(set(SystemSettings.DAEMON_OWNED_FIELDS).issubset(field_names))


class KillSwitchMidCycleTests(AuthenticatedTestCase):
    """A kill switch engaged during a cycle stops the next cycle."""

    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.circuit_breaker_triggered = False
        self.settings.save()
        self.portfolio = Portfolio.objects.create(
            name="E11 Race Book",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.risk = get_risk_manager()
        self.addCleanup(lambda: self.risk.reset_kill_switch(cleared_by="test_cleanup"))

    def test_kill_switch_engaged_mid_cycle_halts_the_next_cycle(self):
        from trading.services.autotrader import AutoTraderService

        service = AutoTraderService(portfolio=self.portfolio)
        # First cycle: no kill switch, the cycle reaches its planning stage.
        with patch.object(
            service, "_dispatch_cycle", return_value={"success": True, "stub": True}
        ) as dispatch:
            first = service.run_cycle(force=True)
        self.assertTrue(first["success"])
        self.assertEqual(dispatch.call_count, 1)

        # The operator hits the kill switch while the daemon is between cycles.
        self.risk.trigger_kill_switch("operator panic", anomaly_type="MANUAL_OVERRIDE")

        with patch.object(
            service, "_dispatch_cycle", return_value={"success": True, "stub": True}
        ) as dispatch:
            second = service.run_cycle(force=True)

        self.assertFalse(second["success"])
        self.assertTrue(second.get("kill_switch"))
        dispatch.assert_not_called()

    def test_kill_switch_engaged_mid_cycle_halts_the_next_unforced_cycle(self):
        from trading.services.autotrader import AutoTraderService

        service = AutoTraderService(portfolio=self.portfolio)
        self.risk.trigger_kill_switch("operator panic", anomaly_type="MANUAL_OVERRIDE")

        with patch.object(
            service, "_dispatch_cycle", return_value={"success": True, "stub": True}
        ) as dispatch:
            result = service.run_cycle(force=False)

        # should_run() refuses while the kill switch is active, so the cycle
        # never reaches the dispatch stage.
        self.assertFalse(result["success"])
        dispatch.assert_not_called()
        self.assertTrue(self.risk.is_kill_switch_active()[0])


class TwoInstanceTests(AuthenticatedTestCase):
    """The OS singleton lock must stop a second daemon before it trades."""

    def setUp(self):
        super().setUp()
        from trading.management.commands.run_autotrader import SingleInstanceLock

        self.lock_path = (
            Path(self.enterContext(tempfile.TemporaryDirectory(prefix="e11-lock-")))
            / "autotrader.lock"
        )
        self.lock = SingleInstanceLock(str(self.lock_path))
        self.assertTrue(self.lock.acquire())
        self.addCleanup(self.lock.release)

    def test_second_instance_exits_before_running_a_cycle(self):
        from trading.management.commands.run_autotrader import (
            Command,
            SingleInstanceLock,
        )

        holder = SingleInstanceLock()
        self.assertTrue(holder.acquire())
        self.addCleanup(holder.release)
        command = Command()
        command.stdout = io.StringIO()
        command.stderr = io.StringIO()
        with patch.object(Command, "_execute_supervised") as supervised:
            with self.assertRaises(SystemExit) as ctx:
                command.handle(once=True, force=True)

        self.assertEqual(ctx.exception.code, 1)
        supervised.assert_not_called()
        self.assertIn("already running", command.stderr.getvalue())

    def test_lock_is_released_on_exit_and_reacquired_on_restart(self):
        from trading.management.commands.run_autotrader import SingleInstanceLock

        self.lock.release()
        restarted = SingleInstanceLock(str(self.lock_path))
        self.assertTrue(restarted.acquire())
        restarted.release()

    def test_a_held_lock_blocks_a_second_handle(self):
        from trading.management.commands.run_autotrader import SingleInstanceLock

        contender = SingleInstanceLock(str(self.lock_path))
        self.assertFalse(contender.acquire())


class BoundedSoakHarnessTests(AuthenticatedTestCase):
    """The bounded soak harness reports bounded growth and no file leaks."""

    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.auto_trading_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.save()
        # A leaked scratch file from another test would make the heartbeat
        # count flaky; the harness is what must not leak, not the fixture.
        from trading.services.watchdog import HEARTBEAT_FILE

        for stale in HEARTBEAT_FILE.parent.glob(HEARTBEAT_FILE.name + ".tmp_*"):
            try:
                stale.unlink()
            except OSError:
                pass

    def _run_soak(self, iterations=40):
        out = io.StringIO()
        call_command(
            "soak_autotrader",
            iterations=iterations,
            interval=0.0,
            stub_cycle=True,
            stdout=out,
        )
        return json.loads(out.getvalue())

    def test_soak_reports_bounded_memory_and_one_heartbeat_file(self):
        report = self._run_soak(iterations=40)

        self.assertTrue(report["ok"])
        self.assertEqual(report["iterations"], 40)
        self.assertEqual(report["heartbeat_files"], 1)
        self.assertEqual(
            report["heartbeat_file_names"], [".autotrader_heartbeat.json"]
        )
        self.assertLess(report["memory_growth_bytes"], 8 * 1024 * 1024)
        self.assertTrue(report["lock_acquired"])
        self.assertTrue(report["lock_released"])

    def test_soak_prunes_routine_automation_logs(self):
        from trading.models import AutomationLog

        cap = AutomationLog.ROUTINE_MAX_ROWS
        AutomationLog.objects.bulk_create(
            [
                AutomationLog(action="BROKER_SYNC", status="INFO", details="soak")
                for _ in range(cap + 25)
            ]
        )
        self.assertGreater(AutomationLog.objects.count(), cap)

        report = self._run_soak(iterations=50)

        self.assertGreater(report["pruned"], 0)
        self.assertLessEqual(AutomationLog.objects.count(), cap)

    def test_soak_second_instance_is_refused(self):
        from trading.management.commands.run_autotrader import SingleInstanceLock

        holder = SingleInstanceLock()
        self.assertTrue(holder.acquire())
        try:
            out = io.StringIO()
            call_command(
                "soak_autotrader",
                iterations=5,
                interval=0.0,
                stub_cycle=True,
                stdout=out,
            )
            report = json.loads(out.getvalue())
        finally:
            holder.release()

        self.assertFalse(report["ok"])
        self.assertFalse(report["lock_acquired"])
        self.assertEqual(report["iterations"], 0)
