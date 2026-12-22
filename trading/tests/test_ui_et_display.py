"""Stored datetimes are UTC; the UI must show US Eastern with the real zone label.

``TIME_ZONE = "UTC"`` and ``USE_TZ = True``, so Django's ``|date:`` filter
renders UTC.  Templates that appended a literal ``ET`` to those values showed
UTC clock times labelled Eastern (``19:33 ET`` for 14:33 EST), and the
statusbar strings ran ``strftime`` on the raw UTC value.  These tests pin the
conversion and the EST/EDT label for winter and summer instants.
"""

from __future__ import annotations

from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.template import Context, Template
from django.test import SimpleTestCase
from django.urls import reverse

from portfolio.models import Portfolio, Trade
from trading.models import AutomationLog, Stock, SystemSettings, TradingSignal
from trading.services.market_calendar import et_zone_label, format_et
from trading.tests.support import AuthenticatedTestCase as TestCase

UTC = dt_timezone.utc

# 19:33 UTC is 14:33 EST in winter and 15:33 EDT in summer.
WINTER_UTC = datetime(2026, 12, 20, 19, 33, 22, tzinfo=UTC)
SUMMER_UTC = datetime(2026, 7, 1, 19, 33, 22, tzinfo=UTC)


class FormatEtTests(SimpleTestCase):
    def test_winter_is_est(self):
        self.assertEqual(format_et(WINTER_UTC, "%H:%M"), "14:33 EST")
        self.assertEqual(et_zone_label(WINTER_UTC), "EST")

    def test_summer_is_edt(self):
        self.assertEqual(format_et(SUMMER_UTC, "%H:%M"), "15:33 EDT")
        self.assertEqual(et_zone_label(SUMMER_UTC), "EDT")

    def test_spring_forward_boundary(self):
        # 2026-03-08 02:00 EST -> 03:00 EDT; 07:00 UTC is the transition.
        before = datetime(2026, 3, 8, 6, 59, tzinfo=UTC)
        after = datetime(2026, 3, 8, 7, 0, tzinfo=UTC)
        self.assertEqual(format_et(before, "%H:%M"), "01:59 EST")
        self.assertEqual(format_et(after, "%H:%M"), "03:00 EDT")

    def test_fall_back_boundary(self):
        # 2026-11-01 02:00 EDT -> 01:00 EST; 06:00 UTC is the transition.
        before = datetime(2026, 11, 1, 5, 59, tzinfo=UTC)
        after = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)
        self.assertEqual(format_et(before, "%H:%M"), "01:59 EDT")
        self.assertEqual(format_et(after, "%H:%M"), "01:00 EST")

    def test_naive_is_treated_as_utc(self):
        self.assertEqual(
            format_et(datetime(2026, 12, 20, 19, 33), "%H:%M"), "14:33 EST"
        )


class EtTemplateFilterTests(SimpleTestCase):
    def _render(self, template, **context):
        return Template("{% load et_time %}" + template).render(Context(context))

    def test_et_filter_renders_eastern_with_zone(self):
        self.assertEqual(
            self._render("{{ dt|et:'d M H:i' }}", dt=WINTER_UTC),
            "20 Dec 14:33 EST",
        )

    def test_et_filter_uses_edt_in_summer(self):
        self.assertEqual(
            self._render("{{ dt|et:'H:i' }}", dt=SUMMER_UTC), "15:33 EDT"
        )

    def test_et_date_filter_converts_the_calendar_date(self):
        # 01:00 UTC on the 21st is still 20:00 EST on the 20th.
        dt = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
        self.assertEqual(
            self._render("{{ dt|et_date:'d M Y' }}", dt=dt), "20 Dec 2026"
        )

    def test_filters_render_empty_for_none(self):
        self.assertEqual(self._render("[{{ dt|et:'H:i' }}]", dt=None), "[]")
        self.assertEqual(self._render("[{{ dt|et_date:'d M Y' }}]", dt=None), "[]")


class UiEasternDisplayTests(TestCase):
    """The rendered pages must show Eastern wall-clock time, not UTC."""

    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.book = Portfolio.objects.create(
            name="ET Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
            last_synced_at=WINTER_UTC,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")

    def _get(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_account_statusbar_and_last_sync_are_eastern(self):
        body = self._get(reverse("ui:account", args=[self.book.id]))
        self.assertIn("Last sync <b>14:33 EST</b>", body)
        self.assertIn("20 Dec 14:33 EST", body)
        self.assertNotIn("19:33", body)

    def test_account_opened_date_uses_the_eastern_calendar_day(self):
        Portfolio.objects.filter(pk=self.book.pk).update(
            created_at=datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
        )
        body = self._get(reverse("ui:account", args=[self.book.id]))
        self.assertIn("opened 20 Dec 2026", body)
        self.assertNotIn("opened 21 Dec 2026", body)

    def test_open_order_and_fill_times_are_eastern(self):
        pending = Trade.objects.create(
            portfolio=self.book,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("10"),
            price=Decimal("500.00"),
            status="PENDING",
        )
        Trade.objects.filter(pk=pending.pk).update(created_at=WINTER_UTC)
        Trade.objects.create(
            portfolio=self.book,
            stock=self.stock,
            trade_type="BUY",
            quantity=Decimal("5"),
            price=Decimal("500.00"),
            status="FILLED",
            filled_at=SUMMER_UTC,
        )
        body = self._get(reverse("ui:account", args=[self.book.id]))
        self.assertIn("20 Dec 14:33 EST", body)  # open order created_at
        self.assertIn("01 Jul 15:33 EDT", body)  # filled_at
        self.assertNotIn("19:33", body)

    def test_accounts_run_history_and_statusbar_are_eastern(self):
        log = AutomationLog.objects.create(action="CYCLE_RUN", status="SUCCESS")
        AutomationLog.objects.filter(pk=log.pk).update(timestamp=WINTER_UTC)
        body = self._get(reverse("ui:accounts"))
        self.assertIn("Last run <b>14:33 EST</b>", body)
        self.assertIn("20 Dec 14:33 EST", body)
        self.assertNotIn("19:33", body)

    def test_settings_updated_at_is_eastern(self):
        SystemSettings.objects.filter(pk=1).update(updated_at=WINTER_UTC)
        cache.delete("system_settings_singleton")
        body = self._get(reverse("ui:settings"))
        self.assertIn("Saved <b>14:33 EST</b>", body)
        self.assertIn("updated 20 Dec 14:33 EST", body)
        self.assertIn("v10.1 · 2026.12.20", body)
        self.assertNotIn("19:33", body)

    def test_executed_signal_time_is_eastern(self):
        TradingSignal.objects.create(
            stock=self.stock,
            signal_date=date(2026, 12, 20),
            signal_type="BUY",
            is_executed=True,
            executed_at=WINTER_UTC,
        )
        body = self._get(reverse("ui:signals"))
        self.assertIn("20 Dec 14:33 EST", body)
        self.assertNotIn("19:33", body)

    def test_default_paper_name_uses_eastern_time(self):
        with patch("trading.ui_views.timezone.now", return_value=WINTER_UTC):
            response = self.client.post(
                reverse("ui:create_account"), {"kind": "paper"}
            )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Portfolio.objects.filter(name="Paper Dec 20 14:33").exists())
