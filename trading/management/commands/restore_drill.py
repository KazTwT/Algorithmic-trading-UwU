"""Restore the newest database backup into a scratch SQLite file and verify it."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from trading.services.backup import restore_drill


class Command(BaseCommand):
    help = (
        "Restore a database backup into a scratch SQLite database, compare its "
        "row counts with the dump manifest, and exit non-zero on any mismatch."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--file",
            default=None,
            help="Backup file to drill (defaults to the newest backup).",
        )
        parser.add_argument(
            "--keep-scratch",
            action="store_true",
            help="Keep the restored scratch database and print its path.",
        )
        parser.add_argument(
            "--json", action="store_true", help="Print the report as JSON."
        )

    def handle(self, *args, **options):
        result = restore_drill(
            path=options["file"], keep_scratch=options["keep_scratch"]
        )

        if options["json"]:
            self.stdout.write(json.dumps(result, sort_keys=True))
        else:
            self.stdout.write(
                f"[{'OK' if result.get('ok') else 'FAIL'}] restore_drill: "
                f"file={result.get('file')} "
                f"restored={result.get('restored_objects')} "
                f"expected={result.get('expected_objects')} "
                f"integrity={result.get('integrity')} "
                f"seconds={result.get('seconds')}"
            )
            if result.get("error"):
                self.stdout.write(f"  error: {result['error']}")
            for item in result.get("mismatches", [])[:20]:
                self.stdout.write(
                    f"  mismatch {item['table']}: expected {item['expected']} "
                    f"restored {item['restored']}"
                )
            if result.get("scratch"):
                self.stdout.write(f"  scratch: {result['scratch']}")
            drift = result.get("drift") or {}
            if drift:
                self.stdout.write(
                    f"  drift: {len(drift)} table(s) differ from the live database"
                )

        if not result.get("ok"):
            raise CommandError(
                "restore drill failed: "
                f"{result.get('error') or result.get('mismatches')}"
            )
        if not options["json"]:
            self.stdout.write(self.style.SUCCESS("Restore drill passed."))
