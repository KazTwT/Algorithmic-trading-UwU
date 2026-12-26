"""The latest-close resolver must follow session date, not insert order."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase

from trading.models import PriceData, Stock
from trading.views import _upsert_price_history, get_latest_close_prices


def _fields(stock, day, close, **extra):
    fields = dict(
        stock=stock,
        date=day,
        open_price=Decimal(str(close)),
        high=Decimal(str(close)),
        low=Decimal(str(close)),
        close=Decimal(str(close)),
        adjusted_close=Decimal(str(close)),
        volume=1000,
    )
    fields.update(extra)
    return fields


class LatestCloseResolverTests(TestCase):
    def setUp(self):
        cache.clear()
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def tearDown(self):
        cache.clear()

    def test_out_of_order_backfill_does_not_win(self):
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 25), "100.00"))
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 27), "102.00"))
        # Gap backfill inserted last, so it owns the highest primary key.
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 26), "97.50"))
        cache.clear()

        prices = get_latest_close_prices([self.stock.id])

        self.assertEqual(prices[self.stock.id], Decimal("102.0000"))

    def test_new_price_history_invalidates_the_cached_close(self):
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 26), "100.00"))
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 27), "102.00"))
        cache.clear()
        self.assertEqual(
            get_latest_close_prices([self.stock.id])[self.stock.id],
            Decimal("102.0000"),
        )

        # A newer session written through the same PriceData table must not
        # leave the resolver serving the old close.
        _upsert_price_history(
            self.stock,
            [
                {
                    "date": date(2026, 11, 30),
                    "open": 103.0,
                    "high": 106.0,
                    "low": 102.0,
                    "close": 105.0,
                    "volume": 1000,
                    "adjusted_close": 105.0,
                }
            ],
        )

        self.assertEqual(
            get_latest_close_prices([self.stock.id])[self.stock.id],
            Decimal("105.0000"),
        )

    def test_latest_stored_close_is_bounded_and_correct(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from trading.views import _latest_stored_close

        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 20), "90.00"))
        PriceData.objects.create(**_fields(self.stock, date(2026, 11, 27), "102.00"))

        with CaptureQueriesContext(connection) as queries:
            value = _latest_stored_close(self.stock.id)

        self.assertEqual(value, Decimal("102.0000"))
        self.assertTrue(
            any("LIMIT 1" in query["sql"].upper() for query in queries.captured_queries)
        )

    def test_night_print_is_not_shown_as_the_daily_close(self):
        PriceData.objects.create(
            **_fields(
                self.stock,
                date(2026, 12, 7),
                "110.00",
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=16 * 60,
            )
        )
        # A newer night-session print cannot prove an RTH close; it must not
        # become the dashboard/quick-trade latest close.
        PriceData.objects.create(
            **_fields(
                self.stock,
                date(2026, 12, 8),
                "111.00",
                session_kind=PriceData.SESSION_OVERNIGHT,
                close_minute_et=20 * 60,
            )
        )
        cache.clear()

        prices = get_latest_close_prices([self.stock.id])

        self.assertEqual(prices[self.stock.id], Decimal("110.0000"))

    def test_newer_verified_rth_session_still_wins(self):
        PriceData.objects.create(
            **_fields(
                self.stock,
                date(2026, 12, 7),
                "110.00",
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=16 * 60,
            )
        )
        PriceData.objects.create(
            **_fields(
                self.stock,
                date(2026, 12, 8),
                "112.00",
                session_kind=PriceData.SESSION_RTH,
                close_minute_et=16 * 60,
            )
        )
        cache.clear()

        prices = get_latest_close_prices([self.stock.id])

        self.assertEqual(prices[self.stock.id], Decimal("112.0000"))
