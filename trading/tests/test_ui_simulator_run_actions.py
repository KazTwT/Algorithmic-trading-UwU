"""UI-C3: saved simulator runs were read-only.

The saved-runs table offered only Open.  Each row now also has Re-run (a link
back to /simulator/ with that run's window prefilled), CSV (the trade log as a
download) and Delete (a POST with a confirm, like the universe Remove button).
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse

from trading.models import PriceData, SimulationRun, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _run(**overrides) -> SimulationRun:
    defaults = dict(
        name="Sim 1",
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
        equity_curve_json=json.dumps(
            [
                {"date": "2026-01-05", "equity": 100000.0},
                {"date": "2026-03-05", "equity": 110000.0},
            ]
        ),
        trade_log_json=json.dumps(
            [
                {
                    "date": "2026-02-02",
                    "entry_date": "2026-01-06",
                    "exit_date": "2026-02-02",
                    "ticker": "QQQ",
                    "shares": 10,
                    "buy_price": 400.0,
                    "sell_price": 420.0,
                    "pnl": 200.0,
                    "pnl_pct": 5.0,
                    "reason": "rebalance",
                }
            ]
        ),
    )
    defaults.update(overrides)
    return SimulationRun.objects.create(**defaults)


class SavedRunRowActionsTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.run = _run()
        self.html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

    def test_the_row_offers_rerun_with_the_run_window(self):
        self.assertIn(
            f"{reverse('ui:simulator')}?start=2026-01-05&amp;days=40&amp;capital=100000",
            self.html,
        )

    def test_the_row_offers_a_csv_download(self):
        self.assertIn(
            f'href="{reverse("ui:simulator_run_export", args=[self.run.id])}"',
            self.html,
        )

    def test_the_row_offers_a_confirmed_delete_post(self):
        self.assertIn(
            f'data-post="{reverse("ui:simulator_run_delete", args=[self.run.id])}"',
            self.html,
        )
        self.assertIn("Delete saved run Sim 1?", self.html)


class SavedRunDeleteTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.run = _run()

    def test_post_deletes_the_run(self):
        response = self.client.post(
            reverse("ui:simulator_run_delete", args=[self.run.id])
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertFalse(SimulationRun.objects.filter(pk=self.run.id).exists())

    def test_get_is_rejected(self):
        response = self.client.get(
            reverse("ui:simulator_run_delete", args=[self.run.id])
        )
        self.assertEqual(response.status_code, 405)
        self.assertTrue(SimulationRun.objects.filter(pk=self.run.id).exists())

    def test_a_missing_run_404s(self):
        response = self.client.post(
            reverse("ui:simulator_run_delete", args=[999999])
        )
        self.assertEqual(response.status_code, 404)


class SavedRunExportTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.run = _run()
        self.response = self.client.get(
            reverse("ui:simulator_run_export", args=[self.run.id])
        )

    def test_the_response_is_a_csv_attachment(self):
        self.assertEqual(self.response.status_code, 200)
        self.assertIn("text/csv", self.response["Content-Type"])
        self.assertIn(
            f'filename="sim-{self.run.id}-trades.csv"',
            self.response["Content-Disposition"],
        )

    def test_the_csv_carries_the_trade_log(self):
        rows = list(csv.reader(io.StringIO(self.response.content.decode("utf-8"))))
        self.assertEqual(
            rows[0],
            [
                "exit_date",
                "entry_date",
                "ticker",
                "shares",
                "buy_price",
                "sell_price",
                "pnl",
                "pnl_pct",
                "reason",
            ],
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "2026-02-02")
        self.assertEqual(rows[1][2], "QQQ")
        self.assertEqual(rows[1][8], "rebalance")

    def test_a_missing_run_404s(self):
        response = self.client.get(
            reverse("ui:simulator_run_export", args=[999999])
        )
        self.assertEqual(response.status_code, 404)


class SimulatorRerunPrefillTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        # The form bounds come from the stored QQQ bars; without them the
        # window collapses to today and every picked date is out of range.
        stock = Stock.objects.create(ticker="QQQ", name="QQQ", sector="ETF")
        for day in (date(2025, 12, 1), date(2026, 6, 1)):
            PriceData.objects.create(
                stock=stock,
                date=day,
                open_price=Decimal("400.00"),
                high=Decimal("401.00"),
                low=Decimal("399.00"),
                close=Decimal("400.00"),
                volume=1000,
            )

    def _form_value(self, html: str, name: str) -> str:
        marker = f'name="{name}"'
        self.assertIn(marker, html)
        tail = html.split(marker, 1)[1]
        return tail.split('value="', 1)[1].split('"', 1)[0]

    def test_the_query_string_prefills_the_form(self):
        html = self.client.get(
            reverse("ui:simulator"),
            {"start": "2026-01-05", "days": "40", "capital": "100000"},
        ).content.decode("utf-8")
        self.assertEqual(self._form_value(html, "start_date"), "2026-01-05")
        self.assertEqual(self._form_value(html, "duration_days"), "40")
        self.assertEqual(self._form_value(html, "initial_capital"), "100000")

    def test_junk_values_fall_back_to_the_defaults(self):
        html = self.client.get(
            reverse("ui:simulator"),
            {"start": "not-a-date", "days": "abc", "capital": "-5"},
        ).content.decode("utf-8")
        self.assertEqual(self._form_value(html, "duration_days"), "60")
        self.assertEqual(self._form_value(html, "initial_capital"), "250000")

    def test_a_start_outside_the_stored_bars_is_ignored(self):
        html = self.client.get(
            reverse("ui:simulator"), {"start": "1990-01-01"}
        ).content.decode("utf-8")
        self.assertNotEqual(self._form_value(html, "start_date"), "1990-01-01")


class SavedRunOwnershipTests(TestCase):
    """A saved run is visible only to the operator who saved it."""

    def setUp(self):
        self.run = _run(owner=self.operator)
        self.other = get_user_model().objects.create_user(
            "other-operator", password=None
        )
        self.client.force_login(self.other)
        enable_dev_tool(self.client)

    def test_another_operator_cannot_open_the_run(self):
        response = self.client.get(reverse("ui:simulator_run", args=[self.run.id]))

        self.assertEqual(response.status_code, 404)

    def test_another_operator_cannot_delete_the_run(self):
        response = self.client.post(
            reverse("ui:simulator_run_delete", args=[self.run.id])
        )

        self.assertEqual(response.status_code, 404)
        self.assertTrue(SimulationRun.objects.filter(pk=self.run.id).exists())

    def test_another_operator_cannot_export_the_run(self):
        response = self.client.get(
            reverse("ui:simulator_run_export", args=[self.run.id])
        )

        self.assertEqual(response.status_code, 404)

    def test_the_saved_runs_table_hides_another_operators_run(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertNotIn("Sim 1", html)
