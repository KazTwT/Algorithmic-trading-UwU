#!/usr/bin/env python3
"""V19 HELIX-CASHRELEASE coverage gate (deterministic, diagnostic only).

The council authorised exactly one change: re-extract the three balance-sheet
tags ``InventoryNet``, ``AccountsReceivableNetCurrent`` and
``AccountsPayableCurrent`` from the *committed* FSDS vintage and print FY2021
joint coverage.  This runner is that gate.

It refuses to fabricate.  If the raw FSDS zips are not present under
``data/sec_fundamentals/_zips`` it prints ``raw_vintage_present=false`` and
``coverage=0``, which fails the pre-registered ``>=700 CIKs with 3 consecutive
annual values`` keep condition.

Reproducibility:
    python tools/v19_cashrelease_coverage.py --json

Data (free only):
    data/sec_fundamentals/_zips/*.zip   raw FSDS quarterly bundles (num/sub)
    data/sec_fundamentals/panel.csv.gz  the 29-tag derived panel (fallback census)
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Optional, Set

BS_TAGS = (
    "InventoryNet",
    "AccountsReceivableNetCurrent",
    "AccountsPayableCurrent",
)
YEARS = (2018, 2019, 2020, 2021)
MIN_COVERAGE = 700
MIN_CONSECUTIVE = 3


def _digits(raw: str) -> int:
    return int("".join(ch for ch in (raw or "") if ch.isdigit())[:8] or "0")


def _iter_num_lines(zpath: Path):
    with zipfile.ZipFile(zpath) as zf:
        names = {n.lower(): n for n in zf.namelist()}
        num_name = names.get("num.txt")
        sub_name = names.get("sub.txt")
        if not num_name or not sub_name:
            return
        cik_of: Dict[str, str] = {}
        with zf.open(sub_name) as handle:
            reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8", errors="replace"), delimiter="\t")
            for row in reader:
                adsh = (row.get("adsh") or "").strip()
                cik = (row.get("cik") or "").strip()
                if adsh and cik:
                    cik_of[adsh] = cik
        with zf.open(num_name) as handle:
            reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8", errors="replace"), delimiter="\t")
            for row in reader:
                tag = (row.get("tag") or "").strip()
                if tag not in BS_TAGS:
                    continue
                adsh = (row.get("adsh") or "").strip()
                cik = cik_of.get(adsh)
                if not cik:
                    continue
                try:
                    year = int((row.get("ddate") or "0")[:4])
                    qtrs = int(row.get("qtrs") or 0)
                    value = float(row.get("value") or "nan")
                except (TypeError, ValueError):
                    continue
                if qtrs != 0 or year not in YEARS:
                    continue
                yield cik, tag, year, value


def scan_raw(zips: list[Path]) -> Dict[str, Dict[str, Dict[int, float]]]:
    """cik -> tag -> year -> value (last value wins; coverage gate only)."""
    out: Dict[str, Dict[str, Dict[int, float]]] = defaultdict(lambda: defaultdict(dict))
    for zpath in zips:
        try:
            for cik, tag, year, value in _iter_num_lines(zpath):
                out[cik][tag][year] = value
        except (zipfile.BadZipFile, OSError, KeyError):
            continue
    return out


def coverage(raw: Dict[str, Dict[str, Dict[int, float]]]) -> Dict[str, int]:
    all_three = 0
    consecutive_three = 0
    per_tag = Counter()
    for _cik, tags in raw.items():
        have = [tag for tag in BS_TAGS if tag in tags]
        for tag in have:
            per_tag[tag] += 1
        if len(have) != len(BS_TAGS):
            continue
        all_three += 1
        # three consecutive fiscal years of every tag present
        years_ok = 0
        for y in (2019, 2020, 2021):
            if all(y in tags[tag] for tag in BS_TAGS):
                years_ok += 1
        if years_ok >= MIN_CONSECUTIVE:
            consecutive_three += 1
    return {
        "ciks_with_any_tag": len(raw),
        "ciks_with_all_three": all_three,
        "ciks_with_three_consecutive_annual": consecutive_three,
        "rows_by_tag": dict(per_tag),
    }


def derived_panel_census(panel: Path) -> Dict[str, object]:
    if not panel.exists():
        return {"panel_present": False}
    tags = Counter()
    rows = 0
    with gzip.open(panel, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows += 1
            tags[row["tag"]] += 1
    return {
        "panel_present": True,
        "panel_rows": rows,
        "panel_unique_tags": len(tags),
        "missing_tag_rows": {tag: tags.get(tag, 0) for tag in BS_TAGS},
        "id_operating_assets_rows": tags.get("IncreaseDecreaseInOperatingAssets", 0),
        "id_operating_liabilities_rows": tags.get("IncreaseDecreaseInOperatingLiabilities", 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zips", default="data/sec_fundamentals/_zips")
    parser.add_argument("--panel", default="data/sec_fundamentals/panel.csv.gz")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    zdir = Path(args.zips)
    zips = sorted(zdir.glob("*.zip")) if zdir.exists() else []
    raw = scan_raw(zips) if zips else {}
    cov = coverage(raw) if raw else {
        "ciks_with_any_tag": 0,
        "ciks_with_all_three": 0,
        "ciks_with_three_consecutive_annual": 0,
        "rows_by_tag": {},
    }
    keep = cov["ciks_with_three_consecutive_annual"] >= MIN_COVERAGE
    out = {
        "lane": "concentrated",
        "lineage": "HELIX-CASHRELEASE",
        "experiment": "re-extract InventoryNet/AccountsReceivableNetCurrent/AccountsPayableCurrent; FY2021 joint coverage gate",
        "survivorship_biased": True,
        "promotable": False,
        "raw_vintage_present": bool(zips),
        "raw_zip_count": len(zips),
        "raw_zip_dir": str(zdir),
        "coverage": cov,
        "derived_panel": derived_panel_census(Path(args.panel)),
        "gate": {
            "min_coverage": MIN_COVERAGE,
            "min_consecutive_annual": MIN_CONSECUTIVE,
            "keep": keep,
            "verdict": "KEEP_MECHANISM" if keep else "KILL_MECHANISM",
        },
    }
    if not zips:
        out["data_blocker"] = (
            "data/sec_fundamentals/_zips is empty; data/ is gitignored, so the "
            "raw FSDS num/sub vintage is not in the workspace. Only the derived "
            "29-tag panel and 28-tag quarterly extracts are present. The "
            "authorised 'same committed vintage' re-extraction cannot run here; "
            "it needs a raw-bundle restore, not a strategy change."
        )
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
