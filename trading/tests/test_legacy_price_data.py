"""Legacy daily ingestion must not store an unfinished same-day bar."""

import json
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from trading.tests.support import AuthenticatedTestCase as TestCase
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import PriceData, Stock
from trading.services import v10_history
from trading.services.engine_v10 import V10Engine
from trading.services.massive_client import MassiveAPIClient
from trading.services.v10_history import history_diagnostics, history_is_stale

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
                "trading.services.v10_history.get_eastern_time",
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
                "trading.services.v10_history.get_eastern_time",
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
                "trading.services.v10_history.get_eastern_time",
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
                "trading.services.v10_history.get_eastern_time",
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
                "trading.services.v10_history.get_eastern_time",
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


def _weekdays_ending(last, count):
    days, cursor = [], last
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _series(days, base, drift, wobble=0.0015):
    return [
        base * ((1.0 + drift) ** index) * (1.0 + (wobble if index % 2 else -wobble))
        for index in range(len(days))
    ]


class MissingAdjustedCloseReadinessTests(TestCase):
    LAST = date(2026, 11, 27)

    def _seed(self, ticker, days):
        stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=Decimal("100.0000"),
                    high=Decimal("101.0000"),
                    low=Decimal("99.0000"),
                    close=Decimal("100.0000"),
                    adjusted_close=Decimal("100.0000"),
                    volume=1000,
                )
                for day in days
            ]
        )

    def test_refresh_stores_none_and_forces_backfill(self):
        days = _weekdays_ending(self.LAST, 250)
        for ticker in v10_history.HISTORY_TICKERS:
            # QQQ is missing the expected session until the refresh below;
            # the other funds are complete so only QQQ can make us stale.
            self._seed(ticker, days[:-1] if ticker == "QQQ" else days)

        last = self.LAST

        class _Client:
            def fetch_stock_data(self, *args, **kwargs):
                return [
                    {
                        "date": last,
                        "open": 100.0,
                        "high": 101.0,
                        "low": 99.0,
                        "close": 100.0,
                        "volume": 1000,
                    }
                ]

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_Client(),
        ):
            response = self.client.post(
                reverse("trading:refresh_stock", args=["QQQ"])
            )
        self.assertEqual(response.status_code, 200)

        row = PriceData.objects.get(stock__ticker="QQQ", date=self.LAST)
        self.assertIsNone(row.adjusted_close)

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["missing_adjusted"], 1)
            self.assertEqual(diag["TQQQ"]["missing_adjusted"], 0)
            self.assertTrue(diag["QQQ"]["expected_present"])
            self.assertTrue(history_is_stale())


class EngineIgnoresStoredPartialBarTests(TestCase):
    def test_partial_session_bar_does_not_block_the_completed_session(self):
        days = _weekdays_ending(date(2026, 11, 27), 260)
        portfolio = Portfolio.objects.create(
            name="Partial Bar Portfolio",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )

        def write(ticker, prices):
            stock, _ = Stock.objects.get_or_create(
                ticker=ticker, defaults={"name": ticker}
            )
            PriceData.objects.bulk_create(
                [
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=round(price, 4),
                        high=round(price * 1.01, 4),
                        low=round(price * 0.99, 4),
                        close=round(price, 4),
                        adjusted_close=round(price, 4),
                        volume=1_000_000,
                    )
                    for day, price in zip(days, prices)
                ]
            )
            return stock

        write("QQQ", _series(days, 300.0, 0.0008))
        write("TQQQ", _series(days, 50.0, 0.0024))
        write("QLD", _series(days, 70.0, 0.0016))
        write("BIL", [100.0] * len(days))
        write("SPY", _series(days, 400.0, 0.0006))

        # The legacy refresher stored today's unfinished bar with a close and
        # an "adjusted" close equal to it.
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=date(2026, 11, 30),
            open_price=Decimal("500.0000"),
            high=Decimal("501.0000"),
            low=Decimal("499.0000"),
            close=Decimal("500.0000"),
            adjusted_close=Decimal("500.0000"),
            volume=1000,
        )

        with patch(
            "trading.services.engine_v10.expected_decision_session",
            return_value=days[-1],
        ):
            plan = V10Engine(portfolio=portfolio).plan()

        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["as_of"], days[-1])
