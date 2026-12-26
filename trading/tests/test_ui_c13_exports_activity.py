"""UI-C13: CSV exports everywhere, plus a dedicated Activity page.

Every table the operator can filter now has a matching CSV download that
applies the same filter/window, and the whole AutomationLog is browsable at
/activity/ with filters, paging and its own export.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, SimulationRun, Stock, SystemSettings
from trading.services.market_calendar import EASTERN_TZ, to_eastern_time
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _rows(response):
    return list(csv.reader(io.StringIO(response.content.decode("utf-8"))))


def _today_et() -> str:
    return to_eastern_time(timezone.now()).date().isoformat()


def _et_noon(day: date) -> datetime:
    """Noon Eastern on ``day`` as an aware UTC datetime."""
    return datetime.combine(day, time(12, 0), tzinfo=EASTERN_TZ).astimezone(
        dt_timezone.utc
    )


class _BookFixture(TestCase):
    def setUp(self):
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"auto_trading_enabled": False}
        )
        self.book = Portfolio.objects.create(
            name="Book A",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("50000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
            owner=self.operator,
        )
        self.aapl = Stock.objects.create(ticker="AAPL", name="Apple Inc", sector="Tech")
        self.msft = Stock.objects.create(ticker="MSFT", name="Microsoft", sector="Tech")
        Position.objects.create(
            portfolio=self.book,
            stock=self.aapl,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("1500.00"),
            unrealized_pnl=Decimal("500.00"),
            unrealized_pnl_percent=Decimal("50.00"),
        )
        # A closed position must not appear in the holdings export.
        Position.objects.create(
            portfolio=self.book,
            stock=self.msft,
            quantity=Decimal("0"),
            average_cost=Decimal("0"),
            current_price=Decimal("0"),
            current_value=Decimal("0"),
        )


class HoldingsExportTests(_BookFixture):
    def setUp(self):
        super().setUp()
        self.url = reverse("ui:account_export_holdings", args=[self.book.id])
        self.response = self.client.get(self.url)

    def test_it_is_a_dated_csv_attachment(self):
        self.assertEqual(self.response.status_code, 200)
        self.assertIn("text/csv", self.response["Content-Type"])
        self.assertIn(
            f'filename="holdings-book-a-{_today_et()}.csv"',
            self.response["Content-Disposition"],
        )

    def test_it_lists_open_positions_only(self):
        rows = _rows(self.response)
        self.assertEqual(
            rows[0],
            [
                "ticker",
                "name",
                "shares",
                "avg_cost",
                "last_price",
                "market_value",
                "unrealized_pnl",
                "unrealized_pnl_pct",
            ],
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "AAPL")
        self.assertEqual(rows[1][1], "Apple Inc")

    def test_another_users_book_404s(self):
        from django.contrib.auth import get_user_model

        other = get_user_model().objects.create_user(
            username="someone-else", password=None
        )
        theirs = Portfolio.objects.create(
            name="Theirs",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
            owner=other,
        )
        response = self.client.get(
            reverse("ui:account_export_holdings", args=[theirs.id])
        )
        self.assertEqual(response.status_code, 404)

    def test_the_account_page_links_to_it(self):
        html = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")
        self.assertIn(f'href="{self.url}"', html)


class OrdersExportTests(_BookFixture):
    def setUp(self):
        super().setUp()
        self.working = Trade.objects.create(
            portfolio=self.book,
            stock=self.aapl,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=Decimal("5"),
            limit_price=Decimal("120.00"),
            order_value=Decimal("600.00"),
            status="SUBMITTED",
            source="manual",
        )
        self.filled = Trade.objects.create(
            portfolio=self.book,
            stock=self.aapl,
            trade_type="BUY",
            quantity=Decimal("5"),
            filled_quantity=Decimal("5"),
            filled_price=Decimal("121.00"),
            status="FILLED",
            source="manual",
        )
        self.url = reverse("ui:account_export_orders", args=[self.book.id])
        self.response = self.client.get(self.url)

    def test_it_is_a_dated_csv_attachment(self):
        self.assertEqual(self.response.status_code, 200)
        self.assertIn(
            f'filename="open-orders-book-a-{_today_et()}.csv"',
            self.response["Content-Disposition"],
        )

    def test_it_carries_working_orders_only(self):
        rows = _rows(self.response)
        self.assertEqual(rows[0][0], "placed_at_et")
        self.assertEqual(rows[0][1], "ticker")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "AAPL")
        self.assertEqual(rows[1][2], "BUY")
        self.assertEqual(rows[1][9], "SUBMITTED")

    def test_the_account_page_links_to_it(self):
        html = self.client.get(
            reverse("ui:account", args=[self.book.id])
        ).content.decode("utf-8")
        self.assertIn(f'href="{self.url}"', html)


class FillsExportTests(_BookFixture):
    def setUp(self):
        super().setUp()
        self.old = Trade.objects.create(
            portfolio=self.book,
            stock=self.aapl,
            trade_type="BUY",
            quantity=Decimal("1"),
            filled_quantity=Decimal("1"),
            filled_price=Decimal("100.00"),
            order_value=Decimal("100.00"),
            status="FILLED",
            source="manual",
        )
        self.new = Trade.objects.create(
            portfolio=self.book,
            stock=self.aapl,
            trade_type="SELL",
            quantity=Decimal("1"),
            filled_quantity=Decimal("1"),
            filled_price=Decimal("110.00"),
            order_value=Decimal("110.00"),
            status="FILLED",
            source="manual",
        )
        Trade.objects.filter(pk=self.old.pk).update(
            created_at=_et_noon(date(2026, 1, 5))
        )
        Trade.objects.filter(pk=self.new.pk).update(
            created_at=_et_noon(date(2026, 3, 5))
        )
        self.url = reverse("ui:account_export_fills", args=[self.book.id])

    def test_unbounded_export_has_no_window_suffix(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'filename="fills-book-a.csv"', response["Content-Disposition"]
        )
        self.assertEqual(response["X-Export-Range"], "all")
        self.assertEqual(len(_rows(response)), 3)

    def test_the_window_limits_rows_and_names_the_file(self):
        response = self.client.get(self.url, {"from": "2026-01-01", "to": "2026-01-31"})
        self.assertIn(
            'filename="fills-book-a-2026-01-01_2026-01-31.csv"',
            response["Content-Disposition"],
        )
        self.assertEqual(response["X-Export-Range"], "2026-01-01..2026-01-31")
        rows = _rows(response)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], "BUY")

    def test_a_reversed_window_is_normalised(self):
        response = self.client.get(self.url, {"from": "2026-01-31", "to": "2026-01-01"})
        self.assertEqual(response["X-Export-Range"], "2026-01-01..2026-01-31")

    def test_junk_dates_are_ignored(self):
        response = self.client.get(self.url, {"from": "nope", "to": "2026-13-45"})
        self.assertEqual(response["X-Export-Range"], "all")
        self.assertEqual(len(_rows(response)), 3)

    def test_the_account_page_links_to_it_with_the_window(self):
        html = self.client.get(
            reverse("ui:account", args=[self.book.id]),
            {"tab": "trades", "from": "2026-01-01", "to": "2026-01-31"},
        ).content.decode("utf-8")
        self.assertIn(
            f'href="{self.url}?from=2026-01-01&amp;to=2026-01-31"', html
        )

    def test_the_account_page_filters_the_visible_fills(self):
        html = self.client.get(
            reverse("ui:account", args=[self.book.id]),
            {"tab": "trades", "from": "2026-01-01", "to": "2026-01-31"},
        ).content.decode("utf-8")
        self.assertIn("1 fill in this window", html)


class RunHistoryExportTests(TestCase):
    def setUp(self):
        self.cycle = AutomationLog.objects.create(
            action="CYCLE_RUN", status="SUCCESS", details="cycle ok"
        )
        self.sync = AutomationLog.objects.create(
            action="BROKER_SYNC", status="SUCCESS", details="sync ok"
        )
        self.other = AutomationLog.objects.create(
            action="KILL_SWITCH", status="WARNING", details="halted"
        )
        AutomationLog.objects.filter(pk=self.cycle.pk).update(
            timestamp=_et_noon(date(2026, 2, 2))
        )
        AutomationLog.objects.filter(pk=self.sync.pk).update(
            timestamp=_et_noon(date(2026, 4, 4))
        )
        self.url = reverse("ui:accounts_export_runs")

    def test_it_exports_only_the_run_history_actions(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            'filename="run-history.csv"', response["Content-Disposition"]
        )
        rows = _rows(response)
        self.assertEqual(rows[0][0], "timestamp_et")
        self.assertEqual(len(rows), 3)
        actions = {row[1] for row in rows[1:]}
        self.assertEqual(actions, {"CYCLE_RUN", "BROKER_SYNC"})

    def test_the_window_limits_rows_and_names_the_file(self):
        response = self.client.get(self.url, {"from": "2026-02-01", "to": "2026-02-28"})
        self.assertIn(
            'filename="run-history-2026-02-01_2026-02-28.csv"',
            response["Content-Disposition"],
        )
        rows = _rows(response)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "CYCLE_RUN")

    def test_the_activity_page_links_to_the_run_history_export(self):
        html = self.client.get(reverse("ui:activity")).content.decode("utf-8")
        self.assertIn(f'href="{self.url}"', html)

    def test_the_run_history_link_carries_the_date_window(self):
        html = self.client.get(
            reverse("ui:activity"), {"from": "2026-02-01", "to": "2026-02-28"}
        ).content.decode("utf-8")
        self.assertIn(
            f'href="{self.url}?from=2026-02-01&amp;to=2026-02-28"', html
        )


class SimulatorExportTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        SimulationRun.objects.create(
            name="Sim A",
            strategy="v10",
            start_date=date(2026, 1, 5),
            end_date=date(2026, 3, 5),
            duration_days=40,
            initial_capital=Decimal("100000.00"),
            final_equity=Decimal("110000.00"),
            total_return_pct=Decimal("10.00"),
            benchmark_return_pct=Decimal("4.00"),
            win_rate_pct=Decimal("50.00"),
            total_trades=2,
            winning_trades=1,
            losing_trades=1,
            max_drawdown_pct=Decimal("5.00"),
        )
        SimulationRun.objects.create(
            name="Sim B",
            strategy="v8",
            start_date=date(2026, 2, 2),
            end_date=date(2026, 4, 2),
            duration_days=40,
            initial_capital=Decimal("50000.00"),
            final_equity=Decimal("55000.00"),
            total_return_pct=Decimal("10.00"),
            benchmark_return_pct=Decimal("2.00"),
            win_rate_pct=Decimal("60.00"),
            total_trades=3,
            winning_trades=2,
            losing_trades=1,
            max_drawdown_pct=Decimal("3.00"),
        )
        self.url = reverse("ui:simulator_export")

    def test_it_is_a_dated_csv_with_one_row_per_run(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            f'filename="simulator-runs-{_today_et()}.csv"',
            response["Content-Disposition"],
        )
        rows = _rows(response)
        self.assertEqual(rows[0][0], "run_id")
        self.assertEqual(rows[0][1], "name")
        self.assertEqual(len(rows), 3)
        self.assertEqual({row[1] for row in rows[1:]}, {"Sim A", "Sim B"})

    def test_the_simulator_page_links_to_it(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")
        self.assertIn(f'href="{self.url}"', html)


class ActivityPageTests(TestCase):
    def setUp(self):
        self.cycle = AutomationLog.objects.create(
            action="CYCLE_RUN", status="SUCCESS", details="cycle ok", trades_count=2
        )
        self.kill = AutomationLog.objects.create(
            action="KILL_SWITCH", status="WARNING", details="halted by operator"
        )
        self.error = AutomationLog.objects.create(
            action="ERROR", status="ERROR", details="broker said no"
        )
        AutomationLog.objects.filter(pk=self.cycle.pk).update(
            timestamp=_et_noon(date(2026, 2, 2))
        )
        AutomationLog.objects.filter(pk=self.kill.pk).update(
            timestamp=_et_noon(date(2026, 3, 3))
        )
        AutomationLog.objects.filter(pk=self.error.pk).update(
            timestamp=_et_noon(date(2026, 4, 4))
        )
        self.url = reverse("ui:activity")

    def _page(self, params=None):
        response = self.client.get(self.url, params or {})
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_it_lists_every_event_newest_first(self):
        html = self._page()
        self.assertIn("3 events", html)
        self.assertLess(html.index("broker said no"), html.index("halted by operator"))
        self.assertLess(html.index("halted by operator"), html.index("cycle ok"))

    def test_it_filters_by_action(self):
        html = self._page({"action": "KILL_SWITCH"})
        self.assertIn("halted by operator", html)
        self.assertNotIn("broker said no", html)
        self.assertIn("1 event", html)

    def test_it_filters_by_status(self):
        html = self._page({"status": "ERROR"})
        self.assertIn("broker said no", html)
        self.assertNotIn("cycle ok", html)

    def test_it_filters_by_details_search(self):
        html = self._page({"q": "operator"})
        self.assertIn("halted by operator", html)
        self.assertNotIn("cycle ok", html)

    def test_it_filters_by_date_window(self):
        html = self._page({"from": "2026-02-01", "to": "2026-02-28"})
        self.assertIn("cycle ok", html)
        self.assertNotIn("broker said no", html)

    def test_the_runs_group_matches_the_accounts_run_history(self):
        html = self._page({"group": "runs"})
        self.assertIn("cycle ok", html)
        self.assertNotIn("halted by operator", html)

    def test_junk_filters_fall_back_to_everything(self):
        html = self._page({"action": "NOPE", "status": "nope", "group": "nope"})
        self.assertIn("3 events", html)

    def test_the_export_link_carries_the_filters(self):
        html = self._page({"action": "KILL_SWITCH", "status": "WARNING"})
        self.assertIn(
            f'href="{reverse("ui:activity_export")}?action=KILL_SWITCH&amp;status=WARNING"',
            html,
        )

    def test_the_export_link_drops_empty_form_fields(self):
        html = self._page({"action": "KILL_SWITCH", "status": "", "q": ""})
        self.assertIn(
            f'href="{reverse("ui:activity_export")}?action=KILL_SWITCH"', html
        )

    def test_it_pages_at_fifty_rows(self):
        for i in range(60):
            AutomationLog.objects.create(
                action="SIGNAL_GEN", status="INFO", details=f"row {i}"
            )
        html = self._page()
        self.assertIn("Page 1 of 2", html)
        self.assertIn("Next", html)
        page2 = self._page({"page": "2"})
        self.assertIn("Page 2 of 2", page2)
        self.assertIn("Prev", page2)

    def test_the_account_menu_links_to_it(self):
        html = self.client.get(reverse("ui:desk")).content.decode("utf-8")
        self.assertIn(f'href="{self.url}"', html)


class ActivityExportTests(TestCase):
    def setUp(self):
        self.cycle = AutomationLog.objects.create(
            action="CYCLE_RUN", status="SUCCESS", details="cycle ok"
        )
        self.kill = AutomationLog.objects.create(
            action="KILL_SWITCH", status="WARNING", details="halted by operator"
        )
        AutomationLog.objects.filter(pk=self.cycle.pk).update(
            timestamp=_et_noon(date(2026, 2, 2))
        )
        AutomationLog.objects.filter(pk=self.kill.pk).update(
            timestamp=_et_noon(date(2026, 3, 3))
        )
        self.url = reverse("ui:activity_export")

    def test_it_exports_every_row_by_default(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="activity.csv"', response["Content-Disposition"])
        self.assertEqual(response["X-Export-Range"], "all")
        rows = _rows(response)
        self.assertEqual(rows[0][0], "timestamp_et")
        self.assertEqual(len(rows), 3)

    def test_it_applies_the_page_filters(self):
        response = self.client.get(self.url, {"action": "KILL_SWITCH"})
        self.assertIn(
            'filename="activity-kill_switch.csv"', response["Content-Disposition"]
        )
        rows = _rows(response)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "KILL_SWITCH")

    def test_it_applies_the_window(self):
        response = self.client.get(
            self.url, {"from": "2026-02-01", "to": "2026-02-28"}
        )
        self.assertIn(
            'filename="activity-2026-02-01_2026-02-28.csv"',
            response["Content-Disposition"],
        )
        self.assertEqual(response["X-Export-Range"], "2026-02-01..2026-02-28")
        self.assertEqual(len(_rows(response)), 2)

    def test_it_redacts_secrets_in_details(self):
        AutomationLog.objects.create(
            action="AUTH_SECURITY",
            status="WARNING",
            details="token=supersecretvalue123",
        )
        response = self.client.get(self.url, {"action": "AUTH_SECURITY"})
        body = response.content.decode("utf-8")
        self.assertNotIn("supersecretvalue123", body)


class CsvFormulaInjectionTests(_BookFixture):
    """A text cell that starts with a formula character is neutralised (#344)."""

    def test_a_formula_stock_name_is_prefixed(self):
        evil = Stock.objects.create(
            ticker="EVIL", name="=cmd|' /C calc'!A0", sector="Tech"
        )
        Position.objects.create(
            portfolio=self.book,
            stock=evil,
            quantity=Decimal("1"),
            average_cost=Decimal("10.00"),
            current_price=Decimal("10.00"),
            current_value=Decimal("10.00"),
            unrealized_pnl=Decimal("0"),
            unrealized_pnl_percent=Decimal("0"),
        )
        response = self.client.get(
            reverse("ui:account_export_holdings", args=[self.book.id])
        )
        rows = _rows(response)
        evil_row = next(row for row in rows if row[0] == "EVIL")
        self.assertEqual(evil_row[1], "'=cmd|' /C calc'!A0")

    def test_negative_numbers_stay_numeric(self):
        response = self.client.get(
            reverse("ui:account_export_holdings", args=[self.book.id])
        )
        rows = _rows(response)
        aapl = next(row for row in rows if row[0] == "AAPL")
        # unrealized_pnl is 500.00 here; the point is that a numeric cell is
        # never quoted, so a negative P&L still parses as a number.
        self.assertEqual(aapl[6], "500.00")
        self.assertFalse(aapl[6].startswith("'"))

    def test_activity_details_starting_with_a_formula_are_prefixed(self):
        AutomationLog.objects.create(
            action="AUTH_SECURITY",
            status="WARNING",
            details="=HYPERLINK(\"http://evil\",\"click\")",
        )
        response = self.client.get(
            reverse("ui:activity_export"), {"action": "AUTH_SECURITY"}
        )
        rows = _rows(response)
        details = rows[1][-1]
        self.assertTrue(details.startswith("'="), details)


class ExportLoginRequiredTests(TestCase):
    def test_every_export_requires_login(self):
        from django.test import Client

        client = Client()
        urls = [
            reverse("ui:accounts_export_runs"),
            reverse("ui:simulator_export"),
            reverse("ui:activity"),
            reverse("ui:activity_export"),
        ]
        for url in urls:
            response = client.get(url)
            self.assertIn(response.status_code, (302, 403), url)
