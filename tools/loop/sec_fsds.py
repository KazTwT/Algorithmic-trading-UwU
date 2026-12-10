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

    print(
        f"[sec_fsds] wrote {panel_csv} ({panel_all.shape[0]:,} rows) and "
        f"{manifest_path} ({len(manifest['quarters'])} quarters)",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
