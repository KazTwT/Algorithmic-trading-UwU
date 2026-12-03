"""V10.1 must never replay a 23/5 aggregate as a daily close.

The engine is allowed to use a post-launch bar only when the row explicitly
proves it is an RTH close (``session_kind='rth'`` and the matching 16:00/13:00
close minute).  The synthetic fixture stitches pre-launch legacy rows to a
single post-launch session so both branches of that rule are exercised.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import PriceData, Stock, SystemSettings
from trading.services.engine_v10 import V10Engine
from trading.services.overnight_policy import OVERNIGHT_ERA_START


def _weekdays_ending(end, count):
    days = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _series(days, base, drift):
    return [
        base * ((1.0 + drift) ** index) * (0.9985 if index % 2 else 1.0015)
        for index in range(len(days))
    ]


class RthWindowGateTests(TestCase):
    """#138: an unverified bar inside the SMA200 window must fail closed."""

    def setUp(self):
        self.expected = date(2026, 12, 21)
        self.days = _weekdays_ending(self.expected, 260)
        self.gap_day = self.days[-6]
        self.assertGreaterEqual(self.gap_day, OVERNIGHT_ERA_START)
        self.portfolio = Portfolio.objects.create(
            name="RTH Window Gate",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )
        self._basket()

    def _write(self, ticker, prices):
        stock, _ = Stock.objects.get_or_create(ticker=ticker)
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
                for day, price in zip(self.days, prices)
            ]
        )
        return stock

    def _basket(self):
        self._write("QQQ", _series(self.days, 300.0, 0.0008))
        self._write("TQQQ", _series(self.days, 50.0, 0.0024))
        self._write("QLD", _series(self.days, 70.0, 0.0016))
        self._write("BIL", [100.0] * len(self.days))

    def _engine(self):
        return V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.expected,
        )

    def _prove(self, days):
        PriceData.objects.filter(date__in=days).update(
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=16 * 60,
        )

    def test_unproven_bar_inside_the_indicator_window_fails_closed(self):
        era_days = [d for d in self.days if d >= OVERNIGHT_ERA_START]
        self._prove([d for d in era_days if d != self.gap_day])

        plan = self._engine().plan()

        self.assertFalse(plan["ready"])
        self.assertEqual(plan["allocations"], {})
        self.assertEqual(plan.get("bar_provenance"), "unverified")
        self.assertIn("inside the indicator window", plan["message"])
        self.assertIn(self.gap_day.isoformat(), plan["message"])

    def test_fully_proven_window_still_replays(self):
        era_days = [d for d in self.days if d >= OVERNIGHT_ERA_START]
        self._prove(era_days)

        plan = self._engine().plan()

        self.assertTrue(plan["ready"], plan.get("message"))
        self.assertEqual(plan["as_of"], self.expected)


class RthEngineGateTests(TestCase):
    def setUp(self):
        self.expected = date(2026, 12, 7)
        self.days = _weekdays_ending(self.expected, 260)
        self.assertGreaterEqual(self.expected, OVERNIGHT_ERA_START)
        self.portfolio = Portfolio.objects.create(
            name="RTH Gate",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
        )

    def _write(self, ticker, prices):
        stock, _ = Stock.objects.get_or_create(ticker=ticker)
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
                for day, price in zip(self.days, prices)
            ]
        )
        return stock

    def _basket(self):
        return {
            "QQQ": self._write("QQQ", _series(self.days, 300.0, 0.0008)),
            "TQQQ": self._write("TQQQ", _series(self.days, 50.0, 0.0024)),
            "QLD": self._write("QLD", _series(self.days, 70.0, 0.0016)),
            "BIL": self._write("BIL", [100.0] * len(self.days)),
            "SPY": self._write("SPY", _series(self.days, 400.0, 0.0006)),
        }

    def _engine(self):
        return V10Engine(
            portfolio=self.portfolio,
            settings=SystemSettings(),
            decision_date=self.expected,
        )

    def _prove_expected_session(self):
        PriceData.objects.filter(date=self.expected).update(
            session_kind=PriceData.SESSION_RTH,
            close_minute_et=16 * 60,
        )

    def test_unproven_post_launch_bar_fails_closed(self):
        self._basket()
        plan = self._engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])
        self.assertIn("fail closed", plan["message"])
        self.assertEqual(plan["allocations"], {})
        self.assertEqual(plan.get("bar_provenance"), "unverified")

    def test_proven_post_launch_bar_can_be_replayed(self):
        self._basket()
        self._prove_expected_session()
        plan = self._engine().plan()
        self.assertTrue(plan["ready"], plan.get("message"))
        self.assertEqual(plan["as_of"], self.expected)
        self.assertEqual(plan.get("bar_provenance"), "rth")
        self.assertTrue(plan["targets"])

    def test_night_session_bar_is_not_a_daily_close(self):
        self._basket()
        PriceData.objects.filter(date=self.expected).update(
            session_kind=PriceData.SESSION_OVERNIGHT,
            close_minute_et=16 * 60,
        )
        plan = self._engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])

    def test_partial_bar_is_not_a_daily_close(self):
        self._basket()
        PriceData.objects.filter(date=self.expected).update(
            session_kind=PriceData.SESSION_PARTIAL,
            close_minute_et=None,
        )
        plan = self._engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("unverified daily close", plan["message"])

    def test_quote_sizing_ignores_an_unproven_post_launch_row(self):
        self._basket()
        quotes = self._engine().latest_quotes()
        # The unproven 2026-12-07 row is skipped; the last usable raw close is
        # the previous completed RTH session.
        self.assertEqual(quotes["QQQ"][0], date(2026, 12, 4))
