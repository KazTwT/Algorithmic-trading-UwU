"""Panel hygiene: find and drop stale post-delisting prints from the price CSVs.

The V8 research panel (``data/stage_a`` + ``data/tsmom``) is a Yahoo-style
export.  A delisted name can end its series with a run of flat prints at the
deal price (``open == high == low == close``) after its last real session.
Those bars are not tradable and they distort momentum and volatility, so
``v8_trend.mask_stale_prints`` blanks them in memory.  This tool removes them
from disk instead, so every consumer of the panel sees the same clean series.

Rules
-----
stale print : a trailing run of flat bars (``o == h == l == c``) that starts
              after the last bar with a real range (``high > low``) and whose
              volume is under 1% of that last real bar's volume.  Only the
              trailing run is touched; mid-series flat bars are left alone.
impossible  : ``high < low``, close outside ``[low, high]``, non-finite or
              non-positive price.  Reported, never auto-fixed.  A tolerance of
              4 ULPs absorbs the rounding of adjusted prices, same as
              ``v8_trend.load_panel``.
wide range  : ``high > 2 * low``.  Reported only - these are real crash and
              squeeze bars, not corruption.
short       : fewer than 250 rows.  Reported only.

Usage
-----
    python tools/loop/clean_panel.py            # report only
    python tools/loop/clean_panel.py --apply    # rewrite the CSVs
"""
from __future__ import annotations

import argparse
import os
import sys

import pandas as pd
import numpy as np

DATA_DIRS = ("data/stage_a", "data/tsmom")
MIN_ROWS = 250
WIDE_RANGE = 2.0
STALE_VOL_FRAC = 0.01


def _read(path):
    """Return (raw_lines, frame) for one CSV, or (None, None) if unreadable."""
    with open(path, "r", encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines()
    if len(lines) < 2:
        return None, None
    df = pd.read_csv(path, index_col=0)
    df.index = pd.to_datetime(df.index, utc=True, errors="coerce").tz_localize(None)
    return lines, df


def stale_tail(df):
    """Dates of the trailing flat run that follows the last real-range bar.

    A delisted name ends with flat prints at the deal price.  The volume guard
    keeps a genuinely flat OTC session (SBNY trades at $0.09 with a 1c spread)
    out of the cut: a stale print carries under 1% of the last real bar's
    volume, a live flat session carries about the same.
    """
    if not {"open", "high", "low", "close", "volume"} <= set(df.columns):
        return []
    o, h, l, c, v = (pd.to_numeric(df[k], errors="coerce")
                     for k in ("open", "high", "low", "close", "volume"))
    real = (h > l) & h.notna() & l.notna()
    if not real.any():
        return []
    last_real = real.to_numpy().nonzero()[0][-1]
    tail = df.index[last_real + 1:]
    if len(tail) == 0:
        return []
    flat = ((o == h) & (h == l) & (l == c)).to_numpy()[last_real + 1:]
    if not flat.all():
        return []
    ref = float(v.iloc[last_real])
    if not ref > 0:
        return []
    if float(v.iloc[last_real + 1:].max()) >= ref * STALE_VOL_FRAC:
        return []
    return [str(d)[:10] for d in tail]


def impossible_bars(df):
    """Dates where the OHLC is internally impossible."""
    if not {"open", "high", "low", "close"} <= set(df.columns):
        return []
    o, h, l, c = (pd.to_numeric(df[k], errors="coerce")
                  for k in ("open", "high", "low", "close"))
    tol = 4 * np.spacing(c)
    bad = ((h < l) | (c > h + tol) | (c < l - tol) | (l <= 0)
           | h.isna() | l.isna() | c.isna())
    return [str(d)[:10] for d in df.index[bad]]


def wide_range_bars(df):
    """Dates where high > 2 * low (real crash/squeeze bars, not corruption)."""
    if not {"high", "low"} <= set(df.columns):
        return []
    h = pd.to_numeric(df["high"], errors="coerce")
    l = pd.to_numeric(df["low"], errors="coerce")
    return [str(d)[:10] for d in df.index[(h > l * WIDE_RANGE) & (l > 0)]]


def scan():
    """Walk both panel directories and classify every file."""
    report = {"files": 0, "stale": {}, "impossible": {}, "wide": {}, "short": {}}
    for d in DATA_DIRS:
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".csv"):
                continue
            path = os.path.join(d, name)
            tk = name[:-4]
            lines, df = _read(path)
            if df is None:
                continue
            report["files"] += 1
            if len(df) < MIN_ROWS:
                report["short"][tk] = len(df)
            st = stale_tail(df)
            if st:
                report["stale"][tk] = st
            imp = impossible_bars(df)
            if imp:
                report["impossible"][tk] = imp
            wr = wide_range_bars(df)
            if wr:
                report["wide"][tk] = wr
    return report


def apply(report):
    """Drop the stale-print rows from disk.  Returns the number of rows removed."""
    removed = 0
    for tk, dates in sorted(report["stale"].items()):
        for d in DATA_DIRS:
            path = os.path.join(d, f"{tk}.csv")
            if not os.path.exists(path):
                continue
            with open(path, "r", encoding="utf-8", newline="") as fh:
                lines = fh.read().splitlines()
            drop = set(dates)
            keep = [lines[0]] + [ln for ln in lines[1:]
                                 if ln.split(",", 1)[0][:10] not in drop]
            if len(keep) == len(lines):
                continue
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("\n".join(keep) + "\n")
            removed += len(lines) - len(keep)
    return removed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="rewrite the CSVs instead of only reporting")
    args = ap.parse_args(argv)

    rep = scan()
    print(f"{rep['files']} files scanned")
    print(f"stale prints : {len(rep['stale'])} files, "
          f"{sum(len(v) for v in rep['stale'].values())} bars")
    for tk, dates in sorted(rep["stale"].items()):
        print(f"  {tk:<6} {len(dates):>3}  {', '.join(dates)}")
    print(f"impossible   : {len(rep['impossible'])} files")
    for tk, dates in sorted(rep["impossible"].items()):
        print(f"  {tk:<6} {len(dates):>3}  {', '.join(dates[:5])}")
    print(f"wide range   : {len(rep['wide'])} files, "
          f"{sum(len(v) for v in rep['wide'].values())} bars")
    for tk, dates in sorted(rep["wide"].items()):
        print(f"  {tk:<6} {len(dates):>3}  {', '.join(dates[:5])}")
    print(f"short series : {len(rep['short'])} files")
    for tk, n in sorted(rep["short"].items()):
        print(f"  {tk:<6} {n} rows")

    if args.apply:
        n = apply(rep)
        print(f"\nremoved {n} stale rows from disk")
    elif rep["stale"]:
        print("\nre-run with --apply to drop the stale rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
