"""#186: the NYSE rules are exercised across 2021-2035, not one sample year."""

from datetime import date, datetime, timedelta
from unittest.mock import patch

from django.test import SimpleTestCase

from trading.services.market_calendar import (
    EASTERN_TZ,
    get_market_close_minute,
    get_session_window,
    is_market_early_close,
    is_market_holiday,
    is_market_open,
    is_trading_day,
    next_trading_session,
    previous_trading_session,
)

YEARS = range(2021, 2036)

# Independently tabulated Good Friday dates (Easter Sunday - 2 days).
GOOD_FRIDAY = {
    2021: date(2021, 4, 2),
    2022: date(2022, 4, 15),
    2023: date(2023, 4, 7),
    2024: date(2024, 3, 29),
    2025: date(2025, 4, 18),
    2026: date(2026, 4, 3),
    2027: date(2027, 3, 26),
    2028: date(2028, 4, 14),
    2029: date(2029, 3, 30),
    2030: date(2030, 4, 19),
    2031: date(2031, 4, 11),
    2032: date(2032, 3, 26),
    2033: date(2033, 4, 15),
    2034: date(2034, 4, 7),
    2035: date(2035, 3, 23),
}


def nth_weekday(year, month, weekday, n):
    first = date(year, month, 1)
    return first + timedelta(days=((weekday - first.weekday()) % 7) + 7 * (n - 1))


def last_weekday(year, month, weekday):
    last = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def observed(year, month, day):
    d = date(year, month, day)
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def observed_new_year(year):
    # NYSE Rule 7.2: a Saturday New Year is not observed on Friday Dec 31.
    d = date(year, 1, 1)
    if d.weekday() == 5:
        return d
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def expected_holidays(year):
    days = set()
    for check_year in (year, year + 1):
        new_year = observed_new_year(check_year)
        if new_year.year == year:
            days.add(new_year)
    days.update(
        {
            nth_weekday(year, 1, 0, 3),           # MLK
            nth_weekday(year, 2, 0, 3),           # Washington's Birthday
            GOOD_FRIDAY[year],                    # Good Friday
            last_weekday(year, 5, 0),             # Memorial Day
            observed(year, 7, 4),                 # Independence Day
            nth_weekday(year, 9, 0, 1),           # Labor Day
            nth_weekday(year, 11, 3, 4),          # Thanksgiving
            observed(year, 12, 25),               # Christmas
        }
    )
    if year >= 2022:
        days.add(observed(year, 6, 19))           # Juneteenth
    return days


def expected_early_closes(year):
    holidays = expected_holidays(year)
    days = set()
    for candidate in (date(year, 7, 3), date(year, 12, 24)):
        if candidate.weekday() < 5 and candidate not in holidays:
            days.add(candidate)
    days.add(nth_weekday(year, 11, 3, 4) + timedelta(days=1))
    return days


class MultiYearCalendarTests(SimpleTestCase):
    def test_every_holiday_2021_to_2035_is_closed(self):
        for year in YEARS:
            for day in sorted(expected_holidays(year)):
                with self.subTest(year=year, day=day):
                    self.assertTrue(is_market_holiday(day))
                    self.assertFalse(is_trading_day(day))
                    self.assertFalse(
                        is_market_open(
                            datetime(
                                day.year, day.month, day.day, 10, 0,
                                tzinfo=EASTERN_TZ,
                            )
                        )
                    )

    def test_every_early_close_2021_to_2035_is_a_short_session(self):
        for year in YEARS:
            for day in sorted(expected_early_closes(year)):
                with self.subTest(year=year, day=day):
                    self.assertTrue(is_market_early_close(day))
                    self.assertEqual(
                        get_session_window("regular", day), (570, 780)
                    )
                    self.assertEqual(get_market_close_minute(day), 780)
                    self.assertFalse(
                        is_market_open(
                            datetime(
                                day.year, day.month, day.day, 14, 0,
                                tzinfo=EASTERN_TZ,
                            )
                        )
                    )

    def test_an_ordinary_session_2021_to_2035_is_full_length(self):
        for year in YEARS:
            day = nth_weekday(year, 3, 1, 2)  # second Tuesday of March
            with self.subTest(year=year, day=day):
                self.assertFalse(is_market_holiday(day))
                self.assertFalse(is_market_early_close(day))
                self.assertTrue(is_trading_day(day))
                self.assertEqual(get_session_window("regular", day), (570, 960))
                self.assertTrue(
                    is_market_open(
                        datetime(
                            day.year, day.month, day.day, 10, 0,
                            tzinfo=EASTERN_TZ,
                        )
                    )
                )

    def test_black_friday_rolls_to_the_next_monday(self):
        for year in YEARS:
            thanksgiving = nth_weekday(year, 11, 3, 4)
            black_friday = thanksgiving + timedelta(days=1)
            with self.subTest(year=year):
                self.assertEqual(
                    next_trading_session(black_friday), black_friday + timedelta(days=3)
                )
                self.assertEqual(
                    previous_trading_session(black_friday + timedelta(days=3)),
                    black_friday,
                )

    def test_default_window_uses_the_eastern_date(self):
        # 2026-11-27 is a 13:00 early close.  A server-local date.today() would
        # almost never be that day, so the default must come from ET.
        frozen = datetime(2026, 11, 27, 8, 0, tzinfo=EASTERN_TZ)
        with patch(
            "trading.services.market_calendar.get_eastern_time",
            return_value=frozen,
        ):
            self.assertEqual(get_session_window("regular"), (570, 780))
            self.assertEqual(get_session_window(), (570, 780))
