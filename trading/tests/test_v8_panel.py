"""Tests for the V8 panel refresh service (``trading.services.v8_panel``).

The service fetches the missing tail of the stored V8 universe panel and
splices it onto the stored scale.  Every test injects a fetcher, so nothing
here touches the network.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from trading.models import PriceData, Stock
from trading.services import v8_panel
from trading.services.v8_panel import (
    MAX_PRICE,
    panel_is_stale,
    panel_last_session,
    refresh_v8_panel,
    refresh_v8_panel_if_stale,
    splice,
    universe_tickers,
)

D1 = date(2026, 12, 14)
D2 = date(2026, 12, 15)
D3 = date(2026, 12, 16)
D4 = date(2026, 12, 17)
D5 = date(2026, 12, 18)
VOLUME = 1_000_000


def _bar(day, close, *, kind=PriceData.SESSION_RTH, minute=960, volume=VOLUME):
    """An adjusted-scale bar in the shape ``_fetch_adjusted`` returns."""

    return (
        day,
        close * 0.99,
        close * 1.01,
        close * 0.98,
        close,
        volume,
        kind,
        minute,
    )


def _write(ticker, day, close):
    stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
    PriceData.objects.create(
        stock=stock,
        date=day,
        open_price=Decimal(str(close)),
        high=Decimal(str(close)),
        low=Decimal(str(close)),
        close=Decimal(str(close)),
        adjusted_close=Decimal(str(close)),
        volume=VOLUME,
    )
    return stock


class SpliceTests(TestCase):
    def test_rescales_onto_the_stored_scale_and_keeps_only_new_sessions(self):
        stored = {D1: 100.0, D2: 101.0}
        bars = [_bar(D2, 202.0), _bar(D3, 204.0, volume=500_000)]
        rows, ratio = splice(stored, bars)
        self.assertAlmostEqual(ratio, 2.0)
        self.assertEqual([row[0] for row in rows], [D3])
        day, o, h, l, c, v, kind, minute = rows[0]
        self.assertAlmostEqual(c, 102.0)
        self.assertAlmostEqual(o, 204.0 * 0.99 / 2.0)
        self.assertAlmostEqual(h, 204.0 * 1.01 / 2.0)
        self.assertAlmostEqual(l, 204.0 * 0.98 / 2.0)
        self.assertEqual(v, 500_000)
        self.assertEqual(kind, PriceData.SESSION_RTH)
        self.assertEqual(minute, 960)

    def test_anchor_is_the_last_shared_session(self):
        stored = {D1: 100.0, D2: 101.0}
        bars = [_bar(D1, 400.0), _bar(D2, 202.0), _bar(D3, 204.0)]
        rows, ratio = splice(stored, bars)
        self.assertAlmostEqual(ratio, 2.0)
        self.assertEqual([row[0] for row in rows], [D3])

    def test_no_shared_session_appends_nothing(self):
        rows, ratio = splice({D1: 100.0}, [_bar(D3, 204.0)])
        self.assertEqual(rows, [])
        self.assertIsNone(ratio)

    def test_empty_inputs_append_nothing(self):
        self.assertEqual(splice({}, [_bar(D3, 204.0)]), ([], None))
        self.assertEqual(splice({D1: 100.0}, []), ([], None))

    def test_non_positive_anchor_appends_nothing(self):
        rows, ratio = splice({D1: 100.0}, [_bar(D1, 0.0), _bar(D2, 101.0)])
        self.assertEqual(rows, [])
        self.assertIsNone(ratio)


class PanelStateTests(TestCase):
    def test_last_session_excludes_reference_tickers(self):
        _write("AAA", D3, 10)
        _write("SPY", D5, 500)
        self.assertEqual(panel_last_session(), D3)

    def test_last_session_is_none_without_rows(self):
        self.assertIsNone(panel_last_session())

    def test_stale_when_expected_session_is_missing(self):
        _write("AAA", D3, 10)
        self.assertTrue(panel_is_stale(D4))
        self.assertFalse(panel_is_stale(D3))

    def test_stale_when_panel_is_empty(self):
        self.assertTrue(panel_is_stale(D3))

    def test_a_partial_leading_session_does_not_mask_a_stale_cross_section(self):
        # Live shape: 2026-12-23 held 3 non-reference tickers against 598 on
        # 2026-12-22.  MAX(date) called the panel current, the engine failed
        # closed on the incomplete cross-section, and the refresh never ran.
        for ticker in ("AAA", "BBB", "CCC", "DDD"):
            _write(ticker, D3, 10)
        _write("EEE", D4, 10)
        self.assertEqual(panel_last_session(), D3)
        self.assertTrue(panel_is_stale(D4))

    def test_a_full_leading_session_is_the_last_session(self):
        for ticker in ("AAA", "BBB", "CCC", "DDD"):
            _write(ticker, D3, 10)
            _write(ticker, D4, 10)
        self.assertEqual(panel_last_session(), D4)
        self.assertFalse(panel_is_stale(D4))

    def test_a_quorum_sized_leading_session_counts(self):
        for i in range(10):
            _write(f"AAA{i}", D3, 10)
        for i in range(9):
            _write(f"AAA{i}", D4, 10)
        self.assertEqual(panel_last_session(), D4)

    def test_a_half_written_leading_session_still_reads_as_stale(self):
        # A refresh that died mid-run leaves a partial cross-section behind;
        # it must not be mistaken for a finished session.
        for i in range(10):
            _write(f"AAA{i}", D3, 10)
        for i in range(5):
            _write(f"AAA{i}", D4, 10)
        self.assertEqual(panel_last_session(), D3)
        self.assertTrue(panel_is_stale(D4))

    def test_reference_tickers_do_not_count_toward_the_quorum(self):
        for ticker in ("AAA", "BBB", "CCC", "DDD"):
            _write(ticker, D3, 10)
        _write("EEE", D4, 10)
        for ticker in ("SPY", "QQQ", "HYG", "IWM"):
            _write(ticker, D4, 500)
        self.assertEqual(panel_last_session(), D3)

    def test_a_reference_ticker_far_ahead_still_reports_the_cross_section(self):
        _write("AAA", D1, 10)
        _write("SPY", D1 + timedelta(days=90), 500)
        self.assertEqual(panel_last_session(), D1)

    def test_universe_tickers_lists_every_stored_ticker(self):
        _write("AAA", D1, 10)
        _write("BBB", D1, 20)
        self.assertEqual(universe_tickers(), ["AAA", "BBB"])


class RefreshTests(TestCase):
    def setUp(self):
        v8_panel._LAST_REFRESH_ATTEMPT = None
        v8_panel._LAST_REFRESH_RESULT = None

    def test_writes_the_missing_tail_on_the_stored_scale(self):
        _write("AAA", D1, 100)
        _write("AAA", D2, 101)
        _write("AAA", D3, 102)
        calls = []

        def fetcher(ticker, start, end):
            calls.append((ticker, start, end))
            return [_bar(D3, 204.0), _bar(D4, 206.0), _bar(D5, 208.0)]

        result = refresh_v8_panel(fetcher=fetcher, expected=D5, tickers=["AAA"])
        self.assertEqual(calls, [("AAA", D3 - timedelta(days=10), D5)])
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["written"], 2)
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["skipped"], 0)

        stock = Stock.objects.get(ticker="AAA")
        row = PriceData.objects.get(stock=stock, date=D4)
        self.assertEqual(row.close, Decimal("103.0000"))
        self.assertEqual(row.adjusted_close, Decimal("103.0000"))
        self.assertEqual(row.session_kind, PriceData.SESSION_RTH)
        self.assertEqual(row.close_minute_et, 960)
        self.assertEqual(row.volume, VOLUME)
        self.assertEqual(
            PriceData.objects.get(stock=stock, date=D5).close, Decimal("104.0000")
        )
        # The anchor session is not rewritten.
        self.assertEqual(
            PriceData.objects.get(stock=stock, date=D3).close, Decimal("102.0000")
        )

    def test_anchor_is_the_adjusted_close_not_the_raw_close(self):
        # ``seed_v10_history`` stores the raw close beside the adjusted one.
        # Anchoring on the raw close measured the ratio as adj/raw and put
        # every appended bar on the wrong scale.
        stock, _ = Stock.objects.get_or_create(ticker="AAA", defaults={"name": "AAA"})
        PriceData.objects.create(
            stock=stock,
            date=D3,
            open_price=Decimal("620"),
            high=Decimal("620"),
            low=Decimal("620"),
            close=Decimal("620"),
            adjusted_close=Decimal("558"),
            volume=VOLUME,
        )
        bars = [_bar(D3, 558.0), _bar(D4, 570.0)]
        result = refresh_v8_panel(
            fetcher=lambda *a: bars, expected=D4, tickers=["AAA"]
        )
        self.assertEqual(result["written"], 1)
        row = PriceData.objects.get(stock=stock, date=D4)
        self.assertEqual(row.close, Decimal("570.0000"))
        self.assertEqual(row.adjusted_close, Decimal("570.0000"))

    def test_a_gap_longer_than_the_lookback_is_still_refreshed(self):
        # The anchor window is per ticker, not a global lookback: a name whose
        # newest stored bar is older than the window must not be skipped.
        old = D1 - timedelta(days=30)
        _write("AAA", old, 100)
        calls = []

        def fetcher(ticker, start, end):
            calls.append((ticker, start, end))
            return [_bar(old, 100.0), _bar(D5, 104.0)]

        result = refresh_v8_panel(fetcher=fetcher, expected=D5, tickers=["AAA"])
        self.assertEqual(calls, [("AAA", old - timedelta(days=10), D5)])
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["written"], 1)
        self.assertEqual(
            PriceData.objects.get(stock__ticker="AAA", date=D5).close,
            Decimal("104.0000"),
        )

    def test_second_run_writes_nothing(self):
        _write("AAA", D3, 102)
        bars = [_bar(D3, 204.0), _bar(D4, 206.0)]
        first = refresh_v8_panel(fetcher=lambda *a: bars, expected=D4, tickers=["AAA"])
        self.assertEqual(first["written"], 1)
        second = refresh_v8_panel(fetcher=lambda *a: bars, expected=D4, tickers=["AAA"])
        self.assertEqual(second["written"], 0)
        self.assertEqual(second["updated"], 0)

    def test_ticker_already_at_expected_is_not_fetched(self):
        _write("AAA", D4, 10)
        calls = []

        def fetcher(ticker, start, end):
            calls.append(ticker)
            return []

        result = refresh_v8_panel(fetcher=fetcher, expected=D4, tickers=["AAA"])
        self.assertEqual(calls, [])
        self.assertEqual(result["written"], 0)

    def test_ticker_without_stored_history_is_skipped(self):
        _write("AAA", D3, 10)
        result = refresh_v8_panel(
            fetcher=lambda *a: [_bar(D3, 10.0), _bar(D4, 11.0)],
            expected=D4,
            tickers=["AAA", "ZZZ"],
        )
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["updated"], 1)

    def test_one_failed_fetch_does_not_abort_the_others(self):
        _write("AAA", D3, 10)
        _write("BBB", D3, 20)

        def fetcher(ticker, start, end):
            if ticker == "AAA":
                raise RuntimeError("boom")
            return [_bar(D3, 40.0), _bar(D4, 42.0)]

        result = refresh_v8_panel(fetcher=fetcher, expected=D4, tickers=["AAA", "BBB"])
        self.assertEqual(result["failed"], ["AAA"])
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["written"], 1)
        self.assertEqual(
            PriceData.objects.get(stock__ticker="BBB", date=D4).close,
            Decimal("21.0000"),
        )

    def test_no_new_sessions_writes_nothing(self):
        _write("AAA", D3, 10)
        result = refresh_v8_panel(
            fetcher=lambda *a: [_bar(D3, 20.0)], expected=D4, tickers=["AAA"]
        )
        self.assertEqual(result["written"], 0)
        self.assertEqual(result["updated"], 0)

    def test_bars_above_max_price_are_dropped(self):
        _write("AAA", D3, 10)
        huge = MAX_PRICE + 1.0
        result = refresh_v8_panel(
            fetcher=lambda *a: [_bar(D3, 10.0), _bar(D4, huge)],
            expected=D4,
            tickers=["AAA"],
        )
        self.assertEqual(result["written"], 0)
        self.assertFalse(PriceData.objects.filter(stock__ticker="AAA", date=D4).exists())

    def test_upsert_updates_an_existing_row(self):
        _write("AAA", D3, 10)
        written = v8_panel._upsert("AAA", [_bar(D3, 12.0)])
        self.assertEqual(written, 1)
        self.assertEqual(
            PriceData.objects.get(stock__ticker="AAA", date=D3).close,
            Decimal("12.0000"),
        )

    def test_fetch_adjusted_converts_raw_ohlc_to_the_adjusted_scale(self):
        raw = [
            (
                D4,
                100.0,
                110.0,
                90.0,
                100.0,
                1_000_000,
                50.0,
                PriceData.SESSION_RTH,
                960,
            )
        ]
        with patch(
            "trading.management.commands.seed_v10_history.fetch", return_value=raw
        ):
            bars = v8_panel._fetch_adjusted("AAA", D3, D4)
        self.assertEqual(len(bars), 1)
        day, o, h, l, c, v, kind, minute = bars[0]
        self.assertEqual(day, D4)
        self.assertAlmostEqual(o, 50.0)
        self.assertAlmostEqual(h, 55.0)
        self.assertAlmostEqual(l, 45.0)
        self.assertAlmostEqual(c, 50.0)
        self.assertAlmostEqual(v, 2_000_000.0)
        self.assertEqual(kind, PriceData.SESSION_RTH)
        self.assertEqual(minute, 960)

    def test_fetch_adjusted_drops_bars_without_an_adjusted_close(self):
        raw = [(D4, 100.0, 110.0, 90.0, 100.0, 1_000_000, None, "rth", 960)]
        with patch(
            "trading.management.commands.seed_v10_history.fetch", return_value=raw
        ):
            self.assertEqual(v8_panel._fetch_adjusted("AAA", D3, D4), [])


class RefreshIfStaleTests(TestCase):
    def setUp(self):
        v8_panel._LAST_REFRESH_ATTEMPT = None
        v8_panel._LAST_REFRESH_RESULT = None

    def test_up_to_date_is_a_noop(self):
        _write("AAA", D4, 10)
        result = refresh_v8_panel_if_stale(expected=D4)
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "up_to_date")

    def test_stale_panel_is_refreshed(self):
        _write("AAA", D3, 10)
        with patch.object(
            v8_panel,
            "refresh_v8_panel",
            return_value={"attempted": True, "written": 1},
        ) as mocked:
            result = refresh_v8_panel_if_stale(expected=D4)
        mocked.assert_called_once()
        self.assertTrue(result["attempted"])

    def test_second_call_inside_the_cooldown_is_skipped(self):
        _write("AAA", D3, 10)
        with patch.object(
            v8_panel, "refresh_v8_panel", return_value={"attempted": True}
        ) as mocked:
            refresh_v8_panel_if_stale(expected=D4)
            second = refresh_v8_panel_if_stale(expected=D4)
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(second["reason"], "cooldown")

    def test_a_raising_refresh_is_reported_not_propagated(self):
        _write("AAA", D3, 10)
        with patch.object(
            v8_panel, "refresh_v8_panel", side_effect=RuntimeError("boom")
        ):
            result = refresh_v8_panel_if_stale(expected=D4)
        self.assertTrue(result["attempted"])
        self.assertIn("boom", result["error"])


class CommandTests(TestCase):
    def test_dry_run_writes_nothing(self):
        _write("AAA", D3, 10)
        call_command("refresh_v8_panel", "--dry-run", "--expected", D4.isoformat())
        self.assertFalse(PriceData.objects.filter(date=D4).exists())

    def test_command_reports_the_refresh_result(self):
        payload = {
            "attempted": True,
            "expected": D4.isoformat(),
            "tickers": 1,
            "updated": 1,
            "written": 2,
            "failed": [],
            "skipped": 0,
        }
        with patch.object(v8_panel, "refresh_v8_panel", return_value=payload):
            out = StringIO()
            call_command(
                "refresh_v8_panel", "--expected", D4.isoformat(), stdout=out
            )
        text = out.getvalue()
        self.assertIn("updated 1 tickers", text)
        self.assertIn("wrote 2 bars", text)
