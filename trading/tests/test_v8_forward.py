"""The pre-registered V8 forward-test read (``docs/v8_forward_test.md``).

The forward test fixes its window, its evaluation dates and its decision bar
before any forward data exists.  These tests pin the constants to the document,
the stage boundaries, the refusal to look at a partial window, the decision
rule and the management command.
"""

from __future__ import annotations

import json
from datetime import date
from io import StringIO
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase

from trading.services import v8_decay, v8_forward
from trading.services.engine_v8 import V8Engine
from trading.services.strategy_v8 import V8Panel

DOC = Path(settings.BASE_DIR) / "docs" / "v8_forward_test.md"


def _equity(n_forward: int, seed: int = 0, drift: float = 0.0005) -> pd.Series:
    """A full-panel equity curve with ``n_forward`` sessions in the window."""

    pre = pd.bdate_range("2026-06-01", "2026-12-18")
    fwd = pd.bdate_range("2026-12-21", periods=n_forward)
    idx = pre.append(fwd)
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.01, len(idx))
    return pd.Series((1.0 + r).cumprod(), index=idx)


class PreRegistrationTests(SimpleTestCase):
    def test_constants_match_the_document(self):
        self.assertEqual(v8_forward.FORWARD_START, date(2026, 12, 21))
        self.assertEqual(v8_forward.FORWARD_START, v8_decay.V8_LIVE_START)
        self.assertEqual(v8_forward.INTERIM_SESSIONS, 126)
        self.assertEqual(v8_forward.DECISION_SESSIONS, 252)
        self.assertEqual(v8_forward.INTERIM_DATE, date(2027, 6, 23))
        self.assertEqual(v8_forward.DECISION_DATE, date(2027, 12, 21))
        self.assertEqual(v8_forward.REBAL_CANDIDATE, 7)
        self.assertEqual(v8_forward.CLOSE_DSHARPE, -0.30)
        self.assertEqual(v8_forward.CLOSE_CAGR_TRAIL_PP, 5.0)
        self.assertEqual(v8_forward.LIVE_SHARPE_REVIEW, 0.75)

    def test_document_states_the_same_numbers(self):
        text = DOC.read_text(encoding="utf-8")
        for token in ("126 sessions", "252 sessions", "2027-06-23", "2027-12-21",
                      "0.75", "\u22120.30", "5pp", "2026-12-21"):
            self.assertIn(token, text)

    def test_bootstrap_matches_the_sweep_parameters(self):
        self.assertEqual(v8_forward.N_BOOT, 3000)
        self.assertEqual(v8_forward.MEAN_BLOCK, 20)
        self.assertEqual(v8_forward.SEED, 11)


class StageTests(SimpleTestCase):
    def test_forward_sessions_counts_from_the_live_start(self):
        idx = pd.bdate_range("2026-12-18", periods=4)  # 18, 21, 22, 23
        self.assertEqual(v8_forward.forward_sessions(idx), 3)
        self.assertEqual(v8_forward.forward_sessions(pd.DatetimeIndex([])), 0)

    def test_stage_boundaries(self):
        self.assertEqual(v8_forward.stage_for(0), v8_forward.STAGE_NOT_DUE)
        self.assertEqual(v8_forward.stage_for(125), v8_forward.STAGE_NOT_DUE)
        self.assertEqual(v8_forward.stage_for(126), v8_forward.STAGE_INTERIM)
        self.assertEqual(v8_forward.stage_for(251), v8_forward.STAGE_INTERIM)
        self.assertEqual(v8_forward.stage_for(252), v8_forward.STAGE_DECISION)
        self.assertEqual(v8_forward.stage_for(400), v8_forward.STAGE_DECISION)


class NoPeekingTests(SimpleTestCase):
    def test_before_the_interim_date_nothing_is_computed(self):
        report = v8_forward.evaluate_forward(_equity(10), _equity(10, seed=1))
        self.assertEqual(report["stage"], v8_forward.STAGE_NOT_DUE)
        self.assertEqual(report["verdict"], v8_forward.VERDICT_NOT_DUE)
        self.assertEqual(report["sessions"], 10)
        self.assertEqual(report["sessions_to_interim"], 116)
        self.assertEqual(report["sessions_to_decision"], 242)
        for key in ("incumbent", "candidate", "forward_dsharpe",
                    "extended_bootstrap", "rebal_verdict"):
            self.assertNotIn(key, report)

    def test_interim_read_is_recorded_not_acted_on(self):
        report = v8_forward.evaluate_forward(_equity(126), _equity(126, seed=1))
        self.assertEqual(report["stage"], v8_forward.STAGE_INTERIM)
        self.assertEqual(report["verdict"], v8_forward.VERDICT_RECORDED)
        self.assertIn("rebal_verdict", report)
        self.assertEqual(report["sessions_to_decision"], 126)

    def test_decision_read_applies_the_rule(self):
        report = v8_forward.evaluate_forward(_equity(252), _equity(252, seed=1))
        self.assertEqual(report["stage"], v8_forward.STAGE_DECISION)
        self.assertEqual(report["verdict"], report["rebal_verdict"])
        self.assertEqual(report["sessions_to_decision"], 0)


class DecisionRuleTests(SimpleTestCase):
    def test_close_on_forward_dsharpe(self):
        self.assertEqual(
            v8_forward.rebal_verdict(
                boot_p5=0.5, forward_dsharpe=-0.30,
                forward_cagr_inc=0.10, forward_cagr_cand=0.10,
            ),
            v8_forward.VERDICT_CLOSE,
        )

    def test_close_on_cagr_trail(self):
        self.assertEqual(
            v8_forward.rebal_verdict(
                boot_p5=0.5, forward_dsharpe=0.10,
                forward_cagr_inc=0.20, forward_cagr_cand=0.1499,
            ),
            v8_forward.VERDICT_CLOSE,
        )

    def test_adopt_needs_p5_above_zero(self):
        self.assertEqual(
            v8_forward.rebal_verdict(
                boot_p5=0.0001, forward_dsharpe=0.10,
                forward_cagr_inc=0.10, forward_cagr_cand=0.10,
            ),
            v8_forward.VERDICT_ADOPT,
        )
        self.assertEqual(
            v8_forward.rebal_verdict(
                boot_p5=0.0, forward_dsharpe=0.10,
                forward_cagr_inc=0.10, forward_cagr_cand=0.10,
            ),
            v8_forward.VERDICT_CANDIDATE,
        )

    def test_close_beats_adopt(self):
        self.assertEqual(
            v8_forward.rebal_verdict(
                boot_p5=0.5, forward_dsharpe=-0.31,
                forward_cagr_inc=0.10, forward_cagr_cand=0.10,
            ),
            v8_forward.VERDICT_CLOSE,
        )

    def test_window_verdict(self):
        self.assertEqual(v8_forward.window_verdict(None), v8_forward.VERDICT_INSUFFICIENT)
        self.assertEqual(v8_forward.window_verdict(0.749), v8_forward.VERDICT_REVIEW)
        self.assertEqual(v8_forward.window_verdict(0.75), v8_forward.VERDICT_HOLD)
        self.assertEqual(v8_forward.window_verdict(1.20), v8_forward.VERDICT_HOLD)


class WindowStatsTests(SimpleTestCase):
    def test_window_returns_start_after_the_first_forward_session(self):
        idx = pd.bdate_range("2026-12-18", periods=4)  # 18, 21, 22, 23
        eq = pd.Series([100.0, 110.0, 121.0, 121.0], index=idx)
        r = v8_forward.window_returns(eq)
        self.assertEqual(len(r), 2)
        self.assertAlmostEqual(float(r.iloc[0]), 0.10, places=9)
        self.assertAlmostEqual(float(r.iloc[1]), 0.0, places=9)

    def test_forward_stats_on_an_empty_window_is_zero_not_nan(self):
        eq = pd.Series([100.0, 101.0], index=pd.bdate_range("2026-12-01", periods=2))
        s = v8_forward.forward_stats(eq)
        self.assertEqual(s["n"], 0)
        self.assertEqual(s["sharpe"], 0.0)
        self.assertEqual(s["cagr"], 0.0)


class BootstrapTests(SimpleTestCase):
    def test_stationary_idx_is_bounded_and_deterministic(self):
        a = v8_forward.stationary_idx(50, np.random.default_rng(7), length=30)
        b = v8_forward.stationary_idx(50, np.random.default_rng(7), length=30)
        self.assertEqual(len(a), 30)
        self.assertTrue((a >= 0).all() and (a < 50).all())
        self.assertTrue((a == b).all())

    def test_paired_bootstrap_is_deterministic_and_ordered(self):
        ra = _equity(252).pct_change().dropna()
        rb = _equity(252, seed=1).pct_change().dropna()
        one = v8_forward.paired_bootstrap(ra, rb, n_boot=200, seed=11)
        two = v8_forward.paired_bootstrap(ra, rb, n_boot=200, seed=11)
        self.assertEqual(one, two)
        self.assertLessEqual(one["p5"], one["p50"])
        self.assertLessEqual(one["p50"], one["p95"])
        self.assertEqual(one["n"], len(ra))

    def test_identical_series_have_zero_difference(self):
        r = _equity(252).pct_change().dropna()
        boot = v8_forward.paired_bootstrap(r, r, n_boot=100, seed=11)
        self.assertEqual(boot["dsharpe"], 0.0)
        self.assertEqual(boot["p5"], 0.0)
        self.assertEqual(boot["p_gt0"], 0.0)


class CandidateConfigTests(SimpleTestCase):
    def test_rebal_candidate_is_the_config_knob(self):
        self.assertEqual(V8Engine().config.rebal, 5)
        self.assertEqual(
            V8Engine(config={"rebal": v8_forward.REBAL_CANDIDATE}).config.rebal, 7
        )


class ForwardCommandTests(SimpleTestCase):
    def _panel(self, sessions: int) -> V8Panel:
        dates = pd.bdate_range("2026-12-21", periods=sessions)
        close = pd.DataFrame(1.0, index=dates, columns=["AAA"])
        return V8Panel(close=close, high=close, low=close, volume=close)

    def test_command_reports_not_due_without_computing(self):
        out = StringIO()
        with mock.patch.object(V8Engine, "load_panel", return_value=self._panel(10)):
            call_command("v8_forward_report", "--json", stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["stage"], "not_due")
        self.assertEqual(payload["sessions"], 10)
        self.assertEqual(payload["sessions_to_interim"], 116)
        self.assertNotIn("incumbent", payload)

    def test_command_text_names_the_dates(self):
        out = StringIO()
        with mock.patch.object(V8Engine, "load_panel", return_value=self._panel(10)):
            call_command("v8_forward_report", stdout=out)
        text = out.getvalue()
        self.assertIn("V8 forward test", text)
        self.assertIn("not due", text)
        self.assertIn("2027-06-23", text)
        self.assertIn("2027-12-21", text)

    def test_command_without_a_panel_says_so(self):
        empty = pd.DataFrame()
        panel = V8Panel(close=empty, high=empty, low=empty, volume=empty)
        err = StringIO()
        with mock.patch.object(V8Engine, "load_panel", return_value=panel):
            call_command("v8_forward_report", stderr=err)
        self.assertIn("no stored price panel", err.getvalue())
