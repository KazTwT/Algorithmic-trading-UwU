#!/usr/bin/env python3
"""Download free FRED macro series as CSV files. No API key required."""

from __future__ import annotations

from pathlib import Path
import sys
import urllib.request

SERIES = (
    "DGS10",
    "DGS5",
    "DGS2",
    "DGS30",
    "T10Y2Y",
    "T10Y3M",
    "T5YIE",
    "T10YIE",
    "BAMLH0A0HYM2",
    "BAMLC0A0CM",
    "VIXCLS",
    "DFF",
    "NFCI",
    "ANFCI",
    "STLFSI4",
    "UNRATE",
    "PAYEMS",
    "INDPRO",
    "DTWEXBGS",
    "DCOILWTICO",
)
UA = "Mozilla/5.0 (compatible; v19-research/1.0)"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for series in SERIES:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}"
        request = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
        except Exception as exc:  # noqa: BLE001 - free source may be down
            print(series, "ERROR", exc)
            continue
        if len(body) < 50:
            print(series, "EMPTY")
            continue
        (out / f"{series}.csv").write_bytes(body)
        print(series, len(body), "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
