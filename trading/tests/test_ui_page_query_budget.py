"""UI-B13: page renders must not scale their query count with the data size.

The universe page ran one close-price query per ticker (627 round trips), the
accounts page ran two per book, and every page re-read the ``SystemSettings``
singleton (plus its version-check query) dozens of times.  These tests pin the
budget so a per-row query cannot creep back in.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, PerformanceMetric, Portfolio
from trading.models import PriceData, Stock, SystemSettings, _settings_memo
from trading.tests.support import AuthenticatedTestCase as TestCase


def _stock(ticker: str, *, bar: date | None = None) -> Stock:
    stock = Stock.objects.create(
        ticker=ticker, name=f"{ticker} Fund", sector="ETF", is_active=True
    )
    if bar is not None:
        PriceData.objects.create(
            stock=stock,
            date=bar,
            open_price=Decimal("100.00"),
            high=Decimal("101.00"),
            low=Decimal("99.00"),
            close=Decimal("100.50"),
            volume=1000,
        )
    return stock


def _book(name: str, *, snapshots: int = 0, metrics: int = 0) -> Portfolio:
    book = Portfolio.objects.create(
        name=name,
        initial_cash=Decimal("100000.00"),
        current_cash=Decimal("100000.00"),
        total_value=Decimal("100000.00"),
        is_active=True,
        owner=None,
    )
    now = timezone.now()
    for i in range(snapshots):
        EquitySnapshot.objects.create(
            portfolio=book,
            timestamp=now - timedelta(hours=i),
            total_equity=Decimal("100000.00") + i,
            cash_balance=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
        )
    for i in range(metrics):
        PerformanceMetric.objects.create(
            portfolio=book,
            date=timezone.now().date() - timedelta(days=i),
            total_value=Decimal("100000.00") + i,
            cash_value=Decimal("100000.00"),
            positions_value=Decimal("0.00"),
        )
    return book


def _count(queries, needle: str) -> int:
    return sum(1 for q in queries.captured_queries if needle in q["sql"])


class UniverseQueryBudgetTests(TestCase):
    def setUp(self):
        today = timezone.now().date()
        for i in range(5):
            _stock(f"T{i:03d}", bar=today)

    def test_query_count_does_not_grow_with_the_number_of_tickers(self):
        with CaptureQueriesContext(connection) as small:
            self.assertEqual(
                self.client.get(reverse("ui:universe")).status_code, 200
            )
        today = timezone.now().date()
        for i in range(5, 45):
            _stock(f"T{i:03d}", bar=today)
        with CaptureQueriesContext(connection) as large:
            self.assertEqual(
                self.client.get(reverse("ui:universe")).status_code, 200
            )
        # 40 more tickers used to mean 40 more close-price queries.
        self.assertLessEqual(
            len(large.captured_queries), len(small.captured_queries) + 2
        )
        self.assertLessEqual(
            _count(large, "trading_pricedata"),
            _count(small, "trading_pricedata") + 1,
        )

    def test_the_page_still_shows_every_ticker_with_its_close(self):
        today = timezone.now().date()
        for i in range(5, 45):
            _stock(f"T{i:03d}", bar=today)
        body = self.client.get(reverse("ui:universe")).content.decode("utf-8")
        self.assertIn("T000", body)
        self.assertIn("T044", body)
        self.assertIn("100.50", body)


class AccountsQueryBudgetTests(TestCase):
    def setUp(self):
        for i in range(12):
            _book(f"Book {i}", snapshots=3)

    def test_equity_series_is_fetched_in_bulk_not_per_book(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("ui:accounts"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(_count(queries, "equity_snapshots"), 1)
        self.assertLessEqual(len(queries.captured_queries), 25)

    def test_position_totals_are_aggregated_in_sql(self):
        with CaptureQueriesContext(connection) as queries:
            self.client.get(reverse("ui:accounts"))
        self.assertLessEqual(_count(queries, "portfolio_position"), 2)

    def test_a_book_without_snapshots_falls_back_to_performance_metrics(self):
        _book("Metrics Only", metrics=3)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("ui:accounts"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(_count(queries, "performance_metrics"), 1)


class V10ReplayCacheTests(TestCase):
    """The replay walks every stored session, so it is cached per data state."""

    def _fake_engine(self):
        calls = {"load_bars": 0}

        class FakeEngine:
            config = {"max_leverage": 3.0}

            def load_bars(self):
                calls["load_bars"] += 1
                return {"QQQ": [1]}

        class FakeFeed:
            def __init__(self, bars, config):
                self.regime_series = SimpleNamespace(dates=[date(2026, 1, 2)])

            def frame(self, day):
                return {}

        decision = SimpleNamespace(
            state="state", regime="CALM", qqq_vol20=0.1, notes=""
        )
        return calls, FakeEngine, FakeFeed, decision

    def test_second_call_reuses_the_cached_replay(self):
        from trading import ui_views

        calls, engine, feed, decision = self._fake_engine()
        with patch("trading.services.engine_v10.V10Engine", engine), patch(
            "trading.services.engine_v10.V10Feed", feed
        ), patch(
            "trading.services.strategy_v10.generate_v10_decision",
            return_value=decision,
        ):
            first = ui_views._v10_replay()
            second = ui_views._v10_replay()

        self.assertEqual(calls["load_bars"], 1)
        self.assertEqual(first, second)
        self.assertEqual(len(first[1]), 1)

    def test_a_new_bar_invalidates_the_cached_replay(self):
        from trading import ui_views

        calls, engine, feed, decision = self._fake_engine()
        with patch("trading.services.engine_v10.V10Engine", engine), patch(
            "trading.services.engine_v10.V10Feed", feed
        ), patch(
            "trading.services.strategy_v10.generate_v10_decision",
            return_value=decision,
        ):
            ui_views._v10_replay()
            _stock("QQQ", bar=timezone.now().date())
            ui_views._v10_replay()

        self.assertEqual(calls["load_bars"], 2)


class SettingsMemoTests(TestCase):
    def test_the_memo_is_disarmed_after_a_request(self):
        self.client.get(reverse("ui:settings"))
        self.assertFalse(getattr(_settings_memo, "active", False))
        self.assertIsNone(getattr(_settings_memo, "value", None))

    def test_a_page_reads_the_settings_singleton_once(self):
        SystemSettings.objects.update_or_create(pk=1, defaults={"strategy": "v10"})
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("ui:settings"))
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(_count(queries, "trading_systemsettings"), 2)

    def test_saving_settings_clears_the_memo(self):
        _settings_memo.active = True
        _settings_memo.value = None
        try:
            settings_obj = SystemSettings.get_settings()
            self.assertIsNotNone(_settings_memo.value)
            settings_obj.strategy = "v8"
            settings_obj.save()
            self.assertIsNone(_settings_memo.value)
        finally:
            _settings_memo.active = False
            _settings_memo.value = None
