"""The latest-close resolver must follow session date, not insert order."""

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase

from trading.models import PriceData, Stock
from trading.services.v10_history import _upsert
from trading.views import get_latest_close_prices


def _fields(stock, day, close):
    return dict(
        stock=stock,
        date=day,
        open_price=Decimal(str(close)),
        high=Decimal(str(close)),
        low=Decimal(str(close)),
        close=Decimal(str(close)),
        adjusted_close=Decimal(str(close)),
        volume=1000,
    )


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

        # The V10 history upsert writes a newer session through the same
        # PriceData table; the resolver must not keep serving the old close.
        _upsert(
            "QQQ",
            [(date(2026, 11, 30), 103.0, 104.0, 102.0, 105.0, 1000, 105.0)],
        )

        self.assertEqual(
            get_latest_close_prices([self.stock.id])[self.stock.id],
            Decimal("105.0000"),
        )
