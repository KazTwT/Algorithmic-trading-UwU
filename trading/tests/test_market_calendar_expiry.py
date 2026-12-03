"""The NYSE calendar is rule-based and does not expire after 2027."""

from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.test import SimpleTestCase

from trading.services.market_calendar import (
    expected_decision_session,
    get_market_close_minute,
    is_market_early_close,
    is_market_holiday,
    is_market_open,
    previous_trading_session,
)

EST = dt_timezone(timedelta(hours=-5))
EDT = dt_timezone(timedelta(hours=-4))


class MarketCalendarBeyondStaticTablesTests(SimpleTestCase):
    def test_2028_mlk_is_a_holiday(self):
        mlk = datetime(2028, 1, 17, 10, 0, tzinfo=EST)
        self.assertTrue(is_market_holiday(mlk.date()))
        self.assertFalse(is_market_open(mlk))
        self.assertEqual(previous_trading_session(date(2028, 1, 18)), date(2028, 1, 14))
        self.assertEqual(
            expected_decision_session(datetime(2028, 1, 18, 10, 0, tzinfo=EST)),
            date(2028, 1, 14),
        )

    def test_2028_christmas_and_saturday_new_year_keep_dec31_open(self):
        self.assertFalse(is_market_open(datetime(2028, 12, 25, 10, 0, tzinfo=EST)))
        # 2028-01-01 is a Saturday.  NYSE Rule 7.2 does NOT observe it on
        # Friday 2027-12-31, which remains a real trading session.
        self.assertFalse(is_market_holiday(date(2027, 12, 31)))
        self.assertTrue(is_market_open(datetime(2027, 12, 31, 10, 0, tzinfo=EST)))

    def test_saturday_new_year_never_observes_dec31(self):
        for year in (2010, 2021, 2027, 2032):
            with self.subTest(year=year):
                self.assertEqual(date(year, 12, 31).weekday(), 4)
                self.assertFalse(is_market_holiday(date(year, 12, 31)))
                self.assertTrue(
                    is_market_open(datetime(year, 12, 31, 10, 0, tzinfo=EST))
                )
        self.assertEqual(
            previous_trading_session(date(2022, 1, 3)),
            date(2021, 12, 31),
        )
        self.assertEqual(
            expected_decision_session(datetime(2022, 1, 3, 10, 0, tzinfo=EST)),
            date(2021, 12, 31),
        )

    def test_2028_early_closes_are_computed(self):
        self.assertEqual(get_market_close_minute(date(2028, 7, 3)), 13 * 60)
        self.assertTrue(is_market_early_close(date(2028, 7, 3)))
        # Thanksgiving 2028 is Nov 23; Black Friday is Nov 24.
        self.assertEqual(get_market_close_minute(date(2028, 11, 24)), 13 * 60)

    def test_known_2025_2027_entries_are_preserved(self):
        self.assertTrue(is_market_holiday(date(2026, 7, 3)))
        self.assertTrue(is_market_holiday(date(2027, 3, 26)))
        self.assertTrue(is_market_early_close(date(2026, 11, 27)))
        self.assertFalse(is_market_open(datetime(2026, 7, 3, 10, 0, tzinfo=EDT)))
