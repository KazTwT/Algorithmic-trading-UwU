"""Offline guards for tools/loop/clean_panel.py. Run as a script."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

import clean_panel as C


def _frame(rows):
    """rows: list of (date, open, high, low, close, volume)."""
    df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("date"))
    return df


class StaleTail(unittest.TestCase):
    def test_trailing_flat_run_with_tiny_volume_is_stale(self):
        df = _frame([
            ("2022-12-19", 10.0, 11.0, 9.5, 10.5, 1_000_000),
            ("2022-12-20", 10.5, 11.5, 10.0, 11.0, 900_000),
            ("2022-12-21", 11.0, 11.0, 11.0, 11.0, 100),
            ("2022-12-22", 11.0, 11.0, 11.0, 11.0, 50),
        ])
        self.assertEqual(C.stale_tail(df), ["2022-12-21", "2022-12-22"])

    def test_live_flat_session_is_kept(self):
        # SBNY-style: flat at $0.09 but the volume is real.
        df = _frame([
            ("2023-03-10", 0.09, 0.10, 0.08, 0.09, 1_000_000),
            ("2023-03-13", 0.09, 0.09, 0.09, 0.09, 900_000),
        ])
        self.assertEqual(C.stale_tail(df), [])

    def test_mid_series_flat_bars_are_left_alone(self):
        df = _frame([
            ("2022-12-19", 10.0, 11.0, 9.5, 10.5, 1_000_000),
            ("2022-12-20", 10.5, 10.5, 10.5, 10.5, 10),
            ("2022-12-21", 10.5, 11.5, 10.0, 11.0, 900_000),
        ])
        self.assertEqual(C.stale_tail(df), [])

    def test_last_bar_real_means_no_stale_tail(self):
        df = _frame([
            ("2022-12-19", 10.0, 11.0, 9.5, 10.5, 1_000_000),
            ("2022-12-20", 10.5, 11.5, 10.0, 11.0, 900_000),
        ])
        self.assertEqual(C.stale_tail(df), [])

    def test_missing_columns_are_ignored(self):
        df = pd.DataFrame({"close": [1.0, 2.0]}, index=pd.to_datetime(["2022-12-19", "2022-12-20"]))
        self.assertEqual(C.stale_tail(df), [])


class ImpossibleBars(unittest.TestCase):
    def test_high_below_low_and_close_outside_range(self):
        df = _frame([
            ("2022-12-19", 10.0, 9.0, 10.0, 9.5, 100),   # high < low
            ("2022-12-20", 10.0, 11.0, 9.0, 12.0, 100),  # close > high
            ("2022-12-21", 10.0, 11.0, 9.0, 8.0, 100),   # close < low
            ("2022-12-22", 10.0, 11.0, 9.0, 10.0, 100),  # fine
        ])
        self.assertEqual(C.impossible_bars(df),
                         ["2022-12-19", "2022-12-20", "2022-12-21"])

    def test_four_ulp_rounding_is_tolerated(self):
        # Adjusted prices can put close a hair above high; 4 ULPs is fine.
        hi = 11.0
        df = _frame([
            ("2022-12-19", 10.0, hi, 9.0, hi + 2 * np.spacing(hi), 100),
        ])
        self.assertEqual(C.impossible_bars(df), [])

    def test_non_positive_low_is_impossible(self):
        df = _frame([("2022-12-19", 0.0, 1.0, 0.0, 0.5, 100)])
        self.assertEqual(C.impossible_bars(df), ["2022-12-19"])


class WideRange(unittest.TestCase):
    def test_high_over_twice_low_is_flagged(self):
        df = _frame([
            ("2022-12-19", 10.0, 21.0, 10.0, 20.0, 100),
            ("2022-12-20", 10.0, 19.0, 10.0, 18.0, 100),
        ])
        self.assertEqual(C.wide_range_bars(df), ["2022-12-19"])


class Apply(unittest.TestCase):
    def test_apply_drops_only_the_stale_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "XYZ.csv"
            path.write_text(
                "date,open,high,low,close,volume\n"
                "2022-12-19,10.0,11.0,9.5,10.5,1000000\n"
                "2022-12-20,10.5,11.5,10.0,11.0,900000\n"
                "2022-12-21,11.0,11.0,11.0,11.0,100\n"
                "2022-12-22,11.0,11.0,11.0,11.0,50\n",
                encoding="utf-8",
            )
            with patch.object(C, "DATA_DIRS", (tmp,)):
                rep = C.scan()
                self.assertEqual(rep["stale"], {"XYZ": ["2022-12-21", "2022-12-22"]})
                self.assertEqual(C.apply(rep), 2)
            kept = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(kept), 3)
            self.assertTrue(kept[0].startswith("date,"))
            self.assertTrue(kept[-1].startswith("2022-12-20,"))


if __name__ == "__main__":
    unittest.main()
