#!/usr/bin/env python3
"""qtrs-disciplined point-in-time SEC panel extractor (V19 instrument repair).

Reads the restored Financial Statement Data Sets panel (``panel.csv.gz``) and
emits a long, point-in-time-safe annual fact table keyed on ``(cik, period)``
with the filing ``accepted`` timestamp as the as-of key.

Rules:
  * flow tags  -> keep qtrs == 4 (annual) and qtrs == 1 (single quarter)
  * instant tags -> keep qtrs == 0
  * prefer the LATEST ``accepted`` filing for a given (cik, period, tag), so we
    never read a later restatement before it was filed
  * never mix quarterly and annual magnitudes for the same tag

Usage:
  python tools/v19_sec_panel.py --coverage               # counts only
  python tools/v19_sec_panel.py --coverage --stocks /tmp/v19_stocks
  python tools/v19_sec_panel.py --out /tmp/v19_pit_panel.csv.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = ROOT / "data" / "sec_fundamentals" / "panel.csv.gz"

FLOW_TAGS = {
    "NetCashProvidedByUsedInOperatingActivities",
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsForRepurchaseOfCommonStock",
    "OperatingIncomeLoss",
    "NetIncomeLoss",
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "DepreciationDepletionAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    "InterestExpense",
    "InterestExpenseDebt",
}
INSTANT_TAGS = {
    "Assets",
    "Liabilities",
    "StockholdersEquity",
    "CashAndCashEquivalentsAtCarryingValue",
    "ShortTermInvestments",
    "DebtCurrent",
    "LongTermDebt",
    "LongTermDebtCurrent",
    "LongTermDebtNoncurrent",
    "CommonStockSharesOutstanding",
    "EntityCommonStockSharesOutstanding",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
}
ALL_TAGS = FLOW_TAGS | INSTANT_TAGS


def _read_panel(path: Path, chunk: int = 1_000_000) -> pd.DataFrame:
    keep = []
    for ch in pd.read_csv(path, chunksize=chunk, dtype=str,
                          keep_default_na=False):
        ch = ch[ch["tag"].isin(ALL_TAGS)]
        if len(ch):
            keep.append(ch)
    df = pd.concat(keep, ignore_index=True)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df["qtrs"] = pd.to_numeric(df["qtrs"], errors="coerce")
    df["accepted"] = pd.to_datetime(df["accepted"], errors="coerce")
    df["ddate"] = pd.to_datetime(df["ddate"], errors="coerce")
    # discipline: flows only qtrs in {1,4}; instants only qtrs == 0
    is_flow = df["tag"].isin(FLOW_TAGS)
    ok = (is_flow & df["qtrs"].isin([1, 4])) | ((~is_flow) & (df["qtrs"] == 0))
    df = df[ok & df["value"].notna() & df["accepted"].notna()]
    # point-in-time: latest accepted filing per (cik, data-date, tag, qtrs).
    # Key on ``ddate`` (the end date of the fact), not ``period`` (the filing's
    # reporting period).  A 10-K re-presents prior-year comparatives with the
    # SAME ``period`` but an EARLIER ``ddate``; keying on ``period`` conflates
    # them (AAPL FY2011: $10.159B FY2009 vs $37.529B FY2011).
    df = df.sort_values("accepted").drop_duplicates(
        subset=["cik", "tag", "ddate", "qtrs"], keep="last")
    return df


def coverage(df: pd.DataFrame, stocks_dir: Path | None = None) -> dict:
    df = df.copy()
    df["year"] = pd.to_datetime(df["ddate"], format="%Y%m%d",
                                errors="coerce").dt.year
    per_year = {}
    for y, g in df.groupby("year"):
        per_year[int(y)] = {
            "cik": int(g["cik"].nunique()),
            "cfo": int(g.loc[g["tag"] == "NetCashProvidedByUsedInOperatingActivities", "cik"].nunique()),
            "assets": int(g.loc[g["tag"] == "Assets", "cik"].nunique()),
            "debt_current": int(g.loc[g["tag"] == "DebtCurrent", "cik"].nunique()),
            "cash": int(g.loc[g["tag"] == "CashAndCashEquivalentsAtCarryingValue", "cik"].nunique()),
            "buyback": int(g.loc[g["tag"] == "PaymentsForRepurchaseOfCommonStock", "cik"].nunique()),
        }
    out = {"total_ciks": int(df["cik"].nunique()),
           "rows": int(len(df)), "per_year": per_year}

    if stocks_dir and Path(stocks_dir).exists():
        tickers = sorted(p.stem for p in Path(stocks_dir).glob("*.csv"))
        tick_to_cik = {}
        ct = ROOT / "data" / "sec_fundamentals" / "company_tickers.json"
        if ct.exists():
            raw = json.loads(ct.read_text())
            for v in raw.values():
                tick_to_cik[str(v.get("ticker", "")).upper()] = str(v.get("cik_str", ""))
        ciks = {tick_to_cik.get(t.upper()) for t in tickers} - {None, ""}
        have = df["cik"].isin(ciks)
        out["stocks_snapshot"] = {
            "tickers": len(tickers),
            "tickers_with_cik": len(ciks),
            "tickers_with_any_fact": int(df.loc[have, "cik"].nunique()),
            "tickers_with_cfo": int(df.loc[have & (df["tag"] ==
                "NetCashProvidedByUsedInOperatingActivities"), "cik"].nunique()),
            "tickers_with_debt_current": int(df.loc[have & (df["tag"] ==
                "DebtCurrent"), "cik"].nunique()),
        }
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel", default=str(DEFAULT_PANEL))
    ap.add_argument("--stocks", default="/tmp/v19_stocks")
    ap.add_argument("--out", default="")
    ap.add_argument("--coverage", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    df = _read_panel(Path(args.panel))
    if args.out:
        df.to_csv(args.out, index=False, compression="gzip")
        print(f"wrote {args.out}  rows={len(df)}  ciks={df['cik'].nunique()}")
    if args.coverage or not args.out:
        cov = coverage(df, Path(args.stocks) if args.stocks else None)
        if args.json:
            print(json.dumps(cov, indent=2))
        else:
            print(f"total ciks {cov['total_ciks']}  rows {cov['rows']}")
            for y, c in cov["per_year"].items():
                print(f"{y}: cik {c['cik']:5d}  cfo {c['cfo']:5d}  assets {c['assets']:5d}  "
                      f"debt_cur {c['debt_current']:4d}  cash {c['cash']:4d}  bb {c['buyback']:4d}")
            if "stocks_snapshot" in cov:
                print("snapshot:", cov["stocks_snapshot"])


if __name__ == "__main__":
    main()
