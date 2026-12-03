"""Read-only verification of the append-only trade audit hash chain.

The web process writes the log and the health probe reads a cached status;
this command performs the full scan without constructing a logger (whose
startup path may repair a torn tail) so it is safe to run against production
files.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from trading.services.audit_logger import TradeAuditLogger

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Verify the trade-audit SHA-256 hash chain and cache its status."

    def add_arguments(self, parser):
        parser.add_argument(
            "--json", action="store_true", help="Print the report as JSON."
        )
        parser.add_argument(
            "--file",
            default=None,
            help="Audit JSONL path (defaults to TRADE_AUDIT_LOG_FILE).",
        )

    def handle(self, *args, **options):
        default_path = Path(settings.TRADE_AUDIT_LOG_FILE)
        path = (
            Path(options["file"]).resolve()
            if options["file"]
            else default_path
        )
        is_production_path = path == default_path.resolve()
        initialized = path.exists() and path.stat().st_size > 0

        if not initialized:
            # A fresh deployment has no audit file yet.  That is not a broken
            # chain, and it must never poison the production health key.
            status = {
                "valid": None,
                "initialized": False,
                "total_records": 0,
                "corrupted_records_count": 0,
                "head_seq": None,
                "checked_at": timezone.now().isoformat(),
                "file": str(path),
            }
            if options["json"]:
                self.stdout.write(json.dumps(status, sort_keys=True))
            else:
                self.stdout.write(
                    "[SKIP] audit_chain: not initialized "
                    "(no audit file/records yet)"
                )
            return

        # Read-only: do not run the logger constructor, which may quarantine
        # and truncate a torn tail.
        logger = TradeAuditLogger.__new__(TradeAuditLogger)
        logger.log_file = path
        report = logger.verify_audit_trail()
        status = {
            "valid": bool(report.get("valid")),
            "initialized": True,
            "total_records": int(report.get("total_records") or 0),
            "corrupted_records_count": int(
                report.get("corrupted_records_count") or 0
            ),
            "head_seq": report.get("head_seq"),
            "checked_at": timezone.now().isoformat(),
            "file": str(path),
        }
        if is_production_path:
            # A custom --file is an operator probe; it must not overwrite the
            # status the production /health/ probe reads.
            cache.set("audit_chain_status", status, timeout=900)
            # LocMem is per-process, so the CLI and the web workers do not
            # share it.  Persist a small sidecar on the audit disk for the
            # cross-process health probe.
            try:
                import os

                status_path = path.with_name("audit_chain_status.json")
                tmp_path = status_path.with_name(
                    status_path.name + f".tmp-{os.getpid()}"
                )
                tmp_path.write_text(
                    json.dumps(status, sort_keys=True), encoding="utf-8"
                )
                os.replace(tmp_path, status_path)
            except OSError as status_err:
                logger.warning(
                    "[AuditVerify] Could not persist chain status: %s",
                    status_err,
                )

        if options["json"]:
            self.stdout.write(json.dumps(status, sort_keys=True))
        else:
            self.stdout.write(
                f"[{'OK' if status['valid'] else 'FAIL'}] audit_chain: "
                f"valid={status['valid']} records={status['total_records']} "
                f"corrupt={status['corrupted_records_count']} "
                f"head_seq={status['head_seq']}"
            )
            for item in report.get("corrupted_details", [])[:20]:
                self.stdout.write(
                    f"  line {item.get('line')}: {item.get('error')}"
                )

        if not status["valid"]:
            raise CommandError(
                "audit hash chain is invalid: "
                f"{status['corrupted_records_count']} corrupt record(s)"
            )
        self.stdout.write(
            self.style.SUCCESS("Audit hash chain verified.")
        )
