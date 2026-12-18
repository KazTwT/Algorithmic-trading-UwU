"""Probe stooq.com for free delisted US equity history (no API key needed)."""
import urllib.request

TICKERS = ["sivb", "frcb", "bbby", "twtr", "atvi", "dish", "dfs", "cern",
           "xlnx", "pxd", "mro", "aapl"]


def fetch(t):
    url = f"https://stooq.com/q/d/l/?s={t}.us&i=d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status, r.read().decode("utf-8", "replace")


for t in TICKERS:
    try:
        code, body = fetch(t)
        lines = [x for x in body.strip().split("\n") if x.strip()]
        ok = len(lines) > 2 and lines[0].lower().startswith("date")
        if ok:
            print(f"{t:6s} {code} rows={len(lines)-1:5d} "
                  f"{lines[1][:10]} -> {lines[-1][:10]}")
        else:
            print(f"{t:6s} {code} rows=0  {lines[0][:50] if lines else ''}")
    except Exception as e:
        print(f"{t:6s} ERR {type(e).__name__}: {e}")
