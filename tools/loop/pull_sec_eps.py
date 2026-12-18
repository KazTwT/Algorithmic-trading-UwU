"""Pull as-reported quarterly diluted EPS from SEC EDGAR company facts.

Free, no key.  Writes data/sec/eps/<TICKER>.json with the raw fact list plus a
cleaned quarterly table: period end, first public filing date, EPS value.

Resumable: skips tickers already on disk.
"""
import glob
import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
DATA = os.path.join(ROOT, "data", "stage_a")
OUTDIR = os.path.join(ROOT, "data", "sec", "eps")
UA = {"User-Agent": "quant-research contact@example.com"}

CONCEPTS = ["EarningsPerShareDiluted", "EarningsPerShareBasic",
            "EarningsPerShareBasicAndDiluted"]


def get(url, tries=3):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as f:
                return f.read()
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(1.5 * (k + 1))


def cik_map():
    d = json.loads(get("https://www.sec.gov/files/company_tickers.json"))
    return {v["ticker"].upper(): int(v["cik_str"]) for v in d.values()}


def quarterly(facts):
    """Keep ~quarterly periods, first-filed value per period end."""
    best = {}
    for f in facts:
        s, e = f.get("start"), f.get("end")
        if not s or not e:
            continue
        try:
            import datetime as dt
            d0 = dt.date.fromisoformat(s)
            d1 = dt.date.fromisoformat(e)
        except Exception:
            continue
        days = (d1 - d0).days
        if not (70 <= days <= 110):
            continue
        v = f.get("val")
        if v is None:
            continue
        key = e
        prev = best.get(key)
        if prev is None or f.get("filed", "9999") < prev["filed"]:
            best[key] = {"end": e, "filed": f.get("filed"), "val": float(v),
                         "form": f.get("form")}
    return sorted(best.values(), key=lambda r: r["end"])


def one(t, cik):
    p = os.path.join(OUTDIR, f"{t}.json")
    if os.path.exists(p):
        return t, "cached"
    for c in CONCEPTS:
        url = (f"https://data.sec.gov/api/xbrl/companyconcept/"
               f"CIK{cik:010d}/us-gaap/{c}.json")
        try:
            d = json.loads(get(url))
        except Exception:
            continue
        units = d.get("units", {})
        facts = units.get("USD/shares") or units.get("USD-per-shares") or []
        q = quarterly(facts)
        if len(q) >= 12:
            with open(p, "w") as f:
                json.dump({"ticker": t, "cik": cik, "concept": c,
                           "quarterly": q}, f)
            return t, f"ok {c} n={len(q)}"
    return t, "none"


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    tickers = sorted(os.path.basename(f)[:-4]
                     for f in glob.glob(os.path.join(DATA, "*.csv")))
    cm = cik_map()
    todo = [(t, cm[t]) for t in tickers if t in cm]
    print(f"tickers={len(tickers)} with_cik={len(todo)}")
    done = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for t, st in ex.map(lambda a: one(*a), todo):
            done += 1
            if done % 50 == 0:
                print(f"  {done}/{len(todo)}")
    files = glob.glob(os.path.join(OUTDIR, "*.json"))
    print(f"cached files: {len(files)}")


if __name__ == "__main__":
    main()
