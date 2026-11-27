"""Remove legacy zero/negative-quantity trades from the ledger.

Older code paths could persist a ``BUY 0 shares`` row when a position size was
empty. Those rows have no economic effect but clutter every trade list, so this
command removes them. New orders are blocked at ``OrderRouter.route_order``.
"""

from django.core.management.base import BaseCommand

from portfolio.models import Trade


class Command(BaseCommand):
    help = "Delete trades whose quantity is zero or negative."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report how many rows would be deleted without deleting them.",
        )

    def handle(self, *args, **options):
        queryset = Trade.objects.filter(quantity__lte=0)
        count = queryset.count()
        if options.get("dry_run"):
            self.stdout.write(f"Found {count} zero/negative-quantity trades (dry run).")
            return

        if count:
            deleted, _ = queryset.delete()
            self.stdout.write(self.style.SUCCESS(f"Deleted {deleted} zero/negative-quantity trades."))
        else:
            self.stdout.write("No zero/negative-quantity trades found.")
