"""Robust Yahoo chart-API puller for the stage_a coverage gap.

Yahoo 429s aggressively; the previous puller gave up after 3 tries. This one
rotates query1/query2, backs off exponentially, and retries hard. Writes
data/stage_a/<TICKER>.csv in the existing schema. Never overwrites.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

import pandas as pd

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
STAGE = os.path.join(ROOT, "data", "stage_a")
REFS = os.path.join(ROOT, "data", "refs", "membership.csv")
LOG = os.path.join(ROOT, "results", "pull_missing2.json")

P1 = 1420070400  # 2015-01-01
P2 = 1767225600  # 2026-01-01
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
}
HOSTS = ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
URL = "https://{h}/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d&events=div%2Csplits"


def fetch(sym, tries=8):
    last = None
    for k in range(tries):
        host = HOSTS[k % len(HOSTS)]
        url = URL.format(h=host, sym=sym, p1=P1, p2=P2)
        try:
            req = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(req, timeout=45).read())
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (404, 400):
                raise RuntimeError("HTTP %d" % e.code)
            time.sleep(min(3 * (k + 1), 45))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(min(2 * (k + 1), 30))
    raise RuntimeError("%s: %s" % (type(last).__name__, last))


def to_frame(payload):
    res = payload["chart"]["result"][0]
    ts = res.get("timestamp") or []
    if not ts:
        raise RuntimeError("no timestamps")
    q = res["indicators"]["quote"][0]
    adj = res["indicators"].get("adjclose", [{}])[0].get("adjclose")
    df = pd.DataFrame({
        "date": pd.to_datetime(ts, unit="s", utc=True).tz_convert("America/New_York").date,
        "open": q.get("open"),
        "high": q.get("high"),
        "low": q.get("low"),
        "close": q.get("close"),
        "volume": q.get("volume"),
        "adjclose": adj if adj is not None else q.get("close"),
    })
    df = df.dropna(subset=["close", "adjclose"])
    df = df[df["close"] > 0]
    df = df.drop_duplicates(subset="date", keep="last").sort_values("date")
    if len(df) < 150:
        raise RuntimeError("only %d rows" % len(df))
    return df


def main():
    m = pd.read_csv(REFS)
    m["ticker"] = m["ticker"].astype(str)
    have = {f[:-4] for f in os.listdir(STAGE) if f.endswith(".csv")}
    m["key"] = m["ticker"].str.replace(".", "-", regex=False)
    win = m[(m["start_date"].astype(str) <= "2025-12-30")
            & (m["end_date"].isna() | (m["end_date"].astype(str) >= "2017-01-03"))]
    todo = sorted(set(win["key"]) - have)
    print("missing in window: %d" % len(todo), flush=True)

    ok, failed = [], []
    for n, t in enumerate(todo, 1):
        path = os.path.join(STAGE, "%s.csv" % t)
        if os.path.exists(path) and os.path.getsize(path) > 5000:
            ok.append(t)
            continue
        try:
            df = to_frame(fetch(t))
            df.to_csv(path, index=False, float_format="%.6f")
            ok.append(t)
            print("[%d/%d] %s %d rows" % (n, len(todo), t, len(df)), flush=True)
        except Exception as exc:  # noqa: BLE001
            failed.append({"ticker": t, "error": str(exc)[:160]})
            print("[%d/%d] %s FAIL %s" % (n, len(todo), t, str(exc)[:70]), flush=True)
        time.sleep(0.5)

    json.dump({"pulled": ok, "failed": failed, "total": len(todo)},
              open(LOG, "w"), indent=1)
    print("DONE ok=%d fail=%d" % (len(ok), len(failed)), flush=True)


if __name__ == "__main__":
    main()
