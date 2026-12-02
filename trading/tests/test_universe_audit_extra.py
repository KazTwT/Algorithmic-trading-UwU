"""#239: universe audit covers raw-only bars, dot/dash duplicates and bundling."""

from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from trading.models import PriceData, Stock
from trading.services.massive_client import SP500_UNIVERSE


def _bar(stock, close="100.00"):
    PriceData.objects.create(
        stock=stock,
        date=date(2026, 12, 1),
        open_price=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        adjusted_close=Decimal(close),
        volume=1000,
    )


class UniverseAuditExtraTests(TestCase):
    def test_reports_empty_raw_only_and_dot_dash_duplicates(self):
        empty = Stock.objects.create(ticker="EMPTY", name="No History")
        raw = Stock.objects.create(ticker="RAW", name="Raw Only")
        PriceData.objects.create(
            stock=raw,
            date=date(2026, 12, 1),
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.00"),
            adjusted_close=None,
            volume=1000,
        )
        # Valid, adjusted bars keep the duplicate pair out of empty_history and
        # raw_only_history, so their only finding is the dot/dash collision.
        _bar(Stock.objects.create(ticker="BRK.B", name="Berkshire B"))
        _bar(Stock.objects.create(ticker="BRK-B", name="Berkshire B dash"))

        out = StringIO()
        call_command("universe_audit", stdout=out)
        text = out.getvalue()

        self.assertIn(f"[WARN] empty_history: 1: {empty.ticker}", text)
        self.assertIn(f"[WARN] raw_only_history: 1: {raw.ticker}", text)
        self.assertIn(
            "[WARN] dot_dash_duplicates: BRK.B: BRK-B, BRK.B", text
        )

    def test_bundled_symbols_reports_complete_and_missing_coverage(self):
        bundled = sorted(SP500_UNIVERSE)
        self.assertGreaterEqual(len(bundled), 100)
        Stock.objects.bulk_create(
            [Stock(ticker=ticker, name=ticker) for ticker in bundled]
        )

        out = StringIO()
        call_command("universe_audit", stdout=out)
        self.assertIn("[OK  ] bundled_symbols: complete", out.getvalue())

        Stock.objects.filter(ticker=bundled[0]).delete()
        out = StringIO()
        call_command("universe_audit", stdout=out)
        self.assertIn("[WARN] bundled_symbols: 1 not tracked", out.getvalue())

    def test_duplicate_section_reports_none_on_a_clean_universe(self):
        # Guard the "none" detail: a healthy universe must say so explicitly
        # rather than silently dropping the section (a regression that made the
        # audit look clean only because it stopped reporting).
        for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
            _bar(Stock.objects.create(ticker=ticker, name=ticker))

        out = StringIO()
        call_command("universe_audit", stdout=out)

        self.assertIn("[OK  ] dot_dash_duplicates: none", out.getvalue())

    def test_bundled_symbols_check_engages_at_the_maturity_threshold(self):
        # Below 100 tracked rows the bundled-coverage check stays silent...
        Stock.objects.bulk_create(
            [Stock(ticker=f"T{index:03d}", name="synthetic") for index in range(99)]
        )
        out = StringIO()
        call_command("universe_audit", stdout=out)
        self.assertNotIn("bundled_symbols", out.getvalue())

        # ...and crossing 100 rows enables it, warning about missing bundled
        # S&P symbols instead of reporting a false "complete".
        Stock.objects.create(ticker="T099", name="synthetic")
        out = StringIO()
        call_command("universe_audit", stdout=out)
        self.assertIn("[WARN] bundled_symbols:", out.getvalue())

    def test_clean_universe_exits_without_findings(self):
        for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
            stock = Stock.objects.create(ticker=ticker, name=ticker)
            PriceData.objects.create(
                stock=stock,
                date=date(2026, 12, 1),
                open_price=Decimal("100.00"),
                high=Decimal("101.00"),
                low=Decimal("99.00"),
                close=Decimal("100.00"),
                adjusted_close=Decimal("100.00"),
                volume=1000,
            )

        out = StringIO()
        call_command("universe_audit", stdout=out)
        text = out.getvalue()

        self.assertIn("Universe audit complete", text)
        # The bundled-coverage check only applies to a mature universe.
        self.assertNotIn("bundled_symbols", text)
