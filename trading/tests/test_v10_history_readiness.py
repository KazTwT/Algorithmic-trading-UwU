"""Data-readiness invariants for the V10.1 live host.

The strategy acts on the previous *completed* NYSE session.  These tests pin
the two failure modes that produced silent skips and stale trades:

* a same-day partial Yahoo bar must never be stored as a close;
* a missing previous session must make the feed stale, not "ready enough".
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from trading.models import PriceData, Stock
from trading.services import v10_history
from trading.services.market_calendar import is_market_holiday
from trading.services.v10_history import (
    completed_sessions_only,
    ensure_v10_history,
    history_diagnostics,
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

class InvalidCloseTests(TestCase):
    """A stored zero close is unusable history and must trigger a re-fetch."""

    LAST = date(2026, 11, 27)

    def _seed(self, ticker, *, rows=250, bad_close_on=None, last=None, bad_adjusted_on=None):
        stock, _ = Stock.objects.get_or_create(ticker=ticker)
        last = last or self.LAST
        objects = []
        for offset in range(rows):
            day = last - timedelta(days=rows - 1 - offset)
            close = Decimal("0.0000") if day == bad_close_on else Decimal("100.0000")
            adjusted = (
                Decimal("0.0000")
                if day == bad_adjusted_on
                else Decimal("100.0000")
            )
            objects.append(
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=Decimal("100.0000"),
                    high=Decimal("101.0000"),
                    low=Decimal("99.0000"),
                    close=close,
                    adjusted_close=adjusted,
                    volume=1000,
                )
            )
        PriceData.objects.bulk_create(objects)

    def _seed_basket(self, *, rows=250, bad_close_on=None, bad_adjusted_on=None):
        for ticker in v10_history.HISTORY_TICKERS:
            self._seed(
                ticker,
                rows=rows,
                bad_close_on=bad_close_on if ticker == "QQQ" else None,
                bad_adjusted_on=bad_adjusted_on if ticker == "QQQ" else None,
            )

    def test_real_zero_close_row_makes_history_stale(self):
        # A real trading session: a weekend/holiday row is no longer counted
        # (see #317), so the bad row must fall on a session the ladder reads.
        bad_day = self.LAST - timedelta(days=2)
        self._seed_basket(bad_close_on=bad_day)

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["invalid_close"], 1)
            self.assertTrue(history_is_stale())
            self.assertFalse(
                history_is_stale(
                    {
                        ticker: {
                            **diag[ticker],
                            "invalid_close": 0,
                            "missing_sessions": 0,
                        }
                        for ticker in v10_history.HISTORY_TICKERS
                    }
                )
            )

    def test_newer_partial_cannot_mask_a_missing_completed_session(self):
        before = self.LAST - timedelta(days=1)
        for ticker in v10_history.HISTORY_TICKERS:
            self._seed(ticker, rows=250, last=before)
        # A legacy refresh stored the current session's unfinished bar.  It is
        # newer than the expected close, so MAX(date) alone used to report the
        # feed as ready even though the required session was absent.
        self._seed_basket_partial_after()
        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreater(diag["QQQ"]["last"], self.LAST.isoformat())
            self.assertFalse(diag["QQQ"]["expected_present"])
            self.assertTrue(history_is_stale())

    def _seed_basket_partial_after(self):
        for ticker in v10_history.HISTORY_TICKERS:
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            PriceData.objects.create(
                stock=stock,
                date=self.LAST + timedelta(days=3),
                open_price=Decimal("100.0000"),
                high=Decimal("101.0000"),
                low=Decimal("99.0000"),
                close=Decimal("100.0000"),
                adjusted_close=Decimal("100.0000"),
                volume=1000,
            )

    def test_backfill_refetches_a_ticker_with_an_unusable_close(self):
        # LAST-1 is Thanksgiving 2026 (not a session); use a real trading day so
        # the refetched bar actually repairs the stored row.
        bad_day = self.LAST - timedelta(days=2)
        self._seed_basket(rows=250, bad_close_on=bad_day)

        def fetcher(ticker, start, end):
            return [
                (day, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)
                for day in (
                    self.LAST - timedelta(days=2),
                    self.LAST - timedelta(days=1),
                    self.LAST,
                )
            ]

        with (
            patch.object(
                v10_history,
                "get_eastern_time",
                return_value=datetime(2026, 11, 30, 9, 45, tzinfo=ET),
            ),
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=self.LAST,
            ),
        ):
            result = ensure_v10_history(
                min_rows=3,
                start=date(2026, 11, 1),
                end=datetime(2026, 11, 30, tzinfo=ET).date(),
                fetcher=fetcher,
            )

        self.assertTrue(result["attempted"])
        self.assertEqual(result["missing"], ["QQQ"])
        # Existing dates are updated in place; the count reports rows written
        # (not just inserted), otherwise a repair looks like "fetched: 0".
        self.assertEqual(result["fetched"], {"QQQ": 2})
        self.assertEqual(history_diagnostics()["QQQ"]["invalid_close"], 0)

    def test_non_positive_adjusted_close_is_stale_and_refetched(self):
        # #292: load_bars drops a zero adjusted close, shifting SMA200/vol20.
        bad_day = self.LAST - timedelta(days=2)  # a real trading session
        self._seed_basket(rows=250, bad_adjusted_on=bad_day)

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["missing_adjusted"], 1)
            self.assertTrue(history_is_stale())

        def fetcher(ticker, start, end):
            return [
                (bad_day, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)
            ]

        with (
            patch.object(
                v10_history,
                "get_eastern_time",
                return_value=datetime(2026, 11, 30, 9, 45, tzinfo=ET),
            ),
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=self.LAST,
            ),
        ):
            result = ensure_v10_history(
                min_rows=3,
                start=date(2026, 11, 1),
                end=datetime(2026, 11, 30, tzinfo=ET).date(),
                fetcher=fetcher,
            )
            diag = history_diagnostics()

        self.assertEqual(result["missing"], ["QQQ"])
        self.assertEqual(result["fetched"], {"QQQ": 1})
        self.assertEqual(diag["QQQ"]["missing_adjusted"], 0)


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


class AncientHistoryAndUpsertTests(TestCase):
    """#57/#58: old bad rows must not block readiness and upserts must not erase."""

    LAST = date(2026, 11, 27)

    def _seed_recent(self, adjusted=True):
        for ticker in v10_history.HISTORY_TICKERS:
            stock, _ = Stock.objects.get_or_create(ticker=ticker)
            objects = []
            # Cover the full 350-day diagnostic window contiguously.
            for offset in range(380):
                day = self.LAST - timedelta(days=379 - offset)
                objects.append(
                    PriceData(
                        stock=stock,
                        date=day,
                        open_price=Decimal("100.0000"),
                        high=Decimal("101.0000"),
                        low=Decimal("99.0000"),
                        close=Decimal("100.0000"),
                        adjusted_close=(
                            Decimal("100.0000") if adjusted else None
                        ),
                        volume=1000,
                    )
                )
            PriceData.objects.bulk_create(objects)

    def test_ancient_raw_only_row_outside_the_window_is_ignored(self):
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.create(
            stock=qqq,
            date=date(2016, 6, 1),
            open_price=Decimal("100.0000"),
            high=Decimal("101.0000"),
            low=Decimal("99.0000"),
            close=Decimal("100.0000"),
            adjusted_close=None,
            volume=1000,
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["missing_adjusted"], 0)
            self.assertFalse(history_is_stale())

    def test_off_session_close_minute_is_unverified_and_stale(self):
        """#316: readiness must use the same RTH predicate as the engine.

        A row stamped ``rth`` with a 20:00 close minute is rejected by
        ``V10Engine.plan`` but used to be counted as verified by diagnostics,
        so the plan deadlocked and the auto-repair never ran.
        """
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        bad_day = self.LAST - timedelta(days=2)  # a real 16:00 session
        PriceData.objects.filter(stock=qqq, date=bad_day).update(
            session_kind=PriceData.SESSION_RTH, close_minute_et=20 * 60
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["unverified_recent"], 1)
            self.assertTrue(history_is_stale())

    def test_pre_era_non_rth_row_is_unverified(self):
        """#316: an explicit non-RTH row in the window is unverified pre-era.

        The old diagnostics only inspected rows on/after ``OVERNIGHT_ERA_START``,
        so an explicit overnight/extended row from before the launch was
        rejected by the engine yet still reported as ready.
        """
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        bad_day = self.LAST - timedelta(days=2)
        self.assertLess(bad_day, v10_history.OVERNIGHT_ERA_START)
        PriceData.objects.filter(stock=qqq, date=bad_day).update(
            session_kind=PriceData.SESSION_OVERNIGHT, close_minute_et=None
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreaterEqual(diag["QQQ"]["unverified_recent"], 1)
            self.assertTrue(history_is_stale())

    def test_auto_repair_refetches_a_bar_with_an_off_session_close_minute(self):
        """#316: the deadlock must actually heal, not just be detected."""
        from trading.services.market_calendar import get_market_close_minute

        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        bad_day = self.LAST - timedelta(days=2)
        PriceData.objects.filter(stock=qqq, date=bad_day).update(
            session_kind=PriceData.SESSION_RTH, close_minute_et=20 * 60
        )

        def fetcher(ticker, start, end):
            if ticker != "QQQ":
                return []
            return [
                (
                    bad_day,
                    100.0,
                    101.0,
                    99.0,
                    100.0,
                    1000,
                    100.0,
                    PriceData.SESSION_RTH,
                    get_market_close_minute(bad_day),
                )
            ]

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            result = ensure_v10_history(
                min_rows=200,
                start=self.LAST - timedelta(days=v10_history.REFRESH_LOOKBACK_DAYS),
                end=self.LAST,
                fetcher=fetcher,
            )
            diag = history_diagnostics()

        self.assertEqual(result["missing"], ["QQQ"])
        self.assertEqual(diag["QQQ"]["unverified_recent"], 0)
        self.assertFalse(history_is_stale(diag, expected=self.LAST))

    def test_early_close_bar_with_regular_close_minute_is_unverified(self):
        """#316: an early-close day must require its actual 13:00 close."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.filter(stock=qqq, date=self.LAST).update(
            session_kind=PriceData.SESSION_RTH, close_minute_et=16 * 60
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertTrue(diag["QQQ"]["unverified_expected"])
            self.assertGreaterEqual(diag["QQQ"]["unverified_recent"], 1)
            self.assertTrue(history_is_stale())

    def test_non_session_bad_bar_does_not_block_readiness(self):
        """#317: a weekend/holiday row is not a session and cannot gate V10."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        saturday = date(2026, 11, 21)
        self.assertEqual(saturday.weekday(), 5)
        PriceData.objects.filter(stock=qqq, date=saturday).update(
            adjusted_close=None, close=Decimal("0.0000")
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertEqual(diag["QQQ"]["missing_adjusted"], 0)
            self.assertEqual(diag["QQQ"]["invalid_close"], 0)
            self.assertFalse(history_is_stale())
            # The repair must not waste a provider request on a row that is
            # not a session; readiness is already clean without it.
            result = ensure_v10_history(
                min_rows=200,
                start=self.LAST - timedelta(days=500),
                end=self.LAST,
                fetcher=lambda *args: self.fail("unexpected fetch"),
            )
            self.assertFalse(result["attempted"])

    def test_holiday_bad_bar_does_not_block_readiness(self):
        """#317: a market-holiday row is not a session and cannot gate V10."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        thanksgiving = date(2026, 11, 26)
        self.assertTrue(is_market_holiday(thanksgiving))
        PriceData.objects.filter(stock=qqq, date=thanksgiving).update(
            adjusted_close=None, close=Decimal("0.0000")
        )

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()

        self.assertEqual(diag["QQQ"]["missing_adjusted"], 0)
        self.assertEqual(diag["QQQ"]["invalid_close"], 0)
        self.assertFalse(history_is_stale(diag, expected=self.LAST))

    def test_refresh_fetches_only_the_missing_tail(self):
        """#319: a one-session repair must not re-download the full window."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        missing_days = [self.LAST, self.LAST - timedelta(days=2)]
        PriceData.objects.filter(stock=qqq, date__in=missing_days).delete()
        calls = []

        def fetcher(ticker, start, end):
            calls.append((ticker, start, end))
            return [
                (day, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)
                for day in missing_days
            ]

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            result = ensure_v10_history(
                min_rows=200,
                start=self.LAST - timedelta(days=v10_history.REFRESH_LOOKBACK_DAYS),
                end=self.LAST,
                fetcher=fetcher,
            )

        self.assertEqual(result["missing"], ["QQQ"])
        self.assertEqual(len(calls), 1)
        _ticker, start, _end = calls[0]
        self.assertEqual(
            start,
            missing_days[1] - timedelta(days=v10_history.REFRESH_TAIL_BUFFER_DAYS),
        )

    def test_refresh_fetches_only_the_single_missing_session(self):
        """#319: the common one-session tail repair must not fetch 350 days."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        PriceData.objects.filter(stock=qqq, date=self.LAST).delete()
        calls = []

        def fetcher(ticker, start, end):
            calls.append((ticker, start, end))
            return [(self.LAST, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)]

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            result = ensure_v10_history(
                min_rows=200,
                start=self.LAST - timedelta(days=v10_history.REFRESH_LOOKBACK_DAYS),
                end=self.LAST,
                fetcher=fetcher,
            )

        self.assertEqual(result["missing"], ["QQQ"])
        self.assertEqual(len(calls), 1)
        _ticker, start, _end = calls[0]
        self.assertEqual(
            start,
            self.LAST - timedelta(days=v10_history.REFRESH_TAIL_BUFFER_DAYS),
        )

    def test_upsert_reports_updates_and_keeps_existing_adjusted_close(self):
        stock, _ = Stock.objects.get_or_create(ticker="QQQ")
        existing = PriceData.objects.create(
            stock=stock,
            date=self.LAST,
            open_price=Decimal("100.0000"),
            high=Decimal("101.0000"),
            low=Decimal("99.0000"),
            close=Decimal("100.0000"),
            adjusted_close=Decimal("400.0000"),
            volume=1000,
        )

        written = v10_history._upsert(
            "QQQ",
            [(self.LAST, 100.0, 101.0, 99.0, 100.0, 1000, None)],
        )

        self.assertEqual(written, 1)
        existing.refresh_from_db()
        self.assertEqual(existing.adjusted_close, Decimal("400.0000"))

    def test_refresh_fetch_window_is_bounded(self):
        from unittest.mock import MagicMock

        fake = MagicMock(return_value={})
        with (
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=self.LAST,
            ),
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            # Simulate a host that has only been up a few seconds: the
            # "never attempted" sentinel must not be mistaken for a recent
            # attempt (guarded check flake from the old 0.0 sentinel).
            patch.object(v10_history.time, "monotonic", return_value=5.0),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            v10_history.refresh_v10_history_if_stale()

        self.assertTrue(fake.called)
        kwargs = fake.call_args.kwargs
        self.assertGreaterEqual(
            kwargs["start"],
            self.LAST - timedelta(days=v10_history.REFRESH_LOOKBACK_DAYS),
        )

    def test_first_refresh_after_boot_is_not_suppressed_by_cooldown(self):
        """A fresh host has monotonic() < cooldown_seconds.

        The "never attempted" sentinel must not be a real 0.0 timestamp, or
        the first stale-history refresh is silently skipped for the first ten
        minutes after boot.
        """
        from unittest.mock import MagicMock

        fake = MagicMock(return_value={"attempted": True})
        with (
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=self.LAST,
            ),
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history.time, "monotonic", return_value=30.0),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        self.assertTrue(fake.called)
        self.assertTrue(result["attempted"])

    def test_recent_attempt_is_still_cooldown_limited(self):
        from unittest.mock import MagicMock

        fake = MagicMock(return_value={})
        with (
            patch.object(
                v10_history,
                "expected_decision_session",
                return_value=self.LAST,
            ),
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", 1000.0),
            patch.object(v10_history.time, "monotonic", return_value=1200.0),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        self.assertFalse(fake.called)
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "cooldown")

    def test_peer_holding_the_refresh_lock_skips_the_fetch(self):
        """#314: daemon + web must fetch one stale session only once."""
        from unittest.mock import MagicMock

        from trading.services.process_lock import InterProcessLock

        fake = MagicMock(return_value={})
        lock = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        self.assertTrue(lock.acquire())
        try:
            with (
                patch.object(
                    v10_history, "history_is_stale", return_value=True
                ),
                patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
                patch.object(v10_history, "ensure_v10_history", fake),
            ):
                result = v10_history.refresh_v10_history_if_stale()
        finally:
            lock.release()

        fake.assert_not_called()
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "lock_held")

    def test_refresh_completed_by_a_peer_is_not_fetched_again(self):
        """#314: re-read staleness under the lock before downloading."""
        from unittest.mock import MagicMock

        fake = MagicMock(return_value={})
        with (
            patch.object(
                v10_history, "history_is_stale", side_effect=[True, False]
            ),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        fake.assert_not_called()
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "up_to_date")

    def test_another_os_process_holding_the_refresh_lock_skips_the_fetch(self):
        """#314: the daemon and the web worker are separate OS processes.

        The in-process lock cannot serialize them, so prove the host-wide lock
        is what prevents a duplicate Yahoo request when a peer process owns it.
        """
        from unittest.mock import MagicMock

        from trading.tests.support import lock_held_by_another_process

        fake = MagicMock(return_value={})
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
            lock_held_by_another_process(v10_history.REFRESH_LOCK_NAME),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        fake.assert_not_called()
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "lock_held")

    def test_refresh_failure_releases_the_host_lock(self):
        """#314: a provider failure must not leave the host-wide lock held."""
        from unittest.mock import MagicMock

        from trading.services.process_lock import InterProcessLock

        fake = MagicMock(side_effect=RuntimeError("provider down"))
        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        self.assertTrue(result["attempted"])
        self.assertIn("provider down", result["error"])
        lock = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_diagnostics_failure_after_acquiring_releases_the_host_lock(self):
        """#314: the host lock must be released on every exit path.

        The post-acquire staleness re-read can raise (e.g. a DB error).  The
        manual acquire/finally rewrite must still free the lock, otherwise
        every later cycle in both processes would skip as ``lock_held``.
        """
        from trading.services.process_lock import InterProcessLock

        with (
            patch.object(
                v10_history,
                "history_is_stale",
                side_effect=[True, RuntimeError("diagnostics unavailable")],
            ),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
        ):
            with self.assertRaises(RuntimeError):
                v10_history.refresh_v10_history_if_stale()

        lock = InterProcessLock(v10_history.REFRESH_LOCK_NAME)
        try:
            self.assertTrue(lock.acquire())
        finally:
            lock.release()

    def test_unwritable_lock_path_falls_back_to_refreshing(self):
        """#314: a broken lock file must not permanently block history repair.

        If the temp lock directory is unavailable, refusing the fetch would
        leave the V10.1 history stale forever.  A duplicate provider request is
        harmless, so the refresh must proceed unlocked.
        """
        import tempfile
        from pathlib import Path
        from unittest.mock import MagicMock

        from trading.services import process_lock

        fake = MagicMock(return_value={"attempted": True, "missing": []})
        blocker = Path(tempfile.mkdtemp()) / "not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        bad_path = blocker / "v10-history.lock"

        with (
            patch.object(v10_history, "history_is_stale", return_value=True),
            patch.object(v10_history, "_LAST_REFRESH_ATTEMPT", None),
            patch.object(v10_history, "ensure_v10_history", fake),
            patch.object(process_lock, "_lock_path", return_value=bad_path),
        ):
            result = v10_history.refresh_v10_history_if_stale()

        self.assertTrue(fake.called)
        self.assertTrue(result["attempted"])

    def test_gap_inside_the_recent_indicator_window_is_stale(self):
        """#63: deleting one recent QQQ session must block the plan."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = self.LAST - timedelta(days=2)  # a real trading session
        PriceData.objects.filter(stock=qqq, date=victim).delete()

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreaterEqual(diag["QQQ"]["missing_sessions"], 1)
            self.assertTrue(history_is_stale())

    def test_refresher_repairs_a_midwindow_gap(self):
        """#63: a detected gap must be reported and re-fetched, not ignored."""
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = self.LAST - timedelta(days=2)
        PriceData.objects.filter(stock=qqq, date=victim).delete()
        fetched = []

        def fetcher(ticker, start, end):
            fetched.append(ticker)
            return [
                (victim, 100.0, 101.0, 99.0, 100.0, 1000, 100.0)
            ]

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            result = ensure_v10_history(
                min_rows=200,
                start=self.LAST - timedelta(days=500),
                end=self.LAST,
                fetcher=fetcher,
            )

        self.assertIn("QQQ", result["missing"])
        self.assertIn("QQQ", fetched)
        self.assertTrue(
            PriceData.objects.filter(
                stock=qqq, date=victim, adjusted_close__isnull=False
            ).exists()
        )

    def test_gap_inside_the_confirmation_window_is_stale(self):
        """A gap beyond the 20-day vol window still corrupts the ladder."""
        from trading.services.market_calendar import is_trading_day

        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = self.LAST - timedelta(days=45)
        while not is_trading_day(victim):
            victim -= timedelta(days=1)
        PriceData.objects.filter(stock=qqq, date=victim).delete()

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreaterEqual(diag["QQQ"]["missing_sessions"], 1)
            self.assertTrue(history_is_stale())

    def test_multiple_missing_recent_sessions_are_counted(self):
        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        victims = [
            self.LAST - timedelta(days=offset) for offset in (2, 3, 4)
        ]
        PriceData.objects.filter(stock=qqq, date__in=victims).delete()

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreaterEqual(diag["QQQ"]["missing_sessions"], 3)

    def test_gap_at_the_oldest_window_edge_is_stale(self):
        from trading.services.market_calendar import is_trading_day

        self._seed_recent()
        qqq = Stock.objects.get(ticker="QQQ")
        victim = self.LAST - timedelta(days=340)
        while not is_trading_day(victim):
            victim -= timedelta(days=1)
        PriceData.objects.filter(stock=qqq, date=victim).delete()

        with patch.object(
            v10_history,
            "expected_decision_session",
            return_value=self.LAST,
        ):
            diag = history_diagnostics()
            self.assertGreaterEqual(diag["QQQ"]["missing_sessions"], 1)
