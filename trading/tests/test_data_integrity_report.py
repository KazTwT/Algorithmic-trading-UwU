"""Tests for the read-only data-integrity report (trading.services.data_integrity)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import (
    AutomationLog,
    IndexMembership,
    PriceData,
    Stock,
    SystemSettings,
)
from trading.services.data_integrity import build_report


def _bar(stock, day, close="100.00", adjusted="100.00"):
    return PriceData.objects.create(
        stock=stock,
        date=day,
        open_price=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        adjusted_close=Decimal(adjusted) if adjusted is not None else None,
        volume=1000,
    )


def _check(report, name):
    for check in report["checks"]:
        if check["name"] == name:
            return check
    raise AssertionError(f"no {name} check in {[c['name'] for c in report['checks']]}")


class DataIntegrityReportTests(TestCase):
    def setUp(self):
        self.day = date(2026, 12, 24)
        self.aaa = Stock.objects.create(ticker="AAA", name="AAA Corp")
        self.bbb = Stock.objects.create(ticker="BBB", name="BBB Corp")
        _bar(self.aaa, self.day)
        _bar(self.bbb, self.day)
        IndexMembership.objects.create(ticker="AAA", start_date=date(2020, 1, 1))
        IndexMembership.objects.create(ticker="BBB", start_date=date(2020, 1, 1))

    def test_report_shape_and_clean_panel(self):
        report = build_report()

        self.assertIn(report["status"], ("OK", "WARN", "FAIL"))
        self.assertEqual(
            set(report["counts"]), {"OK", "WARN", "FAIL"}
        )
        names = [c["name"] for c in report["checks"]]
        for expected in (
            "app_vs_broker_equity",
            "ledger_identity",
            "fills",
            "audit_log",
            "panel_freshness",
            "stale_prints",
            "universe_coverage",
            "adjusted_prices",
            "zero_quantity_positions",
            "leverage",
        ):
            self.assertIn(expected, names)
        self.assertEqual(_check(report, "stale_prints")["status"], "OK")
        self.assertEqual(_check(report, "universe_coverage")["status"], "OK")
        self.assertEqual(_check(report, "adjusted_prices")["status"], "OK")

    def test_stale_print_on_an_active_member_is_flagged(self):
        PriceData.objects.filter(stock=self.aaa, date=self.day).delete()
        _bar(self.aaa, self.day - timedelta(days=5))

        report = build_report()

        stale = _check(report, "stale_prints")
        self.assertEqual(stale["status"], "WARN")
        self.assertEqual(stale["data"]["examples"], ["AAA"])

    def test_missing_active_member_bar_is_a_coverage_warning(self):
        IndexMembership.objects.create(ticker="CCC", start_date=date(2020, 1, 1))

        report = build_report()

        coverage = _check(report, "universe_coverage")
        self.assertEqual(coverage["status"], "WARN")
        self.assertEqual(coverage["data"]["examples"], ["CCC"])
        self.assertAlmostEqual(coverage["data"]["coverage"], 2 / 3, places=3)

    def test_adjusted_price_scale_jump_is_flagged(self):
        _bar(self.aaa, self.day - timedelta(days=1), close="100.00", adjusted="100.00")
        PriceData.objects.filter(stock=self.aaa, date=self.day).update(
            adjusted_close=Decimal("50.00")
        )

        report = build_report()

        adjusted = _check(report, "adjusted_prices")
        self.assertEqual(adjusted["status"], "WARN")
        self.assertEqual(adjusted["data"]["scale_jumps"], 1)
        self.assertIn("AAA", adjusted["data"]["examples"][0])

    def test_missing_adjusted_close_is_flagged(self):
        PriceData.objects.filter(stock=self.aaa, date=self.day).update(
            adjusted_close=None
        )

        report = build_report()

        adjusted = _check(report, "adjusted_prices")
        self.assertEqual(adjusted["status"], "WARN")
        self.assertEqual(adjusted["data"]["null_adjusted"], 1)

    def test_filled_trade_without_fill_price_is_flagged(self):
        book = Portfolio.objects.create(
            name="Book", initial_cash=Decimal("1000"), current_cash=Decimal("1000"),
            total_value=Decimal("1000"), is_active=True,
        )
        Trade.objects.create(
            portfolio=book, stock=self.aaa, trade_type="BUY", quantity=1,
            status="FILLED", filled_quantity=1, filled_price=None,
            filled_at=timezone.now(),
        )

        report = build_report()

        self.assertEqual(_check(report, "fills")["status"], "WARN")
        self.assertEqual(_check(report, "fills")["data"]["missing_fill"], 1)

    def test_recent_error_row_is_flagged(self):
        AutomationLog.objects.create(action="ERROR", status="ERROR", details="boom")

        report = build_report()

        self.assertEqual(_check(report, "audit_log")["status"], "WARN")
        self.assertEqual(_check(report, "audit_log")["data"]["errors_24h"], 1)

    def test_app_vs_broker_equity_mismatch_is_flagged(self):
        Portfolio.objects.create(
            name="Synced", initial_cash=Decimal("1000"), current_cash=Decimal("1000"),
            total_value=Decimal("1000"), broker_total_equity=Decimal("1200"),
            is_active=True,
        )

        report = build_report()

        self.assertEqual(_check(report, "app_vs_broker_equity")["status"], "WARN")

    def test_leveraged_v8_target_book_is_inside_the_ceiling(self):
        book = Portfolio.objects.create(
            name="V8 Main", initial_cash=Decimal("100000"),
            current_cash=Decimal("-50000"), total_value=Decimal("100000"),
            is_active=True,
        )
        Position.objects.create(
            portfolio=book, stock=self.aaa, quantity=100,
            average_cost=Decimal("100"), current_price=Decimal("150"),
            current_value=Decimal("150000"),
        )
        SystemSettings.objects.create(strategy="v8", target_portfolio=book)

        report = build_report()

        leverage = _check(report, "leverage")
        self.assertEqual(leverage["status"], "OK")
        self.assertAlmostEqual(leverage["data"]["leverage"], 1.5, places=3)

    def test_leverage_above_the_ceiling_fails(self):
        book = Portfolio.objects.create(
            name="V8 Main", initial_cash=Decimal("100000"),
            current_cash=Decimal("-300000"), total_value=Decimal("100000"),
            is_active=True,
        )
        Position.objects.create(
            portfolio=book, stock=self.aaa, quantity=100,
            average_cost=Decimal("100"), current_price=Decimal("4000"),
            current_value=Decimal("400000"),
        )
        SystemSettings.objects.create(strategy="v8", target_portfolio=book)

        report = build_report()

        self.assertEqual(_check(report, "leverage")["status"], "FAIL")
        self.assertEqual(report["status"], "FAIL")


class DataIntegrityReportCommandTests(TestCase):
    def test_json_output_is_parseable(self):
        out = StringIO()

        call_command("data_integrity_report", "--json", stdout=out)

        payload = json.loads(out.getvalue())
        self.assertIn("checks", payload)
        self.assertIn("status", payload)

    def test_text_output_lists_every_check(self):
        out = StringIO()

        call_command("data_integrity_report", stdout=out)

        text = out.getvalue()
        self.assertIn("panel_freshness:", text)
        self.assertIn("Data-integrity report:", text)

    def test_fail_on_issues_raises_when_a_check_is_not_ok(self):
        # No panel data in a fresh test DB -> panel_freshness is WARN.
        with self.assertRaises(CommandError) as ctx:
            call_command(
                "data_integrity_report", "--fail-on-issues", stdout=StringIO()
            )

        self.assertIn("panel_freshness", str(ctx.exception))
