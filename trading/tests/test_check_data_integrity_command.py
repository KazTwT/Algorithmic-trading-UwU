"""#160: the read-only data-integrity audit reports ledger/settings drift."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock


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
        self.assertIn("v10_history:", text)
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
