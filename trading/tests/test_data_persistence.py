"""Regression tests for the price/data persistence layer.

These pin the data-quality rules the V10.1 host and the momentum engine rely
on: a local cache that stops before the requested end date is not "current",
a price is never returned for a session outside its tolerance window, a V10
ETF row without a split/dividend-adjusted close is incomplete, and a provider
that repeats a session date must not duplicate or abort an upsert.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.management.commands import seed_v10_history as seed_cmd
from trading.models import PriceData, Stock
from trading.services.market_calendar import is_trading_day
from trading.services.massive_client import (
    LOCAL_HISTORY_STALE_DAYS,
    MassiveAPIClient,
)
from trading.services.v10_history import ensure_v10_history, history_diagnostics


def _weekdays(count, end=date(2024, 1, 5)):
    """``count`` weekday sessions ending on ``end`` (inclusive), ascending."""

    days = []
    cursor = end
    while len(days) < count:
        if is_trading_day(cursor):
            days.append(cursor)
        cursor = cursor - timedelta(days=1)
    return sorted(days)


def _remote_bar(day, close=100.0):
    return {
        "date": day,
        "open": close,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": 1_000_000,
    }


def _price_rows(stock, days, adjusted=True, adjusted_value=None):
    rows = []
    for index, day in enumerate(days):
        close = 100.0 + index * 0.1
        rows.append(
            PriceData(
                stock=stock,
                date=day,
                open_price=Decimal(str(round(close, 4))),
                high=Decimal(str(round(close * 1.01, 4))),
                low=Decimal(str(round(close * 0.99, 4))),
                close=Decimal(str(round(close, 4))),
                volume=1_000_000,
                adjusted_close=(
                    Decimal(str(adjusted_value))
                    if adjusted_value is not None
                    else (Decimal(str(round(close, 4))) if adjusted else None)
                ),
            )
        )
    return rows


class MassiveLocalFreshnessTests(TestCase):
    """A stale local cache must not masquerade as a complete fetch."""

    def setUp(self):
        cache.delete("system_settings_singleton")
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")
        self.days = _weekdays(70, end=date(2024, 1, 5))
        PriceData.objects.bulk_create(_price_rows(self.stock, self.days))
        self.client = MassiveAPIClient(api_key="test-key")

    @patch.object(MassiveAPIClient, "_fetch_from_yahoo_finance")
    def test_stale_local_bars_do_not_short_circuit_the_fetch(self, fetch):
        remote = [_remote_bar(day) for day in _weekdays(10, end=date(2024, 2, 29))]
        fetch.return_value = remote

        rows = self.client.fetch_stock_data(
            "QQQ", "2023-10-01", "2024-02-29", force_network=True
        )

        fetch.assert_called_once()
        self.assertEqual(len(rows), len(remote))
        self.assertEqual(rows[-1]["date"], remote[-1]["date"])

    @patch.object(MassiveAPIClient, "_fetch_from_yahoo_finance")
    def test_fresh_local_bars_still_avoid_the_network(self, fetch):
        # The newest local bar is Friday 2024-01-05; Monday 2024-01-08 is only a
        # weekend away, so the cache is current enough to use as-is.
        rows = self.client.fetch_stock_data(
            "QQQ", self.days[0].isoformat(), "2024-01-08"
        )

        fetch.assert_not_called()
        self.assertEqual(len(rows), len(self.days))


class LocalCacheCompletenessTests(TestCase):
    """#318: a fresh tail is not enough to answer an older/adjusted request."""

    def setUp(self):
        cache.delete("system_settings_singleton")
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")
        # 70 weekday sessions ending 2024-01-05 (~100 calendar days).
        self.days = _weekdays(70, end=date(2024, 1, 5))
        PriceData.objects.bulk_create(_price_rows(self.stock, self.days))
        self.client = MassiveAPIClient(api_key="test-key")

    @override_settings(TESTING=False)
    @patch.object(MassiveAPIClient, "_fetch_from_yahoo_finance")
    def test_local_cache_missing_requested_start_falls_through_to_provider(self, fetch):
        remote = [
            _remote_bar(day)
            for day in _weekdays(260, end=date(2024, 1, 5))
        ]
        fetch.return_value = remote

        # The local tail is recent, but it does not reach two years back.
        rows = self.client.fetch_stock_data("QQQ", "2022-11-01", "2024-01-05")

        fetch.assert_called_once()
        self.assertEqual(len(rows), len(remote))
        self.assertEqual(rows[0]["date"], remote[0]["date"])

    @override_settings(TESTING=False)
    @patch.object(MassiveAPIClient, "_fetch_from_yahoo_finance")
    def test_backfill_repairs_null_adjusted_when_local_cache_is_fresh(self, fetch):
        from trading.services.momentum_calculator import MomentumCalculator

        days = _weekdays(250, end=date.today())
        self.stock.price_data.all().delete()
        PriceData.objects.bulk_create(_price_rows(self.stock, days))
        raw_day = days[100]
        PriceData.objects.filter(stock=self.stock, date=raw_day).update(
            adjusted_close=None
        )
        fetch.return_value = [
            {
                "date": day,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.0,
                "adjusted_close": 100.0,
                "volume": 1000,
            }
            for day in days
        ]

        written = MomentumCalculator().backfill_price_data(
            self.stock, days_back=365
        )

        fetch.assert_called_once()
        self.assertGreaterEqual(written, len(days))
        repaired = PriceData.objects.get(stock=self.stock, date=raw_day)
        self.assertIsNotNone(repaired.adjusted_close)

    @override_settings(TESTING=False)
    @patch.object(MassiveAPIClient, "_fetch_from_yahoo_finance")
    def test_short_start_gap_containing_a_session_falls_through(self, fetch):
        # The local cache starts only a few calendar days after the requested
        # start, well inside LOCAL_HISTORY_STALE_DAYS.  One of those skipped
        # days is still an NYSE session, so the cache cannot answer the range.
        oldest = self.days[0]
        requested_start = oldest - timedelta(days=3)
        gap = (oldest - requested_start).days
        self.assertGreater(gap, 0)
        self.assertLessEqual(gap, LOCAL_HISTORY_STALE_DAYS)
        self.assertTrue(
            any(
                is_trading_day(requested_start + timedelta(days=offset))
                for offset in range(gap)
            )
        )
        remote = [_remote_bar(day) for day in _weekdays(260, end=date(2024, 1, 5))]
        fetch.return_value = remote

        rows = self.client.fetch_stock_data(
            "QQQ", requested_start.isoformat(), "2024-01-05"
        )

        fetch.assert_called_once()
        self.assertEqual(len(rows), len(remote))
        self.assertEqual(rows[0]["date"], remote[0]["date"])


class PriceOnDateAlignmentTests(TestCase):
    """``get_price_on_date`` must not return an unrelated session's close."""

    def setUp(self):
        cache.delete("system_settings_singleton")
        self.stock = Stock.objects.create(ticker="QQQ", name="QQQ")
        PriceData.objects.create(
            stock=self.stock,
            date=date(2024, 6, 3),
            open_price=Decimal("500"),
            high=Decimal("500"),
            low=Decimal("500"),
            close=Decimal("500"),
            volume=1000,
        )
        self.client = MassiveAPIClient(api_key="test-key")

    def test_a_bar_far_outside_the_tolerance_window_is_not_used(self):
        price = self.client.get_price_on_date("QQQ", date(2024, 1, 2), tolerance_days=7)
        self.assertIsNone(price)

    def test_a_bar_inside_the_tolerance_window_is_still_used(self):
        self.stock.price_data.create(
            stock=self.stock,
            date=date(2024, 1, 3),
            open_price=Decimal("480"),
            high=Decimal("480"),
            low=Decimal("480"),
            close=Decimal("480"),
            volume=1000,
        )
        price = self.client.get_price_on_date("QQQ", date(2024, 1, 2), tolerance_days=7)
        self.assertEqual(price, 480.0)


class V10HistoryAdjustedTests(TestCase):
    """A V10 ETF row with no adjusted close is not usable history."""

    def setUp(self):
        self.days = _weekdays(200)
        for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
            stock = Stock.objects.create(ticker=ticker, name=ticker, sector="ETF")
            # QQQ is written raw-only: exactly the state a partial/legacy sync
            # leaves behind. The other funds are complete.
            PriceData.objects.bulk_create(
                _price_rows(stock, self.days, adjusted=(ticker != "QQQ"))
            )

    def test_missing_adjusted_close_triggers_a_backfill(self):
        calls = []

        def fetcher(ticker, start, end):
            calls.append(ticker)
            return [
                (day, 100.0, 101.0, 99.0, 100.0, 1000, 100.0) for day in self.days
            ]

        # Pin the completed session to the fixture end so only QQQ's missing
        # adjusted close (not the fixture's age) selects a backfill.
        with patch(
            "trading.services.v10_history.expected_decision_session",
            return_value=self.days[-1],
        ):
            result = ensure_v10_history(
                min_rows=200, end=self.days[-1], fetcher=fetcher
            )

        self.assertEqual(calls, ["QQQ"])
        self.assertEqual(result["missing"], ["QQQ"])
        self.assertNotEqual(result["fetched"]["QQQ"], -1)
        self.assertEqual(history_diagnostics()["QQQ"]["missing_adjusted"], 0)


class DuplicateSessionBarTests(TestCase):
    """A provider repeating a session date must not abort or duplicate an upsert."""

    def test_seed_command_collapses_repeated_dates(self):
        day = date(2024, 1, 2)
        bars = [
            (day, 100.0, 101.0, 99.0, 100.5, 1000, 100.0),
            (day, 101.0, 102.0, 100.0, 101.5, 1100, 101.0),
        ]
        with patch.object(seed_cmd, "fetch", return_value=bars):
            call_command("seed_v10_history", "--tickers", "QQQ")

        rows = PriceData.objects.filter(stock__ticker="QQQ")
        self.assertEqual(rows.count(), 1)
        # The latest copy of a repeated session wins.
        self.assertEqual(rows.first().close, Decimal("101.5000"))

    def test_history_backfill_collapses_repeated_dates(self):
        day = date(2024, 1, 2)
        bars = [
            (day, 100.0, 101.0, 99.0, 100.5, 1000, 100.0),
            (day, 101.0, 102.0, 100.0, 101.5, 1100, 101.0),
        ]

        result = ensure_v10_history(
            min_rows=1,
            end=day,
            fetcher=lambda ticker, start, end: list(bars),
        )

        self.assertNotIn(-1, result["fetched"].values())
        for ticker in ("QQQ", "TQQQ", "QLD", "BIL"):
            self.assertEqual(
                PriceData.objects.filter(stock__ticker=ticker).count(), 1
            )


class PolygonAggregateDateTimezoneTests(TestCase):
    """#296: Polygon dates must not depend on the host timezone."""

    def _client_with(self, timestamp_ms):
        from types import SimpleNamespace

        client = MassiveAPIClient(api_key="test-key")
        agg = SimpleNamespace(
            timestamp=timestamp_ms,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1000,
            vwap=100.2,
            transactions=10,
        )
        client.client = SimpleNamespace(list_aggs=lambda *args, **kwargs: [agg])
        return client

    def _run_with_eastern_local_time(self, callable_):
        import os
        import time

        old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        if hasattr(time, "tzset"):
            time.tzset()
        try:
            return callable_()
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            if hasattr(time, "tzset"):
                time.tzset()

    def test_daily_aggregate_at_utc_midnight_keeps_the_utc_date(self):
        from datetime import datetime, timezone as dt_timezone

        timestamp_ms = int(
            datetime(2024, 1, 3, tzinfo=dt_timezone.utc).timestamp() * 1000
        )
        client = self._client_with(timestamp_ms)

        with patch.object(
            MassiveAPIClient, "_fetch_from_yahoo_finance", return_value=[]
        ):
            bars = self._run_with_eastern_local_time(
                lambda: client.fetch_stock_data(
                    "QQQ",
                    "2024-01-01",
                    "2024-01-05",
                    force_network=True,
                    use_cache=False,
                )
            )

        self.assertEqual([bar["date"] for bar in bars], [date(2024, 1, 3)])

    def test_daily_aggregate_near_eastern_midnight_keeps_the_utc_date(self):
        # 2024-01-03 04:30 UTC is still 2024-01-02 23:30 in New York.  A
        # host-local conversion (the #296 defect) would persist the bar under
        # 2024-01-02 and shift the whole V10 ETF history by a session.
        from datetime import datetime, timezone as dt_timezone

        timestamp_ms = int(
            datetime(2024, 1, 3, 4, 30, tzinfo=dt_timezone.utc).timestamp()
            * 1000
        )
        client = self._client_with(timestamp_ms)

        with patch.object(
            MassiveAPIClient, "_fetch_from_yahoo_finance", return_value=[]
        ):
            bars = self._run_with_eastern_local_time(
                lambda: client.fetch_stock_data(
                    "QQQ",
                    "2024-01-01",
                    "2024-01-05",
                    force_network=True,
                    use_cache=False,
                )
            )

        self.assertEqual([bar["date"] for bar in bars], [date(2024, 1, 3)])

    def test_intraday_aggregate_near_midnight_uses_explicit_zone(self):
        from datetime import datetime, timezone as dt_timezone

        timestamp_ms = int(
            datetime(2024, 1, 3, 2, 30, tzinfo=dt_timezone.utc).timestamp()
            * 1000
        )
        client = self._client_with(timestamp_ms)

        bars = self._run_with_eastern_local_time(
            lambda: client.fetch_stock_data(
                "QQQ",
                "2024-01-03",
                "2024-01-03",
                multiplier=30,
                timespan="minute",
                force_network=True,
                use_cache=False,
            )
        )

        self.assertEqual([bar["date"] for bar in bars], [date(2024, 1, 3)])

    def test_intraday_polygon_result_is_not_replaced_by_the_daily_fallback(self):
        from datetime import datetime, timezone as dt_timezone

        timestamp_ms = int(
            datetime(2024, 1, 3, 15, 0, tzinfo=dt_timezone.utc).timestamp()
            * 1000
        )
        client = self._client_with(timestamp_ms)
        fallback = [
            {
                "date": date(2024, 1, 2),
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "volume": 1,
            }
        ]

        with patch.object(
            MassiveAPIClient,
            "_fetch_from_yahoo_finance",
            return_value=fallback,
        ) as fallback_mock:
            bars = client.fetch_stock_data(
                "QQQ",
                "2024-01-03",
                "2024-01-03",
                multiplier=30,
                timespan="minute",
                force_network=True,
                use_cache=False,
            )

        fallback_mock.assert_not_called()
        self.assertEqual([bar["date"] for bar in bars], [date(2024, 1, 3)])
