"""#115: simulation history keeps the last ten runs, not their JSON forever."""

import json
from datetime import date

from django.test import TestCase

from trading.models import SimulationRun


class SimulationRunRetentionTests(TestCase):
    def _make(self, index):
        return SimulationRun.objects.create(
            name=f"sim-{index}",
            strategy="v10",
            start_date=date(2026, 1, 2),
            end_date=date(2026, 2, 2),
            duration_days=20,
            final_equity=100000 + index,
            total_return_pct=index,
            equity_curve_json=json.dumps([{"day": f"d{index}", "equity": index}]),
            trade_log_json=json.dumps([{"trade": index}]),
        )

    def test_only_the_latest_ten_runs_are_kept(self):
        runs = [self._make(index) for index in range(12)]

        kept_ids = set(SimulationRun.objects.values_list("id", flat=True))

        self.assertEqual(len(kept_ids), 10)
        self.assertFalse(SimulationRun.objects.filter(pk=runs[0].pk).exists())
        self.assertFalse(SimulationRun.objects.filter(pk=runs[1].pk).exists())
        self.assertTrue(
            {run.pk for run in runs[-10:]}.issubset(kept_ids)
        )

    def test_prune_is_a_noop_below_the_cap(self):
        runs = [self._make(index) for index in range(3)]

        self.assertEqual(SimulationRun.prune_old_runs(), 0)
        self.assertEqual(SimulationRun.objects.count(), len(runs))
