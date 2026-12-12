"""Build the insider open-market purchase panel from SEC Form 3/4/5 data sets.

This is the independent data source for the CLUSTER candidate: quarterly zips at
https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/

Only non-derivative open-market purchases are kept (`TRANS_CODE = P`), because
option exercises, grants and tax withholding encode compensation, not conviction.
Each row carries the filing date so a signal can be built with no look-ahead.

Output under <out>:
  insider_purchases.csv.gz   one row per reported purchase
  insider_clusters.csv.gz    issuer x calendar month: distinct buyers, total value
  manifest.json              quarters present, row counts, build time
"""

from __future__ import annotations

import argparse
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from insider_mechanism1 import filter_purchase_panel, ingest_sec_zip  # noqa: E402

BASE_URL = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets"
USER_AGENT = (
    os.environ.get("SEC_USER_AGENT") or ""
).strip() or "QuantTrader V19 research ops@quanttrader.local"

PURCHASE_CODE = "P"


def quarter_range(start: str, end: str):
    def parse(q: str) -> tuple[int, int]:
        year, qn = q.lower().split("q")
        return int(year), int(qn)

    sy, sq = parse(start)
    ey, eq = parse(end)
    y, q = sy, sq
    while (y, q) <= (ey, eq):
        yield y, q
        q += 1
        if q == 5:
            y, q = y + 1, 1


def download(url: str, target: Path) -> bool:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 1_000_000:
        return True
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            data = response.read()
        target.write_bytes(data)
        return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise
    finally:
        time.sleep(0.2)


def _tsv(archive: zipfile.ZipFile, name: str, usecols: list[str]) -> pd.DataFrame:
    with archive.open(name) as raw:
        return pd.read_csv(
            io.TextIOWrapper(raw, encoding="latin-1"),
            sep="\t",
            usecols=usecols,
            dtype=str,
            na_values=[""],
            keep_default_na=False,
        )


def process_quarter(zip_path: Path, *, filter_pipe: bool = True) -> pd.DataFrame:
    raw = ingest_sec_zip(zip_path)
    if raw.empty:
        return raw
    if filter_pipe:
        clean, _ = filter_purchase_panel(raw)
        if clean.empty:
            return clean
        out = clean.copy()
        out["filing_date"] = pd.to_datetime(out["filing_date"]).dt.strftime("%Y-%m-%d")
        out["trans_date"] = pd.to_datetime(out["trans_date"]).dt.strftime("%Y-%m-%d")
        return out
    return raw


def clusters(purchases: pd.DataFrame) -> pd.DataFrame:
    """Issuer x calendar month: how many distinct insiders bought, and how much."""
    if purchases.empty:
        return purchases
    frame = purchases.copy()
    frame["month"] = pd.to_datetime(frame["filing_date"]).dt.to_period("M").astype(str)
    grouped = (
        frame.groupby(["issuer_cik", "ticker", "month"])
        .agg(
            distinct_buyers=("owner_cik", "nunique"),
            total_value=("value", "sum"),
            median_value=("value", "median"),
            last_filing=("filing_date", "max"),
        )
        .reset_index()
    )
    return grouped.sort_values(["issuer_cik", "month"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2011q1")
    parser.add_argument("--end", default="2024q4")
    parser.add_argument("--out", default="data/sec_insiders")
    parser.add_argument("--zips", default=None)
    parser.add_argument("--out-file", default="insider_purchases.csv.gz")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--keep-zips", action="store_true")
    parser.add_argument("--no-pipe-filter", action="store_true")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    quarter_dir = out / "quarters"
    quarter_dir.mkdir(parents=True, exist_ok=True)
    zips_dir = Path(args.zips) if args.zips else (out / "_zips")
    manifest_path = out / "manifest.json"

    frames: list[pd.DataFrame] = []
    manifest = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": BASE_URL,
        "pipe_filtered": not args.no_pipe_filter,
        "quarters": [],
        "rows": 0,
    }
    for year, quarter in quarter_range(args.start, args.end):
        label = f"{year}q{quarter}"
        cached = quarter_dir / f"{label}.csv.gz"
        zip_path = zips_dir / f"{label}.zip"
        if not zip_path.is_file():
            alt_zip = zips_dir / f"{label}_form345.zip"
            if alt_zip.is_file():
                zip_path = alt_zip
        print(f"[insider] {label}", flush=True)
        if cached.is_file() and not args.rebuild:
            frame = pd.read_csv(cached)
        elif zip_path.is_file():
            frame = process_quarter(zip_path, filter_pipe=not args.no_pipe_filter)
            if not args.keep_zips and not args.offline:
                zip_path.unlink(missing_ok=True)
            frame.to_csv(cached, index=False, compression="gzip")
        elif args.offline:
            print(f"  {label}: missing offline zip, skipped", flush=True)
            continue
        else:
            url = f"{BASE_URL}/{label}_form345.zip"
            if not download(url, zip_path):
                print(f"  {label}: not published, skipped", flush=True)
                continue
            frame = process_quarter(zip_path, filter_pipe=not args.no_pipe_filter)
            if not args.keep_zips:
                zip_path.unlink(missing_ok=True)
            frame.to_csv(cached, index=False, compression="gzip")
        print(f"  {label}: {len(frame):,} purchases", flush=True)
        manifest["quarters"].append(label)
        if not frame.empty:
            frames.append(frame)

    if not frames:
        print("[insider] no data collected", file=sys.stderr)
        return 1
    purchases = pd.concat(frames, ignore_index=True)
    purchases.to_csv(out / args.out_file, index=False, compression="gzip")
    clustered = clusters(purchases)
    clustered.to_csv(out / "insider_clusters.csv.gz", index=False, compression="gzip")
    manifest["rows"] = int(len(purchases))
    manifest["clusters"] = int(len(clustered))
    manifest["generated_utc"] = datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[insider] wrote {len(purchases):,} purchases / {len(clustered):,} cluster-months",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
