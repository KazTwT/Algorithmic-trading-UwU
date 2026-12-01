"""Queryable realized-slippage report for filled trades.

Examples::

    python manage.py execution_quality_report
    python manage.py execution_quality_report --ticker TQQQ --session overnight
    python manage.py execution_quality_report --since 2026-12-01 --json

The report counts fills whose reference is missing as ``unknown`` and never
folds them in as 0 bps.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.core.management.base import BaseCommand


def _fmt(value) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value)


class Command(BaseCommand):
    help = "Report realized execution slippage overall, by ticker, and by session window."

    def add_arguments(self, parser):
        parser.add_argument("--portfolio", type=str, default="", help="Portfolio name to filter.")
        parser.add_argument("--ticker", type=str, default="", help="Ticker to filter.")
        parser.add_argument(
            "--session",
            type=str,
            default="",
            choices=["", "regular", "overnight", "rth"],
            help="Session window to filter.",
        )
        parser.add_argument("--since", type=str, default="", help="Earliest trade date (YYYY-MM-DD).")
        parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.models import SystemSettings
        from trading.services.execution_quality import (
            aggregate_execution_quality,
            stats_to_json,
        )

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name__iexact=options["portfolio"]).first()
            if portfolio is None:
                self.stderr.write(f"portfolio not found: {options['portfolio']}")
                return

        report = aggregate_execution_quality(
            portfolio=portfolio,
            ticker=options["ticker"] or None,
            session=options["session"] or None,
            since=options["since"] or None,
            settings_obj=SystemSettings.get_settings(),
        )

        if options["json"]:
            self.stdout.write(json.dumps(stats_to_json(report), indent=2, default=str))
            return

        cap = report["overall"]["cap_bps"]
        self.stdout.write(f"Execution quality (cap {cap} bps; positive = cost)")
        self._line("overall", report["overall"])
        if report["by_session"]:
            self.stdout.write("")
            self.stdout.write("By session window:")
            for key, stats in report["by_session"].items():
                self._line(f"  {key}", stats)
        if report["by_ticker"]:
            self.stdout.write("")
            self.stdout.write("By ticker:")
            for key, stats in report["by_ticker"].items():
                self._line(f"  {key}", stats)
        if report["by_ticker_session"]:
            self.stdout.write("")
            self.stdout.write("By ticker + session:")
            for key, stats in report["by_ticker_session"].items():
                self._line(f"  {key}", stats)

    def _line(self, label: str, stats: dict) -> None:
        self.stdout.write(
            f"{label}: n={stats['count']} unknown={stats['unknown']} "
            f"mean={_fmt(stats['mean_bps'])} median={_fmt(stats['median_bps'])} "
            f"p95={_fmt(stats['p95_bps'])} max={_fmt(stats['max_bps'])} "
            f"breaches={stats['breaches']}"
        )
