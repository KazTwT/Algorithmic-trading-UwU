"""Read-only data-integrity audit.

Run this before/after a deploy or when the dashboard and broker disagree.  It
never mutates a row; findings are printed and, with ``--fail-on-issues``, turn
into a non-zero exit so an operator or CI job can gate on them.

A database that is behind the migration graph cannot be audited meaningfully
(the ledger columns may not exist yet), so the command reports schema drift and
stops instead of crashing with an ``OperationalError``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Optional

from django.core.management.base import BaseCommand, CommandError
from django.db import OperationalError, ProgrammingError, connection
from django.db.migrations.exceptions import InconsistentMigrationHistory
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from portfolio.models import Portfolio, Position, Trade
from trading.models import SystemSettings
from trading.services.order_router import OPEN_ORDER_STATUSES
from trading.services.v8_panel import panel_is_stale, panel_last_session


def _v8_leverage_context() -> tuple[Optional[Decimal], Optional[int]]:
    """(gross ceiling, target portfolio id) for the active V8 book.

    V8 is a leveraged 4-name book: the engine sizes gross up to
    ``V8Config.gross_ceiling`` (3.50x equity), so a negative cash balance on
    the target book is the expected margin debit, not ledger corruption.  The
    audit only excuses the debt when the book is the V8 target and its gross
    exposure is inside the engine's own ceiling.
    """
    settings_row = SystemSettings.objects.first()
    if settings_row is None:
        return None, None
    if str(settings_row.strategy or "").strip().lower() != "v8":
        return None, None
    from trading.services.strategy_v8 import V8Config

    ceiling = Decimal(str(V8Config().gross_ceiling))
    return ceiling, settings_row.target_portfolio_id


def _gross_leverage(portfolio: Portfolio) -> Optional[Decimal]:
    """Gross long exposure / equity, or None when equity is not positive."""
    equity = portfolio.total_value or Decimal("0")
    if equity <= Decimal("0"):
        return None
    gross = sum(
        (position.current_value or Decimal("0"))
        for position in portfolio.positions.filter(quantity__gt=0)
    )
    return gross / equity


def _expected_v8_margin(
    portfolio: Portfolio, ceiling: Optional[Decimal], target_id: Optional[int]
) -> Optional[str]:
    """Describe the margin as expected V8 leverage, or None when it is not."""
    if ceiling is None or target_id is None or portfolio.id != target_id:
        return None
    leverage = _gross_leverage(portfolio)
    if leverage is None or leverage > ceiling:
        return None
    return (
        f"leveraged V8 book #{portfolio.id} {portfolio.name}: "
        f"gross {leverage:.2f}x <= {ceiling:.2f}x ceiling "
        f"(cash {portfolio.current_cash})"
    )


class Command(BaseCommand):
    help = "Audit ledger/settings/V8-panel integrity without writing anything."

    SCHEMA_ERRORS = (OperationalError, ProgrammingError)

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

    def _schema_drift(self) -> Optional[str]:
        """Return a description when the DB does not match the migration graph."""

        try:
            executor = MigrationExecutor(connection)
            executor.loader.check_consistent_history(connection)
            pending = [
                migration
                for migration, backwards in executor.migration_plan(
                    executor.loader.graph.leaf_nodes()
                )
                if not backwards
            ]
        except InconsistentMigrationHistory as exc:
            return f"inconsistent migration history: {exc}"
        except self.SCHEMA_ERRORS as exc:
            return (
                "migration state is unreadable "
                f"({type(exc).__name__}); the database is uninitialised or corrupt"
            )

        if not pending:
            return None
        shown = ", ".join(
            f"{migration.app_label}.{migration.name}" for migration in pending[:10]
        )
        if len(pending) > 10:
            shown += f", ... (+{len(pending) - 10} more)"
        return f"{len(pending)} unapplied migration(s): {shown}"

    def _report_checks(self, report, stale_after) -> None:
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

        ceiling, target_id = _v8_leverage_context()

        negative_cash = list(
            Portfolio.objects.filter(is_active=True, current_cash__lt=0).values_list(
                "id", "name", "current_cash"
            )
        )
        unexpected_cash = []
        expected_cash = []
        for pid, name, cash in negative_cash:
            portfolio = Portfolio.objects.get(pk=pid)
            expected = _expected_v8_margin(portfolio, ceiling, target_id)
            if expected:
                expected_cash.append(expected)
            else:
                unexpected_cash.append(f"#{pid} {name} cash={cash}")
        report(
            "OK" if not unexpected_cash else "FAIL",
            "negative_cash",
            (
                "none"
                if not negative_cash
                else "; ".join(expected_cash + unexpected_cash)
            ),
        )

        margin_drift = []
        margin_expected = []
        for portfolio in Portfolio.objects.filter(is_active=True):
            try:
                debt = portfolio.margin_debit
            except Exception:
                continue
            if debt is not None and debt > Decimal("0"):
                expected = _expected_v8_margin(portfolio, ceiling, target_id)
                if expected:
                    margin_expected.append(expected)
                else:
                    margin_drift.append(f"#{portfolio.id} {portfolio.name} debt={debt}")
        report(
            "OK" if not margin_drift else "FAIL",
            "margin_debit",
            (
                "none"
                if not margin_drift and not margin_expected
                else "; ".join(margin_expected + margin_drift)
            ),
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

        last_session = panel_last_session()
        stale = panel_is_stale()
        report(
            "OK" if not stale else "WARN",
            "v8_panel",
            (
                f"last session {last_session}"
                if not stale
                else f"stale: last session {last_session}"
            ),
        )

    def _finish(self, issues, options) -> None:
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

    def handle(self, *args, **options):
        issues = []
        stale_after = timezone.now() - timedelta(
            minutes=max(1, int(options["stale_minutes"]))
        )

        def report(level: str, name: str, detail: str):
            self.stdout.write(f"[{level:4}] {name}: {detail}")
            if level != "OK":
                issues.append(f"{name}: {detail}")

        drift = self._schema_drift()
        if drift:
            report("FAIL", "schema_drift", drift)
            self.stdout.write(
                self.style.WARNING(
                    "Database schema does not match the migration graph; run "
                    "`manage.py migrate` before trusting this audit."
                )
            )
            self._finish(issues, options)
            return

        try:
            self._report_checks(report, stale_after)
        except self.SCHEMA_ERRORS as exc:
            # A column/table can also be missing on a DB whose migration rows
            # claim to be current (manual edits, partial restore).  Report the
            # drift rather than aborting with a traceback.
            report(
                "FAIL",
                "schema_drift",
                f"schema does not match the migration graph "
                f"({type(exc).__name__}); run `manage.py migrate`",
            )

        self._finish(issues, options)
