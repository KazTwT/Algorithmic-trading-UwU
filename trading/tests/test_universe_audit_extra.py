"""#239: universe audit covers raw-only bars and dot/dash duplicate symbols."""

from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from trading.models import PriceData, Stock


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
        Stock.objects.create(ticker="BRK.B", name="Berkshire B")
        Stock.objects.create(ticker="BRK-B", name="Berkshire B dash")

        out = StringIO()
        call_command("universe_audit", stdout=out)
        text = out.getvalue()

        self.assertIn("empty_history", text)
        self.assertIn(empty.ticker, text)
        self.assertIn("raw_only_history", text)
        self.assertIn(raw.ticker, text)
        self.assertIn("dot_dash_duplicates", text)
        self.assertIn("BRK.B", text)
        self.assertIn("BRK-B", text)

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

        self.assertIn("Universe audit complete", out.getvalue())
