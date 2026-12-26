"""The V8 simulator: replay the live book over a window of the research panel.

The /simulator/ page replayed only V10.1 while the live book is V8.  These
tests pin the V8 side: the window replay, the warmup-prefix shortcut, the
bounds and the API contract.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
from django.urls import reverse

from trading.models import IndexMembership, PriceData, SimulationRun, Stock
from trading.services import v8_simulator
from trading.services.strategy_v8 import DEFAULT_V8_CONFIG, V8Panel, replay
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


class V8SimulatorWindowTests(TestCase):
    def setUp(self):
        self.panel, self.references = _panel()
        self.start = self.panel.dates[330].date()
        self.end = self.panel.dates[380].date()

    def _run(self, capital=100_000.0):
        return v8_simulator.run_window(
            self.start,
            self.end,
            capital,
            panel=self.panel,
            references=self.references,
        )

    def test_payload_shape_and_arithmetic(self):
        out = self._run()

        self.assertEqual(out["strategy"], "v8")
        self.assertEqual(out["initial_capital"], 100_000.0)
        self.assertEqual(out["equity_curve"][0]["equity"], 100_000.0)
        self.assertEqual(out["final_equity"], out["equity_curve"][-1]["equity"])
        self.assertAlmostEqual(
            out["total_return_pct"],
            (out["final_equity"] / out["initial_capital"] - 1.0) * 100.0,
            places=1,
        )
        self.assertEqual(out["duration_days"], len(out["equity_curve"]))
        self.assertEqual(out["start_date"], self.panel.dates[330].date().isoformat())
        self.assertEqual(out["end_date"], self.panel.dates[380].date().isoformat())
        self.assertTrue(np.isfinite(out["sharpe"]))
        self.assertLessEqual(out["max_drawdown_pct"], 0.0)

    def test_trade_log_is_the_target_book(self):
        out = self._run()

        self.assertTrue(out["trade_log"])
        row = out["trade_log"][0]
        self.assertEqual(set(row), {"date", "ticker", "weight_pct", "price", "gross_pct"})
        self.assertIn(row["ticker"], TICKERS)
        self.assertGreater(row["weight_pct"], 0.0)
        self.assertGreater(row["gross_pct"], 0.0)
        self.assertEqual(out["total_trades"], out["info"]["rebalances"])

    def test_warmup_prefix_reproduces_the_full_panel_replay(self):
        """The 300-session prefix must give the same window as the whole panel."""

        out = self._run()
        mask = self.panel.dates <= pd.Timestamp(self.end)
        full = replay(
            V8Panel(
                close=self.panel.close.loc[mask],
                high=self.panel.high.loc[mask],
                low=self.panel.low.loc[mask],
                volume=self.panel.volume.loc[mask],
            ),
            {k: v.loc[mask] for k, v in self.references.items()},
            DEFAULT_V8_CONFIG,
            start=str(self.start),
        )
        window = full.equity.loc[pd.Timestamp(self.start) : pd.Timestamp(self.end)]
        expected = float(window.iloc[-1] / window.iloc[0])

        self.assertAlmostEqual(out["final_equity"] / out["initial_capital"], expected, places=6)

    def test_window_with_no_sessions_is_a_value_error(self):
        with self.assertRaises(ValueError):
            v8_simulator.run_window(
                date(2019, 1, 1),
                date(2019, 1, 5),
                100_000.0,
                panel=self.panel,
                references=self.references,
            )


class V8SimulatorBoundsTests(TestCase):
    def test_bounds_read_the_staged_csv_dates(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stage_a").mkdir()
            (root / "tsmom").mkdir()
            (root / "refs").mkdir()
            dates = pd.bdate_range("2020-01-01", periods=400)
            frame = pd.DataFrame(
                {
                    "date": dates.strftime("%Y-%m-%d"),
                    "close": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "volume": 1000.0,
                }
            )
            frame.to_csv(root / "stage_a" / "AAA.csv", index=False)
            (root / "refs" / "membership.csv").write_text(
                "ticker,start_date,end_date\nAAA,2020-01-01,\n", encoding="utf-8"
            )

            out = v8_simulator.bounds(str(root))

        self.assertEqual(out["max"], dates[-1].date())
        self.assertEqual(out["min"], dates[v8_simulator.WARMUP_SESSIONS - 1].date())

    def test_bounds_use_the_union_of_every_file(self):
        """A file that starts later must not push the earliest start forward.

        The staged files do not share a first session (``A.csv`` starts
        2016-01-04, ``AAL.csv`` 2015-01-02), so reading one file put the
        earliest start a year late and rejected the 2017-01-03 window that
        reproduces the published headline.
        """

        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stage_a").mkdir()
            (root / "tsmom").mkdir()
            (root / "refs").mkdir()
            long = pd.bdate_range("2020-01-01", periods=400)
            short = long[100:]
            for name, dates in (("AAA.csv", long), ("BBB.csv", short)):
                pd.DataFrame(
                    {
                        "date": dates.strftime("%Y-%m-%d"),
                        "close": 100.0,
                        "high": 101.0,
                        "low": 99.0,
                        "volume": 1000.0,
                    }
                ).to_csv(root / "stage_a" / name, index=False)
            (root / "refs" / "membership.csv").write_text(
                "ticker,start_date,end_date\nAAA,2020-01-01,\n", encoding="utf-8"
            )

            out = v8_simulator.bounds(str(root))

        self.assertEqual(out["min"], long[v8_simulator.WARMUP_SESSIONS - 1].date())
        self.assertEqual(out["max"], long[-1].date())

    def test_panel_available_is_false_without_the_csv_panel(self):
        self.assertFalse(v8_simulator.panel_available())


def _write_db(panel, references):
    """Store ``panel`` and ``references`` as PriceData rows (the live panel)."""

    stocks = {}
    for ticker in list(panel.close.columns) + list(references):
        stocks[ticker], _ = Stock.objects.get_or_create(
            ticker=ticker, defaults={"name": ticker}
        )
    rows = []
    for ticker in panel.close.columns:
        for day in panel.dates:
            close = float(panel.close.at[day, ticker])
            rows.append(
                PriceData(
                    stock=stocks[ticker],
                    date=day.date(),
                    open_price=Decimal(str(round(close, 4))),
                    high=Decimal(str(round(float(panel.high.at[day, ticker]), 4))),
                    low=Decimal(str(round(float(panel.low.at[day, ticker]), 4))),
                    close=Decimal(str(round(close, 4))),
                    adjusted_close=Decimal(str(round(close, 4))),
                    volume=int(panel.volume.at[day, ticker]),
                    session_kind=PriceData.SESSION_RTH,
                    close_minute_et=960,
                )
            )
    for ticker, series in references.items():
        for day, close in series.items():
            value = Decimal(str(round(float(close), 4)))
            rows.append(
                PriceData(
                    stock=stocks[ticker],
                    date=day.date(),
                    open_price=value,
                    high=value,
                    low=value,
                    close=value,
                    adjusted_close=value,
                    volume=1_000_000,
                    session_kind=PriceData.SESSION_RTH,
                    close_minute_et=960,
                )
            )
    PriceData.objects.bulk_create(rows, batch_size=1000)
    IndexMembership.objects.bulk_create(
        [
            IndexMembership(ticker=ticker, start_date=panel.dates[0].date())
            for ticker in panel.close.columns
        ]
    )


class V8SimulatorDbFallbackTests(TestCase):
    """A server without the research CSVs replays the live book's own panel.

    Render never had ``data/stage_a`` staged, so the simulator hid the V8
    option there.  The stored price table is the panel the daemon trades, so it
    is the fallback source.
    """

    def setUp(self):
        v8_simulator._DB_CACHE.update(at=0.0, panel=None, references=None)
        self.addCleanup(
            v8_simulator._DB_CACHE.update, at=0.0, panel=None, references=None
        )
        self.panel, self.references = _panel()
        _write_db(self.panel, self.references)

    def test_panel_source_falls_back_to_the_stored_price_table(self):
        self.assertEqual(v8_simulator.panel_source(), v8_simulator.SOURCE_DB)
        self.assertTrue(v8_simulator.panel_available())

    def test_bounds_read_the_stored_panel_dates(self):
        panel, _ = v8_simulator._db_panel()

        out = v8_simulator.bounds()

        self.assertEqual(out["max"], panel.dates[-1].date())
        self.assertEqual(
            out["min"], panel.dates[v8_simulator.WARMUP_SESSIONS - 1].date()
        )

    def test_load_sim_panel_returns_the_live_engine_panel(self):
        panel, references = v8_simulator.load_sim_panel()

        self.assertEqual(list(panel.close.columns), list(self.panel.close.columns))
        self.assertIsNotNone(panel.member)
        self.assertEqual(set(references), set(REFS))

    def test_run_window_replays_the_stored_panel(self):
        bounds = v8_simulator.bounds()

        out = v8_simulator.run_window(bounds["min"], bounds["max"], 100_000.0)

        self.assertEqual(out["strategy"], "v8")
        self.assertEqual(out["start_date"], bounds["min"].isoformat())
        self.assertEqual(out["end_date"], bounds["max"].isoformat())
        self.assertGreater(out["total_trades"], 0)

    def test_simulator_page_offers_v8_when_only_the_db_panel_exists(self):
        enable_dev_tool(self.client)
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn('value="v8"', html)
        self.assertIn("stored price panel", html)


class V8SimulatorApiTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.url = reverse("trading:api_run_v8_simulation")

    def _post(self, payload):
        return self.client.post(self.url, payload)

    def test_get_is_405(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_missing_start_date_is_400(self):
        response = self._post({})

        self.assertEqual(response.status_code, 400)
        self.assertIn("Start date", response.json()["error"])

    def test_invalid_start_date_is_400(self):
        response = self._post({"start_date": "nope"})

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()["success"])

    def test_duration_out_of_range_is_400(self):
        response = self._post({"start_date": "2024-01-02", "duration_days": "0"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("duration_days", response.json()["error"])

    def test_non_positive_capital_is_400(self):
        response = self._post(
            {"start_date": "2024-01-02", "duration_days": "30", "initial_capital": "0"}
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("initial_capital", response.json()["error"])

    def test_unstaged_panel_says_so(self):
        response = self._post({"start_date": "2024-01-02", "duration_days": "30"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("research panel", response.json()["error"])

    def test_start_before_the_warmup_is_400(self):
        with (
            mock.patch.object(v8_simulator, "panel_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
        ):
            response = self._post({"start_date": "2016-01-04", "duration_days": "30"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("2017-03-13", response.json()["error"])

    def test_success_stores_a_v8_run(self):
        payload = {
            "strategy": "v8",
            "name": "V8 (2024-01-02 +124s)",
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
            "info": {"rebalances": 25},
        }
        with (
            mock.patch.object(v8_simulator, "panel_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
            mock.patch.object(v8_simulator, "run_window", return_value=dict(payload)) as run,
        ):
            response = self._post(
                {"start_date": "2024-01-02", "duration_days": "180", "initial_capital": "250000"}
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["result"]["strategy"], "v8")
        self.assertIn("simulation_id", body["result"])
        run.assert_called_once()
        stored = SimulationRun.objects.get(pk=body["result"]["simulation_id"])
        self.assertEqual(stored.strategy, "v8")
        self.assertEqual(stored.end_date, date(2024, 6, 28))
        self.assertEqual(stored.total_trades, 25)
        self.assertEqual(stored.initial_capital, Decimal("250000.00"))

    def test_window_is_clipped_at_the_last_panel_session(self):
        payload = {
            "strategy": "v8",
            "name": "V8 (2026-12-01 +13s)",
            "initial_capital": 1000.0,
            "final_equity": 1010.0,
            "total_return_pct": 1.0,
            "total_return_usd": 10.0,
            "benchmark_return_pct": 0.5,
            "alpha_pct": 0.5,
            "win_rate_pct": 50.0,
            "total_trades": 1,
            "winning_trades": 1,
            "losing_trades": 0,
            "max_drawdown_pct": 0.0,
            "cagr_pct": 1.0,
            "sharpe": 0.1,
            "sortino_ratio": None,
            "vol_pct": 1.0,
            "duration_days": 13,
            "start_date": "2026-12-01",
            "end_date": "2026-12-18",
            "equity_curve": [{"date": "2026-12-01", "equity": 1000.0}],
            "trade_log": [],
            "info": {"rebalances": 1},
        }
        with (
            mock.patch.object(v8_simulator, "panel_available", return_value=True),
            mock.patch.object(
                v8_simulator,
                "bounds",
                return_value={"min": date(2017, 3, 13), "max": date(2026, 12, 18)},
            ),
            mock.patch.object(v8_simulator, "run_window", return_value=dict(payload)) as run,
        ):
            self._post({"start_date": "2026-12-01", "duration_days": "3650"})

        self.assertEqual(run.call_args[0][1], date(2026, 12, 18))
