"""UI-B21: the Overview regime card must show its as-of date and stale warning.

``ui_views.desk`` passed ``regime_stale`` / ``regime_as_of`` to the template but
``desk.html`` never rendered them, so an old regime/vol snapshot looked current
even when the price panel was stale.  The card now always shows ``as of <date>``,
adds a warning badge + banner when the snapshot is stale, and tones down the
live-decision copy ("evaluated at the close", "Next evaluation 16:05 ET") while
the engine will not trade.
"""

from __future__ import annotations

from decimal import Decimal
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


def _v8_payload(**overrides):
    payload = {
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
        "picks": [{"ticker": "NVDA", "weight": 0.25}],
        "universe": 412,
        "ranked": ["NVDA", "MSFT"],
        "windows": [{"window": 10, "above": True}, {"window": 30, "above": False}],
        "age_sessions": 21,
        "age_since": "2026-11-20",
        "risk_on": True,
        "rebalances": 3,
        "rebalance_log": [],
        "config": {
            "top_n": 4,
            "rebal": 5,
            "vol_look": 20,
            "target_vol": 0.18,
            "gross_ceiling": 3.5,
            "windows": [10, 30],
            "caps": [{"ticker": "SPY", "cap": 0.95}],
        },
    }
    payload.update(overrides)
    return payload


def _v10_payload(**overrides):
    payload = {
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
    payload.update(overrides)
    return payload


class _DeskRegimeMixin:
    def _desk(self, payload):
        with patch(
            "trading.services.market_regime.get_display_regime",
            return_value=payload,
        ):
            response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class V8RegimeStaleTests(_DeskRegimeMixin, AuthenticatedTestCase):
    def setUp(self):
        _make_portfolio()
        settings_obj = SystemSettings.get_settings()
        settings_obj.strategy = "v8"
        settings_obj.save(update_fields=["strategy"])

    def test_fresh_v8_regime_shows_as_of_and_no_warning(self):
        html = self._desk(_v8_payload())
        self.assertIn("data-regime-asof", html)
        self.assertIn("as of 18 Dec", html)
        self.assertNotIn("data-regime-stale", html)
        self.assertNotIn("data-regime-stale-note", html)
        self.assertIn("evaluated at the close", html)
        self.assertIn("Next evaluation", html)
        self.assertIn("Evaluation at the close", html)

    def test_stale_v8_regime_shows_badge_banner_and_pauses_copy(self):
        html = self._desk(
            _v8_payload(data_stale=True, as_of="2026-12-17")
        )
        self.assertIn("data-regime-stale", html)
        self.assertIn("Stale data", html)
        self.assertIn("data-regime-stale-note", html)
        self.assertIn("Latest completed session 17 Dec", html)
        self.assertIn("expected 18 Dec", html)
        self.assertIn("as of 17 Dec", html)
        self.assertIn("last completed session", html)
        self.assertNotIn("evaluated at the close", html)
        self.assertIn("Evaluation paused", html)
        self.assertNotIn("Next evaluation", html)
        self.assertNotIn("Evaluation at the close", html)
        # the V8 panel itself still renders its vote and gross
        self.assertIn("73%", html)
        self.assertIn("1.59\u00d7", html)

    def test_pending_v8_regime_says_no_completed_session(self):
        html = self._desk(
            _v8_payload(
                status="DATA_PENDING",
                label="Data pending",
                data_stale=True,
                as_of=None,
                windows=[],
                age_sessions=None,
                age_since=None,
                regime_vote=None,
                gross=None,
                vol_scale=None,
                cap_scale=None,
                realised_vol=None,
                picks=[],
            )
        )
        self.assertIn("no completed session", html)
        self.assertIn("data-regime-stale-note", html)
        self.assertIn("Latest completed session unknown", html)


class V10RegimeStaleTests(_DeskRegimeMixin, AuthenticatedTestCase):
    def setUp(self):
        _make_portfolio()
        settings_obj = SystemSettings.get_settings()
        settings_obj.strategy = "v10"
        settings_obj.save(update_fields=["strategy"])

    def test_fresh_v10_regime_shows_as_of_and_no_warning(self):
        html = self._desk(_v10_payload())
        self.assertIn("as of 18 Dec", html)
        self.assertNotIn("data-regime-stale", html)
        self.assertIn("5 states · evaluated at the close", html)
        self.assertIn("Next evaluation", html)

    def test_stale_v10_regime_shows_badge_banner_and_keeps_the_ladder(self):
        html = self._desk(
            _v10_payload(data_stale=True, as_of="2026-12-16")
        )
        self.assertIn("data-regime-stale", html)
        self.assertIn("Stale data", html)
        self.assertIn("Latest completed session 16 Dec", html)
        self.assertIn("expected 18 Dec", html)
        self.assertIn("as of 16 Dec", html)
        self.assertIn("5 states · last completed session", html)
        self.assertNotIn("evaluated at the close", html)
        self.assertIn("Evaluation paused", html)
        self.assertNotIn("Next evaluation", html)
        # the V10.1 ladder is still rendered (5 rungs)
        self.assertEqual(html.count('class="node'), 5)
