"""#147: universe adds are capped, validated, and never armed without bars."""

from datetime import date
import threading
from unittest.mock import patch

from django.urls import reverse

from trading.models import PriceData, Stock
from trading.tests.support import AuthenticatedTestCase as TestCase


class _RowsClient:
    def __init__(self, rows_by_ticker=None):
        self.rows_by_ticker = rows_by_ticker or {}
        self.calls = []
        self._lock = threading.Lock()

    def fetch_stock_data(self, ticker, *args, **kwargs):
        with self._lock:
            self.calls.append(ticker)
        return self.rows_by_ticker.get(ticker, [])


def _row(day=date(2026, 11, 25)):
    return {
        "date": day,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.0,
        "volume": 1000,
    }


class UniverseAddValidationTests(TestCase):
    def _post(self, tickers, rows_by_ticker=None, client=None):
        client = client or _RowsClient(rows_by_ticker)
        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=client,
        ):
            return self.client.post(
                reverse("trading:add_custom_stock"),
                {"tickers": tickers},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )

    def test_add_rejects_more_than_the_per_request_cap(self):
        tickers = [f"T{index:03d}" for index in range(51)]

        response = self._post(",".join(tickers))

        self.assertEqual(response.status_code, 400)
        self.assertIn("Too many tickers", response.json()["error"])
        self.assertFalse(Stock.objects.filter(ticker__in=tickers).exists())

    def test_repair_all_is_capped_and_reports_the_remainder(self):
        for index in range(60):
            Stock.objects.create(
                ticker=f"R{index:03d}",
                name=f"Repair {index}",
            )
        client = _RowsClient()

        response = self._post("", client=client)

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(set(client.calls)), 50)
        self.assertEqual(len(client.calls), 50)
        self.assertEqual(payload["remaining"], 10)
        self.assertIn("10 more under-populated", payload["message"])

    def test_invalid_symbols_are_reported_not_created(self):
        response = self._post(
            "AAPL, $$$$",
            rows_by_ticker={"AAPL": [_row()]},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertIn("AAPL", payload["added"])
        self.assertEqual(payload["failed"][0]["ticker"], "$$$$"[:10])
        self.assertFalse(Stock.objects.filter(ticker="$$$$").exists())
        self.assertTrue(Stock.objects.filter(ticker="AAPL").exists())

    def test_ticker_without_price_history_is_not_created(self):
        response = self._post("ZZZZ", rows_by_ticker={})

        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["added"], [])
        self.assertEqual(payload["failed"][0]["ticker"], "ZZZZ")
        self.assertIn("no price history", payload["failed"][0]["error"])
        self.assertFalse(Stock.objects.filter(ticker="ZZZZ").exists())
        self.assertFalse(PriceData.objects.filter(stock__ticker="ZZZZ").exists())
