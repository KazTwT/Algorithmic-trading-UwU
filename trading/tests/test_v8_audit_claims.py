"""Pin the V8 backtest audit claims in ``docs/v8_backtest_audit.md``.

``results/`` is tracked in git, so these assertions run on every clone; each
test still skips if its artifact is missing.  They are the regression guard: if
a re-run of an audit script moves a number, the document is wrong and this
fails.

The point of the file is that the proof is not prose.  Each class pins one
section of the document against the JSON artifact that backs it.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

RESULTS = Path(settings.BASE_DIR) / "results"
DOC = Path(settings.BASE_DIR) / "docs" / "v8_backtest_audit.md"
FORWARD_DOC = Path(settings.BASE_DIR) / "docs" / "v8_forward_test.md"


class _AuditArtifacts(SimpleTestCase):
    """Load the named artifacts once per class, or skip the whole class."""

    ARTIFACTS: tuple[str, ...] = ()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        missing = [n for n in cls.ARTIFACTS if not (RESULTS / n).exists()]
        if missing:
            raise unittest.SkipTest(
                "audit artifacts not on this host: " + ", ".join(missing)
            )
        cls.art = {
            n: json.loads((RESULTS / n).read_text(encoding="utf-8"))
            for n in cls.ARTIFACTS
        }


class HeadlineTests(_AuditArtifacts):
    ARTIFACTS = ("audit_decomp.json", "audit_rebuild.json")

    def test_headline_metrics(self):
        h = self.art["audit_decomp.json"]["headline"]
        self.assertAlmostEqual(h["cagr"], 53.8043, places=4)
        self.assertAlmostEqual(h["sharpe"], 1.4859, places=4)
        self.assertAlmostEqual(h["maxdd"], -25.846, places=3)
        self.assertAlmostEqual(h["vol"], 32.5166, places=4)
        self.assertEqual(h["n"], 2260)
        self.assertEqual(h["start"], "2017-01-04")
        self.assertEqual(h["end"], "2025-12-30")
        self.assertAlmostEqual(h["avg_gross"], 1.485, places=3)
        self.assertEqual(h["n_rebalances"], 452)

    def test_independent_rebuild_matches_to_zero(self):
        v = self.art["audit_rebuild.json"]["verdict"]
        self.assertTrue(v["reproduces_within_1pp"])
        for key in ("cagr_gap_pp", "sharpe_gap", "maxdd_gap_pp", "vol_gap_pp"):
            self.assertAlmostEqual(v[key], 0.0, places=6, msg=key)
        for key in ("cagr_pp", "sharpe", "maxdd_pp", "vol_pp"):
            self.assertAlmostEqual(v["matches_engine"][key], 0.0, places=6, msg=key)

    def test_rebuild_caveats_are_recorded(self):
        """The book is not hard-capped after fills; the doc must say so."""
        c = self.art["audit_rebuild.json"]["verdict"]["caveats"]
        self.assertAlmostEqual(c["peak_lev"], 3.8657, places=4)
        self.assertEqual(c["over_cap_fills"], 18)
        self.assertAlmostEqual(c["peak_fill_name"], 0.927, places=3)


class HardCapTests(_AuditArtifacts):
    """Fill-time cap check: the caveat is priced, not just named."""

    ARTIFACTS = ("audit_hardcap.json",)

    def test_baseline_reproduces_the_headline(self):
        m = self.art["audit_hardcap.json"]["variants"]["none"]["metrics"]
        self.assertAlmostEqual(m["cagr"], 0.538043, places=5)
        self.assertAlmostEqual(m["sharpe"], 1.485934, places=5)
        self.assertAlmostEqual(m["maxdd"], -0.258460, places=5)
        self.assertAlmostEqual(m["vol"], 0.325166, places=5)

    def test_capped_variants_hold_the_caps(self):
        v = self.art["audit_hardcap.json"]["variants"]
        for tag in ("scale", "trim", "daily"):
            self.assertEqual(v[tag]["info"]["over_cap_fills"], 0, msg=tag)
            self.assertLessEqual(v[tag]["info"]["peak_fill_lev"], 3.5 + 1e-9,
                                 msg=tag)
        self.assertAlmostEqual(v["trim"]["info"]["peak_fill_name"], 0.875,
                               places=6)
        self.assertAlmostEqual(v["daily"]["info"]["peak_fill_name"], 0.875,
                               places=6)
        self.assertEqual(v["daily"]["info"]["days_over_cap"], 0)
        self.assertLessEqual(v["daily"]["info"]["peak_lev"], 3.5 + 1e-9)

    def test_cap_cost_is_small(self):
        d = self.art["audit_hardcap.json"]["delta"]
        for tag in ("scale", "trim", "daily"):
            self.assertGreater(d[tag]["cagr_pp"], -0.5, msg=tag)
            self.assertLess(d[tag]["cagr_pp"], 0.0, msg=tag)
            self.assertGreater(d[tag]["sharpe"], -0.005, msg=tag)
            self.assertAlmostEqual(d[tag]["maxdd_pp"], 0.0, places=6, msg=tag)
        self.assertAlmostEqual(d["scale"]["cagr_pp"], -0.356, places=3)
        self.assertAlmostEqual(d["trim"]["cagr_pp"], -0.365, places=3)
        self.assertAlmostEqual(d["daily"]["cagr_pp"], -0.474, places=3)


class LookaheadTests(_AuditArtifacts):
    ARTIFACTS = ("audit_lookahead.json",)

    def test_verdict(self):
        v = self.art["audit_lookahead.json"]["verdict"]
        self.assertEqual(v["selection_signal_lookahead"], "NONE")
        self.assertEqual(v["fill_convention_lookahead"], "NONE")
        self.assertEqual(v["survivorship_bias"], "PRESENT")
        self.assertTrue(v["headline_is_reproducible_causally"])

    def test_causal_reproduction_of_the_plan(self):
        sel = self.art["audit_lookahead.json"]["selection"]
        self.assertEqual(sel["buffer_plan_pos"]["match_rate"], 1.0)
        self.assertEqual(sel["buffer_plan_pos"]["exact"], 1.0)
        self.assertEqual(sel["mismatches"], [])
        self.assertEqual(sel["plan_names_not_eligible"], [])
        stats = sel["plan_rank_stats"]
        self.assertEqual(stats["n"], 1808)
        self.assertEqual(stats["frac_rank_gt_40"], 0.0)

    def test_signal_shift_is_non_monotone(self):
        """A one-day leak would decay smoothly; this does not."""
        shift = self.art["audit_lookahead.json"]["signal_shift"]
        self.assertAlmostEqual(shift["0"]["cagr"], 53.8, places=2)
        self.assertAlmostEqual(shift["1"]["cagr"], 47.51, places=2)
        self.assertAlmostEqual(shift["2"]["cagr"], 42.2, places=2)
        self.assertAlmostEqual(shift["5"]["cagr"], 61.84, places=2)
        self.assertGreater(shift["5"]["cagr"], shift["0"]["cagr"])

    def test_fill_convention_is_indistinguishable(self):
        fill = self.art["audit_lookahead.json"]["fill_convention"]
        self.assertAlmostEqual(fill["same_bar_corr_level"], 0.998792, places=6)
        self.assertAlmostEqual(fill["next_bar_corr_level"], 0.998962, places=6)
        self.assertLess(
            abs(fill["same_bar_corr_level"] - fill["next_bar_corr_level"]), 0.001
        )


class DataTests(_AuditArtifacts):
    ARTIFACTS = ("audit_data.json",)

    def test_panel_health(self):
        h = self.art["audit_data.json"]["health"]
        self.assertEqual(h["files"], 637)
        self.assertEqual(h["dup_or_unsorted"], [])
        self.assertEqual(h["nonpositive"], [])
        self.assertEqual(len(h["short"]), 1)
        self.assertTrue(h["short"][0].startswith("data/stage_a/APOL.csv:"))

    def test_no_impossible_or_stale_bars_on_disk(self):
        h = self.art["audit_data.json"]["health"]
        self.assertEqual(h["impossible_bars"], [])
        self.assertEqual(h["stale_prints"], [])

    def test_wide_range_bars_were_never_held(self):
        bars = self.art["audit_data.json"]["health"]["wide_range_bars"]
        self.assertEqual(len(bars), 6)
        self.assertEqual(
            {b["ticker"] for b in bars},
            {"ANRZQ", "ARNC", "GL", "PARA", "SBNY", "STI"},
        )
        self.assertFalse(any(b["ever_held"] for b in bars))

    def test_panel_is_real(self):
        v = self.art["audit_data.json"]["verdict"]
        self.assertTrue(v["panel_is_real"])
        self.assertEqual(v["n_year_obs"], 18)
        self.assertAlmostEqual(v["mean_abs_diff_pp"], 0.04, places=2)
        self.assertAlmostEqual(v["max_abs_diff_pp"], 0.21, places=2)


class FrictionTests(_AuditArtifacts):
    ARTIFACTS = ("audit_haircut.json", "audit_costs_fixed.json")

    def test_ladder(self):
        sc = self.art["audit_haircut.json"]["scenarios"]
        expected = {
            "A backtest as reported": (53.77, 1.486, -25.83, 89.3),
            "B realistic retail $100k-1M": (49.92, 1.408, -25.86, 84.9),
            "C realistic $10M": (45.33, 1.312, -26.03, 78.0),
            "D stressed $25-50M": (34.82, 1.081, -29.12, 56.7),
        }
        for name, (cagr, sharpe, maxdd, surv) in expected.items():
            with self.subTest(scenario=name):
                row = sc[name]
                self.assertAlmostEqual(row["cagr"], cagr, places=2)
                self.assertAlmostEqual(row["sharpe"], sharpe, places=3)
                self.assertAlmostEqual(row["maxdd"], maxdd, places=2)
                self.assertAlmostEqual(row["surv"], surv, places=1)

    def test_every_tier_clears_the_plan_bar(self):
        h = self.art["audit_haircut.json"]
        self.assertAlmostEqual(h["plan_required_cagr_pct"], 29.62, places=2)
        for name, row in h["scenarios"].items():
            with self.subTest(scenario=name):
                self.assertGreater(row["margin_pp"], 0.0)
        self.assertAlmostEqual(
            h["scenarios"]["D stressed $25-50M"]["margin_pp"], 5.2, places=1
        )

    def test_backtest_cost_is_below_the_measured_spread(self):
        c = self.art["audit_costs_fixed.json"]
        self.assertAlmostEqual(c["weighted_half_spread_bp"], 3.475, places=3)
        self.assertAlmostEqual(c["backtest_bp_per_side"], 2.5, places=2)
        self.assertLess(c["backtest_bp_per_side"], c["weighted_half_spread_bp"])
        self.assertAlmostEqual(c["backtest_cost_pct_yr"], 0.8642, places=4)
        self.assertAlmostEqual(c["turnover_x_nav"], 34.5663, places=4)


class SurvivorshipTests(_AuditArtifacts):
    ARTIFACTS = ("audit_survivorship.json",)

    def test_point_estimate_and_range(self):
        v = self.art["audit_survivorship.json"]["verdict"]
        self.assertAlmostEqual(v["survivorship_inflation_pp_point_estimate"], 0.0, places=2)
        self.assertEqual(v["survivorship_inflation_pp_range"], [-6.85, 2.77])
        self.assertAlmostEqual(v["honest_cagr_pct"], 53.65, places=2)
        self.assertEqual(v["honest_cagr_range_pct"], [50.88, 60.5])

    def test_coverage_is_reported_not_hidden(self):
        cov = self.art["audit_survivorship.json"]["part1_coverage"]
        self.assertEqual(cov["at_rebalance_dates"]["n"], 452)
        self.assertLess(cov["at_rebalance_dates"]["cov_file"]["median"], 1.0)


class DecompTests(_AuditArtifacts):
    ARTIFACTS = ("audit_decomp.json",)

    def test_closure(self):
        c = self.art["audit_decomp.json"]["closure"]
        self.assertTrue(c["closes"])
        self.assertAlmostEqual(c["per_name_vs_total_abs_diff"], 0.0, places=9)
        self.assertAlmostEqual(c["years_vs_headline_abs_diff"], 0.003386, places=6)
        self.assertAlmostEqual(c["drag_share_of_log_return_pct"], 1.66, places=2)

    def test_not_one_lucky_day(self):
        d = self.art["audit_decomp.json"]["day_concentration"]
        self.assertAlmostEqual(d["top10_share_of_log_return"], 29.09, places=2)
        self.assertAlmostEqual(d["bottom10_share_of_log_return"], -23.47, places=2)
        self.assertEqual(d["n_positive"], 1165)
        self.assertEqual(d["n_negative"], 987)

    def test_alpha_not_beta(self):
        b = self.art["audit_decomp.json"]["beta_alpha"]
        self.assertAlmostEqual(b["beta"], 0.5734, places=4)
        self.assertAlmostEqual(b["alpha_ann_pct"], 39.35, places=2)
        self.assertAlmostEqual(b["t_alpha"], 3.831, places=3)
        self.assertAlmostEqual(b["r2"], 0.1062, places=4)
        d = self.art["audit_decomp.json"]["decomposition"]
        self.assertAlmostEqual(d["beta_share_of_cagr_pct"], 16.0, places=1)
        self.assertAlmostEqual(d["alpha_share_of_cagr_pct"], 73.13, places=2)
        self.assertAlmostEqual(d["vol_matched_edge_pp"], 28.84, places=2)
        self.assertAlmostEqual(d["vol_matched_dd_edge_pp"], 27.62, places=2)


class SweepTests(_AuditArtifacts):
    """Addendum 34/37: the parameter surface is flat and the incumbent is a
    local optimum on every axis tested."""

    ARTIFACTS = (
        "audit_sweep.json",
        "audit_sweep2.json",
        "audit_sweep2_fine.json",
    )

    def _rows(self, name):
        return {r["name"]: r for r in self.art[name]["rows"]}

    def test_incumbent_reproduces(self):
        r = self._rows("audit_sweep2.json")["incumbent"]
        self.assertAlmostEqual(r["cagr"], 53.80, places=2)
        self.assertAlmostEqual(r["sharpe"], 1.4859, places=4)
        self.assertAlmostEqual(r["maxdd"], -25.85, places=2)
        self.assertAlmostEqual(r["surv"], 88.8, places=1)

    def test_no_candidate_clears_the_bar(self):
        boots = self.art["audit_sweep2.json"]["boots"]
        self.assertEqual(len(boots), 14)
        for b in boots:
            self.assertLess(b["p5"], 0.0, b["candidate"])
            self.assertLess(b["p_gt0"], 0.20, b["candidate"])

    def test_rank_buffer_is_a_spike(self):
        rows = self._rows("audit_sweep2_fine.json")
        self.assertAlmostEqual(rows["rb 35"]["sharpe"], 1.4345, places=4)
        self.assertAlmostEqual(rows["rb 40"]["sharpe"], 1.4859, places=4)
        self.assertAlmostEqual(rows["rb 45"]["sharpe"], 1.2768, places=4)
        nb = [rows[f"rb {k}"]["sharpe"] for k in (30, 35, 45, 50)]
        self.assertAlmostEqual(sum(nb) / len(nb), 1.307, places=3)

    def test_no_buffer_is_a_different_strategy(self):
        r = self._rows("audit_sweep2.json")["rank_buffer 0"]
        self.assertAlmostEqual(r["cagr"], 23.72, places=2)
        self.assertAlmostEqual(r["sharpe"], 0.8112, places=4)
        self.assertAlmostEqual(r["maxdd"], -48.71, places=2)

    def test_floor_is_a_spike(self):
        rows = self._rows("audit_sweep2.json")
        self.assertAlmostEqual(rows["floor 5e+07"]["sharpe"], 1.2515, places=4)
        self.assertAlmostEqual(rows["floor 2e+08"]["sharpe"], 1.2912, places=4)
        self.assertAlmostEqual(rows["floor 1e+09"]["sharpe"], 0.9103, places=4)


class PublishedConfigTests(SimpleTestCase):
    """The live engine's defaults must be the audited configuration.

    No artifact needed, so this runs everywhere.  If someone edits a default in
    ``V8Config`` the live book silently stops being the book the audit scored.
    """

    def test_defaults_match_the_audit(self):
        from trading.services.strategy_v8 import CAPS, REGIME_WINDOWS, V8Config

        c = V8Config()
        self.assertEqual(c.top_n, 4)
        self.assertEqual(c.rank_buffer, 40)
        self.assertEqual(c.rebal, 5)
        self.assertEqual(c.vol_look, 60)
        self.assertAlmostEqual(c.target_vol, 0.99, places=6)
        self.assertEqual(c.look, 85)
        self.assertAlmostEqual(c.min_dollar_vol, 1e8, places=0)
        self.assertEqual(c.windows, REGIME_WINDOWS)
        self.assertEqual(len(c.windows), 11)
        self.assertAlmostEqual(c.gross_ceiling, 3.50, places=6)
        self.assertAlmostEqual(c.cap_reference_ceiling, 2.50, places=6)
        self.assertEqual(c.signal_window, 60)
        self.assertEqual(c.warmup, 260)
        self.assertAlmostEqual(c.cost_bps, 2.5, places=6)
        self.assertAlmostEqual(c.financing, 0.025, places=6)
        self.assertEqual(c.caps, CAPS)
        self.assertEqual(
            c.caps,
            (("SPY", 0.95), ("QQQ", 1.25), ("HYG", 0.75), ("IWM", 0.50)),
        )


class DocTests(_AuditArtifacts):
    ARTIFACTS = ("audit_decomp.json", "audit_haircut.json", "audit_rebuild.json",
                 "audit_hardcap.json")

    def _doc(self):
        if not DOC.exists():
            self.skipTest("docs/v8_backtest_audit.md is not on this host")
        return DOC.read_text(encoding="utf-8")

    def test_doc_states_the_headline(self):
        text = self._doc()
        for token in ("53.80%", "1.486", "\u221225.85%", "32.52%"):
            self.assertIn(token, text)

    def test_doc_states_the_caveats(self):
        text = self._doc()
        self.assertIn("survivorship", text.lower())
        self.assertIn("3.87x", text)
        self.assertIn("not hard-capped", text)
        self.assertIn("29.62%", text)
        self.assertIn("knife-edge", text)
        self.assertIn("rank buffer", text)
        self.assertIn("audit_hardcap.json", text)
        self.assertIn("trim every bar", text)
        self.assertIn("0.36\u20130.47pp", text)

    def test_every_artifact_the_doc_names_exists(self):
        text = self._doc()
        named = sorted(set(re.findall(r"results/(audit_[a-z0-9_]+\.json)", text)))
        self.assertGreater(len(named), 10)
        missing = [n for n in named if not (RESULTS / n).exists()]
        self.assertEqual(missing, [])

    def test_doc_does_not_claim_results_is_gitignored(self):
        # results/ is tracked (353 files); only tmp/ is ignored.  The doc used
        # to say the opposite, which made the proof look unreproducible.
        text = self._doc()
        self.assertNotIn("`results/` (gitignored", text)
        self.assertNotIn("both are\ngitignored", text)
        self.assertIn("tracked in git", text)


class ForwardTestPreRegistrationTests(SimpleTestCase):
    """The forward test is pre-registered, not decided after the fact.

    ``docs/v8_forward_test.md`` fixes the two candidates, the window, the
    evaluation dates and the decision bar before any forward data is read.
    Editing it after the first read is a new pre-registration, so these
    assertions are the guard against a quiet rewrite.
    """

    def _doc(self):
        if not FORWARD_DOC.exists():
            self.skipTest("docs/v8_forward_test.md is not on this host")
        return FORWARD_DOC.read_text(encoding="utf-8")

    def test_candidates_and_window_are_named(self):
        text = self._doc()
        self.assertIn("rebal 7", text)
        self.assertIn("signal_window = 60", text)
        self.assertIn("2026-12-21", text)
        self.assertIn("2027-06-23", text)
        self.assertIn("2027-12-21", text)

    def test_decision_bar_is_the_sweep_bar(self):
        text = self._doc()
        self.assertIn("p5 > 0", text)
        self.assertIn("\u22120.30", text)
        self.assertIn("0.75", text)

    def test_pre_registered_before_the_first_read(self):
        text = self._doc()
        self.assertIn("Pre-registered **2026-12-24**", text)
        self.assertIn("No evaluation before the interim date", text)

    def test_baselines_match_the_sweep_artifact(self):
        path = RESULTS / "audit_sweep.json"
        if not path.exists():
            self.skipTest("results/audit_sweep.json is not on this host")
        art = json.loads(path.read_text(encoding="utf-8"))
        by_name = {c["name"]: c for c in art["candidates"]}
        text = self._doc()
        r7 = by_name["rebal 7"]
        self.assertAlmostEqual(r7["cagr"], 58.40, places=2)
        self.assertAlmostEqual(r7["sharpe"], 1.5924, places=4)
        self.assertAlmostEqual(r7["maxdd"], -25.40, places=2)
        self.assertAlmostEqual(r7["surv"], 90.0, places=1)
        self.assertAlmostEqual(r7["boot"]["dsharpe"], 0.1065, places=4)
        self.assertAlmostEqual(r7["boot"]["p5"], -0.1725, places=4)
        self.assertAlmostEqual(r7["boot"]["p_gt0"], 0.7325, places=4)
        self.assertIn("58.40% / 1.592 / \u221225.40% / 90.0%", text)
        self.assertIn("dSharpe +0.1065, p5 \u22120.1725, P(>0) 0.7325", text)
        for name, sharpe in (
            ("tstat 40d", 0.8935),
            ("tstat 60d (incumbent)", 1.4859),
            ("tstat 90d", 0.7547),
            ("tstat 120d", 0.599),
        ):
            self.assertAlmostEqual(by_name[name]["sharpe"], sharpe, places=4)
        self.assertIn(
            "40d \u2192 0.893, 60d \u2192 1.486, 90d \u2192 0.755, 120d \u2192 0.599", text
        )
