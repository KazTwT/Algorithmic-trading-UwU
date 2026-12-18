"""Offline guards for the V8 / ETF research replay. Run as a script."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

import blend_ci as ci
import honest_ladder as HL
import tsmom_blend as B
import v8_trend as V8


class TrendReplay(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.enterContext(patch.object(B, "OUT", Path(folder.name)))

    def test_next_close_orders_both_sides_and_final_mark(self):
        # A doubles on entry day. Only its move after entry belongs to the book.
        dates = pd.bdate_range("2017-01-03", periods=8)
        px = pd.DataFrame(
            {"A": [10, 20, 22, 22, 22, 22, 24, 25], "B": [10, 10, 10, 10, 10, 10, 11, 12]},
            index=dates,
        )
        w = {dates[0]: pd.Series({"A": 0.2}), dates[5]: pd.Series({"B": 0.2})}
        r = B.replay(px, px * 100, w, "tiny")
        fee = 2.5 / 1e4
        a = 0.2 / (1 + 0.2 * fee) / 10
        cash = 1 - a * 20 * (1 + fee)
        before = cash + a * 22
        b = 0.2 * (before - fee * a * 22) / (1 + 0.2 * fee) / 10
        cash += a * 24 * (1 - fee) - b * 11 * (1 + fee)
        self.assertAlmostEqual(r.iloc[0], -a * 20 * fee)
        self.assertAlmostEqual((1 + r).prod(), cash + b * 12)
        self.assertEqual(r.index[-1], dates[-1])
        self.assertEqual(len(r), 7)

    def test_data_and_position_guards(self):
        d = pd.bdate_range("2022-12-21", periods=5)
        p = pd.DataFrame({"ABMD": [10, 10, np.nan, 10, 10]}, index=d)
        vol = p * 100
        w = {d[0]: pd.Series({"ABMD": 0.1})}
        with self.assertRaisesRegex(ValueError, "ABMD: mid-life data gap on 2022-12-23"):
            B.replay(p, vol, w, "gap")
        p.iloc[2:] = np.nan
        with self.assertRaisesRegex(ValueError, "terminal proceeds"):
            B.replay(p, vol, w, "terminal")
        vol.iloc[1] = 0
        with self.assertRaisesRegex(ValueError, "invalid fill"):
            B.replay(p, vol, w, "fill")
        with self.assertRaisesRegex(ValueError, "membership"):
            B.stock_book([None] * 12, None)
        with self.assertRaises(ValueError):
            V8.size_targets({}, 1, pd.Series({"X": 1.26}), 2.5)
        with self.assertRaises(ValueError):
            V8.size_targets({}, 1, pd.Series({"X": -0.1}), 2.5, max_lev=4)

    def test_signal_and_parity_are_causal(self):
        d = pd.bdate_range("2015-01-01", periods=360)
        rng = np.random.default_rng(11)
        px = pd.DataFrame(
            np.exp(np.cumsum(rng.normal(0.001, 0.01, (360, 17)), axis=0)),
            columns=B.FAMILY_SIZE.index,
            index=d,
        )
        orig = B.trend_plans(px, d[260])
        px.iloc[261:] *= 3
        pd.testing.assert_series_equal(orig[d[260]], B.trend_plans(px, d[260])[d[260]])
        stock = {d[320]: pd.Series({"X": 1.0})}
        etf = {d[320]: pd.Series({"Y": 1.0})}
        x = rng.normal(0, 0.01, (360, 2))
        x[:, 1] = x[:, 0] / 3
        r = pd.DataFrame(x, columns=["X", "Y"], index=d)
        r.iloc[320:, 0] = 10
        mix, risk = B.parity(stock, etf, r, r)
        self.assertAlmostEqual(mix[d[320]]["X"], 0.25)
        self.assertAlmostEqual(mix[d[320]]["Y"], 0.75)
        scaled = B.target_plans(mix, risk, 0.5, V8.MAX_LEV)[d[320]]
        self.assertAlmostEqual(scaled["Y"], V8.MAX_LEV / B.EF.TOP_N)
        self.assertAlmostEqual(scaled["X"] * 3, scaled["Y"])

    def test_frontier_uses_explicit_limit_without_changing_default(self):
        dates = pd.bdate_range("2017-01-03", periods=3)
        px = pd.DataFrame(10.0, index=dates, columns=list("ABCDEF"))
        plans = {dates[0]: pd.Series(0.5, index=px.columns)}
        with self.assertRaisesRegex(ValueError, "Name limit"):
            B.replay(px, px, plans, "ordinary")
        r = B.replay(px, px, plans, "stress", limit=3.0)
        self.assertAlmostEqual((1 + r).prod(), 1 / (1 + 3 * 2.5 / 1e4))
        self.assertEqual(V8.MAX_LEV, 1.25)

    def test_confirmed_needs_both_conditions_and_dated_members(self):
        dates = pd.bdate_range(end=V8.START, periods=250).append(
            pd.bdate_range("2017-01-04", periods=2)
        )
        px = pd.DataFrame(90.0, index=dates, columns=["A", "B", "outside", "other"])
        px[["outside", "other"]] = 110.0
        px.loc[dates[-2], "A"] = 110.0  # Exactly half above. Do not reduce.
        volume = px * 100
        member = px > 0
        member[["outside", "other"]] = False
        sma = px * 0 + 100
        args = (px, None, None, volume, None, None, member, None, sma)
        bonds = pd.DataFrame({"HYG": 100.0, "LQD": 100.0}, index=dates)
        bonds.loc[dates[-3:], "HYG"] = [90.0, 90.0, 110.0]
        votes = pd.Series(0.25, index=dates)
        g = B.confirmed_regime(args, bonds, votes)
        self.assertEqual(g.iloc[-3:].tolist(), [0.625, 1.0, 1.0])

    def test_no_silent_calendar_truncation_and_no_imputation(self):
        dates = pd.bdate_range("2017-01-03", periods=80)
        net = pd.DataFrame({"a": 0.01, "b": 0.02}, index=dates)
        with self.assertRaisesRegex(ValueError, "Mismatched"):
            B.parity({}, {}, net.iloc[:-1], net)
        with self.assertRaisesRegex(ValueError, "aligned"):
            ci.intervals(net.mask(net.index.to_series().eq(dates[-1])), "a")
        risk = pd.DataFrame({"forecast": [0.0], "gross": [0.0], "largest": [0.0]}, index=dates[:1])
        cash = {dates[0]: pd.Series(dtype=float)}
        self.assertTrue(B.target_plans(cash, risk, 0.32, 1.25)[dates[0]].empty)

    def test_tuition_paths_match_reference(self):
        r = np.random.default_rng(67).normal(0.0012, 0.016, 409)
        with patch.object(HL, "N_BOOT", 61):
            ci.draws.cache_clear()
            ci.survival_samples.cache_clear()
            ci.payment_blocks.cache_clear()
            samples = ci.survival_samples(r.tobytes())
            history = ci.draws(len(r))[0]
            self.assertEqual(samples[0], HL.survival(r, n_boot=61)[0])
            self.assertEqual(samples[1], HL.survival(r[history], n_boot=61)[0])
            stats = ci.intervals(pd.DataFrame({"x": r, "y": r}), "x", tuition=True)
            delta = stats[stats.metric.str.startswith("delta_")]
            self.assertTrue((delta[["estimate", "low", "high"]] == 0).all().all())
        ci.draws.cache_clear()
        ci.survival_samples.cache_clear()
        ci.payment_blocks.cache_clear()


if __name__ == "__main__":
    unittest.main()
