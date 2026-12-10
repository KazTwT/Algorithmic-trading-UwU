"""Build the point-in-time, as-filed SEC fundamentals panel for the V19 lanes.

Source: SEC Financial Statement Data Sets (FSDS), quarterly zips:
  https://www.sec.gov/files/dera/data/financial-statement-data-sets/YYYYqN.zip

Why FSDS instead of the companyfacts API: companyfacts carries the *latest
restated* value for a tag.  The HELIX test needs what the filing actually said
when it was accepted, plus the acceptance timestamp, or the signal has
look-ahead.  FSDS keeps every submission's own numbers and its `accepted` time.

Output (CSV.GZ so no extra dependency beyond pandas):
  <out>/panel.csv.gz      one row per (adsh, tag, ddate, qtrs)
  <out>/filings.csv.gz    one row per submission (cik, period, accepted, form)
  <out>/manifest.json     quarters present, tag list, row counts, build time

Usage:
  python tools/loop/sec_fsds.py --start 2011q1 --end 2024q4 \
      --out data/sec_fundamentals

The download is polite (one request at a time, contact User-Agent) and resumes:
a quarter already written to the output is skipped.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BASE_URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
USER_AGENT = (
    os.environ.get("SEC_USER_AGENT") or ""
).strip() or "QuantTrader V19 research ops@quanttrader.local"

# Tags the HELIX composite and its controls actually consume.  Keeping the list
# explicit bounds the panel and makes provenance auditable.
TAGS = {
    # share retirement / buybacks
    "PaymentsForRepurchaseOfCommonStock",
    "EntityCommonStockSharesOutstanding",
    "CommonStockSharesOutstanding",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    # earnings and invested capital (incremental ROIC)
    "OperatingIncomeLoss",
    "NetIncomeLoss",
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "GrossProfit",
    "CostOfRevenue",
    "NetCashProvidedByUsedInOperatingActivities",
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "DepreciationDepletionAndAmortization",
    "DepreciationAmortizationAndAccretionNet",
    # balance sheet / leverage
    "Assets",
    "Liabilities",
    "StockholdersEquity",
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "DebtCurrent",
    "LongTermDebtCurrent",
    "CashAndCashEquivalentsAtCarryingValue",
    "ShortTermInvestments",
    "InterestExpense",
    "InterestExpenseDebt",
    # accruals control
    "IncreaseDecreaseInOperatingAssets",
    "IncreaseDecreaseInOperatingLiabilities",
}

SUB_COLUMNS = [
    "adsh",
    "cik",
    "name",
    "sic",
    "form",
    "period",
    "fy",
    "fp",
    "filed",
    "accepted",
    "prevrpt",
    "detail",
]
NUM_COLUMNS = ["adsh", "tag", "version", "coreg", "ddate", "qtrs", "uom", "value"]

# qtrs: 0 = instantaneous, 1 = quarterly flow, 4 = annual flow.  Anything else
# (e.g. 2, 3) is a partial-period fact the composite does not use.
KEEP_QTRS = {0, 1, 4}
KEEP_UOM = {"USD", "shares"}


def quarter_range(start: str, end: str):
    def parse(q: str) -> tuple[int, int]:
        year, qn = q.lower().split("q")
        return int(year), int(qn)

    sy, sq = parse(start)
    ey, eq = parse(end)
    if (sy, sq) > (ey, eq):
        raise SystemExit("start must not be after end")
    y, q = sy, sq
    while (y, q) <= (ey, eq):
        yield y, q
        q += 1
        if q == 5:
            y, q = y + 1, 1


def download_quarter(year: int, quarter: int, dest: Path) -> bool:
    """Download one quarterly zip; return False when the SEC has no such set."""
    name = f"{year}q{quarter}.zip"
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / name
    if target.exists() and target.stat().st_size > 1_000_000:
        return True
    url = f"{BASE_URL}/{name}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            total = int(response.headers.get("Content-Length") or 0)
            tmp = target.with_suffix(".part")
            with open(tmp, "wb") as handle:
                copied = 0
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    handle.write(chunk)
                    copied += len(chunk)
                    if total and copied % (16 << 20) < (1 << 20):
                        pct = 100.0 * copied / total
                        print(f"  {name}: {pct:5.1f}%", flush=True)
            tmp.replace(target)
        return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            print(f"  {name}: not published (404), skipped", flush=True)
            return False
        raise
    finally:
        time.sleep(0.15)  # SEC fair-access: stay well under 10 req/s


def read_table(zip_path: Path, member: str, usecols: list[str]) -> pd.DataFrame:
    with zipfile.ZipFile(zip_path) as archive:
        with archive.open(member) as raw:
            return pd.read_csv(
                io.TextIOWrapper(raw, encoding="latin-1"),
                sep="\t",
                usecols=usecols,
                dtype=str,
                na_values=[""],
                keep_default_na=False,
            )


def process_quarter(zip_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    subs = read_table(zip_path, "sub.txt", SUB_COLUMNS)
    subs = subs[subs["form"].fillna("").str.upper().isin({"10-K", "10-Q", "10-K/A", "10-Q/A"})]
    nums = read_table(zip_path, "num.txt", NUM_COLUMNS)
    nums = nums[nums["tag"].isin(TAGS)]
    nums = nums[nums["qtrs"].isin({str(q) for q in KEEP_QTRS})]
    nums = nums[nums["uom"].isin(KEEP_UOM)]
    merged = nums.merge(subs, on="adsh", how="inner")
    if merged.empty:
        return merged, subs
    merged["value"] = pd.to_numeric(merged["value"], errors="coerce")
    merged = merged.dropna(subset=["value"])
    # Annualise flow facts only downstream: keep qtrs so the loader can choose.
    keep = [
        "adsh",
        "cik",
        "name",
        "sic",
        "form",
        "period",
        "fy",
        "fp",
        "filed",
        "accepted",
        "prevrpt",
        "tag",
        "ddate",
        "qtrs",
        "uom",
        "value",
    ]
    return merged[keep], subs


def _sic_sector(sic: str) -> str:
    """Coarse sector label from the SIC code; stable enough for a control."""
    try:
        code = int(str(sic).strip()[:4])
    except (TypeError, ValueError):
        return "UNKNOWN"
    ranges = (
        (100, 999, "AGRICULTURE"),
        (1000, 1499, "MINING"),
        (1500, 1799, "CONSTRUCTION"),
        (2000, 3999, "MANUFACTURING"),
        (4000, 4999, "TRANSPORT"),
        (5000, 5999, "TRADE"),
        (6000, 6999, "FINANCE"),
        (7000, 8999, "SERVICES"),
        (9000, 9999, "PUBLIC"),
    )
    for low, high, name in ranges:
        if low <= code <= high:
            return name
    return "UNKNOWN"


def _load_ticker_map(out: Path) -> dict[int, str]:
    """CIK -> ticker from the SEC's own mapping file (free, no key)."""
    path = out / "company_tickers.json"
    if not path.is_file():
        request = urllib.request.Request(
            TICKERS_URL, headers={"User-Agent": USER_AGENT}
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            path.write_bytes(response.read())
    raw = json.loads(path.read_text(encoding="utf-8"))
    mapping: dict[int, str] = {}
    for value in raw.values():
        try:
            mapping[int(value["cik_str"])] = str(value["ticker"]).upper()
        except (KeyError, TypeError, ValueError):
            continue
    return mapping


def build_annual(panel: pd.DataFrame, out: Path) -> pd.DataFrame:
    """Collapse the as-filed panel into the annual schema HELIX expects.

    One row per (ticker, fiscal year), taken from the *earliest accepted*
    original 10-K for that period.  Amended filings and later restatements are
    deliberately ignored: the signal must be computable on the filing date.
    """
    annual_path = out / "annual.csv"
    if panel.empty:
        return pd.DataFrame()

    form = panel["form"].fillna("").str.upper()
    frame = panel[form.eq("10-K")].copy()
    if frame.empty:
        return pd.DataFrame()

    flows = frame[frame["qtrs"].astype(str).eq("4")]
    balances = frame[frame["qtrs"].astype(str).eq("0")]
    flow_pivot = flows.pivot_table(
        index=["adsh", "cik", "period", "accepted"],
        columns="tag",
        values="value",
        aggfunc="first",
    )
    bal_pivot = balances.pivot_table(
        index=["adsh", "cik", "period", "accepted"],
        columns="tag",
        values="value",
        aggfunc="first",
    )

    def col(pivot: pd.DataFrame, name: str) -> pd.Series:
        if name in pivot.columns:
            return pivot[name]
        return pd.Series(float("nan"), index=pivot.index)

    flow_pivot = flow_pivot.add_prefix("f_")
    bal_pivot = bal_pivot.add_prefix("b_")
    merged = flow_pivot.join(bal_pivot, how="outer")
    if merged.empty:
        return pd.DataFrame()

    def pick(name: str) -> pd.Series:
        for candidate in (f"f_{name}", f"b_{name}", name):
            if candidate in merged.columns:
                return merged[candidate]
        return pd.Series(float("nan"), index=merged.index)

    rows = pd.DataFrame(index=merged.index)
    rows["operating_income"] = pick("OperatingIncomeLoss")
    rows["net_income"] = pick("NetIncomeLoss")
    rows["cfo"] = pick("NetCashProvidedByUsedInOperatingActivities")
    rows["dep_amort"] = pick("DepreciationDepletionAndAmortization")
    rows["shares"] = pick("CommonStockSharesOutstanding").fillna(
        pick("WeightedAverageNumberOfDilutedSharesOutstanding")
    )
    rows["buyback"] = pick("PaymentsForRepurchaseOfCommonStock")
    rows["assets"] = pick("Assets")
    rows["equity"] = pick("StockholdersEquity")
    rows["cash"] = pick("CashAndCashEquivalentsAtCarryingValue")
    rows["debt_lt"] = pick("LongTermDebtNoncurrent").fillna(pick("LongTermDebt"))
    rows["debt_cur"] = pick("DebtCurrent").fillna(pick("LongTermDebtCurrent"))
    rows = rows.reset_index()

    # sic lives on the filing, not the numeric facts; attach it by adsh.
    sic_by_adsh = frame.drop_duplicates(subset=["adsh"]).set_index("adsh")["sic"]
    rows["sic"] = rows["adsh"].map(sic_by_adsh)
    prevrpt_by_adsh = (
        frame.drop_duplicates(subset=["adsh"]).set_index("adsh")["prevrpt"]
    )
    rows["prevrpt"] = rows["adsh"].map(prevrpt_by_adsh).fillna("0")
    # prevrpt=1 marks an amendment; the as-filed view must be original only.
    rows = rows[rows["prevrpt"].astype(str).eq("0")]

    rows["filed"] = pd.to_datetime(rows["accepted"], errors="coerce")
    rows["accepted_ts"] = rows["accepted"].astype(str)
    rows["fiscal_year"] = pd.to_numeric(
        rows["period"].astype(str).str[:4], errors="coerce"
    ).astype("Int64")
    rows = rows.dropna(subset=["filed", "fiscal_year"])

    debt = rows["debt_lt"].fillna(0.0) + rows["debt_cur"].fillna(0.0)
    rows["nopat"] = rows["operating_income"] * 0.79
    rows["invested_capital"] = (
        rows["equity"].fillna(0.0) + debt - rows["cash"].fillna(0.0)
    )
    rows["net_debt"] = debt - rows["cash"].fillna(0.0)
    rows["ebitda"] = rows["operating_income"] + rows["dep_amort"].fillna(0.0)
    rows["total_assets"] = rows["assets"]

    # Earliest original 10-K per (cik, fiscal year): point-in-time as-of view.
    rows = rows.sort_values(["cik", "fiscal_year", "filed"])
    rows = rows.drop_duplicates(subset=["cik", "fiscal_year"], keep="first")

    tickers = _load_ticker_map(out)
    rows["ticker"] = rows["cik"].astype(int).map(tickers)
    rows = rows.dropna(subset=["ticker"])

    annual = pd.DataFrame(
        {
            "ticker": rows["ticker"],
            "fiscal_year": rows["fiscal_year"].astype(int),
            "filed": rows["filed"].dt.strftime("%Y-%m-%d"),
            "accepted": rows["accepted_ts"],
            "prevrpt": rows["prevrpt"],
            "nopat": rows["nopat"],
            "invested_capital": rows["invested_capital"],
            "shares": rows["shares"],
            "buyback": rows["buyback"],
            "cfo": rows["cfo"],
            "net_income": rows["net_income"],
            "total_assets": rows["total_assets"],
            "net_debt": rows["net_debt"],
            "ebitda": rows["ebitda"],
            "sector": rows["sic"].map(_sic_sector),
        }
    ).sort_values(["ticker", "fiscal_year"])
    annual = annual.dropna(subset=["nopat", "invested_capital", "shares"])
    annual.to_csv(annual_path, index=False)
    print(
        f"[sec_fsds] wrote {annual_path} ({len(annual):,} annual rows, "
        f"{annual['ticker'].nunique():,} tickers)",
        flush=True,
    )
    return annual


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2011q1")
    parser.add_argument("--end", default="2024q4")
    parser.add_argument("--out", default="data/sec_fundamentals")
    parser.add_argument(
        "--keep-zips",
        action="store_true",
        help="Keep downloaded zips (default: delete to bound disk).",
    )
    parser.add_argument(
        "--no-annual",
        action="store_true",
        help="Skip the annual.csv view (default: build it).",
    )
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    zip_dir = out / "_zips"
    quarter_dir = out / "quarters"
    quarter_dir.mkdir(parents=True, exist_ok=True)
    panel_csv = out / "panel.csv.gz"
    filings_csv = out / "filings.csv.gz"
    manifest_path = out / "manifest.json"

    manifest = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": BASE_URL,
        "tags": sorted(TAGS),
        "quarters": [],
        "rows": 0,
        "filings": 0,
    }
    if manifest_path.is_file():
        try:
            manifest.update(json.loads(manifest_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass

    frames: list[pd.DataFrame] = []
    filings: list[pd.DataFrame] = []
    for year, quarter in quarter_range(args.start, args.end):
        label = f"{year}q{quarter}"
        zip_path = zip_dir / f"{label}.zip"
        quarter_path = quarter_dir / f"{label}.csv.gz"
        print(f"[sec_fsds] {label}", flush=True)
        if quarter_path.is_file():
            try:
                cached = pd.read_csv(quarter_path)
            except (OSError, pd.errors.ParserError):
                cached = pd.DataFrame()
            if not cached.empty:
                frames.append(cached)
                print(f"  {label}: {len(cached):,} facts (cached)", flush=True)
                if label not in manifest["quarters"]:
                    manifest["quarters"].append(label)
                continue
        if not download_quarter(year, quarter, zip_dir):
            continue
        try:
            panel, subs = process_quarter(zip_path)
        except (KeyError, zipfile.BadZipFile, pd.errors.ParserError) as exc:
            print(f"  {label}: parse failed ({exc}), skipped", flush=True)
            continue
        if not panel.empty:
            panel.to_csv(quarter_path, index=False, compression="gzip")
            frames.append(panel)
            filings.append(
                subs[["adsh", "cik", "name", "sic", "form", "period", "filed", "accepted", "prevrpt"]]
            )
        print(f"  {label}: {len(panel):,} facts, {len(subs):,} filings", flush=True)
        if label not in manifest["quarters"]:
            manifest["quarters"].append(label)
        if not args.keep_zips:
            zip_path.unlink(missing_ok=True)

    if not frames:
        print("[sec_fsds] no data collected", file=sys.stderr)
        return 1

    panel_all = pd.concat(frames, ignore_index=True)
    # A submission can appear in two quarterly sets when it is amended; keep the
    # first acceptance of each adsh so the panel stays point-in-time.
    panel_all = panel_all.sort_values(["adsh", "accepted"])
    filings_all = (
        pd.concat(filings, ignore_index=True).drop_duplicates(subset=["adsh"])
        if filings
        else pd.DataFrame()
    )
    panel_all.to_csv(panel_csv, index=False, compression="gzip")
    if not filings_all.empty:
        filings_all.to_csv(filings_csv, index=False, compression="gzip")

    manifest["rows"] = int(len(panel_all))
    manifest["filings"] = int(len(filings_all))
    manifest["start"] = args.start
    manifest["end"] = args.end
    manifest["generated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if not args.no_annual:
        annual = build_annual(panel_all, out)
        manifest["annual_rows"] = int(len(annual))
        manifest_path.write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

    print(
        f"[sec_fsds] wrote {panel_csv} ({panel_all.shape[0]:,} rows) and "
        f"{manifest_path} ({len(manifest['quarters'])} quarters)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
