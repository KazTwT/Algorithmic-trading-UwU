"""Dry-run coverage for the V10.1 paper-cycle management command.

The command is the operator's "what would the bot do?" view: it must print the
plan and the deltas, and it must never submit an order. These tests pin both
properties without touching a broker.
"""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from portfolio.models import Portfolio


class RunV10PaperCycleCommandTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Paper Cycle Test",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
            total_value=Decimal("250000.00"),
            is_active=True,
        )

    def test_dry_run_without_history_refuses_to_trade(self):
        out = StringIO()
        call_command(
            "run_v10_paper_cycle",
            "--portfolio",
            self.portfolio.name,
            stdout=out,
        )
        text = out.getvalue()

        # No bars means "I cannot see the market", which is a no-op -- the
        # command must report that and still finish with zero orders.
        self.assertIn("ready: False", text)
        self.assertIn("no QQQ price history", text)
        self.assertIn("sma50:", text)
        self.assertIn("dual_sma:", text)
        self.assertIn("DRY RUN: no orders submitted.", text)
        self.assertNotIn("order submitted", text.lower())

    def test_missing_portfolio_is_reported_not_raised(self):
        err = StringIO()
        call_command(
            "run_v10_paper_cycle",
            "--portfolio",
            "does-not-exist",
            stderr=err,
        )
        self.assertIn("Portfolio not found", err.getvalue())
