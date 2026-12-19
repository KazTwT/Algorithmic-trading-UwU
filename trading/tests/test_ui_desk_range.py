"""The desk hero chart's range tabs slice the real equity series.

The 1M/3M/6M/1Y buttons used to be inert: the chart drew whatever the view
sent and the buttons did nothing.  The view now sends a full trading year
(252 sessions) and the template slices it by date on click.

These tests pin the server half of that contract: the desk page ships the
range buttons with their ``data-range`` keys, and the series it embeds is
capped at one trading year rather than the old 120 points.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio
from trading.models import SystemSettings
from trading.ui_views import _EQUITY_SERIES_LIMIT, _equity_series

SERIES_RE = re.compile(
    r'<script id="eq-values" type="application/json">(.*?)</script>', re.S
)


class DeskRangeTabsTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.portfolio = Portfolio.objects.create(
            name="Range Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        settings_obj.target_portfolio = self.portfolio
        settings_obj.save(update_fields=["target_portfolio"])

    def _seed(self, n):
        now = timezone.now()
        for i in range(n):
            EquitySnapshot.objects.create(
                portfolio=self.portfolio,
                timestamp=now - timedelta(days=n - 1 - i),
                total_equity=Decimal("100000.00") + i,
                cash_balance=Decimal("100000.00"),
                positions_value=Decimal("0.00"),
            )

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _series(self, html):
        match = SERIES_RE.search(html)
        self.assertIsNotNone(match, "eq-values json_script missing from the desk page")
        return json.loads(match.group(1))

    # ---- the buttons -------------------------------------------------

    def test_desk_ships_the_five_range_tabs(self):
        html = self._desk()
        for key in ("1M", "3M", "6M", "1Y", "all"):
            self.assertIn(f'data-range="{key}"', html)

    def test_range_tabs_call_set_data(self):
        html = self._desk()
        self.assertIn("ec.setData(", html)

    # ---- the series --------------------------------------------------

    def test_series_is_capped_at_one_trading_year(self):
        self._seed(300)
        values = self._series(self._desk())
        self.assertEqual(len(values), _EQUITY_SERIES_LIMIT)
        self.assertEqual(_EQUITY_SERIES_LIMIT, 252)
        # oldest first, newest last: the cap keeps the most recent sessions
        self.assertEqual(values[-1], 100299.0)
        self.assertEqual(values[0], 100048.0)

    def test_series_keeps_everything_when_shorter_than_the_cap(self):
        self._seed(10)
        values = self._series(self._desk())
        self.assertEqual(len(values), 10)
        self.assertEqual(values[0], 100000.0)
        self.assertEqual(values[-1], 100009.0)

    def test_equity_series_default_limit_is_one_year(self):
        self._seed(300)
        values, dates = _equity_series(self.portfolio)
        self.assertEqual(len(values), 252)
        self.assertEqual(len(dates), 252)
        self.assertLess(dates[0], dates[-1])
