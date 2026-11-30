from datetime import date, datetime, timezone as dt_timezone

from django.test import SimpleTestCase

from trading.services.market_calendar import (
    get_market_session_info,
    get_session_window,
    is_market_open,
)


class MarketSessionWindowTests(SimpleTestCase):
    def test_regular_open_hours(self):
        # Monday 2026-06-01: 14:00 UTC = 10:00 ET (EDT).
        self.assertTrue(is_market_open(datetime(2026, 6, 1, 14, 0, tzinfo=dt_timezone.utc)))
        # 13:00 UTC = 09:00 ET, before the 09:30 open.
        self.assertFalse(is_market_open(datetime(2026, 6, 1, 13, 0, tzinfo=dt_timezone.utc)))

    def test_extended_session_includes_pre_and_after_hours(self):
        pre = datetime(2026, 6, 1, 11, 0, tzinfo=dt_timezone.utc)  # 07:00 ET
        after = datetime(2026, 6, 1, 23, 0, tzinfo=dt_timezone.utc)  # 19:00 ET
        self.assertFalse(is_market_open(pre, session="regular"))
        self.assertTrue(is_market_open(pre, session="extended"))
        self.assertFalse(is_market_open(after, session="regular"))
        self.assertTrue(is_market_open(after, session="extended"))

    def test_twenty_three_hour_session_boundaries(self):
        # Monday 04:00 UTC = Monday 00:00 ET; open in the 23-hour test mode.
        self.assertTrue(
            is_market_open(
                datetime(2026, 6, 1, 4, 0, tzinfo=dt_timezone.utc),
                session="twenty_three_hour",
            )
        )
        # Tuesday 02:59 UTC = Monday 22:59 ET; still open.
        self.assertTrue(
            is_market_open(
                datetime(2026, 6, 2, 2, 59, tzinfo=dt_timezone.utc),
                session="twenty_three_hour",
            )
        )
        # Tuesday 03:00 UTC = Monday 23:00 ET; the maintenance hour starts.
        self.assertFalse(
            is_market_open(
                datetime(2026, 6, 2, 3, 0, tzinfo=dt_timezone.utc),
                session="twenty_three_hour",
            )
        )

    def test_holidays_and_weekends_stay_closed_in_every_session(self):
        holiday = datetime(2026, 7, 3, 14, 0, tzinfo=dt_timezone.utc)  # observed July 4
        weekend = datetime(2026, 6, 6, 14, 0, tzinfo=dt_timezone.utc)
        for session in ("regular", "extended", "twenty_three_hour"):
            self.assertFalse(is_market_open(holiday, session=session))
            self.assertFalse(is_market_open(weekend, session=session))

    def test_session_info_reports_window_and_progress(self):
        regular = get_market_session_info(
            datetime(2026, 6, 1, 14, 0, tzinfo=dt_timezone.utc)
        )
        self.assertEqual(regular["session"], "regular")
        self.assertEqual(regular["total_session_minutes"], 390)
        self.assertTrue(regular["is_open"])

        extended = get_market_session_info(
            datetime(2026, 6, 1, 23, 0, tzinfo=dt_timezone.utc),
            session="extended",
        )
        self.assertEqual(extended["session"], "extended")
        self.assertEqual(extended["total_session_minutes"], 960)
        self.assertTrue(extended["is_open"])

        continuous = get_market_session_info(
            datetime(2026, 6, 1, 14, 0, tzinfo=dt_timezone.utc),
            session="twenty_three_hour",
        )
        self.assertEqual(continuous["session"], "twenty_three_hour")
        self.assertEqual(continuous["total_session_minutes"], 1380)

    def test_get_session_window_regular_early_close(self):
        # 2026-11-27 is an official 13:00 early close.
        self.assertEqual(get_session_window("regular", date(2026, 11, 27)), (570, 780))
        self.assertEqual(get_session_window("extended", date(2026, 11, 27)), (240, 1200))
        self.assertEqual(get_session_window("twenty_three_hour", date(2026, 11, 27)), (0, 1380))
