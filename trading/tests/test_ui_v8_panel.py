"""The Overview and How pages must render the engine that is actually live.

UI-A5: with ``SystemSettings.strategy == "v8"`` both pages used to show the
V10.1 five-rung ladder, the QQQ 200-day gauge and the V10.1 replay copy under
a "V8" heading.  These tests pin the branch: V8 shows the SPY vote, the gross
scaling and the target book; V10.1 keeps its ladder; the re-entry buffer is a
fraction rendered as a percentage.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase


def _make_portfolio():
    """The desk only renders its dashboard when the operator owns a book."""
    return Portfolio.objects.create(
        name="Desk Book",
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
    )


def _v8_payload():
    return {
        "label": "Risk on - 1.59x gross",
        "status": "RISK_ON",
        "description": "V8 test payload",
        "data_stale": False,
        "expected_session": "2026-12-18",
        "long_entry_allowed": True,
        "target": "NVDA, MSFT at 1.59x gross",
        "as_of": "2026-12-18",
        "rhi_category": "Bull",
        "rhi_badge_css": "",
        "regime_vote": 0.7272727272727273,
        "gross": 1.59,
        "vol_scale": 0.91,
        "cap_scale": 1.0,
        "realised_vol": 0.184,
        "picks": [
            {"ticker": "NVDA", "weight": 0.25},
            {"ticker": "MSFT", "weight": 0.25},
        ],
        "universe": 412,
        "ranked": ["NVDA", "MSFT", "AAPL"],
        "windows": [
            {"window": 10, "above": True},
            {"window": 30, "above": True},
            {"window": 60, "above": False},
        ],
        "age_sessions": 21,
        "age_since": "2026-11-20",
        "risk_on": True,
        "rebalances": 3,
        "rebalance_log": [
            {"date": "2026-12-18", "gross": 1.59, "names": ["NVDA", "MSFT"]},
        ],
        "cash_weight": 0.0,
        "next_rebalance": "2026-12-29",
        "sessions_to_rebalance": 2,
        "config": {
            "top_n": 4,
            "rebal": 5,
            "vol_look": 20,
            "target_vol": 0.18,
            "gross_ceiling": 3.5,
            "windows": [10, 30, 60],
            "caps": [{"ticker": "SPY", "cap": 0.95}],
        },
    }


def _v10_payload():
    return {
        "label": "Risk off",
        "status": "RISK_OFF",
        "description": "V10.1 test payload",
        "data_stale": False,
        "expected_session": "2026-12-18",
        "long_entry_allowed": False,
        "target": "BIL",
        "as_of": "2026-12-18",
        "rhi_category": "Defensive",
        "rhi_badge_css": "",
        "qqq_vol20": 0.43,
        "qqq_close": 500.0,
        "qqq_sma200": 480.0,
    }


class _RegimeStubMixin:
    def _get(self, name, payload):
        with patch(
            "trading.services.market_regime.get_display_regime",
            return_value=payload,
        ):
            response = self.client.get(reverse(name))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class V8PanelTests(_RegimeStubMixin, AuthenticatedTestCase):
    def setUp(self):
        _make_portfolio()
        settings_obj = SystemSettings.get_settings()
        settings_obj.strategy = "v8"
        settings_obj.save(update_fields=["strategy"])

    def test_desk_renders_the_v8_vote_not_the_v10_ladder(self):
        html = self._get("ui:desk", _v8_payload())
        # the V8 panel: vote, gross scaling, window chips, target book
        self.assertIn("3 windows", html)
        self.assertIn("73%", html)
        self.assertIn("1.59\u00d7", html)
        self.assertIn("0.91\u00d7", html)
        self.assertIn("3.50\u00d7", html)
        self.assertIn("10d", html)
        self.assertIn("NVDA", html)
        self.assertIn("25.0%", html)
        self.assertIn("21 sessions", html)
        # the V10.1 ladder must not leak into the V8 panel
        self.assertNotIn("5 states", html)
        self.assertNotIn("QQQ vs 200-day", html)
        self.assertNotIn("Closes below 200-day", html)
        self.assertNotIn("Re-entry buffer", html)
        self.assertNotIn("TQQQ", html)

    def test_how_renders_the_v8_mechanism_not_the_v10_replay(self):
        html = self._get("ui:how", _v8_payload())
        self.assertIn("Rebalance log", html)
        self.assertIn("73%", html)
        self.assertIn("1.59\u00d7", html)
        self.assertIn("NVDA", html)
        self.assertIn("2 of 3", html)  # agree of window_count
        # V10.1 copy must be gone
        self.assertNotIn("The rung picks one fund", html)
        self.assertNotIn("Calm holds", html)
        self.assertNotIn("Transition log", html)
        self.assertNotIn("Re-entry buffer", html)
        self.assertNotIn("Closes below 200-day", html)
        self.assertNotIn("QQQ vs 200-day", html)

    def test_v8_pending_payload_renders_without_inventing_numbers(self):
        pending = {
            "label": "Data pending",
            "status": "DATA_PENDING",
            "description": "Waiting for the V8 price panel.",
            "as_of": None,
            "regime_vote": None,
            "gross": None,
            "vol_scale": None,
            "cap_scale": None,
            "realised_vol": None,
            "picks": [],
            "windows": [],
            "config": {},
        }
        html = self._get("ui:desk", pending)
        self.assertIn("vote pending", html)
        self.assertIn("Data pending", html)
        self.assertNotIn("5 states", html)
        how_html = self._get("ui:how", pending)
        self.assertIn("No V8 panel yet", how_html)
        self.assertNotIn("The rung picks one fund", how_html)
        # A missing config value renders as an em dash, never the Python None.
        self.assertNotIn("None", how_html)


class V8WhyBlockTests(_RegimeStubMixin, AuthenticatedTestCase):
    """The desk must say why the book is the size it is, and when it may trade.

    The regime panel already shows the vote and the gross; this block adds the
    cash left uninvested, the grid date the book may next trade on, and the two
    vote thresholds that would move it either way.
    """

    def setUp(self):
        _make_portfolio()
        settings_obj = SystemSettings.get_settings()
        settings_obj.strategy = "v8"
        settings_obj.save(update_fields=["strategy"])

    def test_why_block_shows_cash_the_grid_date_and_the_thresholds(self):
        html = self._get("ui:desk", _v8_payload())
        self.assertIn("data-v8-why", html)
        self.assertIn("Cash weight", html)
        self.assertIn("0% of NAV", html)
        self.assertIn("Next rebalance", html)
        self.assertIn("29 Dec", html)
        self.assertIn("2 sessions", html)
        self.assertIn("Re-risk at", html)
        self.assertIn("Risk off at", html)
        self.assertIn("2 of 3", html)
        # 3 windows, 2 up: one flip below its SMA turns the regime off.
        self.assertIn("<b>1</b> window below its SMA turns the regime off", html)

    def test_why_block_names_the_vote_as_the_limiter_when_it_is(self):
        payload = _v8_payload()
        payload.update(
            regime_vote=6 / 11,
            gross=1.909,
            vol_scale=3.5,
            cap_scale=1.0,
            windows=[
                {"window": n, "above": i < 6}
                for i, n in enumerate((10, 30, 60, 100, 125, 150, 175, 200, 225, 250, 300))
            ],
            config=dict(payload["config"], windows=[10, 30, 60, 100, 125, 150, 175, 200, 225, 250, 300]),
        )
        html = self._get("ui:desk", payload)
        self.assertIn("6 of 11", html)
        self.assertIn("5</b> more windows above their SMA would take gross to <b>3.50", html)
        self.assertIn("vote 100%", html)

    def test_why_block_is_absent_when_the_payload_has_no_sizing_numbers(self):
        pending = {
            "label": "Data pending",
            "status": "DATA_PENDING",
            "description": "Waiting for the V8 price panel.",
            "as_of": None,
            "regime_vote": None,
            "gross": None,
            "vol_scale": None,
            "cap_scale": None,
            "realised_vol": None,
            "picks": [],
            "windows": [],
            "config": {},
        }
        html = self._get("ui:desk", pending)
        self.assertNotIn("data-v8-why", html)
        self.assertNotIn("Next rebalance", html)

    def test_sizing_notes_math(self):
        from trading.ui_views import _v8_sizing_notes

        # vote-limited: 11 windows, 6 up, vol scale at its ceiling.
        rerisk, derisk = _v8_sizing_notes(3.5, 1.0, 3.5, 6, 11)
        self.assertEqual(rerisk["windows"], 5)
        self.assertEqual(rerisk["vote_pct"], 100)
        self.assertEqual(rerisk["gross_text"], "3.50\u00d7")
        self.assertEqual(derisk["windows"], 1)
        self.assertEqual(derisk["vote_pct"], 45)

        # vol-limited: even a unanimous vote cannot reach the ceiling.
        rerisk, _ = _v8_sizing_notes(0.91, 1.0, 3.5, 2, 3)
        self.assertIsNone(rerisk["windows"])
        self.assertEqual(rerisk["gross_text"], "0.91\u00d7")

        # already at the ceiling: no window has to flip.
        rerisk, _ = _v8_sizing_notes(3.5, 1.0, 3.5, 11, 11)
        self.assertEqual(rerisk["windows"], 0)

        # no sizing numbers yet: nothing to say.
        self.assertEqual(_v8_sizing_notes(None, None, None, 0, 0), (None, None))


class V10LadderTests(_RegimeStubMixin, AuthenticatedTestCase):
    def setUp(self):
        _make_portfolio()
        settings_obj = SystemSettings.get_settings()
        settings_obj.strategy = "v10.1"
        settings_obj.save(update_fields=["strategy"])

    def test_v10_1_keeps_the_ladder_and_never_shows_the_v8_vote(self):
        html = self._get("ui:desk", _v10_payload())
        self.assertIn("5 states", html)
        self.assertIn("QQQ vs 200-day", html)
        self.assertIn("Re-entry buffer", html)
        self.assertNotIn("3 windows", html)
        self.assertNotIn("Gross ceiling", html)
        self.assertNotIn("Realised vol", html)

    def test_v10_1_how_keeps_the_replay_copy(self):
        html = self._get("ui:how", _v10_payload())
        self.assertIn("Transition log", html)
        self.assertIn("The rung picks one fund", html)
        self.assertNotIn("Rebalance log", html)
        self.assertNotIn("Gross ceiling", html)


class ReentryBufferFormatTests(AuthenticatedTestCase):
    def test_reentry_buffer_fraction_is_rendered_as_a_percentage(self):
        _make_portfolio()
        decision = SimpleNamespace(
            as_of=date(2026, 12, 18),
            targets=[],
            regime="CALM",
            qqq_vol20=0.15,
            qqq_close=500.0,
            qqq_sma_slow=480.0,
            notes=(),
            state=SimpleNamespace(below_count=0),
        )
        rungs = [(date(2026, 12, 18), "CALM", 0.15, ())]
        config = {
            "vol_calm": 0.20,
            "vol_high": 0.32,
            "panic_vol": 0.60,
            "confirm_sessions": 5,
            "reentry_buffer": 0.0125,
        }
        with patch(
            "trading.ui_views._v10_replay",
            return_value=(decision, rungs, config),
        ):
            how = self.client.get(reverse("ui:how"))
            desk = self.client.get(reverse("ui:desk"))
        self.assertEqual(how.status_code, 200)
        self.assertEqual(desk.status_code, 200)
        for response in (how, desk):
            html = response.content.decode("utf-8")
            self.assertIn("1.25%", html)
            self.assertNotIn("0.01%", html)


class BelowCountFormatTests(AuthenticatedTestCase):
    """The state machine keeps counting after the gate opens; "25 of 5" read
    like a broken fraction, so a confirmed count says so instead."""

    def setUp(self):
        _make_portfolio()

    def _html(self, below_count):
        decision = SimpleNamespace(
            as_of=date(2026, 12, 18),
            targets=[],
            regime="RISK_OFF",
            qqq_vol20=0.15,
            qqq_close=500.0,
            qqq_sma_slow=480.0,
            notes=(),
            state=SimpleNamespace(below_count=below_count),
        )
        rungs = [(date(2026, 12, 18), "RISK_OFF", 0.15, ())]
        config = {
            "vol_calm": 0.20,
            "vol_high": 0.32,
            "panic_vol": 0.60,
            "confirm_sessions": 5,
            "reentry_buffer": 0.0125,
        }
        with patch(
            "trading.ui_views._v10_replay",
            return_value=(decision, rungs, config),
        ):
            how = self.client.get(reverse("ui:how"))
            desk = self.client.get(reverse("ui:desk"))
        self.assertEqual(how.status_code, 200)
        self.assertEqual(desk.status_code, 200)
        return how.content.decode("utf-8"), desk.content.decode("utf-8")

    def test_a_confirmed_below_count_does_not_read_as_a_broken_fraction(self):
        for html in self._html(25):
            self.assertIn("25 \u00b7 confirmed", html)
            self.assertNotIn("25 of 5", html)

    def test_a_counting_below_count_still_reads_as_of(self):
        for html in self._html(3):
            self.assertIn("3 of 5", html)
