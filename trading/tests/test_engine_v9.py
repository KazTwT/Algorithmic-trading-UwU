"""Tests for the live V9 dispatch host (V8 book + drawdown-gated correlation up-scale).

The fixture is the same 322-session x 40-name panel the V8 engine tests use:
the smallest panel that can produce a decision (300 sessions for the regime
vote, 260 for the warmup, 40 names for the cross-section).  V9 reads the same
bars and the same grid as V8; only the gross differs.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

import numpy as np
import pandas as pd
from django.core.cache import cache
from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import PriceData, Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.engine_v8 import CASH_CUSHION, MIN_UNIVERSE, V8Engine
from trading.services.engine_v9 import V9Engine
from trading.services.market_calendar import is_trading_day
from trading.services.strategy_v8 import build_signals
from trading.services.strategy_v9 import (
    DEFAULT_V9_CONFIG,
    V9Replay,
    correlation_at,
    gross_at,
    multiplier,
    replay_v9,
)
from trading.services.v8_friction import CAPACITY_CEILING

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


class V9Fixture(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.days = _sessions(N_SESSIONS)
        names, refs = _series()
        for ticker, prices in list(names.items()) + list(refs.items()):
            _write(ticker, cls.days, prices)
        cls.portfolio = Portfolio.objects.create(
            name="V9 Test",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )

    def setUp(self):
        cache.clear()

    def engine(self, decision_date=None, config=None, portfolio=None, settings=None):
        return V9Engine(
            portfolio=self.portfolio if portfolio is None else portfolio,
            settings=settings if settings is not None else SystemSettings.get_settings(),
            config=config,
            decision_date=decision_date or self.days[-1],
        )


class V9EngineConfigTests(TestCase):
    def test_defaults_are_the_adopted_h33_centre(self):
        engine = V9Engine()
        self.assertEqual(engine.v9config.c_ref, 0.28)
        self.assertEqual(engine.v9config.lo, 0.5)
        self.assertEqual(engine.v9config.hi, 1.10)
        self.assertEqual(engine.v9config.thr, 0.18)
        self.assertEqual(engine.v9config.corr_look, 60)
        self.assertAlmostEqual(engine.v9config.lev, 3.85, places=12)
        self.assertEqual(engine.v9config.vol_look, 20)
        self.assertEqual(engine.v9config, DEFAULT_V9_CONFIG)

    def test_the_base_config_is_the_frozen_v8_default(self):
        engine = V9Engine()
        self.assertEqual(engine.config, DEFAULT_V9_CONFIG.base)
        self.assertEqual(engine.v9config.base, engine.config)

    def test_config_mapping_overrides_v9_knobs(self):
        engine = V9Engine(config={"thr": 0.25, "hi": 1.2, "corr_look": 40})
        self.assertEqual(engine.v9config.thr, 0.25)
        self.assertEqual(engine.v9config.hi, 1.2)
        self.assertEqual(engine.v9config.corr_look, 40)
        self.assertEqual(engine.v9config.c_ref, 0.28)

    def test_config_mapping_overrides_base_v8_knobs(self):
        engine = V9Engine(config={"rank_buffer": 0, "top_n": 3})
        self.assertEqual(engine.config.rank_buffer, 0)
        self.assertEqual(engine.config.top_n, 3)
        self.assertEqual(engine.v9config.base.rank_buffer, 0)

    def test_nested_base_mapping_is_accepted(self):
        engine = V9Engine(config={"base": {"rank_buffer": 0}})
        self.assertEqual(engine.config.rank_buffer, 0)

    def test_strategy_identity(self):
        engine = V9Engine()
        self.assertEqual(engine.STRATEGY_KEY, "v9")
        self.assertEqual(engine.STRATEGY_NAME, "V9")
        self.assertEqual(engine.LAST_REBALANCE_FIELD, "v9_last_rebalance_session")
        # The V8 class attributes are untouched.
        self.assertEqual(V8Engine.STRATEGY_KEY, "v8")
        self.assertEqual(V8Engine.LAST_REBALANCE_FIELD, "v8_last_rebalance_session")


class V9EngineReplayTests(V9Fixture):
    def test_replay_returns_a_v9_replay(self):
        engine = self.engine()
        result = engine.replay_v9()
        self.assertIsInstance(result, V9Replay)
        self.assertIs(engine.last_replay, result)
        self.assertIs(engine.last_v9_replay, result)

    def test_replay_alias_returns_the_v9_replay(self):
        engine = self.engine()
        self.assertIsInstance(engine.replay(), V9Replay)

    def test_replay_is_cached_by_data_fingerprint(self):
        engine = self.engine()
        first = engine.replay_v9()
        with mock.patch("trading.services.engine_v9.replay_v9") as recompute:
            second = engine.replay_v9()
        recompute.assert_not_called()
        self.assertEqual(first.info, second.info)

    def test_a_v9_knob_change_busts_the_replay_cache(self):
        self.engine().replay_v9()
        with mock.patch(
            "trading.services.engine_v9.replay_v9", wraps=replay_v9
        ) as recompute:
            self.engine(config={"thr": 0.05}).replay_v9()
        recompute.assert_called_once()

    def test_the_replay_plans_are_the_base_book_picks(self):
        engine = self.engine()
        result = engine.replay_v9()
        self.assertEqual(set(result.plans), set(result.base.plans))
        for day, weights in result.plans.items():
            self.assertEqual(set(weights), set(result.base.plans[day]))

    def test_the_replay_uses_the_v9_config(self):
        engine = self.engine(config={"thr": 0.0})
        result = engine.replay_v9()
        self.assertGreater(result.info["gated_rebalances"], 0)

    def test_missing_reference_series_is_refused(self):
        PriceData.objects.filter(stock__ticker="HYG", date=self.days[-1]).delete()
        cache.clear()
        engine = self.engine()
        self.assertIsNone(engine.replay_v9())
        self.assertIn("HYG", engine.last_error)


class V9EngineSelectionTests(V9Fixture):
    def test_picks_are_the_v8_selection(self):
        engine = self.engine()
        panel = engine.load_panel()
        v9 = engine.selection(panel)
        self.assertIsNotNone(v9, engine.last_error)
        v8 = V8Engine(
            portfolio=self.portfolio,
            settings=SystemSettings.get_settings(),
            decision_date=self.days[-1],
        ).selection(panel)
        self.assertIsNotNone(v8)
        self.assertEqual(v9.picks, v8.picks)
        self.assertEqual(v9.ranked, v8.ranked)
        self.assertAlmostEqual(v9.regime, v8.regime, places=12)

    def test_the_gross_is_the_multiplier_formula(self):
        engine = self.engine()
        panel = engine.load_panel()
        selection = engine.selection(panel)
        self.assertIsNotNone(selection, engine.last_error)
        result = engine.last_v9_replay
        j = len(panel.dates) - 1
        signals = build_signals(panel, engine.config)
        rho = correlation_at(signals["ret"], selection.picks, j, engine.v9config.corr_look)
        expo = float(result.base.cap_scale.iloc[j])
        dd = float(engine.last_diagnostics["dd_base"])
        m_eff = multiplier(rho, expo, dd, engine.v9config)
        gross = gross_at(selection.regime, m_eff, expo, engine.v9config)
        self.assertAlmostEqual(selection.vol_scale, m_eff, places=12)
        self.assertAlmostEqual(selection.cap_scale, expo, places=12)
        self.assertAlmostEqual(selection.gross_weight, gross, places=12)
        self.assertAlmostEqual(engine.last_diagnostics["rho"], rho, places=12)

    def test_weights_are_equal_with_the_lev_per_name_cap(self):
        engine = self.engine()
        selection = engine.selection()
        self.assertIsNotNone(selection, engine.last_error)
        equal = 1.0 / len(selection.picks)
        cap = engine.v9config.lev / engine.config.top_n
        for ticker in selection.picks:
            self.assertAlmostEqual(
                selection.weights[ticker],
                min(equal * selection.gross_weight, cap),
                places=12,
            )

    def test_the_gross_never_exceeds_the_lev_ceiling(self):
        engine = self.engine()
        selection = engine.selection()
        self.assertIsNotNone(selection, engine.last_error)
        self.assertLessEqual(selection.gross_weight, engine.v9config.lev + 1e-12)

    def test_cap_scale_is_the_base_replays_own_cap_path(self):
        engine = self.engine()
        panel = engine.load_panel()
        selection = engine.selection(panel)
        self.assertIsNotNone(selection, engine.last_error)
        j = len(panel.dates) - 1
        self.assertAlmostEqual(
            selection.cap_scale,
            float(engine.last_v9_replay.base.cap_scale.iloc[j]),
            places=12,
        )

    def test_dd_base_series_matches_the_replays_own_series(self):
        """The rebuilt drawdown path agrees with the replay on every date it kept."""
        engine = self.engine()
        panel = engine.load_panel()
        result = engine.replay_v9(panel)
        series = engine._dd_base_series(result, panel, engine._replay_start)
        self.assertGreater(len(result.dd_base), 0)
        for day, value in result.dd_base.items():
            self.assertAlmostEqual(float(series.loc[day]), float(value), places=12)

    def test_the_live_decision_row_is_past_the_replays_last_plan(self):
        """The replay needs the execution session, so its plans stop at dates[n-2].

        ``result.dd_base`` is keyed by decision date and therefore never holds
        the live decision row ``dates[n-1]`` -- the drawdown has to be rebuilt
        from the base equity path (``_dd_base_series``).
        """
        engine = self.engine()
        panel = engine.load_panel()
        result = engine.replay_v9(panel)
        self.assertNotIn(panel.dates[-1], result.dd_base.index)
        self.assertEqual(max(result.plans), panel.dates[-2])

    def test_dd_base_off_grid_is_rebuilt_from_the_base_equity_path(self):
        engine = self.engine()
        panel = engine.load_panel()
        selection = engine.selection(panel)
        self.assertIsNotNone(selection, engine.last_error)
        result = engine.last_v9_replay
        j = len(panel.dates) - 1
        self.assertNotIn(panel.dates[j], result.dd_base.index)
        base_ret = result.base.sample_returns(engine._replay_start)
        eqb = (1.0 + base_ret).cumprod()
        expected = float((eqb / eqb.cummax() - 1.0).reindex(panel.dates).fillna(0.0).iloc[j])
        self.assertAlmostEqual(engine.last_diagnostics["dd_base"], expected, places=12)

    def test_the_gate_pins_the_multiplier_to_one_in_a_deep_drawdown(self):
        engine = self.engine(config={"thr": 0.0})
        selection = engine.selection()
        self.assertIsNotNone(selection, engine.last_error)
        self.assertLess(engine.last_diagnostics["dd_base"], 0.0)
        self.assertEqual(selection.vol_scale, 1.0)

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


class V9EnginePlanTests(V9Fixture):
    def test_plan_is_ready_and_reports_v9_telemetry(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["strategy"], "v9")
        self.assertIn("V9 regime", plan["message"])
        self.assertEqual(len(plan["targets"]), 4)
        for key in ("m_eff", "rho", "dd_base", "expo", "cap_scale"):
            self.assertIn(key, plan)
        self.assertNotIn("vol_scale", plan)

    def test_plan_sizes_whole_shares_within_the_gross_budget(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        for target in plan["targets"]:
            self.assertGreater(target["quantity"], 0)
        notional = sum(
            Decimal(t["quantity"]) * Decimal(str(t["price"])) for t in plan["targets"]
        )
        ceiling = plan["equity"] * CASH_CUSHION * Decimal(str(plan["weight_gross"]))
        self.assertLessEqual(notional, ceiling)
        self.assertEqual(len(plan["allocations"]), 4)

    def test_plan_gross_respects_the_lev_ceiling(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertLessEqual(plan["weight_gross"], self.engine().v9config.lev + 1e-9)

    def test_stale_data_is_refused(self):
        PriceData.objects.filter(date=self.days[-1]).delete()
        cache.clear()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("stale data", plan["message"])
        self.assertEqual(plan["strategy"], "v9")

    def test_unverified_close_is_refused(self):
        PriceData.objects.filter(stock__ticker="SPY", date=self.days[-1]).update(
            session_kind=PriceData.SESSION_OVERNIGHT
        )
        cache.clear()
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])

    def test_equity_above_the_capacity_ceiling_is_refused(self):
        self.portfolio.current_cash = Decimal(CAPACITY_CEILING + 1)
        self.portfolio.save(update_fields=["current_cash"])
        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("capacity ceiling", plan["message"])
        self.assertIn("V9", plan["message"])

    def test_off_grid_plan_is_ready_but_not_due(self):
        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertFalse(plan["rebalance_due"])
        self.assertIn("session(s) past", plan["rebalance_note"])

    def test_grid_session_is_due(self):
        plan = self.engine(decision_date=self.days[-2]).plan()
        self.assertTrue(plan["ready"], plan["message"])
        self.assertTrue(plan["rebalance_due"])
        self.assertIn("rebalance grid", plan["rebalance_note"])

    def test_the_grid_matches_the_replays_own_plan_dates(self):
        engine = self.engine()
        panel = engine.load_panel()
        result = engine.replay_v9(panel)
        last_plan = max(result.plans)
        self.assertEqual(last_plan.date(), self.days[-2])
        self.assertEqual(engine.rebalance_grid_offset(panel), 1)


class V9CycleIsolationTests(V9Fixture):
    """``_run_v9_cycle`` trades its own paper book and nothing else."""

    def setUp(self):
        super().setUp()
        self.settings = SystemSettings.get_settings()
        self.settings.strategy = "v9"
        self.settings.v9_enabled = True
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = True
        self.settings.v8_last_rebalance_session = None
        self.settings.v9_last_rebalance_session = None
        self.settings.v9_forward_start = None
        self.settings.target_portfolio = self.portfolio
        self.v9_book = Portfolio.objects.create(
            name="V9 Paper",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
        )
        self.settings.v9_portfolio = self.v9_book
        self.settings.save()
        self.service = AutoTraderService(portfolio=self.portfolio)

    def _run(self, session):
        with mock.patch(
            "trading.services.engine_v8.expected_decision_session",
            return_value=session,
        ):
            return self.service._dispatch_cycle()

    # -- the flag ----------------------------------------------------------

    def test_the_flag_defaults_off(self):
        fresh = SystemSettings.objects.create()
        self.assertFalse(fresh.v9_enabled)
        self.assertIsNone(fresh.v9_portfolio)
        self.assertIsNone(fresh.v9_last_rebalance_session)

    def test_v9_cannot_be_selected_while_the_flag_is_off(self):
        self.settings.v9_enabled = False
        self.settings.strategy = "v9"
        self.settings.save()
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")

    def test_a_v9_row_with_the_flag_off_is_coerced_to_v8(self):
        SystemSettings.objects.filter(pk=self.settings.pk).update(
            strategy="v9", v9_enabled=False
        )
        cache.clear()
        service = AutoTraderService(portfolio=self.portfolio)
        service.settings = SystemSettings.get_settings()
        with mock.patch.object(
            AutoTraderService, "_run_v8_cycle", return_value={"success": True}
        ) as v8, mock.patch.object(
            AutoTraderService, "_run_v9_cycle"
        ) as v9:
            service._dispatch_cycle()
        v9.assert_not_called()
        v8.assert_called_once()
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.strategy, "v8")

    def test_the_flag_on_dispatches_to_the_v9_cycle(self):
        with mock.patch.object(
            AutoTraderService, "_run_v9_cycle", return_value={"success": True}
        ) as v9, mock.patch.object(AutoTraderService, "_run_v8_cycle") as v8:
            self.service._dispatch_cycle()
        v9.assert_called_once()
        v8.assert_not_called()

    # -- isolation ---------------------------------------------------------

    def test_no_v9_book_is_refused(self):
        self.settings.v9_portfolio = None
        self.settings.save()
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self.service._run_v9_cycle()
        execute.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("no isolated paper portfolio", result["message"])

    def test_the_v8_book_cannot_be_the_v9_book(self):
        self.settings.v9_portfolio = self.portfolio
        self.settings.save()
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self.service._run_v9_cycle()
        execute.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("is the V8 target book", result["message"])

    def test_a_broker_connected_v9_book_is_refused(self):
        self.v9_book.snaptrade_user_id = "user-123"
        self.v9_book.snaptrade_account_id = "acct-123"
        self.v9_book.snaptrade_user_secret = "secret-123"
        self.v9_book.save(
            update_fields=[
                "snaptrade_user_id",
                "snaptrade_account_id",
                "snaptrade_user_secret",
            ]
        )
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self.service._run_v9_cycle()
        execute.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("broker-connected", result["message"])

    def test_an_inactive_v9_book_is_refused(self):
        self.v9_book.is_active = False
        self.v9_book.save(update_fields=["is_active"])
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self.service._run_v9_cycle()
        execute.assert_not_called()
        self.assertFalse(result["success"])
        self.assertIn("inactive", result["message"])

    def test_the_cycle_runs_against_the_v9_book_and_restores_the_v8_book(self):
        seen = {}

        def fake_execute(plan, engine, label, unpended=0, mode_label=None):
            seen["portfolio"] = self.service.portfolio.pk
            seen["engine_portfolio"] = engine.portfolio.pk
            seen["label"] = label
            seen["mode"] = mode_label
            return {"success": True}

        with mock.patch.object(
            AutoTraderService, "_execute_plan", side_effect=fake_execute
        ):
            self._run(self.days[-2])
        self.assertEqual(seen["portfolio"], self.v9_book.pk)
        self.assertEqual(seen["engine_portfolio"], self.v9_book.pk)
        self.assertEqual(seen["label"], "V9")
        self.assertEqual(seen["mode"], "PAPER")
        self.assertEqual(self.service.portfolio.pk, self.portfolio.pk)

    def test_the_v8_book_is_restored_even_when_the_cycle_raises(self):
        with mock.patch.object(
            AutoTraderService, "_execute_plan", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                self._run(self.days[-2])
        self.assertEqual(self.service.portfolio.pk, self.portfolio.pk)

    # -- cadence -----------------------------------------------------------

    def test_off_grid_cycle_is_skipped_without_executing(self):
        with mock.patch.object(AutoTraderService, "_execute_plan") as execute:
            result = self._run(self.days[-1])
        execute.assert_not_called()
        self.assertTrue(result["skipped"])
        self.assertIn("session(s) past", result["message"])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v9_last_rebalance_session)

    def test_grid_cycle_records_the_v9_decision_session(self):
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ) as execute:
            self._run(self.days[-2])
        execute.assert_called_once()
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.v9_last_rebalance_session, self.days[-2])
        self.assertIsNone(self.settings.v8_last_rebalance_session)

    def test_grid_cycle_starts_the_forward_test_window(self):
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ):
            self._run(self.days[-2])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.v9_forward_start, self.days[-2])

    def test_the_forward_test_start_is_never_moved(self):
        self.settings.v9_forward_start = self.days[-4]
        self.settings.save()
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ):
            self._run(self.days[-2])
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.v9_forward_start, self.days[-4])

    def test_off_grid_cycle_does_not_start_the_forward_test(self):
        with mock.patch.object(AutoTraderService, "_execute_plan"):
            self._run(self.days[-1])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v9_forward_start)

    def test_a_skipped_rebalance_does_not_start_the_forward_test(self):
        with mock.patch.object(
            AutoTraderService,
            "_execute_plan",
            return_value={"success": True, "rebalance_skipped": True},
        ):
            self._run(self.days[-2])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v9_forward_start)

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
        with mock.patch.object(
            AutoTraderService,
            "_execute_plan",
            return_value={"success": True, "rebalance_skipped": True},
        ):
            self._run(self.days[-2])
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.v9_last_rebalance_session)

    def test_v9_and_v8_keep_separate_rebalance_stamps(self):
        """Trading the V8 grid date must not mark the V9 grid date as done."""
        self.settings.v8_last_rebalance_session = self.days[-2]
        self.settings.save()
        self.service.settings = SystemSettings.get_settings()
        with mock.patch.object(
            AutoTraderService, "_execute_plan", return_value={"success": True}
        ) as execute:
            self._run(self.days[-2])
        execute.assert_called_once()

    def test_a_refused_cycle_logs_an_error_and_trades_nothing(self):
        from trading.models import AutomationLog

        self.settings.v9_portfolio = None
        self.settings.save()
        self.service.settings = SystemSettings.get_settings()
        before = AutomationLog.objects.count()
        result = self.service._run_v9_cycle()
        self.assertFalse(result["success"])
        self.assertEqual(AutomationLog.objects.count(), before + 1)
        log = AutomationLog.objects.order_by("-id").first()
        self.assertEqual(log.status, "ERROR")
        self.assertIn("Strategy: V9", log.details)
