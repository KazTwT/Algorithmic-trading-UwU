"""Data-readiness invariants for the V10.1 live host.

The strategy acts on the previous *completed* NYSE session.  These tests pin
the two failure modes that produced silent skips and stale trades:

* a same-day partial Yahoo bar must never be stored as a close;
* a missing previous session must make the feed stale, not "ready enough".
"""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from django.test import TestCase

from trading.models import PriceData
from trading.services import v10_history
from trading.services.v10_history import (
    completed_sessions_only,
    ensure_v10_history,
    history_is_stale,
)

ET = timezone(timedelta(hours=-5))


def _bar(day, close=100.0):
    return (day, close, close + 1, close - 1, close, 1000, close)


class CompletedSessionTests(TestCase):
    def test_same_day_bar_is_dropped_before_the_close(self):
        before_close = datetime(2026, 11, 30, 10, 0, tzinfo=ET)  # Monday 10:00
        bars = [_bar(date(2026, 11, 27)), _bar(date(2026, 11, 30))]
        kept = completed_sessions_only(bars, now=before_close)
        self.assertEqual([bar[0] for bar in kept], [date(2026, 11, 27)])

    def test_same_day_bar_is_kept_after_the_close(self):
        after_close = datetime(2026, 11, 30, 16, 5, tzinfo=ET)
        bars = [_bar(date(2026, 11, 27)), _bar(date(2026, 11, 30))]
        kept = completed_sessions_only(bars, now=after_close)
        self.assertEqual(
            [bar[0] for bar in kept], [date(2026, 11, 27), date(2026, 11, 30)]
        )

    def test_early_close_session_is_final_at_one_pm(self):
        # 2026-11-27 is a 13:00 ET early close.
        at_1305 = datetime(2026, 11, 27, 13, 5, tzinfo=ET)
        kept = completed_sessions_only([_bar(date(2026, 11, 27))], now=at_1305)
        self.assertEqual(len(kept), 1)


class HistoryStalenessTests(TestCase):
    def _diag(self, last):
        return {
            ticker: {
                "rows": 250,
                "first": "2025-01-02",
                "last": last,
                "missing_adjusted": 0,
            }
            for ticker in v10_history.HISTORY_TICKERS
        }

    def test_previous_session_is_required(self):
        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=date(2026, 11, 27),
        ):
            self.assertFalse(history_is_stale(self._diag("2026-11-27")))
            self.assertTrue(history_is_stale(self._diag("2026-11-26")))

    def test_missing_adjusted_close_is_stale(self):
        diag = self._diag("2026-11-27")
        diag["QQQ"]["missing_adjusted"] = 1
        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=date(2026, 11, 27),
        ):
            self.assertTrue(history_is_stale(diag))

    def test_null_close_row_is_stale(self):
        diag = self._diag("2026-11-27")
        diag["TQQQ"]["missing_close"] = 1
        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=date(2026, 11, 27),
        ):
            self.assertTrue(history_is_stale(diag))


class BackfillFreshnessTests(TestCase):
    def test_backfill_stores_yesterday_but_not_todays_partial_bar(self):
        now = datetime(2026, 11, 30, 9, 45, tzinfo=ET)  # Monday pre-open
        fetched = [_bar(date(2026, 11, 27)), _bar(date(2026, 11, 30))]

        with (
            patch.object(v10_history, "get_eastern_time", return_value=now),
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=date(2026, 11, 27),
            ),
        ):
            result = ensure_v10_history(
                min_rows=1,
                start=date(2026, 11, 1),
                end=date(2026, 11, 30),
                fetcher=lambda ticker, start, end: fetched,
            )

        self.assertTrue(result["attempted"])
        stored = set(
            PriceData.objects.filter(stock__ticker="QQQ").values_list("date", flat=True)
        )
        self.assertEqual(stored, {date(2026, 11, 27)})
