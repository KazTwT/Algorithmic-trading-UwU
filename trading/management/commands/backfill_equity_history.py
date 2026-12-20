"""Backfill ``EquitySnapshot`` from the broker's account-value history.

The desk hero chart reads ``EquitySnapshot``; nothing wrote it before
auto-trading was switched on, so the chart rendered its empty state even
though the connected brokerage already had real account value on record.
See ``trading.services.equity_backfill``.

Usage::

    py manage.py backfill_equity_history
    py manage.py backfill_equity_history --portfolio 4 --days 365
    py manage.py backfill_equity_history --dry-run
"""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from portfolio.models import Portfolio
from trading.services import equity_backfill


class Command(BaseCommand):
    help = "Backfill EquitySnapshot from the broker's account-value history."

    def add_arguments(self, parser):
        parser.add_argument(
            "--portfolio",
            type=int,
            default=None,
            help="Portfolio id (default: the engine's target portfolio)",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=equity_backfill.BACKFILL_DAYS,
            help="How far back to keep points (default: 365)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would be written, write nothing",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Print the result as JSON",
        )

    def handle(self, *args, **options):
        portfolio = (
            Portfolio.objects.filter(pk=options["portfolio"]).first()
            if options["portfolio"]
            else equity_backfill.target_portfolio()
        )
        if portfolio is None:
            self.stderr.write(self.style.ERROR("No portfolio to backfill."))
            return

        result = equity_backfill.backfill_equity_snapshots(
            portfolio,
            days=options["days"],
            dry_run=options["dry_run"],
        )
        if options["json"]:
            self.stdout.write(json.dumps(result, default=str))
            return

        if result.get("ok"):
            self.stdout.write(
                f"portfolio {portfolio.pk}: {result['source']} -> "
                f"{result['written']} points "
                f"({result['first']}..{result['last']})"
            )
            if options["dry_run"]:
                self.stdout.write(self.style.WARNING("dry run: nothing written"))
            else:
                self.stdout.write(self.style.SUCCESS("Equity backfill complete"))
            return

        self.stdout.write(
            self.style.WARNING(
                f"portfolio {portfolio.pk}: no source returned a curve "
                f"({result.get('attempts')})"
            )
        )
