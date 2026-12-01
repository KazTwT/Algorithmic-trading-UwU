"""Noisy broker sync rows must not evict the trading audit trail."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from trading.management.commands.run_autotrader import prune_old_automation_logs
from trading.models import AutomationLog


class AutomationLogRetentionTests(TestCase):
    def _make(self, action, status, count, age_days=0):
        rows = [
            AutomationLog(action=action, status=status, details=f"{action}-{i}")
            for i in range(count)
        ]
        created = AutomationLog.objects.bulk_create(rows)
        if age_days:
            stamp = timezone.now() - timedelta(days=age_days)
            AutomationLog.objects.filter(
                id__in=[row.id for row in created]
            ).update(timestamp=stamp)
        return created

    def test_routine_rows_are_bounded_but_audit_rows_are_kept(self):
        self._make("BROKER_SYNC", "SUCCESS", 2100)
        old_routine = self._make("BROKER_SYNC", "SUCCESS", 10, age_days=3)
        important = self._make("ORDER_EXEC", "SUCCESS", 5, age_days=100)
        expired = self._make("ORDER_EXEC", "SUCCESS", 2, age_days=400)

        deleted = AutomationLog.prune()

        self.assertGreater(deleted, 0)
        self.assertEqual(AutomationLog.objects.filter(action="BROKER_SYNC").count(), 2000)
        self.assertFalse(
            AutomationLog.objects.filter(
                id__in=[row.id for row in old_routine]
            ).exists()
        )
        self.assertTrue(
            AutomationLog.objects.filter(
                id__in=[row.id for row in important]
            ).exists()
        )
        self.assertFalse(
            AutomationLog.objects.filter(
                id__in=[row.id for row in expired]
            ).exists()
        )

    def test_pruner_wrapper_uses_the_same_policy(self):
        important = self._make("STOP_LOSS", "SUCCESS", 1, age_days=200)
        self._make("BROKER_SYNC", "SUCCESS", 2100)

        prune_old_automation_logs()

        self.assertTrue(
            AutomationLog.objects.filter(id=important[0].id).exists()
        )
        self.assertEqual(AutomationLog.objects.filter(action="BROKER_SYNC").count(), 2000)
