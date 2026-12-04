"""V10 history must never treat a raw close as an adjusted close."""

import json
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from portfolio.models import Portfolio
from trading.management.commands import seed_v10_history as seed
from trading.models import PriceData, Stock
from trading.services.engine_v10 import V10Engine
from trading.services.market_regime import ensure_benchmark_history
from trading.services.momentum_calculator import get_momentum_calculator
from trading.services.v10_history import (
    _upsert,
    history_diagnostics,
    history_is_stale,
)

UTC = dt_timezone.utc


class _YahooResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def _yahoo_payload(stamp):
    return {
        "chart": {
            "result": [
                {
                    "timestamp": [stamp],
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


class SeedFetcherAdjustedTests(TestCase):
    def test_fetch_includes_the_requested_end_session(self):
        from urllib.parse import parse_qs, urlparse

        stamp = int(datetime(2024, 1, 4, 14, 30, tzinfo=UTC).timestamp())
        captured = []

        def _open(request, timeout=30):
            captured.append(request.full_url)
            return _YahooResponse(_yahoo_payload(stamp))

        with patch("urllib.request.urlopen", side_effect=_open):
            seed.fetch("QQQ", date(2024, 1, 2), date(2024, 1, 4))

        query = parse_qs(urlparse(captured[0]).query)
        self.assertEqual(
            int(query["period2"][0]), seed.epoch(date(2024, 1, 5))
        )

    def test_fetch_emits_none_when_adjclose_is_absent(self):
        stamp = int(datetime(2026, 11, 25, 15, 0, tzinfo=UTC).timestamp())
        payload = _yahoo_payload(stamp)

        with patch("urllib.request.urlopen", return_value=_YahooResponse(payload)):
            bars = seed.fetch("QQQ", date(2026, 11, 20), date(2026, 11, 30))

        self.assertEqual(len(bars), 1)
        self.assertIsNone(bars[0][6])

    def test_0930_et_stamp_proves_a_regular_session_close(self):
        # 2026-12-07 09:30 EST = 14:30 UTC.
        stamp = int(datetime(2026, 12, 7, 14, 30, tzinfo=UTC).timestamp())
        with patch(
            "urllib.request.urlopen",
            return_value=_YahooResponse(_yahoo_payload(stamp)),
        ):
            bars = seed.fetch("QQQ", date(2026, 12, 7), date(2026, 12, 8))

        self.assertEqual(bars[0][7], PriceData.SESSION_RTH)
        self.assertEqual(bars[0][8], 16 * 60)

    def test_other_stamps_cannot_prove_a_regular_session_close(self):
        # 2026-12-07 14:00 ET = 19:00 UTC: not the 09:30 start, so a 24-hour or
        # late aggregate must be refused by the engine.
        stamp = int(datetime(2026, 12, 7, 19, 0, tzinfo=UTC).timestamp())
        with patch(
            "urllib.request.urlopen",
            return_value=_YahooResponse(_yahoo_payload(stamp)),
        ):
            bars = seed.fetch("QQQ", date(2026, 12, 7), date(2026, 12, 8))

        self.assertEqual(bars[0][7], PriceData.SESSION_UNKNOWN)
        self.assertIsNone(bars[0][8])

    def test_seed_writer_stores_null_without_raising(self):
        day = date(2026, 11, 25)
        with patch.object(
            seed,
            "fetch",
            return_value=[(day, 100.0, 101.0, 99.0, 100.0, 1000, None)],
        ):
            call_command("seed_v10_history", "--tickers", "QQQ")

        row = PriceData.objects.get(stock__ticker="QQQ", date=day)
        self.assertIsNone(row.adjusted_close)
        diag = history_diagnostics()
        self.assertEqual(diag["QQQ"]["missing_adjusted"], 1)
        self.assertTrue(history_is_stale())


class UpsertAdjustedTests(TestCase):
    def test_upsert_stores_null_adjusted_without_raising(self):
        day = date(2026, 11, 25)
        _upsert("QQQ", [(day, 100.0, 101.0, 99.0, 100.0, 1000, None)])

        row = PriceData.objects.get(stock__ticker="QQQ", date=day)
        self.assertIsNone(row.adjusted_close)
        self.assertEqual(history_diagnostics()["QQQ"]["missing_adjusted"], 1)


def _weekdays_ending(last, count):
    days, cursor = [], last
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


class EngineRefusesAdjustedGapsTests(TestCase):
    def _seed_basket(self):
        days = _weekdays_ending(date(2026, 11, 27), 260)
        for ticker, base, drift in (
            ("QQQ", 300.0, 0.0008),
            ("TQQQ", 50.0, 0.0024),
            ("QLD", 70.0, 0.0016),
        ):
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            objects = []
            for index, day in enumerate(days):
                price = base * ((1.0 + drift) ** index)
                objects.append(
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=Decimal(str(round(price, 4))),
                        high=Decimal(str(round(price * 1.01, 4))),
                        low=Decimal(str(round(price * 0.99, 4))),
                        close=Decimal(str(round(price, 4))),
                        adjusted_close=Decimal(str(round(price, 4))),
                        volume=1_000_000,
                    )
                )
            PriceData.objects.bulk_create(objects)
        bil, _ = Stock.objects.get_or_create(ticker="BIL")
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=bil,
                    date=day,
                    open_price=Decimal("100"),
                    high=Decimal("100"),
                    low=Decimal("100"),
                    close=Decimal("100"),
                    adjusted_close=Decimal("100"),
                    volume=1000,
                )
                for day in days
            ]
        )
        return days

    def test_plan_is_not_ready_when_an_adjusted_close_is_missing(self):
        days = self._seed_basket()
        # One split-unadjusted row in the middle of the QQQ series.
        PriceData.objects.filter(
            stock__ticker="QQQ", date=days[100]
        ).update(adjusted_close=None)

        with patch(
            "trading.services.engine_v10.expected_decision_session",
            return_value=days[-1],
        ):
            plan = V10Engine().plan()

        self.assertFalse(plan["ready"])
        self.assertIn("adjusted close missing", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_plan_is_not_ready_when_an_adjusted_close_is_non_positive(self):
        days = self._seed_basket()
        # #292: load_bars drops a zero/negative adjusted close exactly like a
        # NULL one, so the plan guard must refuse it too.
        PriceData.objects.filter(
            stock__ticker="QQQ", date=days[100]
        ).update(adjusted_close=Decimal("0"))

        with patch(
            "trading.services.engine_v10.expected_decision_session",
            return_value=days[-1],
        ):
            plan = V10Engine().plan()

        self.assertFalse(plan["ready"])
        self.assertIn("adjusted close missing or non-positive", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_plan_ignores_a_malformed_non_session_row(self):
        """#317: a weekend bar with a null adjusted close is not a session."""
        days = self._seed_basket()
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=date(2026, 11, 21),  # Saturday inside the 350-day window
            open_price=Decimal("0"),
            high=Decimal("0"),
            low=Decimal("0"),
            close=Decimal("0"),
            adjusted_close=None,
            volume=0,
        )
        portfolio = Portfolio.objects.create(
            name="Non-session Gap Portfolio",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
            total_value=Decimal("250000.00"),
        )

        with patch(
            "trading.services.engine_v10.expected_decision_session",
            return_value=days[-1],
        ):
            plan = V10Engine(portfolio=portfolio).plan()

        self.assertTrue(plan["ready"], plan["message"])


class BenchmarkRepairTests(TestCase):
    def test_raw_only_spy_does_not_block_the_v10_plan(self):
        days = _weekdays_ending(date(2026, 11, 27), 260)
        for ticker, base, drift in (
            ("QQQ", 300.0, 0.0008),
            ("TQQQ", 50.0, 0.0024),
            ("QLD", 70.0, 0.0016),
        ):
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            PriceData.objects.bulk_create(
                [
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=Decimal(str(round(base * ((1 + drift) ** i), 4))),
                        high=Decimal(str(round(base * ((1 + drift) ** i) * 1.01, 4))),
                        low=Decimal(str(round(base * ((1 + drift) ** i) * 0.99, 4))),
                        close=Decimal(str(round(base * ((1 + drift) ** i), 4))),
                        adjusted_close=Decimal(str(round(base * ((1 + drift) ** i), 4))),
                        volume=1_000_000,
                    )
                    for i, day in enumerate(days)
                ]
            )
        bil, _ = Stock.objects.get_or_create(ticker="BIL")
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=bil,
                    date=day,
                    open_price=Decimal("100"),
                    high=Decimal("100"),
                    low=Decimal("100"),
                    close=Decimal("100"),
                    adjusted_close=Decimal("100"),
                    volume=1000,
                )
                for day in days
            ]
        )
        spy, _ = Stock.objects.get_or_create(ticker="SPY")
        PriceData.objects.create(
            stock=spy,
            date=days[-1],
            open_price=Decimal("400"),
            high=Decimal("400"),
            low=Decimal("400"),
            close=Decimal("400"),
            adjusted_close=None,
            volume=1000,
        )

        portfolio = Portfolio.objects.create(
            name="SPY Gap Portfolio",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
            total_value=Decimal("250000.00"),
        )
        with patch(
            "trading.services.engine_v10.expected_decision_session",
            return_value=days[-1],
        ):
            plan = V10Engine(portfolio=portfolio).plan()

        self.assertTrue(plan["ready"], plan["message"])
        self.assertEqual(plan["as_of"], days[-1])

    def test_benchmark_seeder_repairs_a_null_adjusted_row(self):
        spy, _ = Stock.objects.get_or_create(ticker="SPY")
        today = date.today()
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=spy,
                    date=today - timedelta(days=i),
                    open_price=Decimal("400"),
                    high=Decimal("400"),
                    low=Decimal("400"),
                    close=Decimal("400"),
                    adjusted_close=(None if i == 0 else Decimal("400")),
                    volume=1000,
                )
                for i in range(250)
            ]
        )

        class _Calculator:
            def __init__(self):
                self.calls = 0

            def backfill_price_data(self, stock, days_back=420):
                self.calls += 1
                return 1

        calc = _Calculator()
        with patch(
            "trading.services.momentum_calculator.get_momentum_calculator",
            return_value=calc,
        ):
            ensure_benchmark_history(min_bars=200)

        self.assertEqual(calc.calls, 1)

    def test_backfill_updates_an_existing_raw_row(self):
        spy, _ = Stock.objects.get_or_create(ticker="SPY")
        day = date.today() - timedelta(days=1)
        PriceData.objects.create(
            stock=spy,
            date=day,
            open_price=Decimal("400"),
            high=Decimal("400"),
            low=Decimal("400"),
            close=Decimal("400"),
            adjusted_close=None,
            volume=1000,
        )
        calc = get_momentum_calculator()
        with patch.object(
            calc.massive_client,
            "fetch_stock_data",
            return_value=[
                {
                    "date": day,
                    "open": 400.0,
                    "high": 401.0,
                    "low": 399.0,
                    "close": 400.0,
                    "adjusted_close": 200.0,
                    "volume": 1000,
                }
            ],
        ):
            written = calc.backfill_price_data(spy, days_back=10)

        self.assertGreaterEqual(written, 1)
        row = PriceData.objects.get(stock=spy, date=day)
        self.assertEqual(row.adjusted_close, Decimal("200.0000"))
