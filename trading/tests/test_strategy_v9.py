"""Tests for Strategy V9 — the drawdown-gated correlation up-scale (H33).

V9 is the paper candidate: V8's picks and four beta caps with one change, the
gross multiplier ``m_eff = 1 + (m - 1) * expo * gate`` where
``m = clip(c_ref / rho, lo, hi)``.  These tests pin the multiplier arithmetic,
the gross ceiling order, the correlation window, and the replay's invariants
(same picks as V8, different size), plus the iteration-12 reproduction claim.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from django.conf import settings
from django.test import SimpleTestCase

from trading.services import strategy_v8 as v8
from trading.services import strategy_v9 as v9
from trading.services.strategy_v8 import V8Panel

TICKERS = ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")
REFS = ("SPY", "QQQ", "HYG", "IWM")


def _walk(rng, sessions, drift, vol):
    return 200.0 * np.exp(np.cumsum(rng.normal(drift, vol, sessions)))


def _panel(sessions=420, seed=20260101):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2020-01-01", periods=sessions)
    close = pd.DataFrame(
        {t: _walk(rng, sessions, 0.0006, 0.012) for t in TICKERS}, index=dates
    )
    panel = V8Panel(
        close=close,
        high=close * 1.01,
        low=close * 0.99,
        volume=pd.DataFrame(1_000_000.0, index=dates, columns=close.columns),
    )
    references = {
        t: pd.Series(_walk(rng, sessions, 0.0003, 0.008), index=dates) for t in REFS
    }
    return panel, references


class MultiplierTests(SimpleTestCase):
    """``m_eff = 1 + (m - 1) * expo * gate`` with ``m = clip(c_ref / rho, lo, hi)``."""

    def test_rho_at_the_reference_leaves_the_book_alone(self):
        # c_ref / rho == 1.0 exactly at rho = 0.28
        self.assertAlmostEqual(v9.multiplier(0.28, 1.0, 0.0), 1.0, places=12)

    def test_low_correlation_upscales_to_the_hi_cap(self):
        # 0.28 / 0.10 = 2.8 -> clipped to hi 1.10
        self.assertAlmostEqual(v9.multiplier(0.10, 1.0, 0.0), 1.10, places=12)

    def test_high_correlation_degrosses_to_the_lo_cap(self):
        # 0.28 / 0.90 = 0.311 -> clipped to lo 0.5
        self.assertAlmostEqual(v9.multiplier(0.90, 1.0, 0.0), 0.5, places=12)

    def test_negative_correlation_clips_to_lo(self):
        """The research clips a negative rho to ``lo``; it does not fall back to 1.0."""
        self.assertAlmostEqual(v9.multiplier(-0.02, 1.0, 0.0), 0.5, places=12)

    def test_missing_correlation_leaves_the_multiplier_at_one(self):
        self.assertEqual(v9.multiplier(None, 1.0, 0.0), 1.0)
        self.assertEqual(v9.multiplier(float("nan"), 1.0, 0.0), 1.0)

    def test_expo_scales_only_the_deviation_from_one(self):
        # m = 1.10, expo 0.5 -> 1 + 0.10 * 0.5 = 1.05
        self.assertAlmostEqual(v9.multiplier(0.10, 0.5, 0.0), 1.05, places=12)
        # the de-gross side scales the same way: m = 0.5, expo 0.5 -> 0.75
        self.assertAlmostEqual(v9.multiplier(0.90, 0.5, 0.0), 0.75, places=12)

    def test_the_gate_pins_the_multiplier_to_one(self):
        """``1 + (pre - 1) * gate`` switches the whole deviation off, both sides."""
        self.assertAlmostEqual(v9.multiplier(0.10, 1.0, -0.30), 1.0, places=12)
        self.assertAlmostEqual(v9.multiplier(0.90, 1.0, -0.30), 1.0, places=12)

    def test_the_gate_opens_at_exactly_minus_thr(self):
        self.assertAlmostEqual(v9.multiplier(0.10, 1.0, -v9.THR), 1.10, places=12)
        self.assertAlmostEqual(v9.multiplier(0.10, 1.0, -v9.THR - 1e-9), 1.0, places=12)

    def test_the_adopted_constants_are_the_iteration_12_centre(self):
        self.assertEqual((v9.C_REF, v9.LO, v9.HI, v9.THR), (0.28, 0.5, 1.10, 0.18))
        self.assertEqual(v9.CORR_LOOK, 60)
        self.assertEqual(v9.VOL_LOOK, 20)
        self.assertAlmostEqual(v9.LEV, 3.85, places=12)


class GrossTests(SimpleTestCase):
    """``min(min(G * 3.5 * m_eff, lev) * expo, lev)`` — the engine's order."""

    def test_neutral_multiplier_reproduces_the_v8_ceiling(self):
        self.assertAlmostEqual(v9.gross_at(1.0, 1.0, 1.0), 3.50, places=12)

    def test_the_upscale_is_capped_at_lev(self):
        # 1.0 * 3.5 * 1.10 = 3.85 == lev
        self.assertAlmostEqual(v9.gross_at(1.0, 1.10, 1.0), 3.85, places=12)

    def test_expo_applies_after_the_lev_cap(self):
        # min(3.85, 3.85) * 0.5 = 1.925
        self.assertAlmostEqual(v9.gross_at(1.0, 1.10, 0.5), 1.925, places=12)

    def test_expo_cannot_push_gross_above_lev(self):
        self.assertAlmostEqual(v9.gross_at(1.0, 1.10, 2.0), 3.85, places=12)

    def test_regime_half_halves_the_gross(self):
        self.assertAlmostEqual(v9.gross_at(0.5, 1.0, 1.0), 1.75, places=12)


class CorrelationTests(SimpleTestCase):
    def _returns(self, values):
        n = len(next(iter(values.values())))
        idx = pd.bdate_range("2020-01-01", periods=n)
        return pd.DataFrame(
            {k: np.asarray(v, dtype=float) for k, v in values.items()}, index=idx
        )

    def test_identical_series_correlate_at_one(self):
        r = self._returns({"A": np.arange(1.0, 21.0), "B": np.arange(1.0, 21.0)})
        self.assertAlmostEqual(v9.correlation_at(r, ["A", "B"], 20, 20), 1.0, places=9)

    def test_opposite_series_correlate_at_minus_one(self):
        r = self._returns({"A": np.arange(1.0, 21.0), "B": -np.arange(1.0, 21.0)})
        self.assertAlmostEqual(v9.correlation_at(r, ["A", "B"], 20, 20), -1.0, places=9)

    def test_one_name_has_no_pairwise_correlation(self):
        r = self._returns({"A": np.arange(1.0, 21.0)})
        self.assertIsNone(v9.correlation_at(r, ["A"], 20, 20))

    def test_the_window_stops_before_the_decision_row(self):
        """Row ``j`` is the decision close; the window is the ``look`` rows before it."""
        r = self._returns(
            {"A": np.arange(1.0, 22.0), "B": np.arange(1.0, 22.0) ** 2}
        )
        before = v9.correlation_at(r, ["A", "B"], 20, 20)
        r2 = r.copy()
        r2.iloc[20] = [999.0, -999.0]  # the decision row itself
        self.assertAlmostEqual(v9.correlation_at(r2, ["A", "B"], 20, 20), before, places=12)

    def test_a_missing_name_is_dropped_from_the_window(self):
        r = self._returns({"A": np.arange(1.0, 21.0), "B": np.arange(1.0, 21.0)})
        r["B"] = np.nan
        self.assertIsNone(v9.correlation_at(r, ["A", "B"], 20, 20))


class ReplayTests(SimpleTestCase):
    """The replay keeps V8's picks and only changes the size."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.panel, cls.references = _panel()
        cls.result = v9.replay_v9(cls.panel, cls.references, start=None, strict=True)

    def test_the_picks_are_the_base_book_picks(self):
        self.assertEqual(set(self.result.plans), set(self.result.base.plans))
        for day, weights in self.result.plans.items():
            self.assertEqual(list(weights), list(self.result.base.plans[day]))

    def test_the_book_is_not_the_base_book(self):
        self.assertFalse(
            np.allclose(
                self.result.equity.to_numpy(), self.result.base.equity.to_numpy()
            )
        )

    def test_every_plan_respects_the_lev_ceiling(self):
        for day, weights in self.result.plans.items():
            self.assertLessEqual(sum(weights.values()), v9.LEV + 1e-9, msg=str(day))

    def test_the_multiplier_series_covers_every_plan(self):
        self.assertEqual(len(self.result.multiplier), len(self.result.plans))
        self.assertTrue(self.result.multiplier.notna().all())

    def test_the_multiplier_is_bounded_by_the_lo_and_hi_caps(self):
        self.assertGreaterEqual(self.result.multiplier.min(), v9.LO - 1e-12)
        self.assertLessEqual(self.result.multiplier.max(), v9.HI + 1e-12)

    def test_the_gate_count_matches_the_deep_drawdown_plans(self):
        deep = (self.result.dd_base < -v9.THR).sum()
        self.assertEqual(self.result.info["gated_rebalances"], int(deep))

    def test_the_replay_reports_its_own_diagnostics(self):
        info = self.result.info
        self.assertEqual(info["rebalances"], len(self.result.plans))
        self.assertGreater(info["avg_gross"], 0.0)
        self.assertGreater(info["turnover_per_rebal"], 0.0)
        self.assertEqual(info["universe"], len(TICKERS))

    def test_the_plan_gross_is_the_multiplier_formula(self):
        """Every plan's gross is ``gross_at(regime, m_eff, expo)`` — no vol target."""
        regime = (
            v8.sma_votes(self.references["SPY"], v9.DEFAULT_V9_CONFIG.base.windows)
            .fillna(0.0)
            .clip(0.0, 1.0)
        )
        dates = self.panel.dates
        max_name = v9.LEV / v9.DEFAULT_V9_CONFIG.base.top_n
        for day, weights in self.result.plans.items():
            j = int(dates.get_loc(day))
            gross = v9.gross_at(
                float(regime.iloc[j]),
                float(self.result.multiplier[day]),
                float(self.result.expo[day]),
            )
            n = len(weights)
            per_name = min(gross / n, max_name)
            self.assertAlmostEqual(
                sum(weights.values()), n * per_name, places=9, msg=str(day)
            )


class ClaimTests(SimpleTestCase):
    """Pin ``results/v9_backtest.json`` to the iteration-12 H33 claim."""

    ARTIFACT = Path(settings.BASE_DIR) / "results" / "v9_backtest.json"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not cls.ARTIFACT.exists():
            raise unittest.SkipTest("results/v9_backtest.json not on this host")
        cls.art = json.loads(cls.ARTIFACT.read_text(encoding="utf-8"))

    def test_the_replay_reproduces_the_iteration_12_claim(self):
        m = self.art["metrics"]
        self.assertAlmostEqual(m["cagr"] * 100.0, 55.18, places=2)
        self.assertAlmostEqual(m["sharpe"], 1.6055, places=3)
        self.assertAlmostEqual(m["maxdd"] * 100.0, -23.51, places=2)
        self.assertAlmostEqual(m["vol"] * 100.0, 30.20, places=2)

    def test_the_gap_to_the_claim_is_zero(self):
        d = self.art["delta_vs_claim"]
        self.assertAlmostEqual(d["cagr_pp"], 0.0, places=2)
        self.assertAlmostEqual(d["sharpe"], 0.0, places=3)
        self.assertAlmostEqual(d["maxdd_pp"], 0.0, places=2)
        self.assertAlmostEqual(d["vol_pp"], 0.0, places=2)

    def test_the_sample_and_rebalance_count_match_the_research(self):
        m = self.art["metrics"]
        self.assertEqual(m["n"], 2260)
        self.assertEqual(m["start"], "2017-01-04")
        self.assertEqual(m["end"], "2025-12-30")
        self.assertEqual(self.art["info"]["rebalances"], 452)
        self.assertEqual(self.art["info"]["gated_rebalances"], 20)

    def test_the_average_gross_matches_the_research(self):
        self.assertAlmostEqual(self.art["info"]["avg_gross"], 1.388, places=3)
        self.assertAlmostEqual(self.art["info"]["turnover_per_rebal"], 0.6357, places=3)

    def test_the_config_is_the_adopted_h33_centre(self):
        c = self.art["config"]
        self.assertEqual((c["c_ref"], c["lo"], c["hi"], c["thr"]), (0.28, 0.5, 1.10, 0.18))
        self.assertEqual(c["corr_look"], 60)
        self.assertEqual(c["vol_look"], 20)
        self.assertAlmostEqual(c["lev"], 3.85, places=12)
        self.assertEqual(c["base"]["top_n"], 4)
        self.assertAlmostEqual(c["base"]["gross_ceiling"], 3.50, places=12)


class ModuleSurfaceTests(SimpleTestCase):
    def test_v9_does_not_touch_the_frozen_v8_defaults(self):
        self.assertEqual(v8.DEFAULT_V8_CONFIG.gross_ceiling, 3.50)
        self.assertEqual(v8.DEFAULT_V8_CONFIG.top_n, 4)
        self.assertEqual(v8.DEFAULT_V8_CONFIG.vol_look, 60)

    def test_the_default_config_is_the_adopted_one(self):
        c = v9.DEFAULT_V9_CONFIG
        self.assertEqual((c.c_ref, c.lo, c.hi, c.thr), (0.28, 0.5, 1.10, 0.18))
        self.assertEqual(c.base, v8.DEFAULT_V8_CONFIG)
