"""Print the read-only data-integrity report (see trading.services.data_integrity)."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from trading.services.data_integrity import FAIL, build_report


class Command(BaseCommand):
    help = "Run the read-only data-integrity report (broker, fills, audit log, panel)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json", action="store_true", help="Print the report as JSON."
        )
        parser.add_argument(
            "--fail-on-issues",
            action="store_true",
            help="Exit non-zero when any check is WARN or FAIL.",
        )

    def handle(self, *args, **options):
        report = build_report()
        if options["json"]:
            self.stdout.write(json.dumps(report, sort_keys=True, default=str))
        else:
            for check in report["checks"]:
                self.stdout.write(
                    f"[{check['status']:4}] {check['name']}: {check['detail']}"
                )
            counts = report["counts"]
            self.stdout.write(
                f"Data-integrity report: {counts['OK']} OK, {counts['WARN']} WARN, "
                f"{counts['FAIL']} FAIL"
            )
        if options["fail_on_issues"] and report["status"] != "OK":
            raise CommandError(
                "data-integrity report: "
                + ", ".join(
                    f"{c['name']}={c['status']}"
                    for c in report["checks"]
                    if c["status"] != "OK"
                )
            )
        if report["status"] == FAIL:
            self.stderr.write("Data-integrity report has FAIL checks.")
