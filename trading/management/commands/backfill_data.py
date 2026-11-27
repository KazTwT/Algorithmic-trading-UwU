from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from datetime import datetime, timedelta
from trading.services.momentum_calculator import get_momentum_calculator
from trading.models import Stock, PriceData
from decimal import Decimal
import time
import logging

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Backfill historical price data for stocks (with optional daemon mode)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--tickers',
            type=str,
            nargs='+',
            help='Specific stock tickers to backfill (optional)',
        )
        parser.add_argument(
            '--days',
            type=int,
            default=420,
            help='Number of days to backfill (default: 420)',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=20,
            help='Number of stocks per batch (default: 20)',
        )
        parser.add_argument(
            '--update-universe',
            action='store_true',
            help='Update the stock universe before backfilling',
        )
        parser.add_argument(
            '--daemon',
            action='store_true',
            help='Run continuously, refreshing stocks every interval',
        )
        parser.add_argument(
            '--interval',
            type=int,
            default=3600,
            help='Daemon refresh interval in seconds (default: 3600 = 1 hour)',
        )
        parser.add_argument(
            '--quick',
            action='store_true',
            help='Quick refresh: only fetch last 14 days for stocks with data',
        )

    def handle(self, *args, **options):
        momentum_calculator = get_momentum_calculator()
        daemon = options['daemon']
        quick = options['quick']

        if options['update_universe']:
            self.stdout.write('Updating stock universe...')
            stocks = momentum_calculator.update_stock_universe()
            self.stdout.write(
                self.style.SUCCESS(f'Updated stock universe with {len(stocks)} stocks')
            )

        if options['tickers']:
            stocks = Stock.objects.filter(ticker__in=options['tickers'], is_active=True)
            if not stocks:
                raise CommandError('No matching active stocks found')
        else:
            stocks = Stock.objects.filter(is_active=True)

        total_stocks = len(stocks)
        batch_size = options['batch_size']
        days_back = 14 if quick else options['days']

        if daemon:
            self.stdout.write(
                self.style.WARNING(
                    f'DAEMON MODE: refreshing {total_stocks} stocks every {options["interval"]}s'
                )
            )
            iteration = 0
            while True:
                iteration += 1
                self.stdout.write(f'\n=== Daemon iteration {iteration} ===')
                self._run_backfill(momentum_calculator, stocks, batch_size, days_back, quick)
                self.stdout.write(f'Sleeping {options["interval"]}s...')
                time.sleep(options['interval'])
        else:
            self._run_backfill(momentum_calculator, stocks, batch_size, days_back, quick)

    def _run_backfill(self, mc, stocks, batch_size, days_back, quick):
        total_stocks = len(stocks)
        total_new = 0
        processed = 0
        now = timezone.now().date()

        for i in range(0, total_stocks, batch_size):
            batch = stocks[i:i + batch_size]
            for stock in batch:
                try:
                    existing = stock.price_data.count()
                    if quick and existing >= 20:
                        self.stdout.write(f'  {stock.ticker}: already has {existing} bars, skipping quick refresh')
                        processed += 1
                        continue

                    new_records = mc.backfill_price_data(stock, days_back)
                    total_new += new_records
                    processed += 1

                    if new_records > 0:
                        self.stdout.write(f'  {stock.ticker}: +{new_records} records (now {existing + new_records} total)')
                    else:
                        self.stdout.write(f'  {stock.ticker}: no new records needed ({existing} total)')
                except (ValueError, TypeError) as e:
                    self.stdout.write(self.style.ERROR(f'  {stock.ticker}: ERROR {e}'))

            self.stdout.write(f'  Batch: {min(i + batch_size, total_stocks)}/{total_stocks}')

        self.stdout.write(
            self.style.SUCCESS(
                f'\nBackfill complete: {total_new} new records across {processed} stocks'
            )
        )

        # Stats
        start_date = now - timedelta(days=days_back)
        stocks_with = PriceData.objects.filter(date__gte=start_date).values('stock').distinct().count()
        self.stdout.write(f'Stocks with data in range: {stocks_with}/{total_stocks}')
