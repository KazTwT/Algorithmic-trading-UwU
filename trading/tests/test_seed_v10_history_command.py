from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from trading.management.commands import seed_v10_history as cmd
from trading.models import PriceData, Stock


class SeedV10HistoryCommandTests(TestCase):
    def _bars(self, ticker):
        # 5 synthetic *session* bars (skip the weekend)
        days = [
            date(2024, 1, 2),
            date(2024, 1, 3),
            date(2024, 1, 4),
            date(2024, 1, 5),
            date(2024, 1, 8),
        ]
        return [
            (d, 100.0 + i, 101.0 + i, 99.0 + i, 100.5 + i, 1000, 100.0 + i)
            for i, d in enumerate(days)
        ]

    @patch.object(cmd, "fetch")
    def test_command_upserts_and_is_idempotent(self, mock_fetch):
        mock_fetch.side_effect = lambda ticker, start, end: self._bars(ticker)

        call_command("seed_v10_history", "--tickers", "QQQ", "BIL", "--gap-check")
        self.assertEqual(Stock.objects.filter(ticker__in=["QQQ", "BIL"]).count(), 2)
        self.assertEqual(PriceData.objects.filter(stock__ticker="QQQ").count(), 5)
        self.assertEqual(PriceData.objects.filter(stock__ticker="BIL").count(), 5)

        # idempotent re-run updates in place, no duplicate rows
        call_command("seed_v10_history", "--tickers", "QQQ", "BIL")
        self.assertEqual(PriceData.objects.filter(stock__ticker="QQQ").count(), 5)
        self.assertEqual(PriceData.objects.filter(stock__ticker="BIL").count(), 5)
        # adjusted close persisted
        row = PriceData.objects.filter(stock__ticker="QQQ").first()
        self.assertIsNotNone(row.adjusted_close)

    @patch.object(cmd, "fetch")
    def test_gap_check_skips_a_ticker_with_no_rows(self, mock_fetch):
        # A delisted or rate-limited ticker must not crash the whole gap check
        # by handing ``None`` to the date comparison.
        mock_fetch.side_effect = lambda ticker, start, end: (
            self._bars(ticker) if ticker == "QQQ" else []
        )
        out = StringIO()
        call_command(
            "seed_v10_history",
            "--tickers",
            "QQQ",
            "BIL",
            "--gap-check",
            stdout=out,
        )
        text = out.getvalue()
        self.assertIn("BIL: NO BARS RETURNED", text)
        self.assertIn("BIL: no rows; gap check skipped", text)
        self.assertIn("QQQ: rows=5", text)
