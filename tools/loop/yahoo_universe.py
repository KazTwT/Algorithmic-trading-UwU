"""Download daily bars for an explicit ticker universe (point-in-time lists).

Usage: python tools/loop/yahoo_universe.py tools/loop/universe_2010.json data/yahoo_2010

Writes one CSV per ticker plus sectors.json. Sector labels are a coarse static
map; names outside it get "Other". This is a research diagnostic, not an index.
"""

import csv
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
START = 1262304000  # 2010-01-01

SECTORS = {
    "AAPL": "Technology", "MSFT": "Technology", "CSCO": "Technology",
    "ADSK": "Technology", "AKAM": "Technology", "AMD": "Technology",
    "ADP": "Technology", "CTXS": "Technology", "LLTC": "Technology",
    "NOVL": "Technology", "ORCL": "Technology", "TSS": "Technology",
    "JPM": "Financials", "AFL": "Financials", "BEN": "Financials",
    "EFX": "Financials", "FHN": "Financials", "HCBK": "Financials",
    "IVZ": "Financials", "MMC": "Financials", "MTB": "Financials",
    "NYX": "Financials", "PBI": "Financials", "PNW": "Utilities",
    "JEC": "Industrials", "BA": "Industrials", "GD": "Industrials",
    "GWW": "Industrials", "GE": "Industrials", "ROK": "Industrials",
    "RSG": "Industrials", "UTX": "Industrials", "DXC": "Technology",
    "MRK": "Health Care", "UNH": "Health Care", "CI": "Health Care",
    "DGX": "Health Care", "HNZ": "Consumer Staples", "KG": "Consumer Staples",
    "MHS": "Health Care", "MYL": "Health Care", "PDCO": "Health Care",
    "PKI": "Health Care", "FRX": "Health Care", "CEPH": "Health Care",
    "PG": "Consumer Staples", "KR": "Consumer Staples", "GIS": "Consumer Staples",
    "MCD": "Consumer Discretionary", "SBUX": "Consumer Discretionary",
    "M": "Consumer Discretionary", "BBY": "Consumer Discretionary",
    "HRB": "Consumer Discretionary", "LEG": "Consumer Discretionary",
    "ORLY": "Consumer Discretionary", "TIF": "Consumer Discretionary",
    "SHLD": "Consumer Discretionary", "HST": "Real Estate",
    "PSA": "Real Estate", "VTR": "Real Estate", "COP": "Energy",
    "XTO": "Energy", "SLB": "Energy", "SWN": "Energy", "RDC": "Energy",
    "DTE": "Utilities", "SO": "Utilities", "WEC": "Utilities",
    "ETR": "Utilities", "PNW": "Utilities", "CNP": "Utilities",
    "EQT": "Utilities", "SRE": "Utilities", "NEM": "Materials",
    "DNR": "Energy", "APA": "Energy", "ARG": "Energy",
}


def fetch(ticker: str):
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        f"?period1={START}&period2={int(time.time())}&interval=1d"
        "&events=div%2Csplit&includeAdjustedClose=true"
    )
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.load(resp)


def write_csv(dest: Path, ticker: str) -> int:
    data = fetch(ticker)
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        return 0
    r = result[0]
    ts = r.get("timestamp") or []
    q = (r.get("indicators", {}).get("quote") or [{}])[0]
    adj = ((r.get("indicators", {}).get("adjclose") or [{}])[0] or {}).get(
        "adjclose"
    ) or []
    rows = 0
    with dest.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "open", "high", "low", "close", "adjclose", "volume"])
        for i, stamp in enumerate(ts):
            day = datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d")
            vals = [
                q.get(k, [None] * len(ts))[i]
                for k in ("open", "high", "low", "close", "volume")
            ]
            a = adj[i] if i < len(adj) else None
            if vals[3] is None or a is None:
                continue
            w.writerow([day, *vals, a])
            rows += 1
    return rows


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    tickers = [t.strip().upper() for t in spec["tickers"] if t.strip()]
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    (out / "sectors.json").write_text(
        json.dumps({t: SECTORS.get(t, "Other") for t in tickers}, indent=2),
        encoding="utf-8",
    )
    ok = 0
    for ticker in tickers:
        dest = out / f"{ticker}.csv"
        if dest.exists() and dest.stat().st_size > 1000:
            ok += 1
            print(ticker, "cached")
            continue
        try:
            rows = write_csv(dest, ticker)
        except Exception as exc:
            print(ticker, "ERROR", exc)
            continue
        if rows == 0:
            dest.unlink(missing_ok=True)
            print(ticker, "NO DATA")
        else:
            ok += 1
            print(f"{ticker} {rows} rows")
        time.sleep(0.25)
    print(f"available {ok}/{len(tickers)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
