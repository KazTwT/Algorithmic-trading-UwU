"""UI-B11: the account detail chart x-axis rendered ``Invalid Date``.

``_equity_series`` returns ``EquitySnapshot.timestamp`` datetimes when the book
has snapshots, so ``data-dates`` carried ``2026-10-08T20:00:00+00:00``.  The
chart script appended ``T00:00:00Z`` to every entry, which made an invalid Date
and a single deduped "Invalid Date" x-label.  Dates are normalised to
``YYYY-MM-DD`` in the view and the script now parses a full ISO string as-is.
The account chart also had no ``.tip`` element, so hovering showed nothing.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import _iso_dates


def _js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


class IsoDatesTests(TestCase):
    def test_datetimes_are_reduced_to_their_date(self):
        stamp = datetime(2026, 10, 8, 20, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(_iso_dates([stamp]), ["2026-10-08"])

    def test_plain_dates_pass_through(self):
        self.assertEqual(_iso_dates([date(2026, 10, 8)]), ["2026-10-08"])

    def test_no_entry_carries_a_time_component(self):
        stamps = [
            datetime(2026, 10, 8, 20, 0, tzinfo=dt_timezone.utc),
            date(2026, 10, 9),
        ]
        for value in _iso_dates(stamps):
            self.assertNotIn("T", value)
            self.assertRegex(value, r"^\d{4}-\d{2}-\d{2}$")


class AccountChartMarkupTests(TestCase):
    def setUp(self):
        self.book = Portfolio.objects.create(
            name="Chart Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        now = timezone.now()
        for i, equity in enumerate(("100000.00", "101000.00", "102500.00")):
            EquitySnapshot.objects.create(
                portfolio=self.book,
                timestamp=now - timedelta(days=2 - i),
                total_equity=Decimal(equity),
                cash_balance=Decimal(equity),
                positions_value=Decimal("0.00"),
                source="test",
                metadata={},
            )
        self.body = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")

    def _dates_attr(self) -> str:
        match = re.search(r'data-dates="([^"]*)"', self.body)
        self.assertIsNotNone(match, "data-dates attribute missing")
        return match.group(1)

    def test_data_dates_are_date_only(self):
        dates = self._dates_attr().split(",")
        self.assertEqual(len(dates), 3)
        for value in dates:
            self.assertNotIn("T", value)
            self.assertRegex(value, r"^\d{4}-\d{2}-\d{2}$")

    def test_the_chart_has_a_tip_element(self):
        chart = self.body.split('class="chart" data-chart', 1)[1].split("</div>", 1)[0]
        self.assertIn('class="tip"', chart)
        self.assertIn('<span class="t"></span>', chart)


class ChartDateParsingScriptTests(TestCase):
    def setUp(self):
        self.js = _js()

    def test_the_script_no_longer_blindly_appends_a_time(self):
        self.assertNotIn("new Date(s + 'T00:00:00Z')", self.js)
        self.assertNotIn("new Date(p.date + 'T00:00:00Z')", self.js)

    def test_parse_date_only_appends_the_time_when_there_is_none(self):
        fn = self.js.split("function parseDate(s) {", 1)[1].split("\n  }", 1)[0]
        self.assertIn("s.indexOf('T') === -1", fn)
        self.assertIn("s + 'T00:00:00Z'", fn)
        self.assertIn("isNaN(d.getTime()) ? null : d", fn)

    def test_the_chart_init_uses_parse_date(self):
        block = self.js.split("/* ---- 4a. equity chart", 1)[1].split(
            "/* ---- 4b. tabs", 1
        )[0]
        self.assertIn("parseDate(s)", block)

    def test_the_simulator_curve_uses_parse_date(self):
        block = self.js.split("/* ---- 4h. simulator", 1)[1]
        self.assertIn("parseDate(String(p.date))", block)

    def test_the_month_label_loop_skips_unparseable_dates(self):
        block = self.js.split("/* month labels */", 1)[1].split("/* crosshair", 1)[0]
        self.assertIn("if (!dt) return;", block)
