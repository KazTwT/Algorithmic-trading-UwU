"""Read-only decay report for the live V8 book.

Examples::

    python manage.py v8_decay_report
    python manage.py v8_decay_report --json
    python manage.py v8_decay_report --since 2026-12-21 --no-replay

Evaluates the four written kill criteria in ``docs/v8_kill_criteria.md``:
drawdown (K1), live-vs-backtest tracking gap (K2), slippage drift against the
cost model (K3) and the $10M capacity ceiling (K4).  The command never trades
and never writes a row; a ``kill`` verdict is an instruction for the operator.
"""

from __future__ import annotations

import json
from datetime import date

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Read-only V8 decay report: the four written kill criteria and their status."

    def add_arguments(self, parser):
        parser.add_argument("--portfolio", type=str, default="", help="Portfolio name to evaluate.")
        parser.add_argument("--since", type=str, default="", help="Live start date (YYYY-MM-DD).")
        parser.add_argument(
            "--no-replay",
            action="store_true",
            help="Skip the backtest replay; K2 stays insufficient_data.",
        )
        parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.services.v8_decay import evaluate_decay

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name__iexact=options["portfolio"]).first()
            if portfolio is None:
                self.stderr.write(f"portfolio not found: {options['portfolio']}")
                return

        since = None
        if options["since"]:
            try:
                since = date.fromisoformat(options["since"])
            except ValueError:
                self.stderr.write(f"invalid --since date: {options['since']}")
                return

        engine = None
        if options["no_replay"]:
            # evaluate_decay builds an engine only when one is not supplied and
            # a portfolio exists; a stub with no replay keeps K2 insufficient.
            class _NoReplay:
                last_error = "replay skipped (--no-replay)"

                def replay(self):
                    return None

            engine = _NoReplay()

        report = evaluate_decay(portfolio=portfolio, since=since, engine=engine)

        if options["json"]:
            self.stdout.write(json.dumps(report, indent=2, default=str))
            return

        self.stdout.write(
            f"V8 decay report as of {report['as_of']} "
            f"(portfolio {report['portfolio'] or 'n/a'}, since {report['since']})"
        )
        self.stdout.write(
            f"Equity ${report['equity']:,.2f}  status {report['status'].upper()}  "
            f"plan bar {report['plan_required_cagr_pct']:.2f}% CAGR"
        )
        self.stdout.write("")
        for row in report["criteria"]:
            self.stdout.write(
                f"  {row['key']} {row['name']:<18} {row['status']:<18} {row['detail']}"
            )
        self.stdout.write("")
        self.stdout.write(
            "A kill verdict is a written instruction for the operator, not an "
            "automatic liquidation. See docs/v8_kill_criteria.md."
        )
