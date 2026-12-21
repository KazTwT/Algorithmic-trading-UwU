"""The live friction model the V8 engine reads.

``v8_friction`` carries two things: the published audit ladder (pinned by
``test_ui_how_page``) and the live cost curve / capacity bands the engine
consults on every plan.  These tests pin the curve's shape and the guard's
boundaries so a silent edit cannot move the ceiling.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from trading.services import v8_friction


class CostCurveTests(SimpleTestCase):
    def test_curve_points_are_returned_exactly(self):
        for nav, bps in v8_friction.COST_CURVE:
            with self.subTest(nav=nav):
                self.assertAlmostEqual(v8_friction.cost_bps_at(nav), bps, places=9)

    def test_interpolation_is_log_linear(self):
        lo_nav, lo_bps = v8_friction.COST_CURVE[0]
        hi_nav, hi_bps = v8_friction.COST_CURVE[1]
        mid = math.sqrt(lo_nav * hi_nav)
        self.assertAlmostEqual(
            v8_friction.cost_bps_at(mid), (lo_bps + hi_bps) / 2.0, places=9
        )

    def test_curve_is_clamped_at_both_ends(self):
        self.assertEqual(v8_friction.cost_bps_at(1.0), v8_friction.COST_CURVE[0][1])
        self.assertEqual(v8_friction.cost_bps_at(0.0), v8_friction.COST_CURVE[0][1])
        self.assertEqual(v8_friction.cost_bps_at(1e12), v8_friction.COST_CURVE[-1][1])
        self.assertEqual(
            v8_friction.cost_bps_at(float("nan")), v8_friction.COST_CURVE[0][1]
        )

    def test_curve_is_monotonic(self):
        navs = [
            10_000,
            100_000,
            500_000,
            1_000_000,
            5_000_000,
            10_000_000,
            25_000_000,
            50_000_000,
            100_000_000,
            500_000_000,
        ]
        bps = [v8_friction.cost_bps_at(n) for n in navs]
        self.assertEqual(bps, sorted(bps))

    def test_drag_matches_the_published_audit_figures(self):
        # 1.60%/yr at $100k -> 5.24% at $10M -> 13.97%/yr at $100M.
        self.assertAlmostEqual(v8_friction.cost_drag_pct(100_000), 1.60, places=2)
        self.assertAlmostEqual(v8_friction.cost_drag_pct(10_000_000), 5.24, places=2)
        self.assertAlmostEqual(v8_friction.cost_drag_pct(100_000_000), 13.97, places=2)


class CapacityBandTests(SimpleTestCase):
    def test_bands(self):
        self.assertEqual(v8_friction.capacity_state(100_000), "comfortable")
        self.assertEqual(v8_friction.capacity_state(10_000_000), "comfortable")
        self.assertEqual(v8_friction.capacity_state(10_000_001), "strained")
        self.assertEqual(v8_friction.capacity_state(100_000_000), "strained")
        self.assertEqual(v8_friction.capacity_state(100_000_001), "broken")

    def test_friction_at_reports_the_combined_drag(self):
        row = v8_friction.friction_at(100_000)
        self.assertEqual(row["state"], "comfortable")
        self.assertEqual(row["ceiling"], v8_friction.CAPACITY_CEILING)
        self.assertEqual(row["equity"], 100_000.0)
        self.assertAlmostEqual(row["cost_bps"], 4.64, places=2)
        self.assertAlmostEqual(row["cost_drag_pct"], 1.60, places=2)
        self.assertEqual(row["financing_pct"], v8_friction.REALISTIC_FINANCING_PCT)
        self.assertEqual(row["financing_drag_pp"], v8_friction.FINANCING_DRAG_PP)
        # 2.03pp financing + (1.60 - 0.86)pp extra cost = 2.77pp
        self.assertAlmostEqual(row["drag_pp"], 2.77, places=2)

    def test_friction_at_above_the_ceiling_is_strained(self):
        row = v8_friction.friction_at(25_000_000)
        self.assertEqual(row["state"], "strained")
        self.assertGreater(
            row["drag_pp"], v8_friction.friction_at(100_000)["drag_pp"]
        )


class AuditCrossCheckTests(SimpleTestCase):
    """``results/`` is gitignored, so these are local-only cross-checks."""

    def test_cost_curve_matches_the_audit_json_when_present(self):
        path = Path(settings.BASE_DIR) / "results" / "audit_costs_fixed.json"
        if not path.exists():
            self.skipTest("results/audit_costs_fixed.json is not on this host")
        audit = json.loads(path.read_text(encoding="utf-8"))
        rows = list(audit["by_nav"].items())[: len(v8_friction.COST_CURVE)]
        for (nav, bps), (label, row) in zip(v8_friction.COST_CURVE, rows):
            with self.subTest(nav=label):
                self.assertAlmostEqual(row["avg_bp_per_side"], bps, places=2)
        self.assertAlmostEqual(
            audit["turnover_x_nav"], v8_friction.TURNOVER_X_NAV, places=4
        )
        self.assertAlmostEqual(
            audit["backtest_cost_pct_yr"], v8_friction.BACKTEST_COST_PCT, places=4
        )

    def test_financing_drag_matches_the_audit_json_when_present(self):
        path = Path(settings.BASE_DIR) / "results" / "audit_financing.json"
        if not path.exists():
            self.skipTest("results/audit_financing.json is not on this host")
        audit = json.loads(path.read_text(encoding="utf-8"))
        self.assertAlmostEqual(
            audit["haircut_realistic_pp"], v8_friction.FINANCING_DRAG_PP, places=2
        )
        self.assertAlmostEqual(
            audit["paths"]["realistic_ff+1.5"]["avg_rate_pct"],
            v8_friction.REALISTIC_FINANCING_PCT,
            places=2,
        )
