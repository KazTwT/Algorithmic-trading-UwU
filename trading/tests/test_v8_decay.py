"""The V8 decay monitor and its written kill criteria.

``v8_decay`` is the read-only report that answers three questions: is the live
book tracking the replay, are fills costing more than the cost model says, and
is the book still inside the $10M capacity band.  These tests pin the
thresholds, the status precedence, the maths, the daily-equity collapse, the
end-to-end report and the management command.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO

import pandas as pd
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio, Trade
from trading.models import PriceData, Stock
from trading.services import v8_decay
from trading.services.v8_friction import CAPACITY_CEILING, cost_bps_at, friction_at


class StatusAndCriteriaTests(SimpleTestCase):
    def test_overall_status_precedence(self):
        self.assertEqual(v8_decay.overall_status(["ok", "watch"]), "watch")
        self.assertEqual(v8_decay.overall_status(["watch", "kill"]), "kill")
        self.assertEqual(v8_decay.overall_status(["ok", "insufficient_data"]), "ok")
        self.assertEqual(
            v8_decay.overall_status(["insufficient_data"]), "insufficient_data"
        )
        self.assertEqual(v8_decay.overall_status([]), "insufficient_data")

    def test_criteria_table_has_the_four_written_criteria(self):
        rows = v8_decay.criteria_table()
        self.assertEqual([r["key"] for r in rows], ["K1", "K2", "K3", "K4"])
        for row in rows:
            self.assertTrue(row["watch"])
            self.assertTrue(row["kill"])
            self.assertTrue(row["minimum"])

    def test_thresholds_are_the_documented_ones(self):
        self.assertEqual(v8_decay.DRAWDOWN_WATCH_PCT, -28.0)
        self.assertEqual(v8_decay.DRAWDOWN_KILL_PCT, -35.0)
        self.assertEqual(v8_decay.TRACKING_GAP_WATCH_PP, -10.0)
        self.assertEqual(v8_decay.TRACKING_GAP_KILL_PP, -20.0)
        self.assertEqual(v8_decay.MIN_TRACKING_SESSIONS, 20)
        self.assertEqual(v8_decay.SLIPPAGE_WATCH_MULTIPLE, 2.0)
        self.assertEqual(v8_decay.SLIPPAGE_KILL_MULTIPLE, 3.0)
        self.assertEqual(v8_decay.MIN_SLIPPAGE_FILLS, 8)
        self.assertEqual(v8_decay.CAPACITY_WATCH_FRACTION, 0.8)
        self.assertEqual(v8_decay.V8_LIVE_START, date(2026, 12, 21))


class DrawdownTests(SimpleTestCase):
    def test_max_drawdown_pct(self):
        self.assertEqual(v8_decay.max_drawdown_pct([100, 110, 120]), 0.0)
        self.assertAlmostEqual(
            v8_decay.max_drawdown_pct([100, 120, 90, 130]), -25.0, places=6
        )
        self.assertEqual(v8_decay.max_drawdown_pct([]), 0.0)
        self.assertEqual(v8_decay.max_drawdown_pct([0, -5]), 0.0)

    def test_drawdown_status_boundaries(self):
        self.assertEqual(v8_decay.drawdown_status(None), "insufficient_data")
        self.assertEqual(v8_decay.drawdown_status(-27.99), "ok")
        self.assertEqual(v8_decay.drawdown_status(-28.0), "watch")
        self.assertEqual(v8_decay.drawdown_status(-34.99), "watch")
        self.assertEqual(v8_decay.drawdown_status(-35.0), "kill")


class TrackingTests(SimpleTestCase):
    def _series(self, start: date, values):
        index = pd.date_range(start=start, periods=len(values), freq="D")
        return pd.Series(values, index=index)

    def _points(self, start: date, values):
        return [
            (start + timedelta(days=i), float(v)) for i, v in enumerate(values)
        ]

    def test_fewer_than_two_points_is_insufficient(self):
        result = v8_decay.compare_live_to_backtest([], None, 100_000)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["sessions"], 0)

    def test_tracking_gap_ok_when_live_matches_replay(self):
        start = date(2026, 12, 21)
        live = self._points(start, [100_000 + i * 100 for i in range(25)])
        replay = self._series(start, [100 + i * 0.1 for i in range(25)])
        result = v8_decay.compare_live_to_backtest(live, replay, 102_400)
        self.assertEqual(result["sessions"], 25)
        self.assertAlmostEqual(result["live_return_pct"], 2.4, places=2)
        self.assertAlmostEqual(result["backtest_return_pct"], 2.4, places=2)
        self.assertEqual(result["tracking_status"], "ok")
        self.assertEqual(result["status"], "ok")

    def test_tracking_gap_watch_and_kill(self):
        start = date(2026, 12, 21)
        live = self._points(start, [100_000] * 25)
        watch_replay = self._series(start, [100 + i * 0.5 for i in range(25)])
        watch = v8_decay.compare_live_to_backtest(live, watch_replay, 100_000)
        self.assertEqual(watch["tracking_status"], "watch")

        kill_replay = self._series(start, [100 + i * 1.0 for i in range(25)])
        kill = v8_decay.compare_live_to_backtest(live, kill_replay, 100_000)
        self.assertEqual(kill["tracking_status"], "kill")
        self.assertEqual(kill["status"], "kill")

    def test_expected_gap_uses_the_friction_model(self):
        start = date(2026, 12, 21)
        live = self._points(start, [100_000] * 25)
        replay = self._series(start, [100] * 25)
        result = v8_decay.compare_live_to_backtest(live, replay, 100_000)
        drag_pp = float(friction_at(100_000)["drag_pp"])
        years = 24 / 365.25
        self.assertAlmostEqual(result["expected_gap_pp"], -drag_pp * years, places=1)
        self.assertAlmostEqual(result["gap_pp"], 0.0, places=2)

    def test_under_minimum_sessions_stays_insufficient(self):
        start = date(2026, 12, 21)
        live = self._points(start, [100_000, 101_000, 102_000])
        replay = self._series(start, [100, 101, 102])
        result = v8_decay.compare_live_to_backtest(live, replay, 102_000)
        self.assertEqual(result["tracking_status"], "insufficient_data")
        self.assertTrue(any("minimum" in r for r in result["reasons"]))

    def test_missing_replay_is_insufficient_not_a_guess(self):
        start = date(2026, 12, 21)
        live = self._points(start, [100_000 + i for i in range(25)])
        result = v8_decay.compare_live_to_backtest(live, None, 100_024)
        self.assertEqual(result["tracking_status"], "insufficient_data")
        self.assertIsNone(result["backtest_return_pct"])


class CapacityTests(SimpleTestCase):
    def test_capacity_bands(self):
        self.assertEqual(v8_decay.capacity_check(100_000)["status"], "ok")
        self.assertEqual(
            v8_decay.capacity_check(CAPACITY_CEILING * 0.8)["status"], "watch"
        )
        self.assertEqual(
            v8_decay.capacity_check(CAPACITY_CEILING)["status"], "watch"
        )
        self.assertEqual(
            v8_decay.capacity_check(CAPACITY_CEILING + 1)["status"], "kill"
        )

    def test_capacity_reports_headroom_and_cost(self):
        row = v8_decay.capacity_check(100_000)
        self.assertEqual(row["ceiling"], float(CAPACITY_CEILING))
        self.assertAlmostEqual(row["headroom"], CAPACITY_CEILING - 100_000, places=2)
        self.assertAlmostEqual(row["cost_bps"], cost_bps_at(100_000), places=2)


class DecayDatabaseTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="V8 Decay Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")

    def _snapshot(self, when, equity):
        return EquitySnapshot.objects.create(
            portfolio=self.portfolio,
            timestamp=when,
            total_equity=Decimal(str(equity)),
            cash_balance=Decimal("0.00"),
            positions_value=Decimal(str(equity)),
        )

    def _trade(self, *, day, slippage_bps, open_price=None, action="BUY"):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type=action,
            order_type="LIMIT",
            quantity=100,
            filled_quantity=100,
            price=Decimal("100.10"),
            filled_price=Decimal("100.10"),
            status="FILLED",
            source="v8",
            is_settled=True,
            decision_reference_price=Decimal("100.00"),
            decision_reference_source="rth_close",
            filled_at=datetime(day.year, day.month, day.day, 15, 0, tzinfo=timezone.UTC),
        )
        # The post_save execution-quality hook recomputes slippage_bps from the
        # decision reference and the fill; overwrite it directly so the test
        # controls the measured cost the drift maths sees.
        Trade.objects.filter(pk=trade.pk).update(
            slippage_bps=(
                Decimal(str(slippage_bps)) if slippage_bps is not None else None
            )
        )
        trade.refresh_from_db()
        if open_price is not None:
            PriceData.objects.get_or_create(
                stock=self.stock,
                date=day,
                defaults={
                    "open_price": Decimal(str(open_price)),
                    "high": Decimal(str(open_price)),
                    "low": Decimal(str(open_price)),
                    "close": Decimal(str(open_price)),
                    "volume": 1_000_000,
                },
            )
        return trade

    def test_daily_equity_collapses_to_the_last_snapshot_per_et_day(self):
        day1 = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.UTC)
        day1_late = datetime(2026, 12, 21, 21, 0, tzinfo=timezone.UTC)
        day2 = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.UTC)
        self._snapshot(day1, 100_000)
        self._snapshot(day1_late, 101_000)
        self._snapshot(day2, 102_000)

        points = v8_decay.daily_equity(self.portfolio, since=date(2026, 12, 21))
        self.assertEqual([d for d, _ in points], [date(2026, 12, 21), date(2026, 12, 22)])
        self.assertEqual([v for _, v in points], [101_000.0, 102_000.0])

    def test_daily_equity_excludes_pre_go_live_snapshots(self):
        self._snapshot(datetime(2026, 12, 18, 15, 0, tzinfo=timezone.UTC), 90_000)
        self._snapshot(datetime(2026, 12, 21, 15, 0, tzinfo=timezone.UTC), 100_000)
        points = v8_decay.daily_equity(self.portfolio, since=v8_decay.V8_LIVE_START)
        self.assertEqual(len(points), 1)
        self.assertEqual(points[0][0], date(2026, 12, 21))

    def test_slippage_drift_subtracts_the_overnight_gap(self):
        day = date(2026, 12, 22)
        for _ in range(8):
            self._trade(day=day, slippage_bps=10, open_price=100.05)
        result = v8_decay.slippage_drift(self.portfolio, None, 100_000)
        self.assertEqual(result["fills"], 8)
        self.assertEqual(result["measured"], 8)
        self.assertEqual(result["unknown"], 0)
        # 10bp vs decision close minus the 5bp close->open gap = 5bp exec cost.
        self.assertAlmostEqual(result["mean_exec_bps"], 5.0, places=2)
        self.assertAlmostEqual(result["model_bps"], cost_bps_at(100_000), places=2)
        self.assertEqual(result["status"], "ok")

    def test_slippage_drift_watch_and_kill_multiples(self):
        day = date(2026, 12, 22)
        model = cost_bps_at(100_000)
        for _ in range(8):
            self._trade(day=day, slippage_bps=model * 2.5, open_price=100.0)
        watch = v8_decay.slippage_drift(self.portfolio, None, 100_000)
        self.assertEqual(watch["status"], "watch")

        Trade.objects.all().delete()
        for _ in range(8):
            self._trade(day=day, slippage_bps=model * 4.0, open_price=100.0)
        kill = v8_decay.slippage_drift(self.portfolio, None, 100_000)
        self.assertEqual(kill["status"], "kill")

    def test_slippage_drift_unknown_share_promotes_ok_to_watch(self):
        day = date(2026, 12, 22)
        for _ in range(8):
            self._trade(day=day, slippage_bps=1, open_price=100.0)
        for _ in range(9):
            self._trade(day=day, slippage_bps=None, open_price=100.0)
        result = v8_decay.slippage_drift(self.portfolio, None, 100_000)
        self.assertEqual(result["measured"], 8)
        self.assertEqual(result["unknown"], 9)
        self.assertEqual(result["status"], "watch")
        self.assertTrue(any("measurement is broken" in r for r in result["reasons"]))

    def test_slippage_drift_without_fills_is_insufficient(self):
        result = v8_decay.slippage_drift(self.portfolio, None, 100_000)
        self.assertEqual(result["fills"], 0)
        self.assertEqual(result["status"], "insufficient_data")

    def test_evaluate_decay_end_to_end(self):
        start = date(2026, 12, 21)
        for i in range(25):
            day = start + timedelta(days=i)
            self._snapshot(
                datetime(day.year, day.month, day.day, 15, 0, tzinfo=timezone.UTC),
                100_000 + i * 100,
            )

        class _Replay:
            equity = pd.Series(
                [100 + i * 0.1 for i in range(25)],
                index=pd.date_range(start=start, periods=25, freq="D"),
            )

        class _Engine:
            def replay(self):
                return _Replay()

        report = v8_decay.evaluate_decay(
            portfolio=self.portfolio, engine=_Engine()
        )
        self.assertEqual(report["portfolio"], "V8 Decay Test")
        self.assertEqual(report["since"], "2026-12-21")
        self.assertEqual(len(report["criteria"]), 4)
        self.assertEqual([c["key"] for c in report["criteria"]], ["K1", "K2", "K3", "K4"])
        self.assertEqual(report["live_vs_backtest"]["sessions"], 25)
        self.assertEqual(report["status"], "ok")
        self.assertAlmostEqual(report["equity"], 102_400.0, places=2)

    def test_evaluate_decay_without_data_never_invents_a_number(self):
        report = v8_decay.evaluate_decay(portfolio=self.portfolio, engine=object())
        self.assertEqual(report["live_vs_backtest"]["sessions"], 0)
        self.assertEqual(report["criteria"][0]["status"], "insufficient_data")
        self.assertEqual(report["criteria"][1]["status"], "insufficient_data")
        self.assertEqual(report["criteria"][2]["status"], "insufficient_data")
        self.assertEqual(report["criteria"][3]["status"], "ok")

    def test_management_command_json(self):
        out = StringIO()
        call_command("v8_decay_report", "--json", "--no-replay", stdout=out)
        payload = json.loads(out.getvalue())
        self.assertEqual(len(payload["criteria"]), 4)
        self.assertIn("status", payload)
        self.assertIn("capacity", payload)

    def test_management_command_text(self):
        out = StringIO()
        call_command("v8_decay_report", "--no-replay", stdout=out)
        text = out.getvalue()
        self.assertIn("V8 decay report", text)
        self.assertIn("K1", text)
        self.assertIn("K4", text)
