"""#146: provider refreshes stamp provenance and the repair re-fetches it."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.urls import reverse

from trading.models import PriceData, Stock
from trading.services import v10_history
from trading.services.market_calendar import get_market_close_minute
from trading.tests.support import AuthenticatedTestCase as TestCase


def _weekdays_ending(end, count):
    days = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _seed_history(days, unverified_day=None):
    for ticker in v10_history.HISTORY_TICKERS:
        stock, _ = Stock.objects.get_or_create(ticker=ticker)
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
                    session_kind=(
                        PriceData.SESSION_UNKNOWN
                        if ticker == "QQQ" and day == unverified_day
                        else PriceData.SESSION_RTH
                    ),
                    close_minute_et=(
                        None
                        if ticker == "QQQ" and day == unverified_day
                        else get_market_close_minute(day)
                    ),
                )
                for day in days
            ]
        )


class UniverseRefreshProvenanceTests(TestCase):
    def test_refresh_stock_invalidates_the_universe_view_cache(self):
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        cache.set("universe_view_cached_stocks", ("stale", 0), 30)

        class _Client:
            def fetch_stock_data(self, *args, **kwargs):
                return [
                    {
                        "date": date(2026, 12, 10),
                        "open": 100.0,
                        "high": 101.0,
                        "low": 99.0,
                        "close": 100.0,
                        "volume": 1000,
                        "adjusted_close": 100.0,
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
        self.assertIsNone(cache.get("universe_view_cached_stocks"))

    def test_refresh_stock_repairs_existing_raw_only_and_corrected_bars(self):
        stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        existing_day = date(2026, 12, 10)
        new_day = date(2026, 12, 11)
        PriceData.objects.create(
            stock=stock,
            date=existing_day,
            open_price=Decimal("99.00"),
            high=Decimal("100.00"),
            low=Decimal("98.00"),
            close=Decimal("99.00"),
            adjusted_close=None,
            volume=500,
            session_kind=PriceData.SESSION_UNKNOWN,
        )

        class _Client:
            def fetch_stock_data(self, *args, **kwargs):
                return [
                    {
                        "date": existing_day,
                        "open": 100.0,
                        "high": 102.0,
                        "low": 99.0,
                        "close": 101.0,
                        "volume": 1000,
                        "adjusted_close": 101.0,
                    },
                    {
                        "date": new_day,
                        "open": 101.0,
                        "high": 103.0,
                        "low": 100.0,
                        "close": 102.0,
                        "volume": 1100,
                        "adjusted_close": 102.0,
                    },
                ]

        with patch(
            "trading.services.massive_client.get_massive_client",
            return_value=_Client(),
        ):
            response = self.client.post(
                reverse("trading:refresh_stock", args=["QQQ"])
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["bars_created"], 1)
        self.assertEqual(payload["bars_updated"], 1)

        repaired = PriceData.objects.get(stock=stock, date=existing_day)
        self.assertEqual(repaired.close, Decimal("101.0"))
        self.assertEqual(repaired.adjusted_close, Decimal("101.0"))
        self.assertEqual(repaired.session_kind, PriceData.SESSION_RTH)
        self.assertEqual(
            repaired.close_minute_et, get_market_close_minute(existing_day)
        )
        self.assertTrue(
            PriceData.objects.filter(stock=stock, date=new_day).exists()
        )

    def test_refresh_stock_stamps_provider_bars_as_rth(self):
        Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        day = date(2026, 12, 10)

        class _Client:
            def fetch_stock_data(self, *args, **kwargs):
                return [
                    {
                        "date": day,
                        "open": 300.0,
                        "high": 305.0,
                        "low": 299.0,
                        "close": 304.0,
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
        row = PriceData.objects.get(stock__ticker="QQQ", date=day)
        self.assertEqual(row.session_kind, PriceData.SESSION_RTH)
        self.assertEqual(row.close_minute_et, get_market_close_minute(day))


class UnverifiedWindowRepairTests(TestCase):
    def setUp(self):
        self.end = date(2026, 12, 18)
        self.days = _weekdays_ending(self.end, 260)
        self.gap_day = self.days[-5]
        _seed_history(self.days, unverified_day=self.gap_day)

    def test_unverified_window_row_makes_history_stale(self):
        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.end,
        ):
            diag = v10_history.history_diagnostics()

            self.assertEqual(diag["QQQ"]["unverified_recent"], 1)
            self.assertTrue(v10_history.history_is_stale(diag))

    def test_auto_repair_re_fetches_and_stamps_the_session(self):
        from datetime import datetime

        from trading.services.market_calendar import EASTERN_TZ

        def fetcher(ticker, start, end):
            return [
                (
                    self.gap_day,
                    100.0,
                    101.0,
                    99.0,
                    100.0,
                    1000,
                    100.0,
                    PriceData.SESSION_RTH,
                    get_market_close_minute(self.gap_day),
                )
            ]

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.end,
        ), patch.object(
            v10_history,
            "get_eastern_time",
            return_value=datetime(2026, 12, 18, 17, 0, tzinfo=EASTERN_TZ),
        ):
            result = v10_history.ensure_v10_history(
                fetcher=fetcher,
                start=self.days[0],
            )

            self.assertTrue(result["attempted"])
            self.assertIn("QQQ", result["missing"])
            row = PriceData.objects.get(
                stock__ticker="QQQ", date=self.gap_day
            )
            self.assertEqual(row.session_kind, PriceData.SESSION_RTH)
            self.assertEqual(
                v10_history.history_diagnostics()["QQQ"]["unverified_recent"],
                0,
            )
            self.assertFalse(v10_history.history_is_stale())
