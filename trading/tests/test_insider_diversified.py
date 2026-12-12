"""Tests for tools.loop.insider_diversified (causal attribution, 30-50 pos diversification, regime audit)."""

from __future__ import annotations

import json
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

import insider_diversified as div  # noqa: E402
from trading.tests.test_insider_mechanism1 import (  # noqa: E402
    _make_sec_zip,
    _write_price_csv,
)


class InsiderDiversifiedTests(unittest.TestCase):
    def test_causal_portfolio_has_no_same_bar_lookahead(self) -> None:
        """Causal portfolio return on [previous, current] ignores filings/stops revealed at current."""
        dates = pd.bdate_range("2020-01-02", "2022-04-29")
        months = list(pd.date_range("2020-01-31", "2022-03-31", freq="ME"))
        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "prices"
            pdir.mkdir()
            # AAA crashes 50% in final month (months[-2] -> months[-1])
            px_a = np.full(len(dates), 100.0, dtype=np.float64)
            px_a[dates > months[-2]] = 50.0
            # BBB triples in final month (months[-2] -> months[-1]), insider buys ONLY in final month!
            px_b = np.full(len(dates), 100.0, dtype=np.float64)
            px_b[dates > months[-2]] = 300.0
            _write_price_csv(pdir, "AAA", dates, px_a)
            _write_price_csv(pdir, "BBB", dates, px_b)
            prices = div.load_monthly_prices(pdir, min_monthly_bars=2)

            fund = pd.DataFrame(
                [
                    {
                        "ticker": t,
                        "fiscal_year": 2019,
                        "filed": pd.Timestamp("2020-01-15"),
                        "shares": 1_000_000.0,
                        "cfo": 100.0,
                        "net_debt": 50.0,
                        "ebitda": 150.0,
                        "sector": "Tech",
                    }
                    for t in ("AAA", "BBB")
                ]
            )
            # AAA cluster filed at months[0]; BBB cluster filed ONLY at months[-1]
            ins = pd.DataFrame(
                [
                    {"ticker": "AAA", "filing_date": months[0] - pd.Timedelta(days=5), "owner_cik": "1", "value": 50_000.0},
                    {"ticker": "AAA", "filing_date": months[0] - pd.Timedelta(days=3), "owner_cik": "2", "value": 50_000.0},
                    {"ticker": "BBB", "filing_date": months[-1] - pd.Timedelta(days=2), "owner_cik": "3", "value": 50_000.0},
                    {"ticker": "BBB", "filing_date": months[-1] - pd.Timedelta(days=1), "owner_cik": "4", "value": 50_000.0},
                ]
            )
            spec = {
                "buyers": 2,
                "window_days": 60,
                "top_n": 10,
                "max_positions": 10,
                "hold_months": 36,
                "stop_loss": 0.25,
                "use_fundamentals": True,
                "rank_by": "value_over_mcap",
                "min_price": 2.0,
            }
            causal_m = div.run_portfolio(spec, prices, fund, ins, months[0], months[-1], cost=0.0, causal=True)
            buggy_m = div.run_portfolio(spec, prices, fund, ins, months[0], months[-1], cost=0.0, causal=False)
            # Causal: held AAA through the -50% crash at months[-1], never saw BBB before months[-1]
            self.assertAlmostEqual(causal_m["terminal"], 0.5, places=4)
            # Buggy same-bar: dropped AAA at stop-loss and bought BBB before months[-1] move!
            self.assertGreater(buggy_m["terminal"], 1.5)

    def test_diversified_30_to_50_positions_and_cli_json(self) -> None:
        """Broad 40-position portfolio holds >=30 concurrent names and outputs complete JSON."""
        dates = pd.bdate_range("2019-01-02", "2024-12-31")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "prices"
            pdir.mkdir()
            ins_rows = []
            fund_rows = []
            # 55 tickers: 45 rising (+12%/yr), 10 flat benchmark
            for i in range(55):
                t = f"T{i:03d}"
                if i < 45:
                    px = np.linspace(100.0, 175.0, len(dates), dtype=np.float64)
                    # Stagger clusters across 2021-2023 so >=35 active simultaneously in holdout
                    m_dt = pd.Timestamp("2022-01-15") + pd.DateOffset(days=(i % 15) * 15)
                    ins_rows.append({"issuer_cik": str(i), "ticker": t, "filing_date": m_dt.strftime("%Y-%m-%d"), "trans_date": m_dt.strftime("%Y-%m-%d"), "owner_cik": f"A{i}", "relationship": "Director", "title": "", "shares": 500, "price": 100.0, "value": 50_000.0})
                    ins_rows.append({"issuer_cik": str(i), "ticker": t, "filing_date": (m_dt + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), "trans_date": (m_dt + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), "owner_cik": f"B{i}", "relationship": "Officer", "title": "CEO", "shares": 500, "price": 100.0, "value": 50_000.0})
                else:
                    px = np.full(len(dates), 100.0, dtype=np.float64)
                _write_price_csv(pdir, t, dates, px, swap_yahoo_cols=(i % 2 == 0))
                fund_rows.append(
                    {
                        "ticker": t,
                        "fiscal_year": 2020,
                        "filed": "2021-02-15",
                        "nopat": 100.0,
                        "invested_capital": 500.0,
                        "shares": 1_000_000.0,
                        "buyback": 10.0,
                        "cfo": 120.0,
                        "net_income": 90.0,
                        "total_assets": 1000.0,
                        "net_debt": 50.0,
                        "ebitda": 150.0,
                        "sector": "Tech",
                    }
                )
            # Add 5 cluster tickers missing from price dir for survivorship audit
            for m in range(5):
                ins_rows.append({"issuer_cik": f"9{m}", "ticker": f"GONE{m}", "filing_date": "2022-03-10", "trans_date": "2022-03-10", "owner_cik": f"GA{m}", "relationship": "Director", "title": "", "shares": 500, "price": 50.0, "value": 25_000.0})
                ins_rows.append({"issuer_cik": f"9{m}", "ticker": f"GONE{m}", "filing_date": "2022-03-12", "trans_date": "2022-03-12", "owner_cik": f"GB{m}", "relationship": "Officer", "title": "CEO", "shares": 500, "price": 50.0, "value": 25_000.0})

            fund_path = root / "annual.csv"
            pd.DataFrame(fund_rows).to_csv(fund_path, index=False)
            ins_path = root / "insiders.csv.gz"
            pd.DataFrame(ins_rows).to_csv(ins_path, index=False, compression="gzip")
            out_path = root / "diversified.json"

            rc = div.main(
                [
                    "--prices", str(pdir),
                    "--fundamentals", str(fund_path),
                    "--insiders", str(ins_path),
                    "--champion", str(root / "no_champ.json"),
                    "--out", str(out_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "RAN")
            self.assertFalse(payload["edge_capacity_check"]["can_5_7pct_excess_reach_30_40_cagr_at_1x"])

            by_name = {v["variant"]: v for v in payload["variants"]}
            self.assertIn("DIV-40-BROAD", by_name)
            div40 = by_name["DIV-40-BROAD"]
            self.assertGreaterEqual(div40["holdout"]["max_names"], 30)
            self.assertGreater(div40["holdout"]["cagr"], 0.0)
            hold_es = payload["event_study_by_regime"]["holdout_formed_2022_2023"]
            self.assertGreater(hold_es["missing_price_or_bar_events"], 0)
            surv = payload["survivorship_audit"]
            self.assertFalse(surv["includes_delisted_and_failed_names"])
            self.assertTrue(surv["survivorship_biased"])
            self.assertEqual(
                surv["clean_sec_cluster_coverage_holdout_2022_2024"]["distinct_missing_tickers"],
                5,
            )
            self.assertGreater(
                payload["benchmark_reconciliation"]["yahoo_csv_swap_audit"][
                    "swapped_against_naive_col6_count"
                ],
                0,
            )

    def test_single_exclusion_ablations_and_delisted_detection(self) -> None:
        """PIPE footnotes, Direct D, single-owner, and early-delisted tickers are isolated separately."""
        dates = pd.bdate_range("2019-01-02", "2024-12-31")
        delist_dates = pd.bdate_range("2019-01-02", "2023-06-30")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdir = root / "prices"
            zdir = root / "zips"
            pdir.mkdir()
            zdir.mkdir()
            for t in ("PURE", "PIPEF", "INDR", "JNT"):
                _write_price_csv(pdir, t, dates, np.full(len(dates), 50.0, dtype=np.float64))
            _write_price_csv(pdir, "FAIL", delist_dates, np.linspace(50.0, 5.0, len(delist_dates)))
            fund = pd.DataFrame(
                [
                    {
                        "ticker": t,
                        "fiscal_year": 2020,
                        "filed": "2021-01-15",
                        "nopat": 50.0,
                        "invested_capital": 250.0,
                        "shares": 1_000_000.0,
                        "buyback": 5.0,
                        "cfo": 60.0,
                        "net_income": 40.0,
                        "total_assets": 500.0,
                        "net_debt": 20.0,
                        "ebitda": 80.0,
                        "sector": "Tech",
                    }
                    for t in ("PURE", "PIPEF", "INDR", "JNT", "FAIL")
                ]
            )
            fund.to_csv(root / "annual.csv", index=False)

            subs = []
            txs = []
            owners = []
            footnotes = [
                {"ACCESSION_NUMBER": "P-1", "FOOTNOTE_ID": "FN1", "FOOTNOTE_TXT": "Acquired via private placement."},
                {"ACCESSION_NUMBER": "P-2", "FOOTNOTE_ID": "FN1", "FOOTNOTE_TXT": "Acquired via private placement."},
            ]
            specs = [
                ("PURE", "OK", "D", "O1", ""),
                ("PIPEF", "P", "D", "O2", "FN1"),
                ("INDR", "IN", "I", "O3", ""),
                ("JNT", "JN", "D", "O4", ""),
            ]
            for ticker, prefix, d_i, cik_base, fn in specs:
                for k in (1, 2):
                    acc = f"{prefix}-{k}"
                    subs.append({"ACCESSION_NUMBER": acc, "FILING_DATE": "10-JAN-2022", "ISSUERCIK": ticker, "ISSUERTRADINGSYMBOL": ticker})
                    txs.append({
                        "ACCESSION_NUMBER": acc,
                        "NONDERIV_TRANS_SK": str(k),
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "09-JAN-2022",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "1000",
                        "TRANS_PRICEPERSHARE": "25.0",
                        "TRANS_PRICEPERSHARE_FN": fn,
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "1000",
                        "DIRECT_INDIRECT_OWNERSHIP": d_i,
                    })
                    owners.append({"ACCESSION_NUMBER": acc, "RPTOWNERCIK": f"{cik_base}{k}", "RPTOWNERNAME": "Owner", "RPTOWNER_RELATIONSHIP": "Officer", "RPTOWNER_TITLE": "CEO"})
                    if ticker == "JNT":
                        owners.append({"ACCESSION_NUMBER": acc, "RPTOWNERCIK": f"{cik_base}{k}B", "RPTOWNERNAME": "CoOwner", "RPTOWNER_RELATIONSHIP": "Director", "RPTOWNER_TITLE": ""})
            _make_sec_zip(zdir / "2022q1.zip", submissions=subs, nonderiv_trans=txs, owners=owners, footnotes=footnotes)

            clean_ins = pd.DataFrame(
                [
                    {"issuer_cik": "PURE", "ticker": "PURE", "filing_date": "2022-01-10", "trans_date": "2022-01-09", "owner_cik": "O11", "relationship": "Officer", "title": "CEO", "shares": 1000, "price": 25.0, "value": 25_000.0},
                    {"issuer_cik": "PURE", "ticker": "PURE", "filing_date": "2022-01-10", "trans_date": "2022-01-09", "owner_cik": "O12", "relationship": "Officer", "title": "CFO", "shares": 1000, "price": 25.0, "value": 25_000.0},
                ]
            )
            clean_ins.to_csv(root / "clean.csv.gz", index=False, compression="gzip")
            out_path = root / "out.json"
            rc = div.main(
                [
                    "--prices", str(pdir),
                    "--fundamentals", str(root / "annual.csv"),
                    "--insiders", str(root / "clean.csv.gz"),
                    "--raw-insiders", str(root / "clean.csv.gz"),
                    "--zips", str(zdir),
                    "--champion", str(root / "none.json"),
                    "--out", str(out_path),
                ]
            )
            self.assertEqual(rc, 0)
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(payload["survivorship_audit"]["includes_delisted_and_failed_names"])
            self.assertEqual(payload["survivorship_audit"]["tickers_ending_before_2024_06"], 1)
            stages = {row["stage"]: row for row in payload["ablation_matrix"]}
            self.assertEqual(stages["2_raw_p_zip_reingest"]["insiders_rows"], 10)
            self.assertEqual(stages["3_pipe_footnotes_only"]["insiders_rows"], 8)
            self.assertEqual(stages["4_direct_ownership_only"]["insiders_rows"], 8)
            self.assertEqual(stages["5_single_owner_only"]["insiders_rows"], 6)
            self.assertEqual(stages["8_clean_panel_causal"]["insiders_rows"], 2)


if __name__ == "__main__":
    unittest.main()
