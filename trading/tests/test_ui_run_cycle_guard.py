"""The account page's "Run cycle" button must not fire a live cycle on one click.

``trigger_autotrade_cycle`` calls ``run_cycle(force=True)``, which bypasses both
the auto-trading switch and the market-hours guard, so a single click could
place orders outside the session.  The button therefore carries an explicit
confirmation and is disabled — with the reason shown — while auto-trading is
off or the market is closed.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase

UTC = dt_timezone.utc

# Wednesday 2026-12-16 15:00 UTC = 10:00 EST — the regular session is open.
OPEN_UTC = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
# Sunday 2026-12-20 19:33 UTC = 14:33 EST — the market is closed.
CLOSED_UTC = datetime(2026, 12, 20, 19, 33, tzinfo=UTC)

CONFIRM = "Run an autotrader cycle now? This may place orders in Cycle Book."


@contextmanager
def _clock(now):
    """Pin both the market clock and ``timezone.now()`` to one instant."""
    with patch(
        "trading.services.market_calendar.get_eastern_time", return_value=now
    ), patch("trading.ui_views.timezone.now", return_value=now):
        yield


class RunCycleButtonTests(TestCase):
    def setUp(self):
        self.book = Portfolio.objects.create(
            name="Cycle Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        self.url = reverse("ui:account", args=[self.book.id])

    def _settings(self, **fields):
        defaults = {
            "auto_trading_enabled": True,
            "execution_interval_minutes": 15,
            "last_autotrade_at": None,
        }
        defaults.update(fields)
        SystemSettings.objects.update_or_create(pk=1, defaults=defaults)

    def _page(self, now):
        with _clock(now):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _button(self, body):
        match = re.search(
            r"<button[^>]*trigger-cycle[^>]*>", body, re.DOTALL
        )
        self.assertIsNotNone(match, "Run cycle button missing from the account page")
        return match.group(0)

    # --- confirmation -----------------------------------------------------

    def test_button_confirms_before_running_a_cycle(self):
        self._settings(last_autotrade_at=OPEN_UTC - timedelta(hours=2))
        button = self._button(self._page(OPEN_UTC))
        self.assertIn(f'data-confirm="{CONFIRM}"', button)
        self.assertNotIn("disabled", button)

    def test_the_post_handler_aborts_when_the_confirmation_is_cancelled(self):
        js = (
            Path(__file__).resolve().parents[1] / "static" / "ui" / "v12.js"
        ).read_text(encoding="utf-8")
        self.assertIn("var ask = btn.getAttribute('data-confirm');", js)
        self.assertIn("if (ask && !window.confirm(ask)) return;", js)

    # --- disabled states --------------------------------------------------

    def test_button_is_disabled_when_auto_trading_is_off(self):
        self._settings(auto_trading_enabled=False)
        body = self._page(OPEN_UTC)
        self.assertIn("disabled", self._button(body))
        self.assertIn("Auto-trading is off", body)

    def test_button_is_disabled_when_the_market_is_closed(self):
        self._settings()
        body = self._page(CLOSED_UTC)
        self.assertIn("disabled", self._button(body))
        self.assertIn("Cycles run in the regular session", body)

    # --- market state and next scheduled cycle ----------------------------

    def test_hint_shows_the_market_state_and_next_cycle_in_eastern_time(self):
        # 14:50 UTC = 09:50 EST; +15m = 10:05 EST.
        self._settings(last_autotrade_at=datetime(2026, 12, 16, 14, 50, tzinfo=UTC))
        body = self._page(OPEN_UTC)
        self.assertIn("Market: <b>Open</b>", body)
        self.assertIn("next scheduled cycle: <b>10:05 EST</b>", body)

    def test_next_cycle_reads_due_now_once_the_interval_has_elapsed(self):
        self._settings(last_autotrade_at=OPEN_UTC - timedelta(hours=2))
        body = self._page(OPEN_UTC)
        self.assertIn("next scheduled cycle: <b>due now</b>", body)

    def test_next_cycle_reads_due_now_when_no_cycle_has_run(self):
        self._settings(last_autotrade_at=None)
        body = self._page(OPEN_UTC)
        self.assertIn("next scheduled cycle: <b>due now</b>", body)

    def test_hint_names_the_closed_market_on_a_weekend(self):
        self._settings()
        body = self._page(CLOSED_UTC)
        self.assertIn("Market: <b>Closed</b>", body)

    def test_next_cycle_points_at_the_next_session_open_while_the_market_is_closed(self):
        # Sunday 14:33 EST -> Monday 09:30 EST.
        self._settings()
        body = self._page(CLOSED_UTC)
        self.assertIn("next scheduled cycle: <b>Mon 09:30 EST</b>", body)

    def test_next_cycle_points_at_todays_open_before_the_bell(self):
        # Wednesday 08:00 EST -> today 09:30 EST.
        self._settings()
        body = self._page(datetime(2026, 12, 16, 13, 0, tzinfo=UTC))
        self.assertIn("next scheduled cycle: <b>Wed 09:30 EST</b>", body)

    def test_next_cycle_points_at_the_next_session_after_the_close(self):
        # Wednesday 16:00 EST -> Thursday 09:30 EST.
        self._settings()
        body = self._page(datetime(2026, 12, 16, 21, 0, tzinfo=UTC))
        self.assertIn("next scheduled cycle: <b>Thu 09:30 EST</b>", body)
