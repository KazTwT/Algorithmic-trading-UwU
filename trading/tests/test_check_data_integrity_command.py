"""#160: the read-only data-integrity audit reports ledger/settings drift."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings


class CheckDataIntegrityCommandTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Integrity Audit",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("-5.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            quantity=0,
            average_cost=Decimal("100.00"),
            current_price=Decimal("100.00"),
            current_value=Decimal("0.00"),
        )
        stale = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("100.00"),
            status="SUBMITTED",
            is_settled=False,
        )
        Trade.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )

    def test_audit_reports_the_ledger_issues(self):
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        self.assertIn("zero_quantity_positions:", text)
        self.assertIn("negative_cash:", text)
        self.assertIn("stale_unsettled_orders:", text)
        self.assertIn("v8_panel:", text)
        self.assertIn("Data-integrity audit found", text)

    def test_fail_on_issues_turns_findings_into_a_nonzero_exit(self):
        with self.assertRaises(CommandError) as ctx:
            call_command(
                "check_data_integrity",
                "--fail-on-issues",
                stdout=StringIO(),
            )

        self.assertIn("negative_cash", str(ctx.exception))
        self.assertIn("zero_quantity_positions", str(ctx.exception))


class LeveragedV8BookTests(TestCase):
    """A V8 target book runs on margin: its debit is expected, not a failure."""

    def setUp(self):
        self.book = Portfolio.objects.create(
            name="V8 Main",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("-50000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="MSI", name="Motorola")
        Position.objects.create(
            portfolio=self.book,
            stock=self.stock,
            quantity=100,
            average_cost=Decimal("100.00"),
            current_price=Decimal("150.00"),
            current_value=Decimal("150000.00"),
        )
        self.settings = SystemSettings.objects.create(
            strategy="v8", target_portfolio=self.book
        )

    def _line(self, text: str, name: str) -> str:
        for line in text.splitlines():
            if f" {name}:" in line:
                return line
        self.fail(f"no {name} line in audit output:\n{text}")

    def test_leveraged_v8_target_book_is_reported_ok(self):
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        cash_line = self._line(text, "negative_cash")
        debt_line = self._line(text, "margin_debit")
        self.assertIn("[OK  ]", cash_line)
        self.assertIn("[OK  ]", debt_line)
        self.assertIn("leveraged V8 book", cash_line)
        self.assertIn("1.50x <= 3.50x ceiling", cash_line)
        self.assertIn("leveraged V8 book", debt_line)

    def test_v8_target_book_above_the_ceiling_is_flagged(self):
        Position.objects.filter(portfolio=self.book).update(
            current_value=Decimal("400000.00")
        )
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        self.assertIn("[FAIL] negative_cash:", text)
        self.assertIn("[FAIL] margin_debit:", text)
        self.assertNotIn("leveraged V8 book", text)

    def test_negative_cash_on_a_non_target_book_is_still_flagged(self):
        other = Portfolio.objects.create(
            name="Other book",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("-5.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
        )
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        self.assertIn("[FAIL] negative_cash:", text)
        self.assertIn(f"#{other.id} Other book cash=-5.00", text)
        # The V8 target book itself is still excused.
        self.assertIn("leveraged V8 book", text)

    def test_no_settings_row_keeps_the_strict_check(self):
        SystemSettings.objects.all().delete()
        out = StringIO()

        call_command("check_data_integrity", stdout=out)

        text = out.getvalue()
        self.assertIn("[FAIL] negative_cash:", text)
        self.assertNotIn("leveraged V8 book", text)
