"""Pull daily OHLCV for the V6 mega-cap tech universe that is missing from data/stage_a.

Yahoo chart API v8, stdlib urllib only (repo venv has no requests/yfinance).
open/high/low are multiplied by adjclose/close so they sit on the same
total-return scale as adjclose -- same convention as the existing stage_a CSVs.
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone

TICKERS = ["AAPL", "MSFT", "NVDA", "AVGO", "AMD", "INTC",
           "TXN", "AMAT", "QCOM", "MU", "ADBE", "CSCO"]
OUT = r"K:\Student\Documents\Algorithmic-trading-in-python\data\stage_a"
P1 = int(datetime(2015, 1, 1, tzinfo=timezone.utc).timestamp())
P2 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())


def fetch(t):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{t}"
           f"?period1={P1}&period2={P2}&interval=1d&events=div,split")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def main():
    ok, bad = [], []
    for t in TICKERS:
        path = os.path.join(OUT, f"{t}.csv")
        if os.path.exists(path):
            print(f"skip {t} (exists)")
            ok.append(t)
            continue
        for attempt in range(3):
            try:
                d = fetch(t)
                res = d["chart"]["result"][0]
                ts = res["timestamp"]
                q = res["indicators"]["quote"][0]
                adj = res["indicators"]["adjclose"][0]["adjclose"]
                rows = []
                for i, tt in enumerate(ts):
                    c = q["close"][i]
                    if c is None or c <= 0:
                        continue
                    a = adj[i] if adj[i] is not None else c
                    f = a / c
                    o = q["open"][i] if q["open"][i] else c
                    h = q["high"][i] if q["high"][i] else c
                    lo = q["low"][i] if q["low"][i] else c
                    rows.append((
                        datetime.fromtimestamp(tt, timezone.utc).strftime("%Y-%m-%d"),
                        round(o * f, 6), round(h * f, 6), round(lo * f, 6),
                        round(c * f, 6), int(q["volume"][i] or 0), round(a, 6),
                    ))
                with open(path, "w", newline="") as fh:
                    fh.write("date,open,high,low,close,volume,adjclose\n")
                    for r in rows:
                        fh.write(",".join(str(x) for x in r) + "\n")
                print(f"ok {t} {len(rows)} rows")
                ok.append(t)
                break
            except Exception as e:
                print(f"retry {t} #{attempt}: {e}")
                time.sleep(2)
        else:
            bad.append(t)
        time.sleep(0.4)
    print(f"DONE ok={len(ok)} bad={bad}")


if __name__ == "__main__":
    main()
