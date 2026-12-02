"""Read-only V10.1 history readiness diagnostic."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from trading.services.market_calendar import expected_decision_session, get_eastern_time
from trading.services.v10_history import (
    DEFAULT_START,
    HISTORY_TICKERS,
    history_diagnostics,
)


class Command(BaseCommand):
    help = "Print the expected session, per-ticker gaps and the repair fetch window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json", action="store_true", help="Print the report as JSON."
        )

    def handle(self, *args, **options):
        expected = expected_decision_session()
        end = get_eastern_time().date()
        diagnostics = history_diagnostics(tickers=HISTORY_TICKERS)
        report = {
            "expected_decision_session": expected.isoformat(),
            "fetch_window": {
                "start": DEFAULT_START.isoformat(),
                "end": end.isoformat(),
            },
            "tickers": diagnostics,
        }

        if options["json"]:
            self.stdout.write(json.dumps(report, sort_keys=True, default=str))
            return

        self.stdout.write(f"Expected decision session: {expected.isoformat()}")
        self.stdout.write(
            f"Repair fetch window: {DEFAULT_START.isoformat()} -> {end.isoformat()}"
        )
        for ticker, row in diagnostics.items():
            self.stdout.write(
                f"{ticker}: rows={row.get('rows')} last={row.get('last')} "
                f"missing_sessions={row.get('missing_sessions')} "
                f"missing_adjusted={row.get('missing_adjusted')} "
                f"unverified_recent={row.get('unverified_recent')} "
                f"expected_present={row.get('expected_present')}"
            )
