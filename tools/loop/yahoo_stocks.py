import csv, json, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Point-in-time caveat: this is today's liquid large-cap list, so the backtest
# carries survivorship bias. It is a research universe, not an investable index.
SECTORS = {
    "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology", "AVGO": "Technology",
    "AMD": "Technology", "CRM": "Technology", "ADBE": "Technology", "ORCL": "Technology",
    "CSCO": "Technology", "QCOM": "Technology", "TXN": "Technology", "MU": "Technology",
    "AMAT": "Technology", "LRCX": "Technology", "NOW": "Technology", "INTU": "Technology",
    "IBM": "Technology", "ACN": "Technology",
    "GOOGL": "Communication Services", "META": "Communication Services", "NFLX": "Communication Services",
    "DIS": "Communication Services", "CMCSA": "Communication Services", "T": "Communication Services",
    "VZ": "Communication Services",
    "AMZN": "Consumer Discretionary", "TSLA": "Consumer Discretionary", "HD": "Consumer Discretionary",
    "MCD": "Consumer Discretionary", "NKE": "Consumer Discretionary", "SBUX": "Consumer Discretionary",
    "WMT": "Consumer Staples", "COST": "Consumer Staples", "PG": "Consumer Staples",
    "KO": "Consumer Staples", "PEP": "Consumer Staples", "MDLZ": "Consumer Staples",
    "JPM": "Financials", "BAC": "Financials", "GS": "Financials", "MS": "Financials",
    "V": "Financials", "MA": "Financials", "AXP": "Financials", "BLK": "Financials",
    "JNJ": "Health Care", "UNH": "Health Care", "LLY": "Health Care", "PFE": "Health Care",
    "MRK": "Health Care", "ABBV": "Health Care", "TMO": "Health Care",
    "XOM": "Energy", "CVX": "Energy", "COP": "Energy",
    "CAT": "Industrials", "DE": "Industrials", "HON": "Industrials", "GE": "Industrials",
    "BA": "Industrials", "UPS": "Industrials",
    "NEE": "Utilities", "DUK": "Utilities", "SO": "Utilities",
    "LIN": "Materials", "AMT": "Real Estate", "PLD": "Real Estate",
    "UBER": "Industrials", "PYPL": "Financials",
}

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
START = 1262304000  # 2010-01-01
out_dir = Path("data/yahoo_stocks")
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "sectors.json").write_text(json.dumps(SECTORS, indent=2), encoding="utf-8")

for ticker in SECTORS:
    dest = out_dir / f"{ticker}.csv"
    if dest.exists() and dest.stat().st_size > 1000:
        print(ticker, "cached")
        continue
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
           f"?period1={START}&period2={int(time.time())}&interval=1d"
           "&events=div%2Csplit&includeAdjustedClose=true")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            data = json.load(resp)
    except Exception as exc:  # a dead ticker must not kill the snapshot
        print(ticker, "ERROR", exc)
        continue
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
    print(f"{ticker} {rows} rows")
    time.sleep(0.3)
