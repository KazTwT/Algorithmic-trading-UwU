"""Tests for the live V8 dispatch host (cross-sectional momentum).

The fixture is a 322-session x 40-name panel plus the four reference series,
built from one seeded market factor so the betas are real.  It is deliberately
the smallest panel that can produce a decision: 300 sessions for the regime
vote, 260 for the warmup, 40 names for the cross-section.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock
import os

import numpy as np
import pandas as pd
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from portfolio.models import Portfolio, Position
from trading.models import IndexMembership, PriceData, Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.engine_v8 import CASH_CUSHION, MIN_UNIVERSE, V8Engine
from trading.services.market_calendar import is_trading_day
from trading.services.strategy_v8 import (
    REBAL_ANCHOR,
    V8Panel,
    cap_paths,
    replay,
)
from trading.services.v8_friction import CAPACITY_CEILING, cost_bps_at

N_SESSIONS = 322
N_NAMES = 40
END = date(2025, 6, 30)
VOLUME = 20_000_000


def _sessions(count, end=END):
    days, cursor = [], end
    while len(days) < count:
        if is_trading_day(cursor):
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _calendar_from(start, count):
    days, cursor = [], start
    while len(days) < count:
        if is_trading_day(cursor):
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _series(n_sessions=N_SESSIONS, n_names=N_NAMES, seed=7):
    """One market factor, 40 names and the four reference series."""

    rng = np.random.default_rng(seed)
    market = rng.normal(0.0004, 0.010, n_sessions)

    def path(base, beta, idio, drift=0.0):
        r = drift + beta * market + rng.normal(0.0, idio, n_sessions)
        return [float(x) for x in base * np.cumprod(1.0 + r)]

    refs = {
        "SPY": path(400.0, 1.0, 0.0),
        "QQQ": path(300.0, 1.2, 0.004),
        "HYG": path(80.0, 0.3, 0.002),
        "IWM": path(200.0, 1.1, 0.005),
    }
    names = {}
    for k in range(n_names):
        beta = 0.6 + 0.9 * (k / max(1, n_names - 1))
        drift = 0.0002 + 0.0006 * (k / max(1, n_names - 1))
        names[f"N{k:02d}"] = path(50.0 + 3.0 * k, beta, 0.012, drift)
    return names, refs


def _write(ticker, days, prices):
    stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
    PriceData.objects.bulk_create(
        [
            PriceData(
                stock=stock,
                date=day,
                open_price=round(price, 4),
                high=round(price * 1.01, 4),
                low=round(price * 0.99, 4),
                close=round(price, 4),
                adjusted_close=round(price, 4),
                volume=VOLUME,
            )
            for day, price in zip(days, prices)
        ],
        batch_size=2000,
    )
    return stock


class V8Fixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.days = _sessions(N_SESSIONS)
        names, refs = _series()
        for ticker, prices in list(names.items()) + list(refs.items()):
            _write(ticker, cls.days, prices)
        cls.portfolio = Portfolio.objects.create(
            name="V8 Test",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )

    def setUp(self):
        cache.clear()

    def engine(self, decision_date=None, config=None, portfolio=None, settings=None):
        return V8Engine(
            portfolio=self.portfolio if portfolio is None else portfolio,
            settings=settings if settings is not None else SystemSettings.get_settings(),
            config=config,
            decision_date=decision_date or self.days[-1],
        )


class V8EnginePanelTests(V8Fixture):
    def test_reference_tickers_are_not_in_the_cross_section(self):
        """The backtest panel excludes SPY/QQQ/HYG/IWM; so must the live one."""
        panel = self.engine().load_panel()
        for ticker in ("SPY", "QQQ", "HYG", "IWM"):
            self.assertNotIn(ticker, panel.close.columns)
        self.assertEqual(panel.close.shape[1], N_NAMES)

    def test_non_rth_bar_is_dropped(self):
        stock = Stock.objects.get(ticker="N00")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            session_kind=PriceData.SESSION_OVERNIGHT
        )
        cache.clear()
        panel = self.engine().load_panel()
        self.assertTrue(np.isnan(panel.close.loc[pd.Timestamp(self.days[-1]), "N00"]))
        self.assertTrue(np.isfinite(panel.close.loc[pd.Timestamp(self.days[-2]), "N00"]))

    def test_non_positive_adjusted_close_is_dropped(self):
        stock = Stock.objects.get(ticker="N01")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            adjusted_close=Decimal("0")
        )
        cache.clear()
        panel = self.engine().load_panel()
        self.assertTrue(np.isnan(panel.close.loc[pd.Timestamp(self.days[-1]), "N01"]))

    def test_high_low_and_volume_are_put_on_the_adjusted_scale(self):
        stock = Stock.objects.get(ticker="N02")
        row = PriceData.objects.get(stock=stock, date=self.days[-1])
        row.adjusted_close = row.close * 2
        row.save(update_fields=["adjusted_close"])
        cache.clear()
        panel = self.engine().load_panel()
        day = pd.Timestamp(self.days[-1])
        self.assertAlmostEqual(panel.close.loc[day, "N02"], float(row.adjusted_close), places=4)
        self.assertAlmostEqual(panel.high.loc[day, "N02"], float(row.high) * 2, places=4)
        self.assertAlmostEqual(panel.low.loc[day, "N02"], float(row.low) * 2, places=4)
        self.assertAlmostEqual(panel.volume.loc[day, "N02"], VOLUME / 2, places=0)

    def test_data_key_changes_when_a_bar_is_added(self):
        engine = self.engine()
        before = engine._data_key()
        stock, _ = Stock.objects.get_or_create(ticker="ZZZ", defaults={"name": "ZZZ"})
        PriceData.objects.create(
            stock=stock,
            date=self.days[-1],
            open_price=Decimal("10"),
            high=Decimal("10"),
            low=Decimal("10"),
            close=Decimal("10"),
            adjusted_close=Decimal("10"),
            volume=1000,
        )
        self.assertNotEqual(engine._data_key(), before)

    def test_data_key_changes_when_a_bar_is_corrected_to_rth(self):
        """A provenance fix changes no price, so it needs its own fingerprint."""
        engine = self.engine()
        stock = Stock.objects.get(ticker="N00")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            session_kind=PriceData.SESSION_OVERNIGHT
        )
        before = engine._data_key()
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            session_kind=PriceData.SESSION_RTH
        )
        self.assertNotEqual(engine._data_key(), before)

    def test_data_key_changes_when_a_legacy_bar_is_marked_overnight(self):
        """unknown -> overnight drops the bar from the panel; the key must move."""
        engine = self.engine()
        before = engine._data_key()
        stock = Stock.objects.get(ticker="N00")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            session_kind=PriceData.SESSION_OVERNIGHT
        )
        self.assertNotEqual(engine._data_key(), before)

    def test_panel_is_cached_by_data_key(self):
        engine = self.engine()
        first = engine.load_panel()
        with CaptureQueriesContext(connection) as ctx:
            second = engine.load_panel()
        # Two aggregate queries on a disk-cache hit: the PriceData fingerprint
        # and the IndexMembership fingerprint.  No row-level read of the panel.
        self.assertEqual(len(ctx), 2)
        pd.testing.assert_frame_equal(second.close, first.close)

    def test_panel_is_not_kept_in_the_in_process_cache(self):
        """Pickled the panel is 73 MB; one LocMemCache entry per data key
        OOM-killed the 512 MiB container on the second bar (2026-12-24)."""
        engine = self.engine()
        engine.load_panel()
        first_key = engine._cache_key("v8_panel", engine._data_key())
        stock = Stock.objects.get(ticker="N00")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            close=Decimal("999.0000"), adjusted_close=Decimal("999.0000")
        )
        engine.load_panel()
        second_key = engine._cache_key("v8_panel", engine._data_key())
        self.assertNotEqual(first_key, second_key)
        self.assertIsNone(cache.get(first_key))
        self.assertIsNone(cache.get(second_key))

    def test_data_key_changes_when_the_membership_mask_changes(self):
        """A mask edit changes no price, so it needs its own fingerprint."""
        engine = self.engine()
        before = engine._data_key()
        IndexMembership.objects.create(
            ticker="N00", start_date=self.days[0], end_date=self.days[-1]
        )
        self.assertNotEqual(engine._data_key(), before)


class V8EngineGridTests(TestCase):
    """The rebalance grid has to land on the backtest's sessions."""

    def _panel(self, dates):
        idx = pd.DatetimeIndex(pd.to_datetime(dates))
        frame = pd.DataFrame({"A": 1.0}, index=idx)
        return V8Panel(close=frame, high=frame, low=frame, volume=frame)

    def test_anchor_is_used_when_the_panel_covers_it(self):
        days = _sessions(80, end=date(2017, 3, 31))
        self.assertLessEqual(days[0], date(2017, 1, 3))
        calendar = pd.DatetimeIndex(pd.to_datetime(days))
        self.assertEqual(
            V8Engine()._rebalance_start(self._panel(days), calendar), REBAL_ANCHOR
        )

    def test_phase_is_recovered_from_the_spy_calendar(self):
        calendar = pd.DatetimeIndex(
            pd.to_datetime(_calendar_from(date(2017, 1, 3), 400))
        )
        self.assertEqual(calendar[0].date(), date(2017, 1, 3))
        pos = 103
        panel = self._panel(list(calendar[pos:]))
        start = V8Engine()._rebalance_start(panel, calendar)
        self.assertEqual(start, str(calendar[pos + 2].date()))

        # every rebalance row the replay would take lands on the anchor grid
        i0 = 2
        rows = [i for i in range(i0 + 1, len(panel.dates)) if (i - i0 - 1) % 5 == 0]
        self.assertTrue(rows)
        for i in rows:
            self.assertEqual((pos + i - 1) % 5, 0)

    def test_panel_start_off_the_calendar_returns_none(self):
        calendar = pd.DatetimeIndex(
            pd.to_datetime(_calendar_from(date(2017, 1, 3), 400))
        )
        panel = self._panel([date(2018, 12, 22)])  # a Saturday
        self.assertIsNone(V8Engine()._rebalance_start(panel, calendar))

    def test_calendar_that_does_not_reach_the_anchor_anchors_at_the_panel_start(self):
        days = _sessions(60, end=date(2025, 6, 30))
        calendar = pd.DatetimeIndex(pd.to_datetime(days))
        self.assertEqual(
            V8Engine()._rebalance_start(self._panel(days), calendar), str(days[0])
        )

    def test_empty_calendar_anchors_at_the_panel_start(self):
        days = _sessions(10, end=date(2025, 6, 30))
        self.assertEqual(
            V8Engine()._rebalance_start(self._panel(days), pd.DatetimeIndex([])),
            str(days[0]),
        )


class V8EngineSelectionTests(V8Fixture):
    def test_cap_scale_is_the_replays_own_cap_path(self):
        """The decision bar's cap multiplier must be the backtest's, not a re-derivation."""
        engine = self.engine()
        panel = engine.load_panel()
        selection = engine.selection(panel)
        self.assertIsNotNone(selection, engine.last_error)
        j = len(panel.dates) - 1
        self.assertAlmostEqual(
            selection.cap_scale, float(engine.last_replay.cap_scale.iloc[j]), places=12
        )

        # and that is the backtest's cap path: pass-1 uncapped at 2.50x
        refs = engine.load_references(panel.dates)
        start = engine._rebalance_start(panel, engine._spy_calendar())
        first = replay(
            panel,
            refs,
            replace(engine.config, gross_ceiling=engine.config.cap_reference_ceiling),
            start=start,
            strict=False,
            apply_caps=False,
        )
        paths = cap_paths(first.sample_returns(start), refs, panel.dates, engine.config)
        expected = float(np.prod([p[j] for p in paths]))
        self.assertAlmostEqual(selection.cap_scale, expected, places=12)

    def test_selection_matches_the_backtest_plan_at_the_same_session(self):
        """With the keep-rule off, the live pick is the replay's own plan."""
        config = {"rank_buffer": 0}
        short = self.engine(decision_date=self.days[-2], config=config)
        panel = short.load_panel()
        selection = short.selection(panel)
        self.assertIsNotNone(selection, short.last_error)

        full = self.engine(decision_date=self.days[-1], config=config)
        full_panel = full.load_panel()
        refs = full.load_references(full_panel.dates)
        start = full._rebalance_start(full_panel, full._spy_calendar())
        result = replay(full_panel, refs, full.config, start=start, strict=False)
        plan = result.plans[panel.dates[-1]]

        self.assertEqual(selection.picks, list(plan))
        self.assertEqual(set(selection.weights), set(plan))
        for ticker, weight in plan.items():
            self.assertAlmostEqual(selection.weights[ticker], weight, places=12)

    def test_small_universe_is_refused(self):
        for k in range(N_NAMES - MIN_UNIVERSE + 1):
            PriceData.objects.filter(stock__ticker=f"N{k:02d}").delete()
        cache.clear()
        engine = self.engine()
        self.assertIsNone(engine.selection())
        self.assertIn("cross-section", engine.last_error)

    def test_short_history_is_refused(self):
        engine = self.engine(decision_date=self.days[100])
        self.assertIsNone(engine.selection())
        self.assertIn("sessions of history", engine.last_error)

    def test_missing_reference_series_is_refused(self):
        PriceData.objects.filter(stock__ticker="HYG", date=self.days[-1]).delete()
        cache.clear()
        engine = self.engine()
        self.assertIsNone(engine.selection())
        self.assertIn("HYG", engine.last_error)


class V8EnginePlanTests(V8Fixture):
    def test_plan_is_ready_and_sizes_whole_shares(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["strategy"], "v8")
        self.assertEqual(len(plan["targets"]), 4)
        for target in plan["targets"]:
            self.assertGreater(target["quantity"], 0)
        notional = sum(
            Decimal(t["quantity"]) * Decimal(str(t["price"])) for t in plan["targets"]
        )
        # V8 is a leveraged book: the budget is equity * cushion * gross, so the
        # notional is bounded by the gross the regime vote allowed, not by equity.
        ceiling = plan["equity"] * CASH_CUSHION * Decimal(str(plan["weight_gross"]))
        self.assertLessEqual(notional, ceiling)
        self.assertEqual(len(plan["allocations"]), 4)

    def test_leveraged_targets_are_sized_above_equity(self):
        """A risk-on regime must be able to commit more than 1x equity."""
        spy = Stock.objects.get(ticker="SPY")
        rows = list(
            PriceData.objects.filter(stock=spy).order_by("date").values_list("date", "close")
        )
        PriceData.objects.filter(stock=spy).delete()
        # Add drift without touching the daily variance, so the regime vote goes
        # to 100% while the beta caps still see the same return series.
        _write(
            "SPY",
            [day for day, _ in rows],
            [float(close) * (1.002 ** i) for i, (_, close) in enumerate(rows)],
        )
        cache.clear()
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertGreater(plan["weight_gross"], 1.0)
        notional = sum(
            Decimal(t["quantity"]) * Decimal(str(t["price"])) for t in plan["targets"]
        )
        self.assertGreater(notional, plan["equity"])
        self.assertLessEqual(
            notional,
            plan["equity"] * CASH_CUSHION * Decimal(str(plan["weight_gross"])),
        )

    def test_stale_data_is_refused(self):
        PriceData.objects.filter(date=self.days[-1]).delete()
        cache.clear()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("stale data", plan["message"])

    def test_unverified_close_is_refused(self):
        PriceData.objects.filter(stock__ticker="SPY", date=self.days[-1]).update(
            session_kind=PriceData.SESSION_OVERNIGHT
        )
        cache.clear()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])
        self.assertEqual(plan["bar_provenance"], "unverified")

    def test_position_not_in_the_target_is_sold_to_zero(self):
        stock, _ = Stock.objects.get_or_create(ticker="OLD", defaults={"name": "OLD"})
        Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=10,
            average_cost=Decimal("10.00"),
            current_price=Decimal("10.00"),
            current_value=Decimal("100.00"),
        )
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["allocations"][stock], 0)

    def test_unaffordable_target_is_refused(self):
        self.portfolio.current_cash = Decimal("1.00")
        self.portfolio.save(update_fields=["current_cash"])
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("cannot afford one share", plan["message"])

    def test_plan_reports_friction_at_equity(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        friction = plan["friction"]
        self.assertEqual(friction["state"], "comfortable")
        self.assertEqual(friction["ceiling"], CAPACITY_CEILING)
        self.assertAlmostEqual(
            friction["cost_bps"], round(cost_bps_at(float(plan["equity"])), 2)
        )

    def test_equity_above_the_capacity_ceiling_is_refused(self):
        self.portfolio.current_cash = Decimal(CAPACITY_CEILING + 1)
        self.portfolio.save(update_fields=["current_cash"])
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("capacity ceiling", plan["message"])
        self.assertEqual(plan["friction"]["state"], "strained")

    def test_equity_at_the_capacity_ceiling_is_still_allowed(self):
        self.portfolio.current_cash = Decimal(CAPACITY_CEILING)
        self.portfolio.save(update_fields=["current_cash"])
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["friction"]["state"], "comfortable")


class V8EngineCadenceTests(V8Fixture):
    """The live book trades the backtest's 5-session grid, not the 15-minute clock.

    ``AutoTraderService`` runs every ``execution_interval_minutes`` (15 by
    default) while the backtest rebalances once every ``rebal`` sessions.  The
    gate is the only thing standing between the live book and ~26 rebalances a
    session -- two orders of magnitude more cost drag than the backtest assumes.
    """

    def test_grid_offset_counts_sessions_since_the_last_rebalance_date(self):
        engine = self.engine()
        panel = engine.load_panel()
        # The fixture's 322-session panel starts on the grid (i0 = 0), so the
        # decision dates are indices 0, 5, 10, ... and 321 is one past 320.
        self.assertEqual(engine.rebalance_grid_offset(panel), 1)

    def test_off_grid_session_is_not_due(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertFalse(plan["rebalance_due"])
        self.assertIn("session(s) past", plan["rebalance_note"])

    def test_grid_session_is_due(self):
        plan = self.engine(decision_date=self.days[-2]).plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertTrue(plan["rebalance_due"])
        self.assertIn("rebalance grid", plan["rebalance_note"])

    def test_a_grid_session_is_traded_once(self):
        settings = SystemSettings.get_settings()
        settings.v8_last_rebalance_session = self.days[-2]
        settings.save(update_fields=["v8_last_rebalance_session", "updated_at"])
        plan = self.engine(decision_date=self.days[-2]).plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertFalse(plan["rebalance_due"])
        self.assertIn("already rebalanced", plan["rebalance_note"])

    def test_the_grid_matches_the_replays_own_plan_dates(self):
        """The gate must agree with the dates ``replay`` actually rebalanced on."""
        engine = self.engine()
        panel = engine.load_panel()
        result = engine.replay(panel)
        last_plan = max(result.plans)
        self.assertEqual(last_plan.date(), self.days[-2])
        self.assertEqual(engine.rebalance_grid_offset(panel), 1)


class V8CycleCadenceTests(V8Fixture):
    """``_run_v8_cycle`` skips an off-grid cycle instead of rebalancing."""

    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v8"
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.v8_last_rebalance_session = None
        self.settings.save()
        self.service = AutoTraderService(portfolio=self.portfolio)

    def _run(self, session):
        with mock.patch(
            "trading.services.engine_v8.expected_decision_session",
            return_value=session,
        ):
            return self.service._run_v8_cycle()

    def test_off_grid_cycle_is_skipped_without_executing(self):
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self._run(self.days[-1])
        execute.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertIn("session(s) past", result["message"])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v8_last_rebalance_session)

    def test_grid_cycle_executes_and_records_the_decision_session(self):
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ) as execute:
            result = self._run(self.days[-2])
        execute.assert_called_once()
        self.assertEqual(result, {"success": True})
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.v8_last_rebalance_session, self.days[-2])

    def test_the_same_grid_session_is_not_traded_twice(self):
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ) as execute:
            self._run(self.days[-2])
            second = self._run(self.days[-2])
        self.assertEqual(execute.call_count, 1)
        self.assertTrue(second["skipped"])
        self.assertIn("already rebalanced", second["message"])

    def test_a_cycle_that_lost_the_rebalance_lock_stays_due(self):
        """Another cycle held the lock, so the target was never applied."""
        with mock.patch.object(
            AutoTraderService,
            "_execute_plan",
            return_value={"success": True, "rebalance_skipped": True},
        ):
            self._run(self.days[-2])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v8_last_rebalance_session)


class V8PanelDiskCacheTests(V8Fixture):
    """The panel survives a process restart through the persistent disk."""

    def setUp(self):
        super().setUp()
        from django.conf import settings as django_settings

        folder = Path(django_settings.DATA_DIR) / "cache"
        if folder.exists():
            for stale in folder.glob("v8_panel_*.npz"):
                stale.unlink()

    def _panel_files(self):
        from django.conf import settings as django_settings

        folder = Path(django_settings.DATA_DIR) / "cache"
        return sorted(folder.glob("v8_panel_*.npz"))

    def test_panel_is_written_to_disk_and_reloaded_after_cache_clear(self):
        first = self.engine().load_panel()
        files = self._panel_files()
        self.assertEqual(len(files), 1)
        cache.clear()
        second = self.engine().load_panel()
        self.assertEqual(first.close.shape, second.close.shape)
        self.assertEqual(list(first.close.columns), list(second.close.columns))
        self.assertTrue(first.close.index.equals(second.close.index))
        np.testing.assert_allclose(
            first.close.to_numpy(dtype=float),
            second.close.to_numpy(dtype=float),
            equal_nan=True,
        )
        np.testing.assert_allclose(
            first.volume.to_numpy(dtype=float),
            second.volume.to_numpy(dtype=float),
            equal_nan=True,
        )

    def test_disk_cache_keeps_the_membership_mask(self):
        IndexMembership.objects.create(
            ticker="N00", start_date=self.days[0], end_date=None
        )
        first = self.engine().load_panel()
        self.assertIsNotNone(first.member)
        cache.clear()
        second = self.engine().load_panel()
        self.assertIsNotNone(second.member)
        self.assertTrue(first.member.equals(second.member))

    def test_a_new_bar_writes_a_new_file(self):
        self.engine().load_panel()
        self.assertEqual(len(self._panel_files()), 1)
        stock = Stock.objects.get(ticker="N00")
        PriceData.objects.filter(stock=stock, date=self.days[-1]).update(
            close=Decimal("999.0000"), adjusted_close=Decimal("999.0000")
        )
        cache.clear()
        panel = self.engine().load_panel()
        self.assertEqual(len(self._panel_files()), 2)
        self.assertAlmostEqual(
            float(panel.close.loc[pd.Timestamp(self.days[-1]), "N00"]), 999.0
        )

    def test_corrupt_disk_cache_falls_back_to_a_rebuild(self):
        panel = self.engine().load_panel()
        for path in self._panel_files():
            path.write_bytes(b"not an npz")
        cache.clear()
        rebuilt = self.engine().load_panel()
        self.assertEqual(panel.close.shape, rebuilt.close.shape)
        self.assertTrue(np.isfinite(rebuilt.close.to_numpy(dtype=float)).any())

    def test_prune_keeps_only_the_newest_files(self):
        from trading.services.engine_v8 import PANEL_DISK_CACHE_KEEP

        self.engine().load_panel()
        folder = self._panel_files()[0].parent
        for index in range(PANEL_DISK_CACHE_KEEP + 2):
            stale = folder / f"v8_panel_stale{index}_v1.npz"
            stale.write_bytes(b"x")
            os.utime(stale, (1_000_000 + index, 1_000_000 + index))
        self.engine()._prune_panel_disk_cache(self._panel_files()[0])
        self.assertEqual(len(self._panel_files()), PANEL_DISK_CACHE_KEEP)
