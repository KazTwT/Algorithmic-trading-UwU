"""UI-C14: the account detail chart gets the desk hero's range controls.

The account page drew the whole series with no way to narrow it, no label for
the newest point, and printed raw ``floatformat`` numbers in its tables while
every other page went through ``money()``.  The chart now ships the same
1M/3M/6M/1Y/All tabs as the desk hero (bound by the shared chart init), the
card says "data through <date>", "Last sync" carries a relative age, and the
holdings/orders/fills tables format currency through the same ``money()``
helper as the rest of the UI.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio, Position, Trade
from trading.models import Stock, SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.ui_views import _relative_time


def _js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


class AccountChartQolTestCase(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.book = Portfolio.objects.create(
            name="QoL Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        self.url = reverse("ui:account", args=[self.book.id])

    def _seed(self, n):
        # Fixed timestamps so the "data through" label is deterministic.
        base = datetime(2026, 12, 1, 21, 0, tzinfo=dt_timezone.utc)
        for i in range(n):
            EquitySnapshot.objects.create(
                portfolio=self.book,
                timestamp=base + timedelta(days=i),
                total_equity=Decimal("100000.00") + i,
                cash_balance=Decimal("100000.00"),
                positions_value=Decimal("0.00"),
            )

    def _page(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class RangeTabMarkupTests(AccountChartQolTestCase):
    def test_account_chart_ships_the_five_range_tabs(self):
        self._seed(3)
        body = self._page()
        for key in ("1M", "3M", "6M", "1Y", "all"):
            self.assertIn(f'data-range="{key}"', body)

    def test_range_tabs_live_in_the_chart_panel(self):
        self._seed(3)
        body = self._page()
        panel = body.split("<!-- ===== equity curve ===== -->", 1)[1].split(
            "</section>", 1
        )[0]
        for key in ("1M", "3M", "6M", "1Y", "all"):
            self.assertIn(f'data-range="{key}"', panel)

    def test_two_points_render_the_chart_and_enable_the_tabs(self):
        self._seed(2)
        body = self._page()
        self.assertIn("data-chart", body)
        self.assertNotIn('class="chart-empty"', body)
        self.assertEqual(re.findall(r'data-range="[^"]+"[^>]*\bdisabled\b', body), [])

    def test_no_snapshots_renders_the_empty_state_and_disables_the_tabs(self):
        body = self._page()
        self.assertIn('class="chart-empty"', body)
        self.assertIn("No snapshots yet", body)
        self.assertNotIn("data-chart", body)
        disabled = re.findall(r'data-range="[^"]+"[^>]*\bdisabled\b', body)
        self.assertEqual(len(disabled), 5, disabled)

    def test_one_snapshot_renders_the_empty_state_and_disables_the_tabs(self):
        self._seed(1)
        body = self._page()
        self.assertIn('class="chart-empty"', body)
        self.assertIn("One snapshot so far", body)
        self.assertNotIn("data-chart", body)
        disabled = re.findall(r'data-range="[^"]+"[^>]*\bdisabled\b', body)
        self.assertEqual(len(disabled), 5, disabled)

    def test_chart_svg_has_an_accessible_label(self):
        self._seed(3)
        body = self._page()
        self.assertIn('role="img" aria-label="Equity, last 3 sessions"', body)


class DataThroughLabelTests(AccountChartQolTestCase):
    def test_label_names_the_newest_point_in_eastern_time(self):
        # 2026-12-21 01:00 UTC is still 20 Dec in New York.
        EquitySnapshot.objects.create(
            portfolio=self.book,
            timestamp=datetime(2026, 12, 19, 21, 0, tzinfo=dt_timezone.utc),
            total_equity=Decimal("100000.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
        )
        EquitySnapshot.objects.create(
            portfolio=self.book,
            timestamp=datetime(2026, 12, 21, 1, 0, tzinfo=dt_timezone.utc),
            total_equity=Decimal("100100.00"),
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("100.00"),
        )
        body = self._page()
        self.assertIn("data through 20 Dec 2026", body)
        self.assertNotIn("data through 21 Dec 2026", body)

    def test_no_points_has_no_through_label(self):
        body = self._page()
        self.assertNotIn("data through", body)


class RelativeTimeTests(TestCase):
    def test_units(self):
        now = datetime(2026, 12, 23, 12, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(_relative_time(now - timedelta(seconds=20), now), "just now")
        self.assertEqual(
            _relative_time(now - timedelta(minutes=5), now), "5 minutes ago"
        )
        self.assertEqual(_relative_time(now - timedelta(hours=1), now), "1 hour ago")
        self.assertEqual(_relative_time(now - timedelta(days=2), now), "2 days ago")
        self.assertEqual(_relative_time(now + timedelta(hours=3), now), "in 3 hours")
        self.assertEqual(_relative_time(None, now), "")


class LastSyncRelativeTests(AccountChartQolTestCase):
    def test_last_sync_shows_relative_age(self):
        Portfolio.objects.filter(pk=self.book.pk).update(
            last_synced_at=timezone.now() - timedelta(days=2, hours=1)
        )
        body = self._page()
        self.assertIn("2 days ago", body)
        self.assertIn("Last sync <b>", body)

    def test_never_synced_has_no_relative_age(self):
        body = self._page()
        self.assertIn("Never synced", body)
        self.assertNotIn("just now", body)


class AccountCurrencyFormattingTests(AccountChartQolTestCase):
    def setUp(self):
        super().setUp()
        self.stock = Stock.objects.create(ticker="SPY", name="SPDR S&P 500 ETF")
        Position.objects.create(
            portfolio=self.book,
            stock=self.stock,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("123.456"),
            current_value=Decimal("1234.56"),
            unrealized_pnl=Decimal("234.56"),
            unrealized_pnl_percent=Decimal("23.46"),
        )
        self.loser = Stock.objects.create(ticker="HYG", name="iShares HY Corp Bond")
        Position.objects.create(
            portfolio=self.book,
            stock=self.loser,
            quantity=Decimal("5"),
            average_cost=Decimal("200.00"),
            current_price=Decimal("170.00"),
            current_value=Decimal("850.00"),
            unrealized_pnl=Decimal("-150.00"),
            unrealized_pnl_percent=Decimal("-15.00"),
        )

    def test_holdings_table_formats_currency(self):
        body = self._page()
        self.assertIn("$123.46", body)  # 123.456 rounds to two places
        self.assertIn("$1,234.56", body)
        self.assertIn("$234.56", body)
        self.assertIn("-$150.00", body)
        self.assertIn("$200.00", body)
        self.assertIn("$170.00", body)

    def test_holdings_stat_formats_currency(self):
        body = self._page()
        # 10 x 123.456 + 5 x 170.00 = 2,084.56
        self.assertIn('<div class="stat-v">$2,084.56</div>', body)

    def test_open_order_and_fill_values_are_currency_formatted(self):
        Trade.objects.create(
            portfolio=self.book,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("10"),
            price=Decimal("1234.56"),
            limit_price=Decimal("1234.56"),
            status="PENDING",
        )
        Trade.objects.create(
            portfolio=self.book,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("5"),
            price=Decimal("500.00"),
            filled_price=Decimal("500.00"),
            status="FILLED",
            filled_at=timezone.now(),
        )
        body = self._page()
        self.assertIn("$1,234.56", body)  # limit price
        self.assertIn("$12,345.60", body)  # 10 x 1234.56 order value
        self.assertIn("$2,500.00", body)  # 5 x 500 fill value
        self.assertIn("$500.00", body)  # fill price


class MoneyFilterTests(TestCase):
    def test_formats_with_dollar_and_thousands(self):
        from trading.templatetags.ui_money import money

        self.assertEqual(money(Decimal("104382.19")), "$104,382.19")
        self.assertEqual(money(Decimal("-150")), "-$150.00")
        self.assertEqual(money(None), "\u2014")
        self.assertEqual(money(""), "\u2014")


class AccountChartScriptTests(TestCase):
    def setUp(self):
        self.js = _js()
        self.block = self.js.split("/* ---- 4a. equity chart", 1)[1].split(
            "/* ---- 4b. tabs", 1
        )[0]

    def test_chart_init_binds_range_tabs_to_set_data(self):
        self.assertIn("data-range", self.block)
        self.assertIn("chart.setData(", self.block)
        self.assertIn("aria-selected", self.block)

    def test_range_tabs_are_scoped_to_the_chart_panel(self):
        self.assertIn("el.closest('.panel')", self.block)
        self.assertIn(".seg [data-range]", self.block)

    def test_range_slicing_keeps_two_points(self):
        self.assertIn("Math.max(0, dates.length - 2)", self.block)
