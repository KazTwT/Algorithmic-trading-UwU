"""UI-B20: the topbar market clock must not freeze between reloads.

``_market_clock()`` renders the session state, ET time and countdown once,
server-side.  A page left open across 09:30 or 16:00 ET kept showing the state
it was rendered with.  The clock now ships the ET minutes the client needs
(``open_minute`` / ``close_minute``), ``v12.js`` ticks the wall clock and the
countdown locally, and ``/ui/clock/`` is re-asked whenever the session boundary
is crossed so holidays and 13:00 early closes stay the server's call.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import Client, SimpleTestCase
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import _market_clock, shell_decision_time

ET = ZoneInfo("America/New_York")


def _et(year, month, day, hour, minute):
    return datetime(year, month, day, hour, minute, tzinfo=ET)


class MarketClockStateTests(SimpleTestCase):
    def _clock(self, dt):
        with patch(
            "trading.services.market_calendar.get_eastern_time", return_value=dt
        ):
            return _market_clock()

    def test_premarket_counts_down_to_the_open(self):
        clock = self._clock(_et(2026, 12, 22, 8, 15))
        self.assertEqual(clock["state"], "Pre-market")
        self.assertEqual(clock["time"], "08:15")
        self.assertEqual(clock["countdown"], "1h 15m")
        self.assertEqual(clock["next_label"], "Open")
        self.assertEqual(clock["next_time"], "09:30")
        self.assertFalse(clock["is_open"])
        self.assertEqual(clock["open_minute"], 9 * 60 + 30)
        self.assertEqual(clock["close_minute"], 16 * 60)

    def test_open_counts_down_to_the_close(self):
        clock = self._clock(_et(2026, 12, 22, 10, 30))
        self.assertEqual(clock["state"], "Open")
        self.assertEqual(clock["countdown"], "5h 30m")
        self.assertEqual(clock["next_label"], "Close")
        self.assertEqual(clock["next_time"], "16:00")
        self.assertTrue(clock["is_open"])

    def test_after_hours_has_no_countdown(self):
        clock = self._clock(_et(2026, 12, 22, 17, 0))
        self.assertEqual(clock["state"], "After hours")
        self.assertEqual(clock["countdown"], "—")
        self.assertFalse(clock["is_open"])

    def test_after_hours_points_at_the_evaluation(self):
        # 16:02: the close has passed, the 16:05 evaluation has not.
        clock = self._clock(_et(2026, 12, 22, 16, 2))
        self.assertEqual(clock["state"], "After hours")
        self.assertEqual(clock["next_label"], "Evaluation")
        self.assertEqual(clock["next_time"], "16:05")

    def test_after_the_evaluation_points_at_the_next_open(self):
        clock = self._clock(_et(2026, 12, 22, 16, 30))
        self.assertEqual(clock["next_label"], "Next open")
        self.assertEqual(clock["next_time"], "09:30")

    def test_weekend_is_closed(self):
        clock = self._clock(_et(2026, 12, 26, 10, 0))
        self.assertEqual(clock["state"], "Closed")
        self.assertEqual(clock["countdown"], "—")
        self.assertEqual(clock["next_label"], "Next open")
        self.assertEqual(clock["next_time"], "09:30")

    def test_holiday_is_closed_even_mid_session(self):
        # 2026-12-25 is a Friday and a market holiday.
        clock = self._clock(_et(2026, 12, 25, 10, 0))
        self.assertEqual(clock["state"], "Closed")
        self.assertFalse(clock["is_open"])
        self.assertEqual(clock["next_label"], "Next open")

    def test_early_close_moves_the_decision_and_the_countdown(self):
        # 2026-11-27 is the Friday after Thanksgiving: 13:00 ET close.
        clock = self._clock(_et(2026, 11, 27, 12, 0))
        self.assertEqual(clock["state"], "Open")
        self.assertEqual(clock["next_label"], "Close")
        self.assertEqual(clock["next_time"], "13:00")
        self.assertEqual(clock["close_minute"], 13 * 60)
        self.assertEqual(clock["countdown"], "1h 00m")

    def test_early_close_evaluation_is_five_minutes_after_the_close(self):
        clock = self._clock(_et(2026, 11, 27, 13, 2))
        self.assertEqual(clock["state"], "After hours")
        self.assertEqual(clock["next_label"], "Evaluation")
        self.assertEqual(clock["next_time"], "13:05")
        self.assertEqual(clock["eval_minute"], 13 * 60 + 5)

    def test_open_boundary_flips_at_0930(self):
        self.assertEqual(self._clock(_et(2026, 12, 22, 9, 29))["state"], "Pre-market")
        self.assertEqual(self._clock(_et(2026, 12, 22, 9, 29))["countdown"], "0h 01m")
        self.assertEqual(self._clock(_et(2026, 12, 22, 9, 30))["state"], "Open")

    def test_close_boundary_flips_at_1600(self):
        self.assertEqual(self._clock(_et(2026, 12, 22, 15, 59))["state"], "Open")
        self.assertEqual(self._clock(_et(2026, 12, 22, 15, 59))["countdown"], "0h 01m")
        self.assertEqual(self._clock(_et(2026, 12, 22, 16, 0))["state"], "After hours")


class MarketClockEndpointTests(TestCase):
    def test_clock_endpoint_returns_the_snapshot(self):
        response = self.client.get(reverse("ui:clock"))
        self.assertEqual(response.status_code, 200)
        data = response.json()
        for key in (
            "state",
            "time",
            "next_label",
            "next_time",
            "countdown",
            "is_open",
            "open_minute",
            "close_minute",
            "eval_minute",
        ):
            self.assertIn(key, data)
        self.assertIn(data["state"], ("Open", "Pre-market", "After hours", "Closed"))

    def test_clock_endpoint_requires_login(self):
        response = Client().get(reverse("ui:clock"))
        self.assertEqual(response.status_code, 302)

    def test_clock_endpoint_rejects_post(self):
        self.assertEqual(self.client.post(reverse("ui:clock")).status_code, 405)

    def test_desk_page_ships_the_clock_hooks(self):
        body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn("data-clock", body)
        self.assertIn(f'data-clock-url="{reverse("ui:clock")}"', body)
        self.assertIn("data-open-minute=", body)
        self.assertIn("data-close-minute=", body)
        self.assertIn("data-clock-state", body)
        self.assertIn("data-clock-time", body)
        self.assertIn("data-clock-countdown", body)
        self.assertIn("data-clock-next-label", body)
        self.assertIn("data-clock-next", body)

    def test_clock_does_not_use_the_generic_data_state_hook(self):
        # data-state is the universe/filter card convention; the clock must not
        # add a sixth value to that set (see test_ui_universe_filter_counts).
        body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn("data-clock-session=", body)
        tag = body[body.index("data-clock "):]
        tag = tag[: tag.index(">")]
        self.assertNotIn("data-state=", tag)

    def test_clock_script_ticks_and_refreshes(self):
        from pathlib import Path

        import trading

        js = (
            Path(trading.__file__).resolve().parent / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("data-clock", js)
        self.assertIn("America/New_York", js)
        self.assertIn("visibilitychange", js)
        self.assertIn("setInterval", js)


class TopbarDeadlineCopyTests(TestCase):
    """UI-C16: the topbar names the deadline its countdown is heading to."""

    def test_topbar_no_longer_says_decision(self):
        body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertNotIn("Decision <b", body)
        self.assertIn("data-clock-next-label", body)
        self.assertIn("data-clock-next", body)

    def test_clock_script_updates_the_label_and_the_time(self):
        from pathlib import Path

        import trading

        js = (
            Path(trading.__file__).resolve().parent / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("data-clock-next-label", js)
        self.assertIn("data.next_label", js)
        self.assertIn("data.next_time", js)
        self.assertNotIn("data.decision", js)


class ShellDecisionTimeTests(SimpleTestCase):
    def test_regular_day_evaluates_five_minutes_after_the_close(self):
        self.assertEqual(shell_decision_time(_et(2026, 12, 22, 10, 0)), "16:05 ET")

    def test_early_close_moves_the_evaluation(self):
        # 2026-11-27 is the Friday after Thanksgiving: 13:00 ET close.
        self.assertEqual(shell_decision_time(_et(2026, 11, 27, 10, 0)), "13:05 ET")


class DeskNextCardTests(TestCase):
    def test_next_card_quotes_the_evaluation_time(self):
        from decimal import Decimal

        from portfolio.models import Portfolio

        Portfolio.objects.create(
            name="Desk Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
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
        with patch(
            "trading.services.market_regime.get_display_regime",
            return_value=payload,
        ):
            body = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn("Evaluation at the close", body)
        self.assertIn(shell_decision_time(), body)
