"""Read-only audit of the tracked stock universe.

The universe can grow through explicit adds and momentum refreshes, but an
unbounded/retired set silently slows the dashboard and every repair pass.
This command reports the shape of the table without deleting or touching a
row; ``--fail-on-issues`` turns findings into a non-zero exit.
"""

from __future__ import annotations

import re

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from trading.models import Stock
from trading.services.engine_v10 import ASSET_TICKERS

SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


class Command(BaseCommand):
    help = "Audit stock-universe size, retired rows, history, symbols, and V10 basket."

    def add_arguments(self, parser):
        parser.add_argument(
            "--fail-on-issues",
            action="store_true",
            help="Exit non-zero when any warning/failure is found.",
        )
        parser.add_argument(
            "--max-stocks",
            type=int,
            default=600,
            help="Warn when the tracked universe exceeds this row count.",
        )

    def handle(self, *args, **options):
        issues = []

        def report(level: str, name: str, detail: str):
            self.stdout.write(f"[{level:4}] {name}: {detail}")
            if level != "OK":
                issues.append(f"{name}: {detail}")

        max_stocks = max(1, int(options["max_stocks"]))
        stocks = Stock.objects.annotate(num_bars=Count("price_data"))
        total = stocks.count()
        report(
            "OK" if total <= max_stocks else "WARN",
            "universe_size",
            f"{total} row(s) (limit {max_stocks})",
        )

        empty_history = list(
            stocks.filter(num_bars=0)
            .order_by("ticker")
            .values_list("ticker", flat=True)
        )
        report(
            "OK" if not empty_history else "WARN",
            "empty_history",
            "none"
            if not empty_history
            else f"{len(empty_history)}: {', '.join(empty_history[:25])}",
        )

        raw_only = [
            stock.ticker
            for stock in stocks.filter(num_bars__gt=0).order_by("ticker")
            if stock.price_data.filter(adjusted_close__isnull=True).exists()
        ]
        report(
            "OK" if not raw_only else "WARN",
            "raw_only_history",
            "none"
            if not raw_only
            else f"{len(raw_only)}: {', '.join(raw_only[:25])}",
        )

        folded = {}
        for ticker in stocks.values_list("ticker", flat=True):
            folded.setdefault(ticker.replace("-", "."), []).append(ticker)
        dot_dash_duplicates = {
            key: values for key, values in folded.items() if len(values) > 1
        }
        report(
            "OK" if not dot_dash_duplicates else "WARN",
            "dot_dash_duplicates",
            "none"
            if not dot_dash_duplicates
            else "; ".join(
                f"{key}: {', '.join(sorted(values))}"
                for key, values in sorted(dot_dash_duplicates.items())
            ),
        )

        tracked = set(stocks.values_list("ticker", flat=True))
        if total >= 100:
            from trading.services.massive_client import SP500_UNIVERSE

            untracked = [ticker for ticker in SP500_UNIVERSE if ticker not in tracked]
            report(
                "OK" if not untracked else "WARN",
                "bundled_symbols",
                "complete" if not untracked else f"{len(untracked)} not tracked",
            )

        invalid_symbols = [
            ticker
            for ticker in stocks.order_by("ticker").values_list("ticker", flat=True)
            if not SYMBOL_PATTERN.fullmatch(ticker)
        ]
        report(
            "OK" if not invalid_symbols else "WARN",
            "symbol_format",
            "none"
            if not invalid_symbols
            else f"{len(invalid_symbols)}: {', '.join(invalid_symbols[:25])}",
        )

        inactive = list(
            Stock.objects.filter(is_active=False)
            .order_by("ticker")
            .values_list("ticker", flat=True)
        )
        report(
            "OK" if not inactive else "WARN",
            "retired_or_inactive",
            "none" if not inactive else f"{len(inactive)}: {', '.join(inactive[:25])}",
        )

        v10_rows = dict(
            Stock.objects.filter(ticker__in=ASSET_TICKERS).values_list(
                "ticker", "is_active"
            )
        )
        missing = [ticker for ticker in ASSET_TICKERS if ticker not in v10_rows]
        inactive_v10 = [
            ticker
            for ticker in ASSET_TICKERS
            if ticker in v10_rows and not v10_rows[ticker]
        ]
        if missing:
            report(
                "FAIL",
                "v10_basket",
                "missing " + ", ".join(missing),
            )
        elif inactive_v10:
            report(
                "WARN",
                "v10_basket",
                "present but inactive: " + ", ".join(inactive_v10),
            )
        else:
            report("OK", "v10_basket", "all four ETFs present and active")

        if options["fail_on_issues"] and issues:
            raise CommandError("universe audit issues: " + " | ".join(issues))

        self.stdout.write(
            self.style.SUCCESS(
                "Universe audit complete (read-only)."
                if not issues
                else f"Universe audit found {len(issues)} issue(s); nothing was changed."
            )
        )
