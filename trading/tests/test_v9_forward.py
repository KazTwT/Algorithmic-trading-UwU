"""The pre-registered V9 forward test (``docs/v9_forward_test.md``).

The forward test fixes its window, its evaluation dates and its decision bar
before the V9 paper book has traded a single session.  These tests pin the
constants to the document, the stage boundaries, the refusal to look at a
partial window, the decision rule and the management command.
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
from django.test import SimpleTestCase, TestCase

from trading.models import PriceData, Stock, SystemSettings
from trading.services import v8_forward, v9_forward
from trading.services.strategy_v8 import V8Panel

DOC = Path(settings.BASE_DIR) / "docs" / "v9_forward_test.md"

#: The forward window start used by the synthetic curves below.
START = date(2026, 12, 28)


def _equity(n_forward: int, seed: int = 0, drift: float = 0.0005) -> pd.Series:
    """A full-panel equity curve with ``n_forward`` sessions in the window."""

    pre = pd.bdate_range("2026-06-01", "2026-12-24")
    fwd = pd.bdate_range("2026-12-28", periods=n_forward)
    idx = pre.append(fwd)
    rng = np.random.default_rng(seed)
    r = rng.normal(drift, 0.01, len(idx))
    return pd.Series((1.0 + r).cumprod(), index=idx)


class PreRegistrationTests(SimpleTestCase):
    def test_constants_match_the_document(self):
        self.assertEqual(v9_forward.INTERIM_SESSIONS, 126)
        self.assertEqual(v9_forward.DECISION_SESSIONS, 252)
        self.assertEqual(v9_forward.CLOSE_DSHARPE, -0.30)
        self.assertEqual(v9_forward.CLOSE_CAGR_TRAIL_PP, 5.0)

    def test_document_states_the_same_numbers(self):
        text = DOC.read_text(encoding="utf-8")
        for token in (
            "126 sessions",
            "252 sessions",
            "\u22120.30",
            "5pp",
            "2026-12-27",
            "0.0374",
            "v9_forward_start",
        ):
            self.assertIn(token, text)

    def test_bootstrap_matches_the_sweep_parameters(self):
        self.assertEqual(v9_forward.N_BOOT, 2000)
        self.assertEqual(v9_forward.MEAN_BLOCK, 20)
        self.assertEqual(v9_forward.SEED, 20260101)
        self.assertEqual(v9_forward.N_BOOT, v8_forward.N_BOOT)
        self.assertEqual(v9_forward.MEAN_BLOCK, v8_forward.MEAN_BLOCK)
        self.assertEqual(v9_forward.SEED, v8_forward.SEED)


class StageTests(SimpleTestCase):
    def test_forward_sessions_counts_from_the_start(self):
        idx = pd.bdate_range("2026-12-25", periods=4)  # 25, 28, 29, 30
        self.assertEqual(v9_forward.forward_sessions(idx, START), 3)
        self.assertEqual(v9_forward.forward_sessions(pd.DatetimeIndex([]), START), 0)

    def test_stage_boundaries(self):
        self.assertEqual(v9_forward.stage_for(0), v9_forward.STAGE_NOT_DUE)
        self.assertEqual(v9_forward.stage_for(125), v9_forward.STAGE_NOT_DUE)
        self.assertEqual(v9_forward.stage_for(126), v9_forward.STAGE_INTERIM)
        self.assertEqual(v9_forward.stage_for(251), v9_forward.STAGE_INTERIM)
        self.assertEqual(v9_forward.stage_for(252), v9_forward.STAGE_DECISION)
        self.assertEqual(v9_forward.stage_for(400), v9_forward.STAGE_DECISION)


class DecisionRuleTests(SimpleTestCase):
    def test_close_on_forward_dsharpe(self):
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.5,
                forward_dsharpe=-0.30,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.10,
            ),
            v9_forward.VERDICT_CLOSE,
        )

    def test_close_on_cagr_trail(self):
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.5,
                forward_dsharpe=0.10,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.049,
            ),
            v9_forward.VERDICT_CLOSE,
        )

    def test_a_trail_of_exactly_5pp_does_not_close(self):
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.5,
                forward_dsharpe=0.10,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.05,
            ),
            v9_forward.VERDICT_ADOPT,
        )

    def test_adopt_only_when_the_bootstrap_p5_clears_zero(self):
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.0001,
                forward_dsharpe=0.0,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.10,
            ),
            v9_forward.VERDICT_ADOPT,
        )
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.0,
                forward_dsharpe=0.0,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.10,
            ),
            v9_forward.VERDICT_CANDIDATE,
        )

    def test_close_beats_adopt(self):
        self.assertEqual(
            v9_forward.verdict_for(
                boot_p5=0.9,
                forward_dsharpe=-0.31,
                forward_cagr_inc=0.10,
                forward_cagr_cand=0.10,
            ),
            v9_forward.VERDICT_CLOSE,
        )


class NoPeekingTests(SimpleTestCase):
    def test_before_the_interim_date_nothing_is_computed(self):
        report = v9_forward.evaluate_forward(
            _equity(10), _equity(10, seed=1), start=START, n_boot=50
        )
        self.assertEqual(report["stage"], v9_forward.STAGE_NOT_DUE)
        self.assertEqual(report["verdict"], v9_forward.VERDICT_NOT_DUE)
        self.assertEqual(report["sessions"], 10)
        self.assertEqual(report["sessions_to_interim"], 116)
        self.assertEqual(report["sessions_to_decision"], 242)
        for key in (
            "incumbent",
            "candidate",
            "forward_dsharpe",
            "extended_bootstrap",
            "live_sharpe",
        ):
            self.assertNotIn(key, report)

    def test_interim_read_is_recorded_not_acted_on(self):
        report = v9_forward.evaluate_forward(
            _equity(126), _equity(126, seed=1), start=START, n_boot=50
        )
        self.assertEqual(report["stage"], v9_forward.STAGE_INTERIM)
        self.assertEqual(report["verdict"], v9_forward.VERDICT_RECORDED)
        self.assertIn("incumbent", report)
        self.assertIn("candidate", report)
        self.assertIn("forward_dsharpe", report)
        self.assertIn("extended_bootstrap", report)
        self.assertEqual(report["sessions_to_decision"], 126)

    def test_decision_read_applies_the_rule(self):
        report = v9_forward.evaluate_forward(
            _equity(252), _equity(252, seed=1), start=START, n_boot=50
        )
        self.assertEqual(report["stage"], v9_forward.STAGE_DECISION)
        self.assertEqual(report["sessions_to_decision"], 0)
        expected = v9_forward.verdict_for(
            boot_p5=report["extended_bootstrap"]["p5"],
            forward_dsharpe=report["forward_dsharpe"],
            forward_cagr_inc=report["incumbent"]["cagr"],
            forward_cagr_cand=report["candidate"]["cagr"],
        )
        self.assertEqual(report["verdict"], expected)

    def test_forward_dsharpe_is_candidate_minus_incumbent(self):
        report = v9_forward.evaluate_forward(
            _equity(126, seed=0, drift=0.0005),
            _equity(126, seed=0, drift=0.0020),
            start=START,
            n_boot=50,
        )
        self.assertGreater(report["forward_dsharpe"], 0.0)

    def test_live_sharpe_is_reported_when_live_returns_exist(self):
        live = pd.Series(
            np.random.default_rng(3).normal(0.001, 0.01, 60),
            index=pd.bdate_range("2026-12-28", periods=60),
        )
        report = v9_forward.evaluate_forward(
            _equity(126), _equity(126, seed=1), start=START, live_returns=live, n_boot=50
        )
        self.assertIsNotNone(report["live_sharpe"])
        self.assertIsInstance(report["live_sharpe"], float)

    def test_live_sharpe_is_none_without_live_returns(self):
        report = v9_forward.evaluate_forward(
            _equity(126), _equity(126, seed=1), start=START, n_boot=50
        )
        self.assertIsNone(report["live_sharpe"])


class LiveReturnsTests(SimpleTestCase):
    def test_fewer_than_two_points_is_none(self):
        self.assertIsNone(v9_forward.live_returns_from_equity([]))
        self.assertIsNone(
            v9_forward.live_returns_from_equity([(date(2026, 12, 28), 100.0)])
        )

    def test_returns_are_daily_pct_changes(self):
        series = v9_forward.live_returns_from_equity(
            [
                (date(2026, 12, 28), 100.0),
                (date(2026, 12, 29), 110.0),
                (date(2026, 12, 30), 99.0),
            ]
        )
        self.assertEqual(len(series), 2)
        self.assertAlmostEqual(float(series.iloc[0]), 0.10, places=9)
        self.assertAlmostEqual(float(series.iloc[1]), -0.10, places=9)


class SessionsSinceTests(TestCase):
    def test_counts_spy_sessions_on_or_after_the_start(self):
        spy = Stock.objects.create(ticker="SPY")
        for day in (date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29)):
            PriceData.objects.create(
                stock=spy,
                date=day,
                open_price=1,
                high=1,
                low=1,
                close=1,
                volume=1,
            )
        self.assertEqual(v9_forward.sessions_since(START), 2)
        self.assertEqual(v9_forward.sessions_since(date(2026, 12, 30)), 0)


class ForwardCommandTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.v9_forward_start = None
        self.settings.v9_portfolio = None
        self.settings.save()

    def _extended(self, sessions: int):
        dates = pd.bdate_range("2026-12-28", periods=sessions)
        close = pd.DataFrame(1.0, index=dates, columns=["AAA"])
        panel = V8Panel(close=close, high=close, low=close, volume=close)
        info = {
            "sessions": sessions,
            "first": str(dates[0].date()),
            "last": str(dates[-1].date()),
            "csv_last": "2026-12-24",
            "tail_sessions": sessions,
        }
        return panel, {}, info

    def test_command_without_a_start_says_not_started(self):
        out = StringIO()
        call_command("v9_forward_report", "--json", stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["stage"], "not_due")
        self.assertEqual(payload["verdict"], "not_due")
        self.assertIsNone(payload["forward_start"])
        self.assertIn("first V9 paper cycle", payload["message"])

    def test_command_without_a_start_text_says_not_started(self):
        out = StringIO()
        call_command("v9_forward_report", stdout=out)
        self.assertIn("not started", out.getvalue())

    def test_command_reports_not_due_without_computing(self):
        self.settings.v9_forward_start = START
        self.settings.save()
        out = StringIO()
        with mock.patch.object(
            v9_forward_module(), "load_extended", return_value=self._extended(10)
        ):
            call_command("v9_forward_report", "--json", stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["stage"], "not_due")
        self.assertEqual(payload["sessions"], 10)
        self.assertEqual(payload["sessions_to_interim"], 116)
        self.assertNotIn("incumbent", payload)

    def test_command_text_names_the_stage(self):
        self.settings.v9_forward_start = START
        self.settings.save()
        out = StringIO()
        with mock.patch.object(
            v9_forward_module(), "load_extended", return_value=self._extended(10)
        ):
            call_command("v9_forward_report", stdout=out)
        text = out.getvalue()
        self.assertIn("V9 forward test", text)
        self.assertIn("not due", text)

    def test_command_without_a_panel_says_so(self):
        self.settings.v9_forward_start = START
        self.settings.save()
        err = StringIO()
        with mock.patch.object(
            v9_forward_module(),
            "load_extended",
            side_effect=ValueError("no live price panel"),
        ):
            call_command("v9_forward_report", stderr=err)
        self.assertIn("no live price panel", err.getvalue())

    def test_command_unknown_portfolio_says_so(self):
        self.settings.v9_forward_start = START
        self.settings.save()
        err = StringIO()
        call_command("v9_forward_report", "--portfolio", "nope", stderr=err)
        self.assertIn("portfolio not found", err.getvalue())

    def test_command_at_the_decision_date_applies_the_rule(self):
        self.settings.v9_forward_start = START
        self.settings.save()
        out = StringIO()
        inc = _equity(252, seed=0, drift=0.0005)
        cand = _equity(252, seed=0, drift=0.0020)
        fake = mock.Mock(equity=inc)
        fake_cand = mock.Mock(equity=cand)
        with mock.patch.object(
            v9_forward_module(), "load_extended", return_value=self._extended(252)
        ), mock.patch(
            "trading.services.strategy_v8.replay", return_value=fake
        ), mock.patch(
            "trading.services.strategy_v9.replay_v9", return_value=fake_cand
        ):
            call_command("v9_forward_report", "--json", stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["stage"], "decision")
        self.assertIn("extended_bootstrap", payload)
        self.assertIn(
            payload["verdict"],
            (
                v9_forward.VERDICT_ADOPT,
                v9_forward.VERDICT_CLOSE,
                v9_forward.VERDICT_CANDIDATE,
            ),
        )


def v9_forward_module():
    """The module the command reads ``load_extended`` from."""

    from trading.services import v8_extended

    return v8_extended
