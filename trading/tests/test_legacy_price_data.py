"""Legacy daily ingestion must not store an unfinished same-day bar."""

import json
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from trading.models import PriceData, Stock
from trading.services.massive_client import MassiveAPIClient

ET = dt_timezone(timedelta(hours=-5))


class _YahooResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class LegacyYahooFetchTests(TestCase):
    def test_today_partial_bar_is_dropped_and_adjusted_close_is_kept(self):
        friday = int(datetime(2026, 11, 27, 15, 0, tzinfo=dt_timezone.utc).timestamp())
        monday = int(datetime(2026, 11, 30, 15, 0, tzinfo=dt_timezone.utc).timestamp())
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [friday, monday],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0, 110.0],
                                    "high": [101.0, 111.0],
                                    "low": [99.0, 109.0],
                                    "close": [100.0, 110.0],
                                    "volume": [1000, 2000],
                                }
                            ],
                            "adjclose": [{"adjclose": [90.0, 99.0]}],
                        },
                    }
                ]
            }
        }
        client = MassiveAPIClient.__new__(MassiveAPIClient)

        with (
            patch("urllib.request.urlopen", return_value=_YahooResponse(payload)),
            patch(
                "trading.services.bar_provenance.get_eastern_time",
                return_value=datetime(2026, 11, 30, 10, 0, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual([bar["date"] for bar in bars], [date(2026, 11, 27)])
        self.assertEqual(bars[0]["close"], 100.0)
        self.assertEqual(bars[0]["adjusted_close"], 90.0)

    def _two_day_payload(self):
        friday = int(datetime(2026, 11, 27, 15, 0, tzinfo=dt_timezone.utc).timestamp())
        monday = int(datetime(2026, 11, 30, 15, 0, tzinfo=dt_timezone.utc).timestamp())
        return {
            "chart": {
                "result": [
                    {
                        "timestamp": [friday, monday],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0, 110.0],
                                    "high": [101.0, 111.0],
                                    "low": [99.0, 109.0],
                                    "close": [100.0, 110.0],
                                    "volume": [1000, 2000],
                                }
                            ],
                            "adjclose": [{"adjclose": [90.0, 99.0]}],
                        },
                    }
                ]
            }
        }

    def test_exact_close_keeps_the_session_bar(self):
        client = MassiveAPIClient.__new__(MassiveAPIClient)
        with (
            patch(
                "urllib.request.urlopen",
                return_value=_YahooResponse(self._two_day_payload()),
            ),
            patch(
                "trading.services.bar_provenance.get_eastern_time",
                return_value=datetime(2026, 11, 30, 16, 0, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual(
            [bar["date"] for bar in bars],
            [date(2026, 11, 27), date(2026, 11, 30)],
        )

    def test_minute_before_close_drops_the_session_bar(self):
        client = MassiveAPIClient.__new__(MassiveAPIClient)
        with (
            patch(
                "urllib.request.urlopen",
                return_value=_YahooResponse(self._two_day_payload()),
            ),
            patch(
                "trading.services.bar_provenance.get_eastern_time",
                return_value=datetime(2026, 11, 30, 15, 59, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual([bar["date"] for bar in bars], [date(2026, 11, 27)])

    def test_early_close_boundary_uses_thirteen_hundred_et(self):
        # Black Friday 2026-11-27 is a 13:00 ET early close.  Timestamp is
        # 15:00 UTC = 10:00 ET, before the early close.
        friday = int(
            datetime(2026, 11, 27, 15, 0, tzinfo=dt_timezone.utc).timestamp()
        )
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [friday],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0],
                                    "high": [101.0],
                                    "low": [99.0],
                                    "close": [100.0],
                                    "volume": [1000],
                                }
                            ],
                            "adjclose": [{"adjclose": [90.0]}],
                        },
                    }
                ]
            }
        }
        client = MassiveAPIClient.__new__(MassiveAPIClient)

        with (
            patch(
                "urllib.request.urlopen",
                return_value=_YahooResponse(payload),
            ),
            patch(
                "trading.services.bar_provenance.get_eastern_time",
                return_value=datetime(2026, 11, 27, 13, 0, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual([bar["date"] for bar in bars], [date(2026, 11, 27)])

    def test_one_minute_before_early_close_drops_the_bar(self):
        friday = int(
            datetime(2026, 11, 27, 15, 0, tzinfo=dt_timezone.utc).timestamp()
        )
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [friday],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0],
                                    "high": [101.0],
                                    "low": [99.0],
                                    "close": [100.0],
                                    "volume": [1000],
                                }
                            ],
                            "adjclose": [{"adjclose": [90.0]}],
                        },
                    }
                ]
            }
        }
        client = MassiveAPIClient.__new__(MassiveAPIClient)

        with (
            patch(
                "urllib.request.urlopen",
                return_value=_YahooResponse(payload),
            ),
            patch(
                "trading.services.bar_provenance.get_eastern_time",
                return_value=datetime(2026, 11, 27, 12, 59, tzinfo=ET),
            ),
        ):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual(bars, [])

    def test_missing_adjclose_stays_none_instead_of_copying_raw_close(self):
        friday = int(datetime(2026, 11, 27, 15, 0, tzinfo=dt_timezone.utc).timestamp())
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [friday],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0],
                                    "high": [101.0],
                                    "low": [99.0],
                                    "close": [100.0],
                                    "volume": [1000],
                                }
                            ]
                        },
                    }
                ]
            }
        }
        client = MassiveAPIClient.__new__(MassiveAPIClient)

        with patch("urllib.request.urlopen", return_value=_YahooResponse(payload)):
            bars = client._fetch_from_yahoo_finance(
                "QQQ", "2026-11-01", "2026-12-01"
            )

        self.assertEqual(len(bars), 1)
        self.assertIsNone(bars[0]["adjusted_close"])


class LegacyWriterAdjustedCloseTests(TestCase):
    def test_refresh_stores_provider_adjusted_close(self):
        Stock.objects.create(ticker="AAPL", name="Apple Inc.")

        class _Client:
            def fetch_stock_data(self, *args, **kwargs):
                return [
                    {
                        "date": date(2026, 11, 25),
                        "open": 100.0,
                        "high": 101.0,
                        "low": 99.0,
                        "close": 100.0,
                        "adjusted_close": 90.0,
                        "volume": 1000,
                    }
                ]

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_Client(),
        ):
            response = self.client.post(reverse("trading:refresh_stock", args=["AAPL"]))

        self.assertEqual(response.status_code, 200)
        row = PriceData.objects.get(stock__ticker="AAPL", date=date(2026, 11, 25))
        self.assertEqual(row.close, Decimal("100.0000"))
        self.assertEqual(row.adjusted_close, Decimal("90.0000"))


