"""Append the missing tail to the staged research CSV panel.

``data/stage_a`` and ``data/tsmom`` are a snapshot cut on 2025-12-30 and
nothing refreshed them.  This command fetches the missing bars from Yahoo and
splices them onto each file's own adjusted scale (see
``trading.services.research_panel``).

Usage::

    py manage.py refresh_research_panel
    py manage.py refresh_research_panel --dry-run
    py manage.py refresh_research_panel --dirs stage_a
    py manage.py refresh_research_panel --tickers AAPL,MSFT
    py manage.py refresh_research_panel --json
"""

from __future__ import annotations

import json
from datetime import date

from django.core.management.base import BaseCommand

from trading.services import research_panel


class Command(BaseCommand):
    help = "Append the missing tail to the staged research CSV panel."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dirs",
            default=",".join(research_panel.PANEL_DIRS),
            help="Comma-separated panel directories under DATA_DIR "
            "(default: stage_a,tsmom)",
        )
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
            "--root",
            default="",
            help="Panel root directory (default: settings.DATA_DIR)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what is stale, write nothing",
        )
        parser.add_argument(
            "--json",
            action="store_true",
            help="Print the summary as JSON",
        )

    def handle(self, *args, **options):
        dirs = [d.strip() for d in options["dirs"].split(",") if d.strip()]
        tickers = [t.strip().upper() for t in options["tickers"].split(",") if t.strip()]
        expected = (
            date.fromisoformat(options["expected"]) if options["expected"] else None
        )
        result = research_panel.refresh_research_panel(
            root=options["root"] or None,
            dirs=dirs,
            tickers=tickers or None,
            expected=expected,
            dry_run=options["dry_run"],
        )
        if options["json"]:
            self.stdout.write(json.dumps(result, indent=2))
            return
        self.stdout.write(
            f"expected {result['expected']}: {result['files']} files, "
            f"stale {result['stale']}, updated {result['updated']}, "
            f"appended {result['appended']} rows, current {result['current']}, "
            f"no anchor {result['no_anchor']}, failed {len(result['failed'])}"
        )
        if result["failed"]:
            self.stdout.write(
                self.style.WARNING("failed: " + ", ".join(result["failed"][:20]))
            )
        if result["dry_run"]:
            self.stdout.write(self.style.WARNING("dry run: nothing written"))
        else:
            self.stdout.write(self.style.SUCCESS("research panel refresh complete"))
