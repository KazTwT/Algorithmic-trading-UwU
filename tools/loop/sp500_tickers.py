#!/usr/bin/env python3
"""Fetch the current S&P 500 ticker list from free Wikipedia data."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import urllib.request

URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
ANCHOR = "constituents"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def main() -> int:
    if len(sys.argv) not in {2, 3, 4}:
        print(__doc__)
        return 2
    url = sys.argv[2] if len(sys.argv) >= 3 else URL
    anchor = sys.argv[3] if len(sys.argv) >= 4 else ANCHOR
    request = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=60) as response:
        html = response.read().decode("utf-8", "replace")
    start = html.find(f'id="{anchor}"')
    if start < 0:
        start = html.find('class="wikitable')
    if start < 0:
        raise SystemExit("constituents table not found")
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html[start:], re.S)
    tickers = []
    for row in rows:
        match = re.search(r"<a[^>]*>([A-Z][A-Z0-9.\-]{0,6})</a>", row)
        if match:
            ticker = match.group(1).replace(".", "-")
            if ticker not in tickers:
                tickers.append(ticker)
    if len(tickers) < 400:
        raise SystemExit(f"only {len(tickers)} tickers parsed")
    Path(sys.argv[1]).write_text(
        json.dumps({"tickers": tickers}, indent=2) + "\n", encoding="utf-8"
    )
    print(f"wrote {len(tickers)} tickers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
