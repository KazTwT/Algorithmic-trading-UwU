"""Download consolidated short interest from FINRA's public API.

The API paginates at 5,000 rows and sorts by settlement date ascending, so the
ingest walks offsets and stops once it passes the requested end date. Every row
carries `settlementDate` and `symbolCode`; short interest is published twice a
month, so a signal can use only data that was public on that date.

Output: <out>/short_interest.csv.gz
  symbol, settlement_date, short_qty, days_to_cover, avg_daily_volume
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BASE = "https://api.finra.org/data/group/OTCMarket/name/ConsolidatedShortInterest"
PAGE = 5000
USER_AGENT = "QuantTrader V19 research ops@quanttrader.local"


def fetch_page(offset: int) -> list[dict]:
    request = urllib.request.Request(
        f"{BASE}?limit={PAGE}&offset={offset}",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2020-04-01")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--out", default="data/sec_short_interest")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    start, end = args.start, args.end
    rows: list[dict] = []
    offset = 0
    pages = 0
    last_date = ""
    while True:
        try:
            page = fetch_page(offset)
        except urllib.error.HTTPError as exc:
            print(f"[finra] offset {offset}: HTTP {exc.code}", file=sys.stderr)
            break
        if not page:
            break
        pages += 1
        stop = False
        for item in page:
            date = str(item.get("settlementDate") or "")
            if not date:
                continue
            last_date = date
            if date > end:
                stop = True
                break
            if date < start:
                continue
            rows.append(
                {
                    "symbol": str(item.get("symbolCode") or "").upper(),
                    "settlement_date": date,
                    "short_qty": item.get("currentShortPositionQuantity"),
                    "days_to_cover": item.get("daysToCoverQuantity"),
                    "avg_daily_volume": item.get("averageDailyVolumeQuantity"),
                }
            )
        print(
            f"[finra] page {pages} offset {offset}: {len(page)} rows, "
            f"date {last_date}, kept {len(rows):,}",
            flush=True,
        )
        if stop:
            break
        offset += PAGE
        if pages > 400:  # safety bound
            break
        time.sleep(0.15)

    if not rows:
        print("[finra] no rows collected", file=sys.stderr)
        return 1
    frame = pd.DataFrame(rows)
    frame = frame[frame["symbol"].str.len() > 0]
    frame = frame.drop_duplicates(subset=["symbol", "settlement_date"])
    frame.to_csv(out / "short_interest.csv.gz", index=False, compression="gzip")
    manifest = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": BASE,
        "start": start,
        "end": end,
        "rows": int(len(frame)),
        "symbols": int(frame["symbol"].nunique()),
        "settlements": int(frame["settlement_date"].nunique()),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[finra] wrote {len(frame):,} rows, {manifest['settlements']} settlements, "
        f"{manifest['symbols']:,} symbols",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
