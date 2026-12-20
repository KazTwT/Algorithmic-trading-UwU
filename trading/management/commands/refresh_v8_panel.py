"""Fetch the missing tail of the V8 universe panel into ``trading_pricedata``.

The staged CSV panel (``data/stage_a``) is a snapshot; the live book needs the
previous completed session stored before ``V8Engine.plan()`` will decide.  This
command fetches the missing bars from Yahoo and splices them onto the stored
scale (see ``trading.services.v8_panel``).

Usage::

    py manage.py refresh_v8_panel
    py manage.py refresh_v8_panel --dry-run
    py manage.py refresh_v8_panel --tickers MSI,CASY
"""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand

from trading.services import v8_panel
from trading.services.market_calendar import expected_decision_session


class Command(BaseCommand):
    help = "Fetch the missing tail of the V8 universe panel into PriceData."

    def add_arguments(self, parser):
        parser.add_argument(
            "--tickers",
            default="",
            help="Comma-separated subset of tickers to refresh (default: all)",
        )
        parser.add_argument(
            "--expected",
            default="",
            help="Session to bring the panel up to (YYYY-MM-DD; default: the "
            "previous completed NYSE session)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what is stale, write nothing",
        )

    def handle(self, *args, **options):
        expected = (
            date.fromisoformat(options["expected"])
            if options["expected"]
            else None
        )
        tickers = [t.strip().upper() for t in options["tickers"].split(",") if t.strip()]
        if options["dry_run"]:
            last = v8_panel.panel_last_session()
            self.stdout.write(
                f"panel last session {last}; expected "
                f"{expected or expected_decision_session()}; "
                f"{len(tickers) if tickers else len(v8_panel.universe_tickers())} tickers"
            )
            self.stdout.write(self.style.WARNING("dry run: nothing written"))
            return

        result = v8_panel.refresh_v8_panel(
            expected=expected, tickers=tickers or None
        )
        self.stdout.write(
            f"expected {result['expected']}: updated {result['updated']} tickers, "
            f"wrote {result['written']} bars, skipped {result['skipped']}, "
            f"failed {len(result['failed'])}"
        )
        if result["failed"]:
            self.stdout.write(
                self.style.WARNING("failed: " + ", ".join(result["failed"][:20]))
            )
        self.stdout.write(self.style.SUCCESS("V8 panel refresh complete"))
