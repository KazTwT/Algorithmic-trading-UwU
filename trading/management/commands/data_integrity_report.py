"""Read-only data-integrity report for V10.1.

Examples::

    python manage.py data_integrity_report
    python manage.py data_integrity_report --json
    python manage.py data_integrity_report --portfolio "Paper" --broker snaptrade
    python manage.py data_integrity_report --broker alpaca --since 2026-12-01

The command only reads the local ledger and (optionally) the broker's order
feed.  It never creates, updates or deletes a Trade, TradeFill or cash balance.
Run it against a copied ``db.sqlite3`` when auditing a production snapshot.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        "Report suspect V10 price histories and unreconciled broker fills "
        "(read-only; no orders and no ledger writes)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--tickers",
            type=str,
            default="QQQ,TQQQ,QLD,BIL",
            help="Comma-separated tickers to inspect (default: V10.1 basket).",
        )
        parser.add_argument(
            "--date",
            type=str,
            default="",
            help="Expected completed session (YYYY-MM-DD); defaults to the V10 clock.",
        )
        parser.add_argument(
            "--portfolio",
            type=str,
            default="",
            help="Portfolio name for fill reconciliation.",
        )
        parser.add_argument(
            "--broker",
            type=str,
            default="",
            choices=["", "alpaca", "snaptrade"],
            help="Fetch broker fills for reconciliation (read-only).",
        )
        parser.add_argument(
            "--since",
            type=str,
            default="",
            help="Earliest fill/trade date (YYYY-MM-DD).",
        )
        parser.add_argument(
            "--broker-cash",
            type=str,
            default="",
            help="Broker cash balance to compare with the local ledger.",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=7,
            help="SnapTrade order history window in days (default: 7).",
        )
        parser.add_argument(
            "--json", action="store_true", help="Print machine-readable JSON."
        )

    def handle(self, *args, **options):
        from portfolio.models import Portfolio
        from trading.services.data_integrity import (
            audit_price_histories,
            fetch_alpaca_fills,
            fetch_snaptrade_fills,
            reconcile_fills,
            report_to_json,
            suspect_tickers,
        )

        tickers = [
            ticker.strip().upper()
            for ticker in str(options["tickers"] or "").split(",")
            if ticker.strip()
        ]
        expected = None
        if options["date"]:
            try:
                expected = date.fromisoformat(options["date"])
            except ValueError as exc:
                raise CommandError(f"invalid --date: {exc}") from exc
        since = None
        if options["since"]:
            try:
                since = date.fromisoformat(options["since"])
            except ValueError as exc:
                raise CommandError(f"invalid --since: {exc}") from exc

        histories = audit_price_histories(tickers, expected=expected)

        portfolio = None
        if options["portfolio"]:
            portfolio = Portfolio.objects.filter(
                name__iexact=options["portfolio"]
            ).first()
            if portfolio is None:
                raise CommandError(f"portfolio not found: {options['portfolio']}")
        if options["broker"] and portfolio is None:
            raise CommandError("--broker requires --portfolio")

        fills_report = None
        if options["broker"]:
            broker = options["broker"]
            if broker == "alpaca":
                broker_fills = fetch_alpaca_fills(since=since)
            else:
                broker_fills = fetch_snaptrade_fills(
                    portfolio, days=int(options["days"] or 7)
                )
            broker_cash = None
            if options["broker_cash"]:
                try:
                    broker_cash = Decimal(options["broker_cash"])
                except Exception as exc:
                    raise CommandError(f"invalid --broker-cash: {exc}") from exc
            fills_report = reconcile_fills(
                portfolio,
                broker_fills,
                broker=broker,
                broker_cash=broker_cash,
                since=since,
                check_local_only=True,
            )

        report = {
            "generated_at": datetime.utcnow().isoformat() + "Z",
            "histories": histories,
            "suspect_histories": suspect_tickers(histories),
        }
        if fills_report is not None:
            report["fills"] = fills_report

        if options["json"]:
            self.stdout.write(report_to_json(report))
            return

        self.stdout.write("Data integrity report (read-only)")
        self.stdout.write(
            f"Suspect histories: {', '.join(report['suspect_histories']) or 'none'}"
        )
        for ticker, row in histories.items():
            if row["suspect"]:
                self.stdout.write(f"  {ticker}: SUSPECT")
                for reason in row["suspect_reasons"]:
                    self.stdout.write(f"    - {reason}")
            else:
                events = [
                    f"{item['day']} {item['code']}"
                    for item in row.get("corporate_actions", [])
                ]
                suffix = f" (corporate actions: {', '.join(events)})" if events else ""
                self.stdout.write(f"  {ticker}: ok{suffix}")

        if fills_report is not None:
            self.stdout.write("")
            self.stdout.write(
                f"Fills ({fills_report['broker']}): "
                f"{fills_report['broker_fills']} broker fill(s), "
                f"{fills_report['local_trades']} local trade(s), "
                f"{fills_report['error_count']} error(s), "
                f"{fills_report['warning_count']} warning(s)"
            )
            cash = fills_report["cash"]
            if cash.get("drift") is not None:
                self.stdout.write(
                    f"  cash local={cash.get('local')} broker={cash.get('broker')} "
                    f"drift={cash.get('drift')}"
                )
            if not fills_report["findings"]:
                self.stdout.write("  no unreconciled fills")
            for finding in fills_report["findings"]:
                self.stdout.write(
                    f"  [{finding['severity']}] {finding['code']}: "
                    f"{finding['message']}"
                )
