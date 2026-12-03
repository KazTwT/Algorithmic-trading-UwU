"""#192: the universe audit is read-only and reports the risky row shapes."""

from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from trading.models import PriceData, Stock
from trading.services.engine_v10 import ASSET_TICKERS


def _bar(stock, day=date(2026, 11, 25), close="100.0"):
    PriceData.objects.create(
        stock=stock,
        date=day,
        open_price=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        volume=1000,
        adjusted_close=Decimal(close),
        session_kind=PriceData.SESSION_RTH,
        close_minute_et=16 * 60,
    )


class UniverseAuditCommandTests(TestCase):
    def _clean_v10_universe(self):
        for ticker in ASSET_TICKERS:
            stock = Stock.objects.create(ticker=ticker, name=ticker, is_active=True)
            _bar(stock)

    def test_clean_v10_universe_passes(self):
        self._clean_v10_universe()
        out = StringIO()

        call_command("universe_audit", stdout=out)

        text = out.getvalue()
        self.assertIn("[OK  ] v10_basket", text)
        self.assertIn("Universe audit complete (read-only).", text)

    def test_audit_reports_every_risky_row_shape(self):
        self._clean_v10_universe()
        empty = Stock.objects.create(ticker="EMPTY", name="Empty history")
        inactive = Stock.objects.create(ticker="OLD", name="Retired", is_active=False)
        _bar(inactive)
        malformed = Stock.objects.create(ticker="BAD$", name="Bad symbol")
        _bar(malformed)
        self.assertFalse(empty.price_data.exists())

        out = StringIO()
        with self.assertRaises(CommandError):
            call_command(
                "universe_audit",
                "--fail-on-issues",
                "--max-stocks",
                "2",
                stdout=out,
            )

        text = out.getvalue()
        self.assertIn("[WARN] universe_size", text)
        self.assertIn("[WARN] empty_history", text)
        self.assertIn("EMPTY", text)
        self.assertIn("[WARN] symbol_format", text)
        self.assertIn("BAD$", text)
        self.assertIn("[WARN] retired_or_inactive", text)
        self.assertIn("OLD", text)

    def test_missing_v10_basket_fails_the_audit(self):
        Stock.objects.create(ticker=ASSET_TICKERS[0], name="only one")
        out = StringIO()

        with self.assertRaises(CommandError):
            call_command("universe_audit", "--fail-on-issues", stdout=out)

        self.assertIn("[FAIL] v10_basket", out.getvalue())

    def test_audit_never_mutates_a_row(self):
        self._clean_v10_universe()
        Stock.objects.create(ticker="EMPTY", name="Empty history")
        inactive = Stock.objects.create(ticker="OLD", name="Retired", is_active=False)
        _bar(inactive)

        before = list(
            Stock.objects.order_by("id").values_list(
                "id", "ticker", "name", "is_active"
            )
        )
        price_count = PriceData.objects.count()

        call_command("universe_audit", stdout=StringIO())

        self.assertEqual(
            list(
                Stock.objects.order_by("id").values_list(
                    "id", "ticker", "name", "is_active"
                )
            ),
            before,
        )
        self.assertEqual(PriceData.objects.count(), price_count)
