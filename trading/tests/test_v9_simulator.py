"""The V9 simulator path: the paper candidate replays through the same window
machinery as V8, behind the ``v9_enabled`` flag.

V9 is V8's selection with the drawdown-gated correlation up-scale, so the
window payload must have the V8 shape and the V9 info block (multiplier,
gated rebalances) on top.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
from django.urls import reverse

from trading.models import SimulationRun, SystemSettings
from trading.services import v8_simulator
from trading.services.strategy_v8 import V8Panel
from trading.services.strategy_v9 import DEFAULT_V9_CONFIG, replay_v9
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool

TICKERS = ("AAA", "BBB", "CCC", "DDD", "EEE", "FFF")
REFS = ("SPY", "QQQ", "HYG", "IWM")


def _walk(rng, sessions, drift, vol):
    steps = rng.normal(drift, vol, sessions)
    return 200.0 * np.exp(np.cumsum(steps))


def _panel(sessions=420):
    """A small synthetic panel with enough history for the 300-session vote."""

    rng = np.random.default_rng(20260101)
    dates = pd.bdate_range("2020-01-01", periods=sessions)
    close = pd.DataFrame({t: _walk(rng, sessions, 0.0006, 0.012) for t in TICKERS}, index=dates)
    panel = V8Panel(
        close=close,
        high=close * 1.01,
        low=close * 0.99,
        volume=pd.DataFrame(1_000_000.0, index=dates, columns=close.columns),
    )
    references = {t: pd.Series(_walk(rng, sessions, 0.0003, 0.008), index=dates) for t in REFS}
    return panel, references


class V9SimulatorWindowTests(TestCase):
    def setUp(self):
        self.panel, self.references = _panel()
        self.start = self.panel.dates[330].date()
        self.end = self.panel.dates[380].date()

    def _run(self, capital=100_000.0):
        return v8_simulator.run_window_v9(
            self.start,
            self.end,
            capital,
            panel=self.panel,
            references=self.references,
        )

    def test_payload_shape_matches_v8(self):
        out = self._run()
        v8 = v8_simulator.run_window(
            self.start,
            self.end,
            100_000.0,
            panel=self.panel,
            references=self.references,
        )

        self.assertEqual(out["strategy"], "v9")
        self.assertEqual(set(out), set(v8))
        self.assertEqual(out["initial_capital"], 100_000.0)
        self.assertEqual(out["equity_curve"][0]["equity"], 100_000.0)
        self.assertEqual(out["final_equity"], out["equity_curve"][-1]["equity"])
        self.assertEqual(out["duration_days"], len(out["equity_curve"]))
        self.assertTrue(np.isfinite(out["sharpe"]))
        self.assertLessEqual(out["max_drawdown_pct"], 0.0)

    def test_info_reports_the_v9_multiplier(self):
        out = self._run()

        self.assertIn("gated_rebalances", out["info"])
        self.assertIn("avg_multiplier", out["info"])
        self.assertGreaterEqual(out["info"]["avg_multiplier"], DEFAULT_V9_CONFIG.lo)
        self.assertLessEqual(out["info"]["avg_multiplier"], DEFAULT_V9_CONFIG.hi)
        self.assertLessEqual(out["info"]["peak_lev"], DEFAULT_V9_CONFIG.lev + 1e-9)

    def test_warmup_prefix_reproduces_the_full_panel_replay(self):
        out = self._run()
        mask = self.panel.dates <= pd.Timestamp(self.end)
        full = replay_v9(
            V8Panel(
                close=self.panel.close.loc[mask],
                high=self.panel.high.loc[mask],
                low=self.panel.low.loc[mask],
                volume=self.panel.volume.loc[mask],
            ),
            {k: v.loc[mask] for k, v in self.references.items()},
            DEFAULT_V9_CONFIG,
            start=str(self.start),
        )
        window = full.equity.loc[pd.Timestamp(self.start) : pd.Timestamp(self.end)]
        expected = float(window.iloc[-1] / window.iloc[0])

        self.assertAlmostEqual(out["final_equity"] / out["initial_capital"], expected, places=6)

    def test_window_with_no_sessions_is_a_value_error(self):
        with self.assertRaises(ValueError):
            v8_simulator.run_window_v9(
                date(2019, 1, 1),
                date(2019, 1, 5),
                100_000.0,
                panel=self.panel,
                references=self.references,
            )


def _v9_payload():
    return {
        "strategy": "v9",
        "name": "V9 (2024-01-02 +124s)",
        "initial_capital": 250_000.0,
        "final_equity": 300_000.0,
        "total_return_pct": 20.0,
        "total_return_usd": 50_000.0,
        "benchmark_return_pct": 10.0,
        "alpha_pct": 10.0,
        "win_rate_pct": 60.0,
        "total_trades": 25,
        "winning_trades": 15,
        "losing_trades": 10,
        "max_drawdown_pct": -12.5,
        "cagr_pct": 45.0,
        "sharpe": 1.5,
        "sortino_ratio": None,
        "vol_pct": 30.0,
        "duration_days": 124,
        "start_date": "2024-01-02",
        "end_date": "2024-06-28",
        "equity_curve": [{"date": "2024-01-02", "equity": 250_000.0}],
        "trade_log": [{"date": "2024-01-02", "ticker": "AAA", "weight_pct": 50.0}],
        "info": {"rebalances": 25, "avg_multiplier": 1.02, "gated_rebalances": 3},
    }


class V9SimulatorApiTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.url = reverse("trading:api_run_v8_simulation")
        self.settings = SystemSettings.get_settings()

    def _post(self, payload):
        return self.client.post(self.url, payload)

    def _set_flag(self, on):
        self.settings.v9_enabled = on
        self.settings.save()

    def test_v9_is_refused_while_the_flag_is_off(self):
        self._set_flag(False)

        response = self._post(
            {"start_date": "2024-01-02", "duration_days": "30", "strategy": "v9"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("v9_enabled", response.json()["error"])

    def test_unknown_strategy_is_400(self):
        response = self._post(
            {"start_date": "2024-01-02", "duration_days": "30", "strategy": "v10"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("strategy", response.json()["error"])

    def test_v9_run_is_stored_with_strategy_v9(self):
        self._set_flag(True)
        payload = _v9_payload()
        with (
            mock.patch.object(v8_simulator, "panel_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
            mock.patch.object(
                v8_simulator, "run_window_v9", return_value=dict(payload)
            ) as run9,
            mock.patch.object(v8_simulator, "run_window") as run8,
        ):
            response = self._post(
                {
                    "start_date": "2024-01-02",
                    "duration_days": "180",
                    "initial_capital": "250000",
                    "strategy": "v9",
                }
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["result"]["strategy"], "v9")
        run9.assert_called_once()
        run8.assert_not_called()
        stored = SimulationRun.objects.get(pk=body["result"]["simulation_id"])
        self.assertEqual(stored.strategy, "v9")
        self.assertEqual(stored.initial_capital, Decimal("250000.00"))

    def test_default_strategy_is_still_v8(self):
        payload = _v9_payload()
        payload["strategy"] = "v8"
        with (
            mock.patch.object(v8_simulator, "panel_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
            mock.patch.object(v8_simulator, "run_window", return_value=dict(payload)) as run8,
            mock.patch.object(v8_simulator, "run_window_v9") as run9,
        ):
            response = self._post({"start_date": "2024-01-02", "duration_days": "180"})

        self.assertEqual(response.status_code, 200)
        run8.assert_called_once()
        run9.assert_not_called()
        stored = SimulationRun.objects.get(pk=response.json()["result"]["simulation_id"])
        self.assertEqual(stored.strategy, "v8")


class V9SimulatorPageTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.settings = SystemSettings.get_settings()

    def _set_flag(self, on):
        self.settings.v9_enabled = on
        self.settings.save()

    def _page(self):
        with (
            mock.patch.object(v8_simulator, "panel_source", return_value="csv"),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
        ):
            return self.client.get(reverse("ui:simulator")).content.decode("utf-8")

    def test_v9_option_is_hidden_while_the_flag_is_off(self):
        self._set_flag(False)

        html = self._page()

        self.assertIn('value="v8"', html)
        self.assertNotIn('value="v9"', html)

    def test_v9_option_is_offered_while_the_flag_is_on(self):
        self._set_flag(True)

        html = self._page()

        self.assertIn('value="v9"', html)
        self.assertIn("candidate", html.lower())

    def test_rerun_link_carries_the_strategy(self):
        self._set_flag(True)
        SimulationRun.objects.create(
            name="V9 (2024-01-02 +124s)",
            strategy="v9",
            start_date=date(2024, 1, 2),
            end_date=date(2024, 6, 28),
            duration_days=124,
            initial_capital=Decimal("250000.00"),
            final_equity=Decimal("300000.00"),
            total_return_pct=Decimal("20.00"),
            benchmark_return_pct=Decimal("10.00"),
            win_rate_pct=Decimal("60.00"),
            total_trades=25,
            winning_trades=15,
            losing_trades=10,
            max_drawdown_pct=Decimal("-12.50"),
            equity_curve_json="[]",
            trade_log_json="[]",
        )

        html = self._page()

        self.assertIn("strategy=v9", html)
