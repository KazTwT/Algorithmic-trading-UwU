"""Tests for the research CSV panel refresh (``trading.services.research_panel``).

Every test injects a fetcher, so nothing here touches the network.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from trading.services import research_panel
from trading.services.research_panel import (
    _detect_layout,
    _format_row,
    _stamp,
    refresh_csv,
    refresh_research_panel,
)

D1 = date(2026, 12, 15)
D2 = date(2026, 12, 16)
D3 = date(2026, 12, 17)
D4 = date(2026, 12, 18)

TZ_HEADER = "date,open,high,low,close,volume"
PLAIN_HEADER = "date,open,high,low,close,volume,adjclose"
TSMOM_HEADER = ",close"


def _bar(day, close, *, volume=1_000_000):
    """An adjusted-scale bar in the shape ``fetch_adjusted`` returns."""

    return (
        day,
        close * 0.99,
        close * 1.01,
        close * 0.98,
        close,
        volume,
        "rth",
        960,
    )


def _tz_row(day, close):
    return (
        f"{day.isoformat()} 00:00:00-05:00,"
        f"{close * 0.99!r},{close * 1.01!r},{close * 0.98!r},{close!r},1000000"
    )


def _plain_row(day, close):
    return (
        f"{day.isoformat()},{close * 0.99:.6f},{close * 1.01:.6f},"
        f"{close * 0.98:.6f},{close:.6f},1000000,{close:.6f}"
    )


class LayoutTests(TestCase):
    def _write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return path

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_tz_layout_is_detected(self):
        path = self._write(
            "AAA.csv", TZ_HEADER + "\r\n" + _tz_row(D1, 10.0) + "\r\n"
        )
        layout = _detect_layout(path)
        self.assertTrue(layout.tz_stamped)
        self.assertEqual(layout.newline, "\r\n")
        self.assertFalse(layout.six_decimals)
        self.assertEqual(layout.columns, ("date", "open", "high", "low", "close", "volume"))

    def test_plain_layout_is_detected(self):
        path = self._write(
            "AAA.csv", PLAIN_HEADER + "\n" + _plain_row(D1, 10.0) + "\n"
        )
        layout = _detect_layout(path)
        self.assertFalse(layout.tz_stamped)
        self.assertEqual(layout.newline, "\n")
        self.assertTrue(layout.six_decimals)
        self.assertEqual(layout.columns[-1], "adjclose")

    def test_tsmom_layout_is_detected(self):
        path = self._write("SPY.csv", TSMOM_HEADER + "\n" + f"{D1.isoformat()},10.5\n")
        layout = _detect_layout(path)
        self.assertEqual(layout.columns, ("", "close"))
        self.assertFalse(layout.tz_stamped)
        self.assertFalse(layout.six_decimals)

    def test_stamp_uses_the_eastern_offset_for_the_day(self):
        layout = _detect_layout(
            self._write("AAA.csv", TZ_HEADER + "\r\n" + _tz_row(D1, 10.0) + "\r\n")
        )
        self.assertEqual(_stamp(date(2026, 12, 15), layout), "2026-12-15 00:00:00-05:00")
        self.assertEqual(_stamp(date(2026, 7, 15), layout), "2026-07-15 00:00:00-04:00")

    def test_format_row_writes_adjclose_equal_to_close(self):
        layout = _detect_layout(
            self._write("AAA.csv", PLAIN_HEADER + "\n" + _plain_row(D1, 10.0) + "\n")
        )
        line = _format_row(layout, D2, 1.0, 2.0, 0.5, 1.5, 1234.0)
        self.assertEqual(line, "2026-12-16,1.000000,2.000000,0.500000,1.500000,1234,1.500000")


class RefreshCsvTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _tz_file(self, name="AAA.csv", rows=None):
        path = os.path.join(self.tmp.name, name)
        rows = rows or [(D1, 100.0), (D2, 101.0)]
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(TZ_HEADER + "\r\n")
            for day, close in rows:
                fh.write(_tz_row(day, close) + "\r\n")
        return path

    def _plain_file(self, name="BBB.csv", rows=None):
        path = os.path.join(self.tmp.name, name)
        rows = rows or [(D1, 100.0), (D2, 101.0)]
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(PLAIN_HEADER + "\n")
            for day, close in rows:
                fh.write(_plain_row(day, close) + "\n")
        return path

    def _read(self, path):
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8")

    def test_appends_the_tail_in_the_tz_layout(self):
        path = self._tz_file()
        bars = [_bar(D2, 101.0), _bar(D3, 102.0), _bar(D4, 104.0)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D4)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["appended"], 2)
        text = self._read(path)
        self.assertTrue(text.endswith("\r\n"))
        lines = text.split("\r\n")
        self.assertEqual(lines[-3].split(",")[0], "2026-12-17 00:00:00-05:00")
        self.assertEqual(lines[-2].split(",")[0], "2026-12-18 00:00:00-05:00")
        self.assertEqual(len(lines[-3].split(",")), 6)

    def test_appends_the_tail_in_the_plain_layout(self):
        path = self._plain_file()
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        self.assertEqual(result["status"], "updated")
        text = self._read(path)
        self.assertTrue(text.endswith("\n"))
        last = text.strip().split("\n")[-1].split(",")
        self.assertEqual(last[0], "2026-12-17")
        self.assertEqual(len(last), 7)
        self.assertEqual(last[4], last[6])
        self.assertEqual(len(last[4].split(".")[1]), 6)

    def test_rescales_the_tail_onto_the_stored_scale(self):
        path = self._tz_file()
        # Yahoo re-based the series: the shared session is 2x the stored close.
        bars = [_bar(D2, 202.0), _bar(D3, 204.0)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        self.assertAlmostEqual(result["ratio"], 2.0)
        last = self._read(path).strip().split("\r\n")[-1].split(",")
        self.assertAlmostEqual(float(last[4]), 102.0)

    def test_second_run_is_a_no_op(self):
        path = self._tz_file()
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        before = self._read(path)
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        self.assertEqual(result["status"], "current")
        self.assertEqual(self._read(path), before)

    def test_dry_run_writes_nothing(self):
        path = self._tz_file()
        before = self._read(path)
        calls = []

        def fetcher(*a):
            calls.append(a)
            return [_bar(D2, 101.0), _bar(D3, 102.0)]

        result = refresh_csv(path, fetcher=fetcher, expected=D3, dry_run=True)
        self.assertEqual(result["status"], "stale")
        self.assertEqual(result["last"], D2.isoformat())
        self.assertEqual(calls, [])
        self.assertEqual(self._read(path), before)

    def test_fetch_failure_leaves_the_file_untouched(self):
        path = self._tz_file()
        before = self._read(path)

        def boom(*_a):
            raise RuntimeError("503")

        result = refresh_csv(path, fetcher=boom, expected=D3)
        self.assertEqual(result["status"], "failed")
        self.assertIn("503", result["error"])
        self.assertEqual(self._read(path), before)

    def test_no_shared_session_appends_nothing(self):
        path = self._tz_file()
        before = self._read(path)
        bars = [_bar(D3, 102.0), _bar(D4, 104.0)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D4)
        self.assertEqual(result["status"], "no_anchor")
        self.assertEqual(self._read(path), before)

    def test_tsmom_close_only_file_appends_one_column(self):
        path = os.path.join(self.tmp.name, "SPY.csv")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(TSMOM_HEADER + "\n")
            fh.write(f"{D1.isoformat()},100.0\n{D2.isoformat()},101.0\n")
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        self.assertEqual(result["status"], "updated")
        last = self._read(path).strip().split("\n")[-1].split(",")
        self.assertEqual(last[0], "2026-12-17")
        self.assertEqual(len(last), 2)
        self.assertAlmostEqual(float(last[1]), 102.0)

    def test_missing_trailing_newline_is_repaired_before_appending(self):
        path = os.path.join(self.tmp.name, "CCC.csv")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(TZ_HEADER + "\r\n" + _tz_row(D1, 100.0) + "\r\n" + _tz_row(D2, 101.0))
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        lines = self._read(path).split("\r\n")
        self.assertEqual(lines[-2].split(",")[0], "2026-12-17 00:00:00-05:00")

    def _flat_row(self, day, close, volume):
        return (
            f"{day.isoformat()} 00:00:00-05:00,"
            f"{close!r},{close!r},{close!r},{close!r},{volume}"
        )

    def test_a_stale_post_delisting_tail_is_dropped(self):
        # A delisted name ends with flat prints at the deal price carrying a
        # sliver of the last real session's volume.  Yahoo keeps serving them,
        # so the refresh must not leave them on disk.
        path = self._tz_file(rows=[(D1, 100.0), (D2, 101.0)])
        with open(path, "a", encoding="utf-8", newline="") as fh:
            fh.write(self._flat_row(D3, 101.0, 3) + "\r\n")
            fh.write(self._flat_row(D4, 101.0, 10) + "\r\n")
        flat = [(d, 101.0, 101.0, 101.0, 101.0, v, "rth", 960)
                for d, v in ((D3, 3), (D4, 10))]
        bars = [_bar(D2, 101.0), *flat]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D4)
        self.assertEqual(result["status"], "current")
        self.assertEqual(result["dropped_stale"], 2)
        self.assertEqual(len(self._read(path).splitlines()), 3)

    def test_a_live_flat_session_is_kept(self):
        # SBNY trades at $0.09 with a 1c spread: a flat session there carries
        # about the same volume as the last real bar, so it is not a stale print.
        path = self._tz_file(rows=[(D1, 100.0), (D2, 101.0)])
        with open(path, "a", encoding="utf-8", newline="") as fh:
            fh.write(self._flat_row(D3, 101.0, 900_000) + "\r\n")
        bars = [_bar(D2, 101.0), (D3, 101.0, 101.0, 101.0, 101.0, 900_000, "rth", 960)]
        result = refresh_csv(path, fetcher=lambda *a: bars, expected=D3)
        self.assertEqual(result["status"], "current")
        self.assertEqual(len(self._read(path).splitlines()), 4)


class PanelTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "stage_a"))
        os.makedirs(os.path.join(self.tmp.name, "tsmom"))
        for name in ("AAA.csv", "BBB.csv"):
            with open(
                os.path.join(self.tmp.name, "stage_a", name),
                "w",
                encoding="utf-8",
                newline="",
            ) as fh:
                fh.write(TZ_HEADER + "\r\n" + _tz_row(D1, 100.0) + "\r\n")
        with open(
            os.path.join(self.tmp.name, "tsmom", "SPY.csv"),
            "w",
            encoding="utf-8",
            newline="",
        ) as fh:
            fh.write(TSMOM_HEADER + "\n" + f"{D1.isoformat()},100.0\n")

    def test_summary_counts_every_file(self):
        bars = [_bar(D1, 100.0), _bar(D2, 101.0)]
        result = refresh_research_panel(
            root=self.tmp.name, fetcher=lambda *a: bars, expected=D2
        )
        self.assertEqual(result["files"], 3)
        self.assertEqual(result["updated"], 3)
        self.assertEqual(result["appended"], 3)
        self.assertEqual(result["failed"], [])

    def test_ticker_filter_limits_the_run(self):
        bars = [_bar(D1, 100.0), _bar(D2, 101.0)]
        result = refresh_research_panel(
            root=self.tmp.name, tickers=["AAA"], fetcher=lambda *a: bars, expected=D2
        )
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["updated"], 1)

    def test_dir_filter_limits_the_run(self):
        bars = [_bar(D1, 100.0), _bar(D2, 101.0)]
        result = refresh_research_panel(
            root=self.tmp.name, dirs=["tsmom"], fetcher=lambda *a: bars, expected=D2
        )
        self.assertEqual(result["files"], 1)
        self.assertEqual(result["updated"], 1)

    def test_failed_tickers_are_reported_not_raised(self):
        def boom(ticker, *_a):
            if ticker == "BBB":
                raise RuntimeError("404")
            return [_bar(D1, 100.0), _bar(D2, 101.0)]

        result = refresh_research_panel(
            root=self.tmp.name, fetcher=boom, expected=D2
        )
        self.assertEqual(result["failed"], ["BBB"])
        self.assertEqual(result["updated"], 2)

    def test_command_prints_a_summary(self):
        out = StringIO()
        with self.settings(DATA_DIR=self.tmp.name):
            call_command("refresh_research_panel", "--dry-run", stdout=out)
        text = out.getvalue()
        self.assertIn("files", text)
        self.assertIn("stale 3", text)
        self.assertIn("dry run", text)

    def test_command_json_output(self):
        out = StringIO()
        with self.settings(DATA_DIR=self.tmp.name):
            call_command("refresh_research_panel", "--dry-run", "--json", stdout=out)
        self.assertIn('"files": 3', out.getvalue())
        self.assertIn('"stale": 3', out.getvalue())


class StaleTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "stage_a"))
        os.makedirs(os.path.join(self.tmp.name, "tsmom"))
        research_panel._LAST_REFRESH_ATTEMPT = None
        research_panel._LAST_REFRESH_RESULT = None

    def _write(self, name, rows):
        path = os.path.join(self.tmp.name, "stage_a", name)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(TZ_HEADER + "\r\n")
            for day, close in rows:
                fh.write(_tz_row(day, close) + "\r\n")
        return path

    def test_last_session_is_the_newest_file(self):
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        self._write("BBB.csv", [(D1, 100.0), (D3, 102.0)])
        self.assertEqual(research_panel.panel_last_session(self.tmp.name), D3)

    def test_empty_panel_is_not_stale(self):
        self.assertFalse(research_panel.panel_is_stale(self.tmp.name, expected=D4))

    def test_panel_behind_expected_is_stale(self):
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        self.assertTrue(research_panel.panel_is_stale(self.tmp.name, expected=D4))

    def test_panel_at_expected_is_current(self):
        self._write("AAA.csv", [(D1, 100.0), (D4, 101.0)])
        self.assertFalse(research_panel.panel_is_stale(self.tmp.name, expected=D4))

    def test_up_to_date_is_a_noop(self):
        self._write("AAA.csv", [(D1, 100.0), (D4, 101.0)])
        result = research_panel.refresh_research_panel_if_stale(
            root=self.tmp.name, expected=D4
        )
        self.assertFalse(result["attempted"])
        self.assertEqual(result["reason"], "up_to_date")

    def test_stale_panel_is_refreshed(self):
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        result = research_panel.refresh_research_panel_if_stale(
            root=self.tmp.name, fetcher=lambda *a: bars, expected=D3
        )
        self.assertTrue(result["attempted"])
        self.assertEqual(result["updated"], 1)

    def test_second_call_inside_the_cooldown_is_skipped(self):
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        bars = [_bar(D2, 101.0), _bar(D3, 102.0)]
        research_panel.refresh_research_panel_if_stale(
            root=self.tmp.name, fetcher=lambda *a: bars, expected=D3
        )
        # Make the file stale again so the call reaches the cooldown gate.
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        second = research_panel.refresh_research_panel_if_stale(
            root=self.tmp.name, fetcher=lambda *a: bars, expected=D3
        )
        self.assertEqual(second["reason"], "cooldown")

    def test_a_raising_refresh_is_reported_not_propagated(self):
        self._write("AAA.csv", [(D1, 100.0), (D2, 101.0)])
        with patch.object(
            research_panel, "refresh_research_panel", side_effect=RuntimeError("boom")
        ):
            result = research_panel.refresh_research_panel_if_stale(
                root=self.tmp.name, expected=D3
            )
        self.assertTrue(result["attempted"])
        self.assertIn("boom", result["error"])

    def test_thread_starts_once_and_stops(self):
        thread = research_panel.start_research_panel_refresh_thread(
            interval_seconds=60
        )
        try:
            self.assertTrue(thread.is_alive())
            self.assertIs(
                research_panel.start_research_panel_refresh_thread(
                    interval_seconds=60
                ),
                thread,
            )
        finally:
            research_panel.stop_research_panel_refresh_thread()
        self.assertFalse(thread.is_alive())
