"""Tests for tools.loop.insider_mechanism1 (Task 1 audit, Task 2 event study, Task 3 overlay)."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_LOOP = REPO_ROOT / "tools" / "loop"
if str(TOOLS_LOOP) not in sys.path:
    sys.path.insert(0, str(TOOLS_LOOP))

import insider_mechanism1 as m1  # noqa: E402


def _make_sec_zip(
    zip_path: Path,
    *,
    submissions: list[dict[str, str]],
    nonderiv_trans: list[dict[str, str]],
    owners: list[dict[str, str]],
    footnotes: list[dict[str, str]],
) -> None:
    def _to_tsv(rows: list[dict[str, str]], default_cols: list[str]) -> str:
        cols = list(rows[0].keys()) if rows else default_cols
        buf = io.StringIO()
        buf.write("\t".join(cols) + "\n")
        for row in rows:
            buf.write("\t".join(str(row.get(c, "")) for c in cols) + "\n")
        return buf.getvalue()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "SUBMISSION.tsv",
            _to_tsv(
                submissions,
                ["ACCESSION_NUMBER", "FILING_DATE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"],
            ),
        )
        zf.writestr(
            "NONDERIV_TRANS.tsv",
            _to_tsv(
                nonderiv_trans,
                [
                    "ACCESSION_NUMBER",
                    "NONDERIV_TRANS_SK",
                    "SECURITY_TITLE",
                    "TRANS_DATE",
                    "TRANS_FORM_TYPE",
                    "TRANS_CODE",
                    "TRANS_SHARES",
                    "TRANS_PRICEPERSHARE",
                    "TRANS_PRICEPERSHARE_FN",
                    "TRANS_ACQUIRED_DISP_CD",
                    "SHRS_OWND_FOLWNG_TRANS",
                    "DIRECT_INDIRECT_OWNERSHIP",
                ],
            ),
        )
        zf.writestr(
            "REPORTINGOWNER.tsv",
            _to_tsv(
                owners,
                [
                    "ACCESSION_NUMBER",
                    "RPTOWNERCIK",
                    "RPTOWNERNAME",
                    "RPTOWNER_RELATIONSHIP",
                    "RPTOWNER_TITLE",
                ],
            ),
        )
        zf.writestr(
            "FOOTNOTES.tsv",
            _to_tsv(footnotes, ["ACCESSION_NUMBER", "FOOTNOTE_ID", "FOOTNOTE_TXT"]),
        )


def _write_price_csv(
    directory: Path,
    ticker: str,
    dates: pd.DatetimeIndex,
    closes: np.ndarray[tuple[int, ...], np.dtype[np.float64]],
    *,
    opens: np.ndarray[tuple[int, ...], np.dtype[np.float64]] | None = None,
    adjcloses: np.ndarray[tuple[int, ...], np.dtype[np.float64]] | None = None,
    swap_yahoo_cols: bool = False,
) -> None:
    opens_arr = closes if opens is None else opens
    adj_arr = closes if adjcloses is None else adjcloses
    vols = np.full(len(dates), 2_000_000, dtype=np.int64)
    if swap_yahoo_cols:
        # Mimics yahoo_universe.py header ("adjclose,volume") with swapped columns
        df = pd.DataFrame(
            {
                "date": dates.strftime("%Y-%m-%d"),
                "open": opens_arr,
                "high": np.maximum(opens_arr, closes) * 1.01,
                "low": np.minimum(opens_arr, closes) * 0.99,
                "close": closes,
                "adjclose": vols,
                "volume": adj_arr,
            }
        )
    else:
        df = pd.DataFrame(
            {
                "date": dates.strftime("%Y-%m-%d"),
                "open": opens_arr,
                "high": np.maximum(opens_arr, closes) * 1.01,
                "low": np.minimum(opens_arr, closes) * 0.99,
                "close": closes,
                "volume": vols,
                "adjclose": adj_arr,
            }
        )
    df.to_csv(directory / f"{ticker}.csv", index=False)


def _make_base_price_universe(
    price_dir: Path,
    dates: pd.DatetimeIndex,
    tickers: list[str],
    base_price: float = 100.0,
) -> None:
    for i, t in enumerate(tickers):
        drift = np.linspace(0.0, 0.05 + 0.01 * (i % 3), len(dates), dtype=np.float64)
        px = np.asarray(base_price * (1.0 + drift), dtype=np.float64)
        _write_price_csv(price_dir, t, dates, px, swap_yahoo_cols=(i % 2 == 0))


class InsiderMechanism1Tests(unittest.TestCase):
    def test_ingest_and_footnote_and_joint_exclusions(self) -> None:
        """All 7 footnote patterns, joint filings, and ownership/disp codes are audited."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zips_dir = root / "_zips"
            zips_dir.mkdir()
            price_dir = root / "prices"
            price_dir.mkdir()

            dates = pd.bdate_range("2020-01-02", "2022-06-30")
            _make_base_price_universe(
                price_dir, dates, ["GOOD", "PRIV", "SUBS", "RGHT", "OUTR", "NOTO", "AFFL", "REPU", "JNT"]
            )

            subs = []
            trans = []
            owners = []
            fns = []

            def add_case(
                idx: int,
                ticker: str,
                *,
                trans_code: str = "P",
                acq_disp: str = "A",
                direct_ind: str = "D",
                fn_id: str = "",
                fn_txt: str = "",
                owner_ciks: tuple[str, ...] = ("1001",),
                shares: str = "1000",
                price: str = "50.0",
                duplicate_owner_row: bool = False,
            ) -> None:
                acc = f"ACC-{idx:04d}"
                subs.append(
                    {
                        "ACCESSION_NUMBER": acc,
                        "FILING_DATE": "15-JAN-2020",
                        "ISSUERCIK": f"900{idx}",
                        "ISSUERTRADINGSYMBOL": ticker,
                    }
                )
                trans.append(
                    {
                        "ACCESSION_NUMBER": acc,
                        "NONDERIV_TRANS_SK": f"SK-{idx}",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "14-JAN-2020",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": trans_code,
                        "TRANS_SHARES": shares,
                        "TRANS_PRICEPERSHARE": price,
                        "TRANS_PRICEPERSHARE_FN": fn_id,
                        "TRANS_ACQUIRED_DISP_CD": acq_disp,
                        "SHRS_OWND_FOLWNG_TRANS": "5000",
                        "DIRECT_INDIRECT_OWNERSHIP": direct_ind,
                    }
                )
                for oc in owner_ciks:
                    row = {
                        "ACCESSION_NUMBER": acc,
                        "RPTOWNERCIK": oc,
                        "RPTOWNERNAME": f"Owner {oc}",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    }
                    owners.append(row)
                    if duplicate_owner_row:
                        owners.append(dict(row))
                if fn_id and fn_txt:
                    fns.append(
                        {"ACCESSION_NUMBER": acc, "FOOTNOTE_ID": fn_id, "FOOTNOTE_TXT": fn_txt}
                    )

            # 1 good clean purchase (even with duplicate REPORTINGOWNER row deduplicated)
            add_case(1, "GOOD", duplicate_owner_row=True)
            # Disallowed code / disp / ownership / joint / bounds
            add_case(2, "GOOD", trans_code="S")
            add_case(3, "GOOD", acq_disp="D")
            add_case(4, "GOOD", direct_ind="I")
            add_case(5, "JNT", owner_ciks=("1001", "1002"))
            add_case(6, "GOOD", shares="100", price="50.0")  # $5k < $10k
            # All 7 footnote exclusion phrases (mixed case)
            add_case(7, "PRIV", fn_id="F1", fn_txt="Purchased in a Private Placement offering.")
            add_case(8, "SUBS", fn_id="F1", fn_txt="Pursuant to a SUBSCRIPTION AGREEMENT.")
            add_case(9, "RGHT", fn_id="F1", fn_txt="Acquired in a Rights Offering by issuer.")
            add_case(10, "OUTR", fn_id="F1", fn_txt="Price was OUTSIDE THE RANGE reported.")
            add_case(11, "NOTO", fn_id="F1", fn_txt="Transaction NOT in the Open Market.")
            add_case(12, "AFFL", fn_id="F1", fn_txt="Executed as an affiliate purchase block.")
            add_case(13, "REPU", fn_id="F1", fn_txt="Part of an Issuer Repurchase program.")

            zip_path = zips_dir / "2020q1_form345.zip"
            _make_sec_zip(
                zip_path,
                submissions=subs,
                nonderiv_trans=trans,
                owners=owners,
                footnotes=fns,
            )

            raw_df, info = m1.load_extended_insiders(zips_dir, None)
            self.assertIsNotNone(raw_df)
            assert raw_df is not None
            self.assertEqual(info["source"], "zips")
            # 12 single-owner rows + 2 joint-owner rows = 14 rows (duplicate owner row on #1 deduped)
            self.assertEqual(len(raw_df), 14)

            prices = m1.load_daily_prices(price_dir)
            audit_payload, clean = m1.run_audit(
                raw_df,
                None,
                prices,
                start="2020-01-31",
                end="2021-05-31",
                min_market_tickers=2,
                min_event_tickers=1,
            )
            self.assertEqual(audit_payload["status"], "RAN")
            self.assertEqual(len(clean), 1)
            self.assertEqual(clean.iloc[0]["ticker"], "GOOD")
            pa = audit_payload["panel_audit"]
            self.assertEqual(pa["dropped_trans_code_not_p"], 1)
            self.assertEqual(pa["dropped_not_acquired_a"], 1)
            self.assertEqual(pa["dropped_not_direct_d"], 1)
            self.assertEqual(pa["dropped_joint_or_multi_owner"], 2)
            self.assertEqual(pa["dropped_footnote_total"], 7)
            self.assertEqual(pa["dropped_value_out_of_bounds"], 1)
            for pat in m1.FOOTNOTE_EXCLUSION_PATTERNS:
                self.assertEqual(pa["dropped_footnote_by_keyword_sequential"][pat], 1)

    def test_vwap_split_adjustment_and_price_ratio_qualification(self) -> None:
        """Multi-line filing VWAP, split adjustment via prices, ownership >=10%, and close < VWAP1."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            price_dir = root / "prices"
            price_dir.mkdir()
            dates = pd.bdate_range("2020-01-02", "2021-06-30")

            # Simulate a 4:1 split in Yahoo series: pre-split raw $100 -> series $25.0
            # Event 1 trans_date = 2020-02-03 (bar 22): series close = 25.0, raw VWAP1 = 100.0 -> adj 25.0
            # Event 2 trans_date = 2020-02-20 (bar 35, 12 sessions after filing1): post-split series close = 23.0
            # Multi-line Event 2 fills: 1000 @ $22.00 + 2000 @ $24.00 => VWAP2 = $70,000 / 3,000 = $23.333 <= 0.95*25=23.75
            closes: np.ndarray[tuple[int, ...], np.dtype[np.float64]] = np.full(
                len(dates), 25.0, dtype=np.float64
            )
            closes[35] = 23.0  # trans_date_2 close
            closes[36] = 24.5  # filing_date_2 close (< 25.0 adj VWAP1!)
            closes[37:] = 30.0
            _write_price_csv(price_dir, "SPLT", dates, closes)
            _write_price_csv(price_dir, "FAIL", dates, closes)
            _write_price_csv(price_dir, "BENCH", dates, np.full(len(dates), 50.0, dtype=np.float64))

            prices = m1.load_daily_prices(price_dir)
            cal = m1.build_trading_calendar(prices)

            def make_row(
                acc: str,
                sk: str,
                ticker: str,
                owner: str,
                rel: str,
                tdate: pd.Timestamp,
                fdate: pd.Timestamp,
                shares: float,
                price: float,
                post_shares: float,
            ) -> dict[str, object]:
                return {
                    "ACCESSION_NUMBER": acc,
                    "NONDERIV_TRANS_SK": sk,
                    "issuer_cik": "10",
                    "ticker": ticker,
                    "filing_date": fdate,
                    "trans_date": tdate,
                    "RPTOWNERCIK": owner,
                    "owner_cik": owner,
                    "RPTOWNERNAME": f"Person {owner}",
                    "RPTOWNER_RELATIONSHIP": rel,
                    "relationship": rel,
                    "RPTOWNER_TITLE": "",
                    "title": "",
                    "DIRECT_INDIRECT_OWNERSHIP": "D",
                    "SHRS_OWND_FOLWNG_TRANS": post_shares,
                    "TRANS_ACQUIRED_DISP_CD": "A",
                    "TRANS_FORM_TYPE": "4",
                    "TRANS_CODE": "P",
                    "SECURITY_TITLE": "Common Stock",
                    "shares": shares,
                    "price": price,
                    "value": shares * price,
                    "FOOTNOTE_TEXT": "",
                    "accession_owner_count": 1,
                }

            rows = [
                # SPLT passes: Director-not-Officer buys $30k pre-split @ $100
                make_row("A1", "1", "SPLT", "D1", "Director", dates[22], dates[23], 300, 100.0, 300),
                # Officer buys two fills (VWAP = 23.333 <= 0.95 * 25.0 = 23.75), new position (prior=0)
                make_row("A2", "1", "SPLT", "O1", "Officer", dates[35], dates[36], 1000, 22.0, 1000),
                make_row("A2", "2", "SPLT", "O1", "Officer", dates[35], dates[36], 2000, 24.0, 3000),
                # FAIL1: VWAP2 = 24.0 > 0.95 * 25.0 (23.75) -> fails 95% check
                make_row("B1", "1", "FAIL", "D2", "Director", dates[22], dates[23], 300, 100.0, 300),
                make_row("B2", "1", "FAIL", "O2", "Officer", dates[35], dates[36], 2500, 24.0, 2500),
                # FAIL2: Ownership increase < 10% (prior 100_000, bought 3_000 -> +3%)
                make_row("B3", "1", "FAIL", "O3", "Officer", dates[35], dates[36], 3000, 22.0, 103_000),
                # FAIL3: First owner is Director,Officer -> excluded from Event 1
                make_row("B4", "1", "FAIL", "D4", "Director,Officer", dates[22], dates[23], 300, 100.0, 300),
            ]
            clean = pd.DataFrame(rows)
            filings = m1.aggregate_filings(clean)
            signals, _ = m1.detect_mechanism1_signals(filings, prices, cal)
            self.assertEqual(len(signals), 1)
            sig = signals[0]
            self.assertEqual(sig.ticker, "SPLT")
            self.assertAlmostEqual(sig.first_vwap_adj, 25.0, places=4)
            self.assertAlmostEqual(sig.second_vwap_adj, 70_000.0 / 3_000.0, places=4)
            self.assertEqual(sig.entry_date, dates[37])

    def test_2_to_40_session_window_boundaries_and_lag(self) -> None:
        """Exact 2..40 trading session window and <=3 session filing lag enforcement."""
        with tempfile.TemporaryDirectory() as tmp:
            price_dir = Path(tmp) / "prices"
            price_dir.mkdir()
            dates = pd.bdate_range("2021-01-04", "2021-10-29")
            closes: np.ndarray[tuple[int, ...], np.dtype[np.float64]] = np.full(
                len(dates), 100.0, dtype=np.float64
            )
            closes[5:] = 90.0  # Keep second purchase and filing close <= 95% of 100
            _write_price_csv(price_dir, "WIN", dates, closes)
            prices = m1.load_daily_prices(price_dir)
            cal = m1.build_trading_calendar(prices)

            # First filing at dates[10] (trans_date dates[9], lag=1)
            # Test gaps 1, 2, 40, 41, plus lag=4 rejection
            cases = [
                ("GAP1", 11, 11, False),
                ("GAP2", 12, 12, True),
                ("GAP40", 50, 50, True),
                ("GAP41", 51, 51, False),
                ("LAG4", 20, 24, False),
            ]
            for name, td_idx, fd_idx, expected in cases:
                ticker = name
                _write_price_csv(price_dir, ticker, dates, closes)
                p = m1.load_daily_prices(price_dir)
                c = m1.build_trading_calendar(p)
                clean = pd.DataFrame(
                    [
                        {
                            "ACCESSION_NUMBER": f"{name}-1",
                            "NONDERIV_TRANS_SK": "1",
                            "issuer_cik": "1",
                            "ticker": ticker,
                            "filing_date": dates[10],
                            "trans_date": dates[9],
                            "RPTOWNERCIK": "D1",
                            "owner_cik": "D1",
                            "RPTOWNERNAME": "Dir",
                            "RPTOWNER_RELATIONSHIP": "Director",
                            "RPTOWNER_TITLE": "",
                            "DIRECT_INDIRECT_OWNERSHIP": "D",
                            "SHRS_OWND_FOLWNG_TRANS": 500.0,
                            "TRANS_ACQUIRED_DISP_CD": "A",
                            "TRANS_FORM_TYPE": "4",
                            "TRANS_CODE": "P",
                            "SECURITY_TITLE": "Common Stock",
                            "shares": 300.0,
                            "price": 100.0,
                            "value": 30_000.0,
                            "FOOTNOTE_TEXT": "",
                            "accession_owner_count": 1,
                        },
                        {
                            "ACCESSION_NUMBER": f"{name}-2",
                            "NONDERIV_TRANS_SK": "1",
                            "issuer_cik": "1",
                            "ticker": ticker,
                            "filing_date": dates[fd_idx],
                            "trans_date": dates[td_idx],
                            "RPTOWNERCIK": "O1",
                            "owner_cik": "O1",
                            "RPTOWNERNAME": "Off",
                            "RPTOWNER_RELATIONSHIP": "Officer",
                            "RPTOWNER_TITLE": "CEO",
                            "DIRECT_INDIRECT_OWNERSHIP": "D",
                            "SHRS_OWND_FOLWNG_TRANS": 11_000.0,
                            "TRANS_ACQUIRED_DISP_CD": "A",
                            "TRANS_FORM_TYPE": "4",
                            "TRANS_CODE": "P",
                            "SECURITY_TITLE": "Common Stock",
                            "shares": 1_000.0,  # prior=10_000, +10% exactly
                            "price": 90.0,
                            "value": 90_000.0,
                            "FOOTNOTE_TEXT": "",
                            "accession_owner_count": 1,
                        },
                    ]
                )
                sigs, _ = m1.detect_mechanism1_signals(m1.aggregate_filings(clean), p, c)
                self.assertEqual(len(sigs) == 1, expected, f"failed for {name}")

    def test_no_future_data_used_for_signal_generation(self) -> None:
        """Signals at entry_date are invariant to future filings and price changes after entry_date."""
        with tempfile.TemporaryDirectory() as tmp:
            price_dir = Path(tmp) / "prices"
            price_dir.mkdir()
            dates = pd.bdate_range("2021-01-04", "2022-06-30")

            # Second filing at dates[25] -> entry_date = dates[26]
            closes_base: np.ndarray[tuple[int, ...], np.dtype[np.float64]] = np.full(
                len(dates), 100.0, dtype=np.float64
            )
            closes_base[15:] = 90.0
            closes_base[27:] = 150.0  # post-entry prices

            # 1) Truncated universe ending exactly at entry_date (dates[:27])
            trunc_dates = dates[:27]
            _write_price_csv(price_dir, "ABC", trunc_dates, closes_base[:27])
            _write_price_csv(
                price_dir, "XYZ", trunc_dates, np.full(len(trunc_dates), 50.0, dtype=np.float64)
            )
            prices_trunc = m1.load_daily_prices(price_dir)
            cal_trunc = m1.build_trading_calendar(prices_trunc)

            rows_past = [
                {
                    "ACCESSION_NUMBER": "F1",
                    "NONDERIV_TRANS_SK": "1",
                    "issuer_cik": "1",
                    "ticker": "ABC",
                    "filing_date": dates[10],
                    "trans_date": dates[9],
                    "RPTOWNERCIK": "D1",
                    "owner_cik": "D1",
                    "RPTOWNERNAME": "Dir",
                    "RPTOWNER_RELATIONSHIP": "Director",
                    "RPTOWNER_TITLE": "",
                    "DIRECT_INDIRECT_OWNERSHIP": "D",
                    "SHRS_OWND_FOLWNG_TRANS": 300.0,
                    "TRANS_ACQUIRED_DISP_CD": "A",
                    "TRANS_FORM_TYPE": "4",
                    "TRANS_CODE": "P",
                    "SECURITY_TITLE": "Common Stock",
                    "shares": 300.0,
                    "price": 100.0,
                    "value": 30_000.0,
                    "FOOTNOTE_TEXT": "",
                    "accession_owner_count": 1,
                },
                {
                    "ACCESSION_NUMBER": "F2",
                    "NONDERIV_TRANS_SK": "1",
                    "issuer_cik": "1",
                    "ticker": "ABC",
                    "filing_date": dates[25],
                    "trans_date": dates[24],
                    "RPTOWNERCIK": "O1",
                    "owner_cik": "O1",
                    "RPTOWNERNAME": "Off",
                    "RPTOWNER_RELATIONSHIP": "Officer",
                    "RPTOWNER_TITLE": "CFO",
                    "DIRECT_INDIRECT_OWNERSHIP": "D",
                    "SHRS_OWND_FOLWNG_TRANS": 700.0,
                    "TRANS_ACQUIRED_DISP_CD": "A",
                    "TRANS_FORM_TYPE": "4",
                    "TRANS_CODE": "P",
                    "SECURITY_TITLE": "Common Stock",
                    "shares": 700.0,
                    "price": 90.0,
                    "value": 63_000.0,
                    "FOOTNOTE_TEXT": "",
                    "accession_owner_count": 1,
                },
            ]
            sigs_trunc, _ = m1.detect_mechanism1_signals(
                m1.aggregate_filings(pd.DataFrame(rows_past)), prices_trunc, cal_trunc
            )
            self.assertEqual(len(sigs_trunc), 1)

            # 2) Full universe with dramatic post-entry prices and additional future filings
            closes_mutated = np.asarray(closes_base.copy(), dtype=np.float64)
            closes_mutated[27:] = 500.0
            _write_price_csv(price_dir, "ABC", dates, closes_mutated)
            _write_price_csv(price_dir, "XYZ", dates, np.full(len(dates), 50.0, dtype=np.float64))
            prices_full = m1.load_daily_prices(price_dir)
            cal_full = m1.build_trading_calendar(prices_full)

            rows_with_future = rows_past + [
                {
                    **rows_past[1],
                    "ACCESSION_NUMBER": "F3",
                    "filing_date": dates[35],
                    "trans_date": dates[34],
                    "RPTOWNERCIK": "O2",
                    "owner_cik": "O2",
                    "price": 80.0,
                    "value": 56_000.0,
                }
            ]
            sigs_full, _ = m1.detect_mechanism1_signals(
                m1.aggregate_filings(pd.DataFrame(rows_with_future)), prices_full, cal_full
            )
            sigs_before_cutoff = [s for s in sigs_full if s.entry_date <= dates[26]]
            self.assertEqual(sigs_before_cutoff, sigs_trunc)

    def test_survivorship_delisting_and_portfolio_constraints(self) -> None:
        """Survivorship missing-price audit, delisting exit, 31-day re-entry ban, and CLI JSONs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zips_dir = root / "_zips"
            zips_dir.mkdir()
            price_dir = root / "prices"
            price_dir.mkdir()
            out_dir = root / "results"
            out_dir.mkdir()

            dates = pd.bdate_range("2019-01-02", "2023-12-29")
            # DEAD delists mid-2020; LIVE trades entire span; MISS has no price CSV
            live_px: np.ndarray[tuple[int, ...], np.dtype[np.float64]] = np.linspace(
                100.0, 130.0, len(dates), dtype=np.float64
            )
            live_px[130:170] = 90.0
            _write_price_csv(price_dir, "LIVE", dates, live_px)
            dead_dates = dates[:350]
            dead_px: np.ndarray[tuple[int, ...], np.dtype[np.float64]] = np.full(
                len(dead_dates), 100.0, dtype=np.float64
            )
            dead_px[130:170] = 90.0
            dead_px[250:] = 60.0
            _write_price_csv(price_dir, "DEAD", dead_dates, dead_px)
            _write_price_csv(price_dir, "UNIV", dates, np.full(len(dates), 50.0, dtype=np.float64))

            fund_path = root / "annual.csv"
            pd.DataFrame(
                [
                    {
                        "ticker": "LIVE",
                        "fiscal_year": 2018,
                        "filed": "2019-02-15",
                        "nopat": 100.0,
                        "invested_capital": 500.0,
                        "shares": 10_000_000.0,
                        "buyback": 10.0,
                        "cfo": 120.0,
                        "net_income": 90.0,
                        "total_assets": 1000.0,
                        "net_debt": 50.0,
                        "ebitda": 150.0,
                        "sector": "Tech",
                    },
                    {
                        "ticker": "DEAD",
                        "fiscal_year": 2018,
                        "filed": "2019-02-15",
                        "nopat": 100.0,
                        "invested_capital": 500.0,
                        "shares": 10_000_000.0,
                        "buyback": 10.0,
                        "cfo": 120.0,
                        "net_income": 90.0,
                        "total_assets": 1000.0,
                        "net_debt": 50.0,
                        "ebitda": 150.0,
                        "sector": "Tech",
                    },
                ]
            ).to_csv(fund_path, index=False)

            subs, trans, owners = [], [], []
            pairs = [
                ("L1", "LIVE", dates[120], dates[121], dates[140], dates[141]),
                ("D1", "DEAD", dates[120], dates[121], dates[140], dates[141]),
                ("M1", "MISS", dates[120], dates[121], dates[140], dates[141]),
            ]
            for tag, tkr, td1, fd1, td2, fd2 in pairs:
                subs.extend(
                    [
                        {
                            "ACCESSION_NUMBER": f"{tag}-1",
                            "FILING_DATE": fd1.strftime("%d-%b-%Y").upper(),
                            "ISSUERCIK": "1",
                            "ISSUERTRADINGSYMBOL": tkr,
                        },
                        {
                            "ACCESSION_NUMBER": f"{tag}-2",
                            "FILING_DATE": fd2.strftime("%d-%b-%Y").upper(),
                            "ISSUERCIK": "1",
                            "ISSUERTRADINGSYMBOL": tkr,
                        },
                    ]
                )
                trans.extend(
                    [
                        {
                            "ACCESSION_NUMBER": f"{tag}-1",
                            "NONDERIV_TRANS_SK": "1",
                            "SECURITY_TITLE": "Common Stock",
                            "TRANS_DATE": td1.strftime("%d-%b-%Y").upper(),
                            "TRANS_FORM_TYPE": "4",
                            "TRANS_CODE": "P",
                            "TRANS_SHARES": "300",
                            "TRANS_PRICEPERSHARE": "100.0",
                            "TRANS_PRICEPERSHARE_FN": "",
                            "TRANS_ACQUIRED_DISP_CD": "A",
                            "SHRS_OWND_FOLWNG_TRANS": "300",
                            "DIRECT_INDIRECT_OWNERSHIP": "D",
                        },
                        {
                            "ACCESSION_NUMBER": f"{tag}-2",
                            "NONDERIV_TRANS_SK": "1",
                            "SECURITY_TITLE": "Common Stock",
                            "TRANS_DATE": td2.strftime("%d-%b-%Y").upper(),
                            "TRANS_FORM_TYPE": "4",
                            "TRANS_CODE": "P",
                            "TRANS_SHARES": "700",
                            "TRANS_PRICEPERSHARE": "90.0",
                            "TRANS_PRICEPERSHARE_FN": "",
                            "TRANS_ACQUIRED_DISP_CD": "A",
                            "SHRS_OWND_FOLWNG_TRANS": "700",
                            "DIRECT_INDIRECT_OWNERSHIP": "D",
                        },
                    ]
                )
                owners.extend(
                    [
                        {
                            "ACCESSION_NUMBER": f"{tag}-1",
                            "RPTOWNERCIK": "111",
                            "RPTOWNERNAME": "Dir",
                            "RPTOWNER_RELATIONSHIP": "Director",
                            "RPTOWNER_TITLE": "",
                        },
                        {
                            "ACCESSION_NUMBER": f"{tag}-2",
                            "RPTOWNERCIK": "222",
                            "RPTOWNERNAME": "Off",
                            "RPTOWNER_RELATIONSHIP": "Officer",
                            "RPTOWNER_TITLE": "CEO",
                        },
                    ]
                )

            _make_sec_zip(
                zips_dir / "2019q2.zip",
                submissions=subs,
                nonderiv_trans=trans,
                owners=owners,
                footnotes=[],
            )

            audit_out = out_dir / "insider_audit.json"
            event_out = out_dir / "mechanism1_event.json"
            port_out = out_dir / "mechanism1_portfolio.json"
            rc = m1.main(
                [
                    "--prices", str(price_dir),
                    "--fundamentals", str(fund_path),
                    "--insiders", str(root / "missing_legacy.csv.gz"),
                    "--zips", str(zips_dir),
                    "--quarters", str(root / "empty_q"),
                    "--champion", str(root / "missing_champ.json"),
                    "--audit-out", str(audit_out),
                    "--event-out", str(event_out),
                    "--portfolio-out", str(port_out),
                ]
            )
            self.assertEqual(rc, 0)

            ev = json.loads(event_out.read_text(encoding="utf-8"))
            self.assertEqual(ev["status"], "RAN")
            self.assertEqual(ev["event_counts"]["total_qualifying_signals"], 2)
            self.assertEqual(ev["event_counts"]["delisted_mid_hold"], 1)
            self.assertEqual(ev["survivorship_audit"]["structural_plus_raw_vwap_missing_price_ticker"], 1)

            port = json.loads(port_out.read_text(encoding="utf-8"))
            self.assertEqual(port["status"], "RAN")
            self.assertIn("cost_15bp", port)
            self.assertIn("cost_30bp", port)
            self.assertEqual(len(port["cost_15bp"]["folds"]), 5)
            au = json.loads(audit_out.read_text(encoding="utf-8"))
            for doc in (au, ev, port):
                for key in ("status", "params", "event_counts", "metrics"):
                    self.assertIn(key, doc)

            # Verify determinism across repeated runs on identical inputs
            audit_out_2 = out_dir / "insider_audit_2.json"
            event_out_2 = out_dir / "mechanism1_event_2.json"
            port_out_2 = out_dir / "mechanism1_portfolio_2.json"
            rc2 = m1.main(
                [
                    "--prices", str(price_dir),
                    "--fundamentals", str(fund_path),
                    "--insiders", str(root / "missing_legacy.csv.gz"),
                    "--zips", str(zips_dir),
                    "--quarters", str(root / "empty_q"),
                    "--champion", str(root / "missing_champ.json"),
                    "--audit-out", str(audit_out_2),
                    "--event-out", str(event_out_2),
                    "--portfolio-out", str(port_out_2),
                ]
            )
            self.assertEqual(rc2, 0)
            ev2 = json.loads(event_out_2.read_text(encoding="utf-8"))
            port2 = json.loads(port_out_2.read_text(encoding="utf-8"))
            self.assertEqual(ev["metrics"], ev2["metrics"])
            self.assertEqual(ev["event_counts"], ev2["event_counts"])
            self.assertEqual(port["metrics"], port2["metrics"])
            self.assertEqual(port["cost_15bp"]["folds"], port2["cost_15bp"]["folds"])

            # Verify 31-day re-entry ban directly on consecutive LIVE signals
            prices = m1.load_daily_prices(price_dir)
            cal = m1.build_trading_calendar(prices)
            fundamentals = m1.load_fundamentals(fund_path)
            entry1 = dates[142]
            anniv_idx = int(cal.searchsorted(entry1 + pd.DateOffset(months=12), side="right"))
            exit1 = cal[anniv_idx]
            blocked_entry = cal[anniv_idx + 2]  # < 31 calendar days after exit1
            allowed_entry = cal[int(cal.searchsorted(exit1 + pd.Timedelta(days=31), side="left"))]
            sig_base = m1.Mechanism1Signal(
                ticker="LIVE",
                first_accession="A1",
                second_accession="A2",
                first_owner_cik="D1",
                second_owner_cik="O1",
                first_filing_date=dates[121],
                first_trans_date=dates[120],
                second_filing_date=dates[141],
                second_trans_date=dates[140],
                signal_close_date=dates[141],
                entry_date=entry1,
                first_value=30_000.0,
                second_value=63_000.0,
                first_vwap_raw=100.0,
                second_vwap_raw=90.0,
                first_vwap_adj=100.0,
                second_vwap_adj=90.0,
                signal_close_price=90.0,
                sessions_gap=19,
                ownership_increase_pct=None,
            )
            sig_blocked = m1.Mechanism1Signal(**{**sig_base.__dict__, "second_accession": "B2", "entry_date": blocked_entry})
            sig_allowed = m1.Mechanism1Signal(**{**sig_base.__dict__, "second_accession": "C2", "entry_date": allowed_entry})
            m_ban, _ = m1.simulate_mechanism1_portfolio(
                [sig_base, sig_blocked], prices, fundamentals, cal, dates[0], dates[-1], cost_bps=15.0
            )
            m_ok, _ = m1.simulate_mechanism1_portfolio(
                [sig_base, sig_allowed], prices, fundamentals, cal, dates[0], dates[-1], cost_bps=15.0
            )
            self.assertEqual(m_ban["trades"], 1)
            self.assertEqual(m_ok["trades"], 2)

            # Verify sector cap (max 4 per sector) and 30bp cost monotonicity
            sec_tickers = [f"SEC{i:02d}" for i in range(6)]
            for st in sec_tickers:
                _write_price_csv(price_dir, st, dates, live_px)
            sec_prices = m1.load_daily_prices(price_dir)
            sec_cal = m1.build_trading_calendar(sec_prices)
            sec_fund = pd.DataFrame(
                [
                    {
                        "ticker": st,
                        "fiscal_year": 2018,
                        "filed": "2019-02-15",
                        "nopat": 100.0,
                        "invested_capital": 500.0,
                        "shares": 10_000_000.0,
                        "buyback": 10.0,
                        "cfo": 120.0,
                        "net_income": 90.0,
                        "total_assets": 1000.0,
                        "net_debt": 50.0,
                        "ebitda": 150.0,
                        "sector": "Healthcare",
                    }
                    for st in sec_tickers
                ]
            )
            sec_fund["filed"] = pd.to_datetime(sec_fund["filed"])
            sec_sigs = [
                m1.Mechanism1Signal(
                    **{**sig_base.__dict__, "ticker": st, "second_accession": f"S-{i}"}
                )
                for i, st in enumerate(sec_tickers)
            ]
            m_15, _ = m1.simulate_mechanism1_portfolio(
                sec_sigs, sec_prices, sec_fund, sec_cal, dates[0], dates[-1], cost_bps=15.0
            )
            m_30, _ = m1.simulate_mechanism1_portfolio(
                sec_sigs, sec_prices, sec_fund, sec_cal, dates[0], dates[-1], cost_bps=30.0
            )
            self.assertEqual(m_15["trades"], 4)
            self.assertLess(m_30["after_tax_cagr"], m_15["after_tax_cagr"])

    def test_extended_quarterly_cache_ingest(self) -> None:
        """Extended quarters/*.csv.gz files load cleanly when _zips is absent."""
        with tempfile.TemporaryDirectory() as tmp:
            qdir = Path(tmp) / "quarters"
            qdir.mkdir()
            pd.DataFrame(
                [
                    {
                        "ACCESSION_NUMBER": "ACC-1",
                        "NONDERIV_TRANS_SK": "1",
                        "issuer_cik": "000123",
                        "ticker": "ACME",
                        "filing_date": "2023-05-10",
                        "trans_date": "2023-05-09",
                        "RPTOWNERCIK": "000777",
                        "RPTOWNERNAME": "Jane Doe",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                        "SHRS_OWND_FOLWNG_TRANS": 1000.0,
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "SECURITY_TITLE": "Common Stock",
                        "shares": 1000.0,
                        "price": 30.0,
                        "value": 30000.0,
                        "FOOTNOTE_TEXT": "",
                    }
                ]
            ).to_csv(qdir / "2023q2.csv.gz", index=False, compression="gzip")

            df, info = m1.load_extended_insiders(None, qdir)
            self.assertIsNotNone(df)
            assert df is not None
            self.assertEqual(info["source"], "quarters")
            self.assertEqual(len(df), 1)
            self.assertEqual(df.iloc[0]["owner_cik"], "777")

    def test_data_blocker_when_legacy_cache_lacks_extended_cols(self) -> None:
        """Offline blocker returned cleanly when _zips empty and quarterly cache has only 10 cols."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            qdir = root / "quarters"
            qdir.mkdir()
            pd.DataFrame(
                [
                    {
                        "issuer_cik": "1",
                        "ticker": "AAPL",
                        "filing_date": "2024-01-10",
                        "trans_date": "2024-01-09",
                        "owner_cik": "2",
                        "relationship": "Director",
                        "title": "",
                        "shares": 1000,
                        "price": 100.0,
                        "value": 100000.0,
                    }
                ]
            ).to_csv(qdir / "2024q1.csv.gz", index=False, compression="gzip")

            audit_out = root / "audit.json"
            event_out = root / "event.json"
            port_out = root / "port.json"
            rc = m1.main(
                [
                    "--prices", str(root / "no_prices"),
                    "--fundamentals", str(root / "no_fund.csv"),
                    "--zips", str(root / "no_zips"),
                    "--quarters", str(qdir),
                    "--audit-out", str(audit_out),
                    "--event-out", str(event_out),
                    "--portfolio-out", str(port_out),
                ]
            )
            self.assertEqual(rc, 2)
            self.assertEqual(json.loads(audit_out.read_text(encoding="utf-8"))["status"], "DATA_BLOCKER")
            self.assertEqual(json.loads(event_out.read_text(encoding="utf-8"))["status"], "DATA_BLOCKER")
            self.assertEqual(json.loads(port_out.read_text(encoding="utf-8"))["status"], "DATA_BLOCKER")

    def test_swapped_high_price_low_volume_csv_does_not_corrupt_audit(self) -> None:
        """High-price low-volume swapped Yahoo CSVs must select adjclose, not volume."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            price_dir = root / "prices"
            price_dir.mkdir()
            zips_dir = root / "_zips"
            zips_dir.mkdir()
            dates = pd.bdate_range("2019-01-02", "2022-06-30")

            # NVR-like stock: close=7000, volume jumps 100x (500 -> 50000), header says adjclose,volume
            # while column values are [volume, adjclose].
            nvr_close = np.full(len(dates), 7000.0, dtype=np.float64)
            nvr_vol = np.linspace(500.0, 50_000.0, len(dates), dtype=np.float64)
            pd.DataFrame(
                {
                    "date": dates.strftime("%Y-%m-%d"),
                    "open": nvr_close,
                    "high": nvr_close * 1.01,
                    "low": nvr_close * 0.99,
                    "close": nvr_close,
                    "adjclose": nvr_vol,
                    "volume": nvr_close * 0.98,
                }
            ).to_csv(price_dir / "NVR.csv", index=False)

            # Cluster stock rises +30% per year while universe stays flat
            clu_px = np.linspace(100.0, 200.0, len(dates), dtype=np.float64)
            _write_price_csv(price_dir, "CLU", dates, clu_px, swap_yahoo_cols=True)

            _make_sec_zip(
                zips_dir / "2020q1.zip",
                submissions=[
                    {
                        "ACCESSION_NUMBER": "C-1",
                        "FILING_DATE": "15-JAN-2020",
                        "ISSUERCIK": "1",
                        "ISSUERTRADINGSYMBOL": "CLU",
                    },
                    {
                        "ACCESSION_NUMBER": "C-2",
                        "FILING_DATE": "20-JAN-2020",
                        "ISSUERCIK": "1",
                        "ISSUERTRADINGSYMBOL": "CLU",
                    },
                ],
                nonderiv_trans=[
                    {
                        "ACCESSION_NUMBER": "C-1",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "14-JAN-2020",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "500",
                        "TRANS_PRICEPERSHARE": "110.0",
                        "TRANS_PRICEPERSHARE_FN": "",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "500",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                    },
                    {
                        "ACCESSION_NUMBER": "C-2",
                        "NONDERIV_TRANS_SK": "1",
                        "SECURITY_TITLE": "Common Stock",
                        "TRANS_DATE": "19-JAN-2020",
                        "TRANS_FORM_TYPE": "4",
                        "TRANS_CODE": "P",
                        "TRANS_SHARES": "500",
                        "TRANS_PRICEPERSHARE": "110.0",
                        "TRANS_PRICEPERSHARE_FN": "",
                        "TRANS_ACQUIRED_DISP_CD": "A",
                        "SHRS_OWND_FOLWNG_TRANS": "500",
                        "DIRECT_INDIRECT_OWNERSHIP": "D",
                    },
                ],
                owners=[
                    {
                        "ACCESSION_NUMBER": "C-1",
                        "RPTOWNERCIK": "101",
                        "RPTOWNERNAME": "A",
                        "RPTOWNER_RELATIONSHIP": "Director",
                        "RPTOWNER_TITLE": "",
                    },
                    {
                        "ACCESSION_NUMBER": "C-2",
                        "RPTOWNERCIK": "102",
                        "RPTOWNERNAME": "B",
                        "RPTOWNER_RELATIONSHIP": "Officer",
                        "RPTOWNER_TITLE": "CEO",
                    },
                ],
                footnotes=[],
            )

            prices = m1.load_daily_prices(price_dir)
            self.assertAlmostEqual(float(prices["NVR"]["adjclose"].iloc[-1]), 7000.0 * 0.98, places=2)
            raw_df, _ = m1.load_extended_insiders(zips_dir, None)
            assert raw_df is not None
            audit, _ = m1.run_audit(
                raw_df,
                None,
                prices,
                start="2020-01-31",
                end="2021-05-31",
                min_market_tickers=2,
                min_event_tickers=1,
            )
            self.assertGreater(audit["metrics"]["post_filter_premium_pct"], 0.0)
            self.assertEqual(audit["premium_post"], audit["metrics"]["post_filter_premium_pct"])

            clean_out = root / "insider_purchases_clean.csv.gz"
            rc = m1.main(
                [
                    "--prices", str(price_dir),
                    "--zips", str(zips_dir),
                    "--quarters", str(root / "empty_q"),
                    "--task", "audit",
                    "--audit-out", str(root / "audit.json"),
                    "--clean-panel-out", str(clean_out),
                ]
            )
            self.assertEqual(rc, 0)
            clean_loaded = m1.load_legacy_insiders(clean_out)
            self.assertEqual(len(clean_loaded), 2)


if __name__ == "__main__":
    unittest.main()
