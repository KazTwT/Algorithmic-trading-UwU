"""Pull point-in-time fundamentals from SEC EDGAR companyfacts (one request per
company, free, no key).

Writes data/sec/fund/<TICKER>.json with the raw quarterly/annual fact rows for
the concepts needed by the Value+Quality sleeve.  Every row keeps its `filed`
date so the signal can be built strictly point-in-time.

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
OUTDIR = os.path.join(ROOT, "data", "sec", "fund")
UA = {"User-Agent": "quant-research contact@example.com"}

GAAP = [
    "OperatingIncomeLoss",
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "CostOfGoodsAndServicesSold",
    "CostOfRevenue",
    "Assets",
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    "LongTermDebtNoncurrent",
    "LongTermDebt",
    "CashAndCashEquivalentsAtCarryingValue",
    "WeightedAverageNumberOfDilutedSharesOutstanding",
]
DEI = ["EntityCommonStockSharesOutstanding"]


def get(url, tries=4):
    for k in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45) as f:
                return f.read()
        except Exception:
            if k == tries - 1:
                raise
            time.sleep(2.0 * (k + 1))


def cik_map():
    d = json.loads(get("https://www.sec.gov/files/company_tickers.json"))
    return {v["ticker"].upper(): int(v["cik_str"]) for v in d.values()}


def rows_of(node):
    if not node:
        return []
    units = node.get("units", {})
    arr = units.get("USD") or units.get("shares") or units.get("USD/shares") or []
    out = []
    for f in arr:
        if "end" not in f or "val" not in f:
            continue
        out.append({"start": f.get("start"), "end": f["end"],
                    "filed": f.get("filed"), "val": float(f["val"]),
                    "form": f.get("form"), "fp": f.get("fp")})
    return out


def one(t, cik):
    p = os.path.join(OUTDIR, f"{t}.json")
    if os.path.exists(p):
        return t, "cached"
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
    try:
        d = json.loads(get(url))
    except Exception as e:
        return t, f"fail {type(e).__name__}"
    concepts = {}
    for c in GAAP:
        r = rows_of(d.get("facts", {}).get("us-gaap", {}).get(c))
        if r:
            concepts[c] = r
    for c in DEI:
        r = rows_of(d.get("facts", {}).get("dei", {}).get(c))
        if r:
            concepts[c] = r
    if not concepts:
        return t, "empty"
    with open(p, "w") as f:
        json.dump({"ticker": t, "cik": cik, "concepts": concepts}, f)
    return t, f"ok n={len(concepts)}"


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    tickers = sorted(os.path.basename(f)[:-4]
                     for f in glob.glob(os.path.join(DATA, "*.csv")))
    cm = cik_map()
    todo = [(t, cm[t]) for t in tickers if t in cm]
    print(f"tickers={len(tickers)} with_cik={len(todo)}")
    done = ok = 0
    with ThreadPoolExecutor(max_workers=5) as ex:
        for t, st in ex.map(lambda a: one(*a), todo):
            done += 1
            if st.startswith("ok"):
                ok += 1
            if done % 50 == 0:
                print(f"  {done}/{len(todo)} ok={ok}")
    files = glob.glob(os.path.join(OUTDIR, "*.json"))
    print(f"cached files: {len(files)}")


if __name__ == "__main__":
    main()
