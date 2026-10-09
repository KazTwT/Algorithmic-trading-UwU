from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import datetime
from trading.services.massive_client import get_massive_client


class Command(BaseCommand):
    help = "Test pulling bulk momentum data from Massive API respecting rate limits"

    def add_arguments(self, parser):
        parser.add_argument(
            "--tickers",
            type=str,
            nargs="+",
            default=["AAPL", "NVDA", "MSFT"],
            help="Tickers to fetch",
        )
        parser.add_argument(
            "--date",
            type=str,
            help="Calculation date (YYYY-MM-DD)",
        )

    def handle(self, *args, **options):
        client = get_massive_client()
        calc_date = timezone.now().date()
        if options["date"]:
            calc_date = datetime.strptime(options["date"], "%Y-%m-%d").date()

        tickers = options["tickers"]
        self.stdout.write(f"Fetching momentum data for {tickers} on {calc_date}...")
        result = client.fetch_bulk_momentum_data(tickers, calc_date)

        for ticker, prices in result.items():
            p12 = prices.get("price_12m")
            p1 = prices.get("price_1m")
            p12_str = f"${p12:.2f}" if p12 else "N/A"
            p1_str = f"${p1:.2f}" if p1 else "N/A"
            self.stdout.write(f"  {ticker}: 12m={p12_str}, 1m={p1_str}")
        self.stdout.write(self.style.SUCCESS("Fetch complete!"))
