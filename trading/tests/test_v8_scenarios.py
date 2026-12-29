"""V8 scenarios: windows on the published 2017-2025 curve.

The simulator's V8 scenarios (flat regime, long defensive stretch, drawdown,
rebalance day) are slices of the published book, not fresh windows: the four
beta caps are estimated on the 2017-2025 sample, so ``run_window`` on the same
dates is a different book.  These tests pin the slice path, the info block it
recomputes, the API contract and the page wiring.
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest import mock

import numpy as np
import pandas as pd
from django.urls import reverse

from trading.models import SimulationRun, SystemSettings
from trading.services import v8_simulator
from trading.services.strategy_v8 import V8Panel, stats
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool

TICKERS = ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")
REFS = ("SPY", "QQQ", "HYG", "IWM")


def _walk(rng, sessions, drift, vol):
    steps = rng.normal(drift, vol, sessions)
    return 200.0 * np.exp(np.cumsum(steps))


def _panel(sessions=760):
    rng = np.random.default_rng(20260102)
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


class ScenarioCatalogTests(TestCase):
    def test_the_four_scenarios_are_listed_with_their_end_dates(self):
        rows = v8_simulator.scenario_list()

        self.assertEqual(
            [r["key"] for r in rows], ["flat", "defensive", "drawdown", "rebalance"]
        )
        for row in rows:
            self.assertEqual(row["end"], row["start"] + timedelta(days=row["days"]))
            self.assertTrue(row["label"])
            self.assertTrue(row["description"])
            self.assertTrue(row["look_for"])

    def test_scenario_lookup_returns_a_copy(self):
        found = v8_simulator.scenario("flat")

        self.assertEqual(found["key"], "flat")
        found["label"] = "changed"
        self.assertNotEqual(v8_simulator.scenario("flat")["label"], "changed")
        self.assertIsNone(v8_simulator.scenario("nope"))

    def test_scenarios_need_the_research_csv_panel(self):
        self.assertFalse(v8_simulator.scenarios_available())

    def test_the_rebalance_scenario_names_the_largest_turnover_rebalance(self):
        row = v8_simulator.scenario("rebalance")

        self.assertEqual(row["start"], date(2023, 12, 15))
        self.assertIn("4.78x", row["description"])


class PublishedSliceTests(TestCase):
    """A slice of the published replay, not a fresh book on the window."""

    def setUp(self):
        self.panel, self.references = _panel()
        self.start = self.panel.dates[v8_simulator.WARMUP_SESSIONS].date()
        self.end = self.panel.dates[-1].date()
        for name, value in (
            ("PUBLISHED_START", self.start),
            ("PUBLISHED_END", self.end),
        ):
            patcher = mock.patch.object(v8_simulator, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        v8_simulator._PUBLISHED.update(key=None, replay=None, close=None, references=None)
        self.addCleanup(
            v8_simulator._PUBLISHED.update,
            key=None,
            replay=None,
            close=None,
            references=None,
        )

    def _slice(self, start=None, end=None, **kwargs):
        return v8_simulator.run_published_slice(
            start or self.start,
            end or self.end,
            100_000.0,
            panel=self.panel,
            references=self.references,
            **kwargs,
        )

    def test_full_published_window_reproduces_the_engine_info(self):
        out = self._slice()
        result, _, _ = v8_simulator._published_replay(self.panel, self.references)

        self.assertEqual(out["mode"], "published")
        self.assertIsNone(out["scenario"])
        self.assertTrue(out["info"]["published"])
        self.assertEqual(out["info"]["rebalances"], result.info["rebalances"])
        self.assertAlmostEqual(
            out["info"]["avg_gross"], round(result.info["avg_gross"], 3), places=3
        )
        self.assertAlmostEqual(
            out["info"]["turnover_per_rebal"],
            round(float(result.info["turnover_per_rebal"]), 3),
            places=3,
        )
        self.assertAlmostEqual(
            out["info"]["peak_lev"], round(float(result.info["peak_lev"]), 3), places=3
        )

    def test_a_slice_is_the_published_curve_not_a_fresh_window(self):
        mid = self.panel.dates[v8_simulator.WARMUP_SESSIONS + 120].date()
        out = self._slice(mid, self.end)
        result, _, _ = v8_simulator._published_replay(self.panel, self.references)
        published = result.equity.loc[pd.Timestamp(mid) : pd.Timestamp(self.end)]
        expected = float(published.iloc[-1] / published.iloc[0])

        self.assertAlmostEqual(
            out["final_equity"] / out["initial_capital"], expected, places=6
        )
        fresh = v8_simulator.run_window(
            mid, self.end, 100_000.0, panel=self.panel, references=self.references
        )
        self.assertNotAlmostEqual(
            out["final_equity"], fresh["final_equity"], places=2
        )

    def test_scenario_key_names_the_run(self):
        out = self._slice(
            self.panel.dates[v8_simulator.WARMUP_SESSIONS + 120].date(),
            self.end,
            scenario_key="flat",
        )

        self.assertEqual(out["scenario"], "flat")
        self.assertIn("flat regime", out["name"])
        self.assertEqual(out["strategy"], "v8")

    def test_window_outside_the_published_range_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self._slice(date(2019, 1, 1), date(2019, 6, 1))

    def test_window_past_the_published_end_is_clipped(self):
        out = self._slice(self.start, self.end + timedelta(days=365))

        self.assertEqual(out["end_date"], self.end.isoformat())

    def test_the_published_replay_is_cached(self):
        with mock.patch.object(
            v8_simulator, "replay", wraps=v8_simulator.replay
        ) as replay:
            self._slice()
            self._slice(self.start, self.panel.dates[-30].date())

        self.assertEqual(replay.call_count, 1)


class SliceDrawdownTests(TestCase):
    """A slice that opens at its peak must count the drop from that peak."""

    def test_stats_counts_the_opening_equity_as_a_peak(self):
        r = pd.Series([-0.20, 0.125], index=pd.bdate_range("2024-01-02", periods=2))

        self.assertAlmostEqual(stats(r)["maxdd"], -0.20, places=9)

    def test_stats_keeps_the_drawdown_from_a_later_peak(self):
        r = pd.Series([0.10, -0.50, 0.10], index=pd.bdate_range("2024-01-02", periods=3))

        self.assertAlmostEqual(stats(r)["maxdd"], -0.50, places=9)


class ScenarioApiTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.url = reverse("trading:api_run_v8_simulation")

    def _payload(self, **overrides):
        payload = {
            "strategy": "v8",
            "name": "V8 flat regime (2021-09-08 +373s)",
            "initial_capital": 250_000.0,
            "final_equity": 250_075.0,
            "total_return_pct": 0.03,
            "total_return_usd": 75.0,
            "benchmark_return_pct": 1.0,
            "alpha_pct": -0.97,
            "win_rate_pct": 50.0,
            "total_trades": 75,
            "winning_trades": 38,
            "losing_trades": 37,
            "max_drawdown_pct": -24.7,
            "cagr_pct": 0.02,
            "sharpe": 0.154,
            "sortino_ratio": None,
            "vol_pct": 12.0,
            "duration_days": 373,
            "start_date": "2021-09-08",
            "end_date": "2023-03-02",
            "equity_curve": [{"date": "2021-09-08", "equity": 250_000.0}],
            "trade_log": [],
            "info": {"rebalances": 75, "published": True},
            "mode": "published",
            "scenario": "flat",
        }
        payload.update(overrides)
        return payload

    def test_a_scenario_runs_without_a_start_date(self):
        with (
            mock.patch.object(v8_simulator, "scenarios_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "run_published_slice",
                return_value=self._payload(),
            ) as run,
        ):
            response = self.client.post(
                self.url, {"scenario": "flat", "initial_capital": "250000"}
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["result"]["scenario"], "flat")
        run.assert_called_once()
        args = run.call_args[0]
        self.assertEqual(args[0], date(2021, 9, 8))
        self.assertEqual(args[1], date(2023, 3, 2))
        self.assertEqual(run.call_args[1]["scenario_key"], "flat")
        stored = SimulationRun.objects.get(pk=body["result"]["simulation_id"])
        self.assertEqual(stored.strategy, "v8")
        self.assertEqual(stored.start_date, date(2021, 9, 8))
        self.assertEqual(stored.end_date, date(2023, 3, 2))

    def test_a_scenario_ignores_a_supplied_start_date(self):
        with (
            mock.patch.object(v8_simulator, "scenarios_available", return_value=True),
            mock.patch.object(
                v8_simulator, "run_published_slice", return_value=self._payload()
            ) as run,
        ):
            self.client.post(
                self.url,
                {"scenario": "flat", "start_date": "2024-01-02", "duration_days": "30"},
            )

        self.assertEqual(run.call_args[0][0], date(2021, 9, 8))

    def test_unknown_scenario_is_400(self):
        response = self.client.post(self.url, {"scenario": "nope"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("Unknown scenario", response.json()["error"])

    def test_scenario_with_v9_is_400(self):
        settings = SystemSettings.get_settings()
        settings.v9_enabled = True
        settings.save()

        response = self.client.post(self.url, {"scenario": "flat", "strategy": "v9"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("v8", response.json()["error"])

    def test_scenario_without_the_csv_panel_says_so(self):
        response = self.client.post(self.url, {"scenario": "flat"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("research CSV panel", response.json()["error"])


class ScenarioPageTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)

    def test_the_page_offers_the_scenarios_when_the_csv_panel_is_staged(self):
        with mock.patch.object(v8_simulator, "scenarios_available", return_value=True):
            html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        for key in ("flat", "defensive", "drawdown", "rebalance"):
            self.assertIn(f'data-scenario="{key}"', html)
        self.assertIn("V8 scenarios", html)
        self.assertIn('data-start="2021-09-08"', html)

    def test_the_page_hides_the_scenarios_without_the_csv_panel(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertNotIn("data-scenario=", html)
