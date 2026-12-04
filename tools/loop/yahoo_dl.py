import csv, json, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

TICKERS = ["SPY", "QQQ", "IWM", "EFA", "TLT", "GLD",
           "XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU", "XLB", "XLRE", "XLY", "XLC"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
START = 1262304000  # 2010-01-01
out_dir = Path("data/yahoo")
out_dir.mkdir(parents=True, exist_ok=True)

for ticker in TICKERS:
    dest = out_dir / f"{ticker}.csv"
    if dest.exists() and dest.stat().st_size > 1000:
        print(ticker, "cached")
        continue
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
           f"?period1={START}&period2={int(time.time())}&interval=1d"
           "&events=div%2Csplit&includeAdjustedClose=true")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as resp:
        data = json.load(resp)
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        print(ticker, "NO DATA")
        continue
    r = result[0]
    ts = r.get("timestamp") or []
    q = (r.get("indicators", {}).get("quote") or [{}])[0]
    adj = ((r.get("indicators", {}).get("adjclose") or [{}])[0] or {}).get("adjclose") or []
    rows = 0
    with dest.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "open", "high", "low", "close", "adjclose", "volume"])
        for i, stamp in enumerate(ts):
            day = datetime.fromtimestamp(stamp, tz=timezone.utc).strftime("%Y-%m-%d")
            vals = [q.get(k, [None] * len(ts))[i] for k in ("open", "high", "low", "close", "volume")]
            a = adj[i] if i < len(adj) else None
            if vals[3] is None or a is None:
                continue
            w.writerow([day, *vals, a])
            rows += 1
    first = open(dest).readlines()[1].split(",")[0]
    last = open(dest).readlines()[-1].split(",")[0]
    print(f"{ticker} {rows} rows {first} -> {last}")

print("total", sum(1 for _ in out_dir.glob("*.csv")), "files")
