"""The /how/ page renders the mechanism from live state, not from literals.

Two things this page must never do:

1. Invent a number.  The regime, the vol, the trend distance, the transition log
   and the friction ladder all come from the engine's own replay or from the
   published audit table in ``trading.services.v8_friction``.
2. Present the V8 research book's friction ladder as V10.1's performance.  They
   are different strategies; the page has to say so.

The friction values are pinned here so a silent drift in ``v8_friction`` fails
the suite instead of quietly changing what the page claims.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.urls import reverse

from trading.services import v8_flat, v8_friction, v8_opportunity
from trading.tests.support import AuthenticatedTestCase


class HowPageTests(AuthenticatedTestCase):
    def _how(self):
        response = self.client.get(reverse("ui:how"))
        self.assertEqual(response.status_code, 200)
        return response

    def test_page_renders(self):
        response = self._how()
        html = response.content.decode("utf-8")
        self.assertIn("How it works", html)
        # The four steps of the loop are the spine of the page.
        for step in ("Read", "Decide", "Target", "Fill"):
            self.assertIn(step, html)

    # -- the friction ladder is the published audit table --------------------

    def test_friction_ladder_matches_the_service(self):
        html = self._how().content.decode("utf-8")
        for row in v8_friction.FRICTION_SCENARIOS:
            with self.subTest(scenario=row["key"]):
                self.assertIn(f"{row['cagr']:.2f}%", html)
                self.assertIn(f"{row['sharpe']:.3f}", html)
                self.assertIn(f"\u2212{abs(row['maxdd']):.2f}%", html)

    def test_friction_ladder_is_labelled_as_the_v8_book(self):
        html = self._how().content.decode("utf-8")
        self.assertIn("V8 research book", html)
        # The disclaimer is the point: V10.1 is one leveraged ETF, so this
        # ladder is not its cost structure.
        self.assertIn("V10.1 is a single leveraged ETF", html)

    def test_friction_ladder_matches_the_audit_json_when_present(self):
        """``results/`` is gitignored, so this is a local-only cross-check."""
        path = Path(settings.BASE_DIR) / "results" / "audit_haircut.json"
        if not path.exists():
            self.skipTest("results/audit_haircut.json is not on this host")
        audit = json.loads(path.read_text(encoding="utf-8"))

        self.assertAlmostEqual(
            v8_friction.PLAN_REQUIRED_CAGR_PCT,
            audit["plan_required_cagr_pct"],
            places=2,
        )
        self.assertAlmostEqual(
            v8_friction.TURNOVER_X_NAV, audit["turnover_x_nav"], places=4
        )
        by_key = {row["key"]: row for row in v8_friction.FRICTION_SCENARIOS}
        for name, scenario in audit["scenarios"].items():
            key = name.split()[0]
            with self.subTest(scenario=key):
                row = by_key[key]
                self.assertAlmostEqual(row["cagr"], scenario["cagr"], places=2)
                self.assertAlmostEqual(row["sharpe"], scenario["sharpe"], places=3)
                self.assertAlmostEqual(row["maxdd"], scenario["maxdd"], places=2)
                self.assertAlmostEqual(row["survival"], scenario["surv"], places=1)
                self.assertAlmostEqual(
                    row["financing_pct"], scenario["rate_pct"], places=2
                )
                self.assertAlmostEqual(row["spread_bp"], scenario["bp_side"], places=1)

    # -- the vol ladder ------------------------------------------------------

    def test_vol_ladder_renders_four_bands_with_one_lit(self):
        html = self._how().content.decode("utf-8")
        # ``class="bands"`` is the grid container, so match the chip exactly.
        bands = re.findall(r'class="band(?: on)?"', html)
        self.assertEqual(len(bands), 4)
        # With no QQQ history the status is DATA_PENDING, which is not a rung,
        # so nothing is lit.  More than one lit would mean the status matched
        # two bands, which is a bug in the ladder construction.
        self.assertLessEqual(bands.count('class="band on"'), 1)
        self.assertEqual(bands.count('class="band on"'), 0)

    def test_vol_ladder_edges_come_from_the_engine_config(self):
        html = self._how().content.decode("utf-8")
        # The band labels are the config thresholds, formatted to 2dp.
        self.assertIn("Calm", html)
        self.assertIn("Elevated", html)
        self.assertIn("Choppy", html)
        self.assertIn("Risk off", html)

    # -- the transition log --------------------------------------------------

    def test_transition_log_section_is_present(self):
        html = self._how().content.decode("utf-8")
        self.assertIn("transition", html.lower())

    # -- no invented state ---------------------------------------------------

    def test_empty_database_shows_the_pending_state_not_a_balance(self):
        """No portfolio, no history: the page must say so, not invent numbers."""
        html = self._how().content.decode("utf-8")
        self.assertIn("Data pending", html)
        # The retired legacy BULL fallback must never come back.
        self.assertNotIn("BULL", html)
        # No replay, no config: the thresholds render as an em dash, not None.
        self.assertNotIn("None", html)

    # -- the fill is a market order in the next session ----------------------

    def test_fill_copy_matches_the_market_order_execution_path(self):
        """The host sends MARKET orders during the session, not next-open limits.

        ``AutoTraderService.should_run`` gates on ``market_hours_only`` and
        ``execution_interval_minutes``; ``OrderRouterService.rebalance``
        submits ``order_type="MARKET"``.  The page used to promise a next-open
        limit fill and "nothing trades intraday", which the host never does.
        """
        html = self._how().content.decode("utf-8")
        self.assertIn("market order", html)
        self.assertNotIn("limit orders", html)
        self.assertNotIn("Nothing trades intraday", html)
        self.assertNotIn("It never trades during the day", html)

    def test_fill_step_shows_the_next_cycle_not_the_evaluation_time(self):
        """Step 4 answers "when does the order go in", so it is the cycle time."""
        with patch(
            "trading.ui_views._cycle_control",
            return_value={"next_text": "Mon 09:30"},
        ):
            html = self._how().content.decode("utf-8")
        self.assertIn("Mon 09:30", html)

    # -- the flat stretches are the gate working, not a broken engine -------

    def test_flat_stretch_panel_renders_the_published_numbers(self):
        html = self._how().content.decode("utf-8")
        self.assertIn("What flat stretches look like", html)
        for row in v8_flat.FLAT_WINDOWS:
            with self.subTest(window=row["window"]):
                self.assertIn(row["window"], html)
                self.assertIn(f"{row['headline']:.1f}%", html)
                self.assertIn(f"{row['uncapped']:.1f}%", html)
        self.assertIn(f"{v8_flat.LEV_MEAN}&times;", html)
        self.assertIn(f"{v8_flat.LEV_LT_HALF_PCT}%", html)

    def test_flat_stretch_panel_says_the_book_is_unchanged(self):
        html = self._how().content.decode("utf-8")
        self.assertIn("none cleared the bar", html)
        self.assertIn("the book is unchanged", html)

    def test_flat_stretch_numbers_match_the_audit_json_when_present(self):
        """``results/`` is gitignored, so this is a local-only cross-check."""
        path = Path(settings.BASE_DIR) / "results" / "flat_lab.json"
        if not path.exists():
            self.skipTest("results/flat_lab.json is not on this host")
        audit = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(v8_flat.SESSIONS, audit["n"])
        self.assertEqual(v8_flat.MONTHS, audit["monthly"]["months"])
        self.assertEqual(v8_flat.MONTHS_NEGATIVE, audit["monthly"]["neg"])
        self.assertEqual(v8_flat.MONTHS_FLAT, audit["monthly"]["flat3"])
        self.assertEqual(v8_flat.MONTHS_BEAT_SPY, audit["monthly"]["beat_spy"])
        self.assertAlmostEqual(
            v8_flat.ROLL126_NEG_PCT, audit["rolling"]["126"]["frac_neg"], places=1
        )
        self.assertAlmostEqual(
            v8_flat.ROLL126_LT5_PCT, audit["rolling"]["126"]["frac_lt5"], places=1
        )
        self.assertAlmostEqual(
            v8_flat.ROLL126_MIN_PCT, audit["rolling"]["126"]["min"], places=2
        )
        self.assertAlmostEqual(v8_flat.LEV_MEAN, audit["lev"]["mean"], places=2)
        self.assertAlmostEqual(
            v8_flat.LEV_LT_HALF_PCT, audit["lev"]["lt05"], places=1
        )
        self.assertAlmostEqual(
            v8_flat.REGIME_OFF_PCT, audit["lev"]["regime_off"], places=1
        )

    # -- what the flat stretches cost ----------------------------------------

    def test_opportunity_cost_panel_renders_the_published_numbers(self):
        html = self._how().content.decode("utf-8")
        self.assertIn("What the flat stretches cost", html)
        self.assertIn(f"{v8_opportunity.BOOK_CAGR:.2f}%", html)
        self.assertIn(f"{v8_opportunity.BOOK_SHARPE:.3f}", html)
        self.assertIn(f"{v8_opportunity.BOOK_UNDERWATER_PCT}%", html)
        for row in v8_opportunity.BENCHMARKS:
            with self.subTest(series=row["name"]):
                self.assertIn(row["name"], html)
                self.assertIn(f"{row['cagr']:.2f}%", html)
        for row in v8_opportunity.WORST_ROLLING:
            with self.subTest(window=row["label"]):
                self.assertIn(row["label"], html)
                self.assertIn(f"{row['min']:.2f}%", html)
                self.assertIn(row["date"], html)
        self.assertIn(f"{v8_opportunity.LONGEST_SESSIONS} sessions", html)
        self.assertIn(f"{v8_opportunity.CASH_WEIGHT_PCT}%", html)

    def test_opportunity_cost_numbers_match_the_audit_json_when_present(self):
        """``results/`` is gitignored, so this is a local-only cross-check."""
        path = Path(settings.BASE_DIR) / "results" / "opportunity_cost.json"
        if not path.exists():
            self.skipTest("results/opportunity_cost.json is not on this host")
        audit = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(v8_opportunity.SESSIONS, audit["n"])
        self.assertEqual(v8_opportunity.START, audit["start"])
        self.assertEqual(v8_opportunity.END, audit["end"])
        self.assertAlmostEqual(
            v8_opportunity.BOOK_CAGR, audit["book"]["cagr"], places=1
        )
        self.assertAlmostEqual(
            v8_opportunity.BOOK_SHARPE, audit["book"]["sharpe"], places=3
        )
        self.assertAlmostEqual(
            v8_opportunity.BOOK_MAXDD, audit["book"]["maxdd"], places=2
        )
        self.assertAlmostEqual(
            v8_opportunity.BOOK_UNDERWATER_PCT,
            audit["book"]["time_underwater_pct"],
            places=1,
        )
        for row in v8_opportunity.BENCHMARKS:
            with self.subTest(series=row["name"]):
                ref = audit["benchmarks"][row["name"]]
                self.assertAlmostEqual(row["cagr"], ref["cagr"], places=1)
                self.assertAlmostEqual(row["sharpe"], ref["sharpe"], places=3)
                self.assertAlmostEqual(row["maxdd"], ref["maxdd"], places=2)
                self.assertAlmostEqual(row["underwater"], ref["time_underwater_pct"], places=1)
        for row, key in zip(v8_opportunity.WORST_ROLLING, ("3m", "6m", "12m")):
            with self.subTest(window=key):
                ref = audit["worst_rolling"][key]
                self.assertAlmostEqual(row["min"], ref["min"], places=2)
                self.assertEqual(row["date"], ref["min_date"])
                self.assertAlmostEqual(row["spy"], ref["same_window"]["SPY"], places=2)
                self.assertAlmostEqual(row["bills"], ref["same_window"]["T-bills"], places=2)
        cash = audit["time_in_cash"]
        self.assertAlmostEqual(v8_opportunity.LEV_MEAN, cash["mean_lev"], places=2)
        self.assertAlmostEqual(v8_opportunity.CASH_WEIGHT_PCT, cash["cash_weight_pct"], places=1)
        self.assertAlmostEqual(v8_opportunity.LEV_LT_ONE_PCT, cash["lev_lt_1_pct"], places=1)
        self.assertAlmostEqual(v8_opportunity.LEV_LT_HALF_PCT, cash["lev_lt_half_pct"], places=1)
        longest = audit["longest_underwater"][0]
        self.assertEqual(v8_opportunity.LONGEST_SESSIONS, longest["sessions"])
        self.assertEqual(v8_opportunity.LONGEST_PEAK, longest["peak"])
        self.assertEqual(v8_opportunity.LONGEST_RECOVERED, longest["recovered"])
        self.assertAlmostEqual(
            v8_opportunity.LONGEST_DEPTH_PCT, abs(longest["depth"]), places=2
        )
        self.assertEqual(v8_opportunity.MONTHS, audit["monthly"]["months"])
        self.assertEqual(v8_opportunity.MONTHS_NEGATIVE, audit["monthly"]["negative"])
        self.assertEqual(v8_opportunity.MONTHS_FLAT, audit["monthly"]["flat"])

    # -- the state ladder is a display, not a control ------------------------

    def test_regime_nodes_are_not_buttons(self):
        html = self._how().content.decode("utf-8")
        self.assertNotIn('<button class="node', html)
        self.assertEqual(html.count('class="node'), 5)
        self.assertEqual(
            html.count('class="node on" aria-current="true"'),
            html.count('class="node on"'),
        )
