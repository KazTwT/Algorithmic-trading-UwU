"""E12 — send (or preview) the scheduled digest.

    manage.py send_digest                 # send the configured digest if due
    manage.py send_digest --dry-run       # print the text, send nothing
    manage.py send_digest --period weekly --force --to me@example.com
"""

from django.core.management.base import BaseCommand

from trading.models import SystemSettings
from trading.services import digest


class Command(BaseCommand):
    help = "Send the daily/weekly digest email (or preview it with --dry-run)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--period",
            choices=("daily", "weekly", "test"),
            default=None,
            help="Digest period. Defaults to the configured frequency.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Render and print the digest without sending it.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Send even when the digest is not due (disabled, quiet hours, already sent).",
        )
        parser.add_argument(
            "--to",
            default=None,
            help="Override the recipient address.",
        )
        parser.add_argument(
            "--print",
            dest="print_text",
            action="store_true",
            help="Print the rendered text after sending.",
        )

    def handle(self, *args, **options):
        config = SystemSettings.get_settings()
        period = options["period"] or str(config.digest_frequency or "daily")
        result = digest.send_digest(
            period,
            # A preview always renders, even outside the schedule window.
            force=options["force"] or options["dry_run"],
            dry_run=options["dry_run"],
            recipient=options["to"],
        )
        status = result.get("status")
        if status == "dry_run":
            self.stdout.write(result["text"])
            self.stdout.write(
                self.style.WARNING(
                    f"[dry-run] would send to {result.get('recipient') or '(no recipient)'}"
                )
            )
            return
        if status == "skipped":
            self.stdout.write(
                self.style.WARNING(
                    f"Digest skipped: {result.get('reason')} ({result.get('period')})"
                )
            )
            return
        if status == "failed":
            self.stderr.write(
                self.style.ERROR(f"Digest failed: {result.get('error')}")
            )
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Digest sent to {result.get('recipient')} — {result.get('subject')}"
            )
        )
        if options["print_text"]:
            self.stdout.write(result.get("text", ""))
