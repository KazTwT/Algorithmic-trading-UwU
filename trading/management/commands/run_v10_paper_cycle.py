"""Safe V10.1 paper-cycle dry-run.

Computes the current V10.1 target allocation for the resolved portfolio,
compares it to the live book, and prints the regime, target weights,
legacy sell-to-zero positions and share deltas.  Never submits orders.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand

from trading.models import SystemSettings
from trading.services.autotrader import resolve_target_portfolio
from trading.services.engine_v10 import V10Engine
from trading.services.alpaca_client import ALPACA_PAPER_BASE_URL


class Command(BaseCommand):
    help = "Run a V10.1 paper trading cycle in dry-run mode (no orders submitted)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=True,
            help="Compute targets and deltas without submitting orders (default).",
        )
        parser.add_argument(
            "--portfolio",
            type=str,
            default=None,
            help="Portfolio name to target (default: resolved portfolio).",
        )

    def handle(self, *args, **options):
        from portfolio.models import Portfolio

        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(name=options["portfolio"], is_active=True).first()
            if portfolio is None:
                self.stderr.write(self.style.ERROR(f"Portfolio not found: {options['portfolio']}"))
                return
        else:
            settings_obj = SystemSettings.get_settings()
            portfolio = resolve_target_portfolio(settings_obj)

        if portfolio is None:
            self.stderr.write(self.style.ERROR("No active portfolio available."))
            return

        self.stdout.write(self.style.SUCCESS(f"Portfolio: {portfolio.name} (id={portfolio.id})"))
        self.stdout.write(f"Execution mode: {SystemSettings.get_settings().execution_mode}")
        self.stdout.write(f"Alpaca paper base URL (reference only): {ALPACA_PAPER_BASE_URL}")
        self.stdout.write("Live endpoint is never contacted by this dry-run command.")

        engine = V10Engine(portfolio=portfolio, settings=SystemSettings.get_settings())
        plan = engine.plan()

        self.stdout.write(f"ready: {plan['ready']}")
        self.stdout.write(f"regime: {plan['regime']}")
        self.stdout.write(f"as_of: {plan['as_of']}  sessions: {engine.sessions_available}")
        self.stdout.write(f"equity: {plan['equity']}")
        self.stdout.write(f"holdings: {plan['holdings']}")
        self.stdout.write(f"message: {plan['message']}")
        self.stdout.write(
            f"qqq_close: {plan.get('qqq_close')}  "
            f"sma50: {plan.get('qqq_sma50')}  "
            f"sma200: {plan.get('qqq_sma200')}  "
            f"vol20: {plan.get('qqq_vol20')}"
        )
        self.stdout.write(
            f"ladder: {plan.get('ladder_name')} (rung {plan.get('ladder')})  "
            f"distance_to_sma200: {plan.get('distance_to_sma200_pct')}%  "
            f"reentry_buffer: {plan.get('reentry_buffer_pct')}%  "
            f"dual_sma: enabled={plan.get('dual_sma_enabled')} "
            f"fast>slow={plan.get('fast_above_slow')}"
        )
        self.stdout.write("targets:")
        for t in plan.get("targets", []):
            self.stdout.write(f"  {t['ticker']}: weight={t['weight']} qty={t['quantity']} price={t['price']}")

        # Current positions
        current = {pos.stock.ticker: pos.quantity for pos in portfolio.positions.exclude(quantity=0)}
        self.stdout.write("current positions:")
        for ticker, qty in sorted(current.items()):
            self.stdout.write(f"  {ticker}: {qty}")

        # Deltas and legacy sell-to-zero
        wanted_tickers = {t["ticker"] for t in plan.get("targets", [])}
        allocations = {stock.ticker: qty for stock, qty in plan.get("allocations", {}).items()}
        self.stdout.write("share deltas (target - current):")
        all_tickers = sorted(set(current) | set(allocations) | set(wanted_tickers))
        for ticker in all_tickers:
            target_qty = allocations.get(ticker, 0)
            current_qty = current.get(ticker, 0)
            delta = target_qty - current_qty
            if delta != 0:
                self.stdout.write(f"  {ticker}: {current_qty} -> {target_qty} (delta {delta})")

        legacy = [t for t in current if t not in wanted_tickers]
        self.stdout.write(f"sell-to-zero legacy positions: {legacy}")

        self.stdout.write(self.style.SUCCESS("DRY RUN: no orders submitted."))
