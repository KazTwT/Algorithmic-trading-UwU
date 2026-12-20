"""Write a gzipped JSONL database dump plus manifest and prune old backups."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError

from trading.services.backup import (
    DEFAULT_KEEP,
    create_backup,
    restore_drill,
)


class Command(BaseCommand):
    help = (
        "Write a gzipped JSONL dump of the database plus a manifest, prune old "
        "backups, and optionally run the restore drill on the new file."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir",
            default=None,
            help="Backup directory (defaults to settings.BACKUP_DIR).",
        )
        parser.add_argument(
            "--keep",
            type=int,
            default=DEFAULT_KEEP,
            help=f"How many backups to keep (default {DEFAULT_KEEP}).",
        )
        parser.add_argument(
            "--verify",
            action="store_true",
            help="Run the restore drill on the backup that was just written.",
        )
        parser.add_argument(
            "--json", action="store_true", help="Print the report as JSON."
        )

    def handle(self, *args, **options):
        result = create_backup(dest_dir=options["dir"], keep=options["keep"])
        if options["verify"]:
            result["drill"] = restore_drill(result["path"])

        if options["json"]:
            self.stdout.write(json.dumps(result, sort_keys=True))
        else:
            self.stdout.write(
                f"[OK] backup: file={result['file']} bytes={result['bytes']} "
                f"objects={result['objects']} tables={result['tables']} "
                f"pruned={len(result['pruned'])}"
            )
            drill = result.get("drill")
            if drill is not None:
                self.stdout.write(
                    f"[{'OK' if drill.get('ok') else 'FAIL'}] restore_drill: "
                    f"restored={drill.get('restored_objects')} "
                    f"expected={drill.get('expected_objects')} "
                    f"integrity={drill.get('integrity')} "
                    f"seconds={drill.get('seconds')}"
                )

        drill = result.get("drill")
        if drill is not None and not drill.get("ok"):
            raise CommandError(
                "restore drill failed: "
                f"{drill.get('error') or drill.get('mismatches')}"
            )
        if not options["json"]:
            self.stdout.write(self.style.SUCCESS("Database backup written."))
