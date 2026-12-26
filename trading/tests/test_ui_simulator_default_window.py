"""UI-B7: the simulator's default window must reach the newest stored bar.

The form defaults to 60 calendar days but the start date was seeded 90 days
before the last stored bar, so the default run stopped 30 days short of the
newest data and the page never said where the data ended.
"""

import re
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _qqq_bar(day: date) -> PriceData:
    stock, _ = Stock.objects.get_or_create(
        ticker="QQQ", defaults={"name": "QQQ", "sector": "ETF"}
    )
    return PriceData.objects.create(
        stock=stock,
        date=day,
        open_price=Decimal("400.00"),
        high=Decimal("401.00"),
        low=Decimal("399.00"),
        close=Decimal("400.50"),
        volume=1000,
    )


def _start_value(html: str) -> str:
    match = re.search(r'name="start_date"[^>]*value="([^"]*)"', html)
    assert match, "start_date input not found"
    return match.group(1)


class SimulatorDefaultWindowTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)

    def test_default_start_puts_the_60_day_window_on_the_last_stored_bar(self):
        _qqq_bar(date(2026, 1, 2))
        _qqq_bar(date(2026, 12, 18))

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertEqual(_start_value(html), "2026-10-20")
        start = date.fromisoformat(_start_value(html))
        # duration_days is calendar days: start + 60 must reach the last bar.
        self.assertGreaterEqual(start + timedelta(days=60), date(2026, 12, 18))

    def test_the_page_says_where_the_data_ends(self):
        _qqq_bar(date(2026, 1, 2))
        _qqq_bar(date(2026, 12, 18))

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn("Data through", html)
        self.assertIn("18 Dec 2026", html)

    def test_default_start_is_clamped_to_the_first_stored_bar(self):
        _qqq_bar(date(2026, 12, 1))
        _qqq_bar(date(2026, 12, 18))

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertEqual(_start_value(html), "2026-12-01")

    def test_the_duration_field_is_labelled_in_calendar_days(self):
        _qqq_bar(date(2026, 1, 2))
        _qqq_bar(date(2026, 12, 18))

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn("Calendar days", html)
        self.assertNotIn('<span class="field-k">Sessions</span>', html)

    def test_the_date_input_still_carries_the_stored_bounds(self):
        _qqq_bar(date(2026, 1, 2))
        _qqq_bar(date(2026, 12, 18))

        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn('min="2026-01-02"', html)
        self.assertIn('max="2026-12-18"', html)
