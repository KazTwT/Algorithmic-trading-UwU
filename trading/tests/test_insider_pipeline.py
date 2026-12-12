"""Tests for PIPE filter in insider_cluster, swapped prices in cluster_backtest, and 1.3-1.4x leverage."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_LOOP = REPO_ROOT / "tools" / "loop"
if str(TOOLS_LOOP) not in sys.path:
    sys.path.insert(0, str(TOOLS_LOOP))

import cluster_backtest as cb  # noqa: E402
import insider_cluster as ic  # noqa: E402
import insider_leverage as il  # noqa: E402
from trading.tests.test_insider_mechanism1 import _make_sec_zip  # noqa: E402


class InsiderPipelineTests(unittest.TestCase):
    def test_process_quarter_pipe_filter(self) -> None:
        """insider_cluster.process_quarter excludes PIPE footnotes, indirects, and joint filings."""
        with tempfile.TemporaryDirectory() as tmp:
            zp = Path(tmp) / "2024q1.zip"
            _make_sec_zip(
                zp,
                submissions=[
                    {
                        "ACCESSION_NUMBER": "OK-1",
                        "FILING_DATE": "10-JAN-2024",
                        "ISSUERCIK": "1",
                        "ISSUERTRADINGSYMBOL": "GOOD",
                    },
                    {
                        "ACCESSION_NUMBER": "PIPE-1",
                        "FILING_DATE": "10-JAN-2024",
                        "ISSUERCIK": "2",
                        "ISSUERTRADINGSYMBOL": "PIPE",
                    },
                    {
                        "ACCESSION_NUMBER": "IND-1",
                        "FILING_DATE": "10-JAN-2024",
                        "ISSUERCIK": "3",
                        "ISSUERTRADINGSYMBOL": "IND",
                    },
                    {
                        "ACCESSION_NUMBER": "JNT-1",
                        "FILING_DATE": "10-JAN-2024",
                        "ISSUERCIK": "4",
                        "ISSUERTRADINGSYMBOL": "JNT",
                    },
                ],
                nonderiv_trans=[
                    {
                        "ACCESSION_NUMBER": "OK-1",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "09-JAN-2024",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "1000",
                        "TRANS_PRICEPERSHARE": "25.0",
                        "TRANS_PRICEPERSHARE_FN": "",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "1000",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                    },
                    {
                        "ACCESSION_NUMBER": "PIPE-1",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "09-JAN-2024",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "1000",
                        "TRANS_PRICEPERSHARE": "25.0",
                        "TRANS_PRICEPERSHARE_FN": "F1",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "1000",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                    },
                    {
                        "ACCESSION_NUMBER": "IND-1",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "09-JAN-2024",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "1000",
                        "TRANS_PRICEPERSHARE": "25.0",
                        "TRANS_PRICEPERSHARE_FN": "",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "1000",
                        "DIRECT_INDIRECT_OWNERSHIP": "I",
                    },
                    {
                        "ACCESSION_NUMBER": "JNT-1",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "09-JAN-2024",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "1000",
                        "TRANS_PRICEPERSHARE": "25.0",
                        "TRANS_PRICEPERSHARE_FN": "",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "1000",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                    },
                ],
                owners=[
                    {
                        "ACCESSION_NUMBER": "OK-1",
                        "RPTOWNERCIK": "101",
                        "RPTOWNERNAME": "Dir",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    },
                    {
                        "ACCESSION_NUMBER": "PIPE-1",
                        "RPTOWNERCIK": "102",
                        "RPTOWNERNAME": "Fund",
                        "RPTOWNER_RELATIONSHIP": "TenPercentOwner",
                        "RPTOWNER_TITLE": "",
                    },
                    {
                        "ACCESSION_NUMBER": "IND-1",
                        "RPTOWNERCIK": "103",
                        "RPTOWNERNAME": "LP",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    },
                    {
                        "ACCESSION_NUMBER": "JNT-1",
                        "RPTOWNERCIK": "104",
                        "RPTOWNERNAME": "A",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    },
                    {
                        "ACCESSION_NUMBER": "JNT-1",
                        "RPTOWNERCIK": "105",
                        "RPTOWNERNAME": "B",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    },
                ],
                footnotes=[
                    {
                        "ACCESSION_NUMBER": "PIPE-1",
                        "FOOTNOTE_ID": "F1",
                        "FOOTNOTE_TXT": "Issued in a private placement transaction.",
                    }
                ],
            )
            clean = ic.process_quarter(zp, filter_pipe=True)
            self.assertEqual(len(clean), 1)
            self.assertEqual(clean.iloc[0]["ticker"], "GOOD")

    def test_cluster_backtest_load_prices_swapped_high_price(self) -> None:
        """cluster_backtest.load_prices picks adjclose over volume when volume < 10*close."""
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            dates = pd.bdate_range("2020-01-02", "2022-06-30")
            close = np.full(len(dates), 7000.0, dtype=np.float64)
            vol = np.linspace(1000.0, 40_000.0, len(dates), dtype=np.float64)
            pd.DataFrame(
                {
                    "date": dates.strftime("%Y-%m-%d"),
                    "open": close,
                    "high": close * 1.01,
                    "low": close * 0.99,
                    "close": close,
                    "adjclose": vol,
                    "volume": close * 0.99,
                }
            ).to_csv(pdir / "NVR.csv", index=False)
            loaded = cb.load_prices(pdir)
            self.assertIn("NVR", loaded)
            self.assertAlmostEqual(float(loaded["NVR"].iloc[-1]), 7000.0 * 0.99, places=2)

    def test_simulate_leverage_13_14_and_margin_call(self) -> None:
        """Leverage sim tracks min_equity_ratio, dates, and triggers margin call below 25%."""
        months = list(pd.date_range("2020-01-31", periods=13, freq="ME"))
        # Mild drawdown (-12% month): 1.3x and 1.4x survive without margin call
        curve_ok = [1.0, 1.05, 0.92, 0.98, 1.08, 1.15, 1.20, 1.25, 1.22, 1.30, 1.35, 1.40, 1.45]
        for exp in (1.3, 1.35, 1.4):
            res = il.simulate_leverage(months, curve_ok, exp, 0.06, 0.25, 0.03)
            self.assertFalse(res["margin_call"])
            self.assertIsNone(res["margin_call_date"])
            self.assertLess(res["min_equity_ratio"], 1.0 / exp)
            self.assertIsNotNone(res["min_equity_date"])

        # Severe crash (-65% month): 1.4x (borrowed = 0.4, equity drops to 0.09 -> ratio ~18% < 25%)
        curve_crash = [1.0, 0.35, 0.50, 0.60]
        res_call = il.simulate_leverage(months[:4], curve_crash, 1.4, 0.06, 0.25, 0.03)
        self.assertTrue(res_call["margin_call"])
        self.assertEqual(res_call["margin_call_date"], "2020-02-29")
        self.assertEqual(res_call["cagr"], -1.0)


if __name__ == "__main__":
    unittest.main()
