"""Read-only data-integrity audit.

Run this before/after a deploy or when the dashboard and broker disagree.  It
never mutates a row; findings are printed and, with ``--fail-on-issues``, turn
into a non-zero exit so an operator or CI job can gate on them.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import SystemSettings
from trading.services.engine_v10 import ASSET_TICKERS
from trading.services.order_router import OPEN_ORDER_STATUSES
from trading.services.v10_history import history_diagnostics


class Command(BaseCommand):
    help = "Audit ledger/settings/V10-history integrity without writing anything."

    def add_arguments(self, parser):
        parser.add_argument(
            "--fail-on-issues",
            action="store_true",
            help="Exit non-zero when any warning/failure is found.",
        )
        parser.add_argument(
            "--stale-minutes",
            type=int,
            default=30,
            help="Age after which an unsettled order is reported stale.",
        )

    def handle(self, *args, **options):
        issues = []
        stale_after = timezone.now() - timedelta(
            minutes=max(1, int(options["stale_minutes"]))
        )

        def report(level: str, name: str, detail: str):
            self.stdout.write(f"[{level:4}] {name}: {detail}")
            if level != "OK":
                issues.append(f"{name}: {detail}")

        settings_count = SystemSettings.objects.count()
        report(
            "OK" if settings_count == 1 else "FAIL",
            "settings_singleton",
            f"{settings_count} row(s)",
        )

        zero_positions = Position.objects.filter(quantity=0).count()
        report(
            "OK" if zero_positions == 0 else "WARN",
            "zero_quantity_positions",
            f"{zero_positions} row(s) still store a flat position",
        )

        negative_cash = list(
            Portfolio.objects.filter(is_active=True, current_cash__lt=0).values_list(
                "id", "name", "current_cash"
            )
        )
        report(
            "OK" if not negative_cash else "FAIL",
            "negative_cash",
            (
                "none"
                if not negative_cash
                else "; ".join(
                    f"#{pid} {name} cash={cash}"
                    for pid, name, cash in negative_cash
                )
            ),
        )

        margin_drift = []
        for portfolio in Portfolio.objects.filter(is_active=True):
            try:
                debt = portfolio.margin_debit
            except Exception:
                continue
            if debt is not None and debt > Decimal("0"):
                margin_drift.append(f"#{portfolio.id} {portfolio.name} debt={debt}")
        report(
            "OK" if not margin_drift else "FAIL",
            "margin_debit",
            "none" if not margin_drift else "; ".join(margin_drift),
        )

        stale_orders = list(
            Trade.objects.filter(
                status__in=OPEN_ORDER_STATUSES,
                is_settled=False,
                created_at__lte=stale_after,
            ).values_list("id", "stock__ticker", "status", "created_at")
        )
        report(
            "OK" if not stale_orders else "WARN",
            "stale_unsettled_orders",
            (
                "none"
                if not stale_orders
                else "; ".join(
                    f"#{tid} {ticker} {status} since {created}"
                    for tid, ticker, status, created in stale_orders[:20]
                )
            ),
        )

        diagnostics = history_diagnostics(tickers=ASSET_TICKERS)
        broken = []
        for ticker, row in diagnostics.items():
            problems = []
            if int(row.get("missing_sessions") or 0) > 0:
                problems.append(f"missing={row['missing_sessions']}")
            if int(row.get("invalid_close") or 0) > 0:
                problems.append(f"invalid_close={row['invalid_close']}")
            if int(row.get("missing_adjusted") or 0) > 0:
                problems.append(f"missing_adjusted={row['missing_adjusted']}")
            if int(row.get("unverified_recent") or 0) > 0:
                problems.append(f"unverified={row['unverified_recent']}")
            if problems:
                broken.append(f"{ticker} ({', '.join(problems)})")
        report(
            "OK" if not broken else "WARN",
            "v10_history",
            "ready" if not broken else "; ".join(broken),
        )

        if options["fail_on_issues"] and issues:
            raise CommandError(
                "data-integrity issues: " + " | ".join(issues)
            )
        self.stdout.write(
            self.style.SUCCESS(
                "Data-integrity audit complete (read-only)."
                if not issues
                else f"Data-integrity audit found {len(issues)} issue(s)."
            )
        )
