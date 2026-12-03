"""Read-only shell health probe mirroring the public ``/health/`` payload."""

from __future__ import annotations

import json
import sys

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Print the /health/ JSON payload and exit non-zero when degraded "
        "(read-only)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--pretty",
            action="store_true",
            help="Indent the JSON payload for humans.",
        )

    def handle(self, *args, **options):
        from trading.services.watchdog import check_system_health

        health = check_system_health()
        # The HTTP view removes this transport detail before rendering; the
        # operator command reports the same payload shape and derives exit
        # status from it instead.
        health.pop("http_status", None)
        self.stdout.write(
            json.dumps(
                health,
                indent=2 if options.get("pretty") else None,
                sort_keys=True,
                default=str,
            )
        )
        if health.get("status") != "healthy":
            sys.exit(1)
