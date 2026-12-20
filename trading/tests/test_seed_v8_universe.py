"""Tests for ``seed_v8_universe``'s tail splice and ``--start`` clip."""

from __future__ import annotations

import os
import tempfile
from datetime import date
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from trading.management.commands.seed_v8_universe import _splice_rows
from trading.models import PriceData

D1 = date(2024, 1, 2)
D2 = date(2024, 1, 3)
D3 = date(2024, 1, 4)
D4 = date(2024, 1, 5)
D5 = date(2024, 1, 8)


def _row(day, close):
    return (day, close, close, close, close, 1000.0)


def _write_csv(path, rows, header="date,open,high,low,close,volume"):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(header + "\n")
        for day, o, h, l, c, v in rows:
            handle.write(f"{day.isoformat()},{o},{h},{l},{c},{v}\n")


def _write_close_csv(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("date,close\n")
        for day, _o, _h, _l, c, _v in rows:
            handle.write(f"{day.isoformat()},{c}\n")


class SpliceRowsTests(TestCase):
    def test_rescales_the_tail_onto_the_staged_scale(self):
        stage = [_row(D1, 10.0), _row(D2, 11.0), _row(D3, 12.0)]
        tail = [_row(D3, 24.0), _row(D4, 26.0), _row(D5, 28.0)]
        merged, ratio = _splice_rows(stage, tail)
        self.assertAlmostEqual(ratio, 2.0)
        self.assertEqual([r[0] for r in merged], [D1, D2, D3, D4, D5])
        self.assertAlmostEqual(merged[3][4], 13.0)
        self.assertAlmostEqual(merged[4][4], 14.0)
        self.assertEqual(merged[3][5], 1000.0)

    def test_no_shared_date_leaves_the_stage_untouched(self):
        stage = [_row(D1, 10.0)]
        merged, ratio = _splice_rows(stage, [_row(D3, 24.0)])
        self.assertEqual(merged, stage)
        self.assertIsNone(ratio)

    def test_empty_tail_leaves_the_stage_untouched(self):
        stage = [_row(D1, 10.0)]
        self.assertEqual(_splice_rows(stage, []), (stage, None))


class SeedCommandTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        self.data_dir = os.path.join(root, "data")
        self.tail_dir = os.path.join(root, "tail")
        os.makedirs(os.path.join(self.data_dir, "stage_a"))
        os.makedirs(os.path.join(self.data_dir, "tsmom"))
        os.makedirs(self.tail_dir)

        stage = [_row(D1, 10.0), _row(D2, 11.0), _row(D3, 12.0), _row(D4, 13.0)]
        for ticker in ("AAA", "BBB"):
            _write_csv(
                os.path.join(self.data_dir, "stage_a", f"{ticker}.csv"), stage
            )
        refs = [_row(D1, 100.0), _row(D2, 101.0), _row(D3, 102.0), _row(D4, 103.0)]
        for ticker in ("SPY", "QQQ", "HYG", "IWM"):
            _write_close_csv(
                os.path.join(self.data_dir, "tsmom", f"{ticker}.csv"), refs
            )
            _write_close_csv(
                os.path.join(self.tail_dir, f"{ticker}.csv"),
                [_row(D3, 204.0), _row(D4, 206.0), _row(D5, 208.0)],
            )
        _write_csv(
            os.path.join(self.tail_dir, "AAA.csv"),
            [_row(D3, 24.0), _row(D4, 26.0), _row(D5, 28.0)],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        out = StringIO()
        call_command(
            "seed_v8_universe",
            "--data-dir",
            self.data_dir,
            "--tail-dir",
            self.tail_dir,
            *args,
            stdout=out,
        )
        return out.getvalue()

    def test_tail_is_spliced_onto_the_staged_scale(self):
        self._run()
        aaa = {
            row.date: float(row.close)
            for row in PriceData.objects.filter(stock__ticker="AAA")
        }
        self.assertEqual(aaa[D4], 13.0)
        self.assertEqual(aaa[D5], 14.0)
        spy = {
            row.date: float(row.close)
            for row in PriceData.objects.filter(stock__ticker="SPY")
        }
        self.assertEqual(spy[D4], 103.0)
        self.assertEqual(spy[D5], 104.0)

    def test_start_clips_every_ticker_but_spy(self):
        self._run("--start", D3.isoformat())
        aaa_dates = sorted(
            PriceData.objects.filter(stock__ticker="AAA").values_list(
                "date", flat=True
            )
        )
        self.assertEqual(aaa_dates, [D3, D4, D5])
        spy_dates = sorted(
            PriceData.objects.filter(stock__ticker="SPY").values_list(
                "date", flat=True
            )
        )
        self.assertEqual(spy_dates, [D1, D2, D3, D4, D5])

    def test_spliced_rows_are_rth_closes(self):
        self._run()
        row = PriceData.objects.get(stock__ticker="AAA", date=D5)
        self.assertEqual(row.session_kind, PriceData.SESSION_RTH)
        self.assertEqual(row.adjusted_close, row.close)
        self.assertEqual(row.close_minute_et, 960)
