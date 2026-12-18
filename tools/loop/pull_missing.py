"""Fill the stage_a coverage gap from Yahoo's chart API.

The audited panel only covers 60.21% of member-days because 863 tickers in
data/refs/membership.csv have no CSV in data/stage_a. 176 of those are still
active index members (AMZN, COST, AMGN, ADP, ...). This pulls them so the
eligible universe stops being a 354-name subset of a 1,209-name index.

Writes data/stage_a/<TICKER>.csv in the existing schema:
    date,open,high,low,close,volume,adjclose

Never overwrites an existing file. Point-in-time membership is still enforced
downstream by v8_trend.load_membership, so adding names cannot introduce
survivorship bias -- it only removes a data gap.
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
LOG = os.path.join(ROOT, "results", "pull_missing.json")

P1 = 1420070400  # 2015-01-01
P2 = 1767225600  # 2026-01-01
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
URL = ("https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
       "?period1={p1}&period2={p2}&interval=1d&events=div%2Csplits")


def yahoo_symbol(ticker):
    """BRK.B -> BRK-B for Yahoo."""
    return ticker.replace(".", "-")


def fetch(sym, tries=3):
    url = URL.format(sym=sym, p1=P1, p2=P2)
    last = None
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            raw = urllib.request.urlopen(req, timeout=30).read()
            return json.loads(raw)
        except Exception as exc:  # noqa: BLE001 - network, retry then report
            last = exc
            time.sleep(1.5 * (k + 1))
    raise RuntimeError(f"{sym}: {type(last).__name__} {last}")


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
    if len(df) < 300:
        raise RuntimeError(f"only {len(df)} rows")
    return df


def main():
    m = pd.read_csv(REFS)
    m["ticker"] = m["ticker"].astype(str)
    have = {os.path.basename(p)[:-4] for p in os.listdir(STAGE) if p.endswith(".csv")}
    m["key"] = m["ticker"].str.replace(".", "-", regex=False)
    m["has"] = m["key"].isin(have)
    miss = m[~m["has"]]
    active = miss[miss["end_date"].isna() | (miss["end_date"].astype(str) >= "2025-12-01")]
    todo = sorted(active["key"].unique())
    print(f"missing active tickers: {len(todo)}", flush=True)

    ok, failed = [], []
    for n, t in enumerate(todo, 1):
        path = os.path.join(STAGE, f"{t}.csv")
        if os.path.exists(path):
            ok.append(t)
            continue
        try:
            df = to_frame(fetch(yahoo_symbol(t)))
            df.to_csv(path, index=False, float_format="%.6f")
            ok.append(t)
            print(f"[{n}/{len(todo)}] {t} {len(df)} rows", flush=True)
        except Exception as exc:  # noqa: BLE001 - keep going, report at end
            failed.append({"ticker": t, "error": str(exc)[:160]})
            print(f"[{n}/{len(todo)}] {t} FAIL {str(exc)[:80]}", flush=True)
        time.sleep(0.35)

    out = {"pulled": len(ok), "failed": failed, "total": len(todo)}
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "w") as fh:
        json.dump(out, fh, indent=2)
    print(f"\ndone: {len(ok)} ok, {len(failed)} failed", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
