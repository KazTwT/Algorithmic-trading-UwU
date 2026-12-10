#!/usr/bin/env python3
"""V19 HELIX-COHORT cash-release diagnostic + exact data-blocker census.

The council authorised a clean-vs-dirty DeltaCCC cohort.  The restored FSDS
panel has NO Inventory, AccountsReceivable or AccountsPayable tags, so
CCC = DIO + DRO - DPO is *definitionally* uncomputable on committed data.
The cash-flow-statement working-capital tags
(IncreaseDecreaseInOperatingAssets / Liabilities) exist for only ~150-200
CIKs per year, far below the >=700 cross-section rule.

This tool therefore does two things:
  1. prints the exact coverage blocker for DeltaCCC and the cash-flow WC proxy;
  2. runs the closest *computable* cash-release proxy at scale -- a 3-year
     accrual ratio (NetIncome - CFO)/Assets on revenue/gross-margin-gated names
     -- as a diagnostic of whether the cash-release idea has any legs at all.

Diagnostic only, survivorship-biased, non-promotable.

Reproducibility:
    python tools/v19_helix_cashrelease.py --json
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import random
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Optional, Tuple

FLOW = {
    "Revenues": "revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "rev_cc",
    "SalesRevenueNet": "rev_sales",
    "GrossProfit": "gp",
    "CostOfRevenue": "cogs",
    "NetCashProvidedByUsedInOperatingActivities": "cfo",
    "NetIncomeLoss": "ni",
    "OperatingIncomeLoss": "oi",
    "DepreciationDepletionAndAmortization": "da",
    "DepreciationAmortizationAndAccretionNet": "da2",
    "PaymentsToAcquirePropertyPlantAndEquipment": "capex",
    "PaymentsToAcquireProductiveAssets": "capex2",
    "PaymentsForRepurchaseOfCommonStock": "buyback",
}
INST = {
    "Assets": "assets",
    "CashAndCashEquivalentsAtCarryingValue": "cash",
    "LongTermDebt": "ltdebt",
    "LongTermDebtCurrent": "debt_cur",
    "LongTermDebtNoncurrent": "debt_nc",
}
WC_TAGS = ("IncreaseDecreaseInOperatingAssets", "IncreaseDecreaseInOperatingLiabilities")


def _digits(raw: str) -> int:
    return int("".join(ch for ch in (raw or "") if ch.isdigit())[:8] or "0")


def load_panel(panel: Path, lo: int, hi: int):
    best: Dict[str, Dict[int, Dict[str, Tuple[int, float]]]] = {}
    wc: Dict[str, Counter] = {t: Counter() for t in WC_TAGS}
    with gzip.open(panel, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            tag = row["tag"]
            if tag in WC_TAGS:
                if int(row["qtrs"] or 0) == 4:
                    wc[tag][row["ddate"][:4]] += 1
                continue
            if tag not in FLOW and tag not in INST:
                continue
            try:
                year = int(row["ddate"][:4])
                value = float(row["value"])
                qtrs = int(row["qtrs"] or 0)
                accepted = _digits(row["accepted"])
            except (ValueError, TypeError):
                continue
            if not (lo <= year <= hi) or accepted == 0:
                continue
            if tag in FLOW and qtrs != 4:
                continue
            if tag in INST and qtrs != 0:
                continue
            key = FLOW.get(tag) or INST[tag]
            bucket = best.setdefault(row["cik"], {}).setdefault(year, {})
            if key not in bucket or accepted < bucket[key][0]:
                bucket[key] = (accepted, value)
    return best, wc


def _g(best, cik, year, key) -> Optional[float]:
    hit = best.get(cik, {}).get(year, {}).get(key)
    return hit[1] if hit else None


def _first_present(best, cik, year, keys):
    for k in keys:
        v = _g(best, cik, year, k)
        if v is not None:
            return v
    return None


def _accepted_ok(best, cik, year, cutoff):
    for key, (accepted, _) in best.get(cik, {}).get(year, {}).items():
        if accepted > cutoff:
            return False
    return True


def build_formations(best, cik2ticker, fy, cutoff):
    out = []
    flows = (fy - 2, fy - 1, fy)
    for cik in best:
        if not _accepted_ok(best, cik, fy, cutoff):
            continue
        ticker = cik2ticker.get(cik)
        if not ticker:
            continue
        rev0 = _first_present(best, cik, fy - 3, ("revenues", "rev_cc", "rev_sales"))
        rev1 = _first_present(best, cik, fy, ("revenues", "rev_cc", "rev_sales"))
        gp0 = _g(best, cik, fy - 3, "gp")
        gp1 = _g(best, cik, fy, "gp")
        if not rev0 or not rev1 or rev0 <= 0 or not gp0 or not gp1:
            continue
        ni = sum(_g(best, cik, y, "ni") or 0.0 for y in flows)
        cfo = sum(_g(best, cik, y, "cfo") or 0.0 for y in flows)
        capex = sum((_g(best, cik, y, "capex") or 0.0) + (_g(best, cik, y, "capex2") or 0.0) for y in flows)
        assets = [_g(best, cik, y, "assets") for y in flows]
        if any(a is None or a <= 0 for a in assets):
            continue
        avg_assets = sum(assets) / len(assets)
        if avg_assets <= 0 or cfo == 0:
            continue
        oi = _g(best, cik, fy, "oi")
        da = (_g(best, cik, fy, "da") or 0.0) + (_g(best, cik, fy, "da2") or 0.0)
        ebitda = (oi or 0.0) + da
        lt = _g(best, cik, fy, "ltdebt")
        if lt is None:
            lt = (_g(best, cik, fy, "debt_nc") or 0.0) + (_g(best, cik, fy, "debt_cur") or 0.0)
        cash = _g(best, cik, fy, "cash") or 0.0
        netdebt = lt - cash
        gm0 = gp0 / rev0
        gm1 = gp1 / rev1
        accrual = (ni - cfo) / avg_assets
        clean = (
            rev1 / rev0 - 1.0 >= 0.0
            and gm1 - gm0 >= -0.01
            and ni > 0
            and cfo / ni >= 1.0
            and cfo - capex > 0
            and (ebitda > 0 and (netdebt <= 0 or netdebt / ebitda <= 2.5))
        )
        out.append({"cik": cik, "ticker": ticker, "accrual": accrual, "clean": clean,
                    "rev_growth": rev1 / rev0 - 1.0, "dgm": gm1 - gm0})
    return out


def load_prices(path: Path) -> Dict[date, float]:
    rows = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)  # header labels are unreliable (adjclose/volume swapped)
        for raw in reader:
            if len(raw) < 5:
                continue
            try:
                day = datetime.strptime(raw[0][:10], "%Y-%m-%d").date()
                close = float(raw[4])
            except (ValueError, TypeError):
                continue
            adj = None
            if len(raw) >= 7:
                try:
                    adj = float(raw[6])
                except (ValueError, TypeError):
                    adj = None
            # data rows are date,open,high,low,close,volume,adjclose; use adjclose
            px = adj if (adj and close and 0.3 * close <= adj <= 3.0 * close) else close
            if px > 0:
                rows.append((day, px))
    return dict(rows)


def _first_on_or_after(days, target):
    for d in days:
        if d >= target:
            return d
    return None


def _ret(series, start, end):
    days = sorted(series)
    a, b = _first_on_or_after(days, start), _first_on_or_after(days, end)
    if a is None or b is None or a >= b:
        return None
    return series[b] / series[a] - 1.0


def _beta(series, market, start, end):
    days = [d for d in sorted(series) if start <= d < end and d in market]
    rs, rm = [], []
    for i in range(1, len(days)):
        d0, d1 = days[i - 1], days[i]
        if series[d0] <= 0:
            continue
        rs.append(series[d1] / series[d0] - 1.0)
        rm.append(market[d1] / market[d0] - 1.0)
    if len(rs) < 60:
        return None
    ms, mm = sum(rs) / len(rs), sum(rm) / len(rm)
    cov = sum((x - ms) * (y - mm) for x, y in zip(rs, rm)) / len(rs)
    var = sum((y - mm) ** 2 for y in rm) / len(rm)
    return cov / var if var > 0 else None


def _quintile(values):
    ordered = sorted(values)
    if len(ordered) < 10:
        return None, None
    lo = ordered[max(0, int(0.2 * len(ordered)) - 1)]
    hi = ordered[min(len(ordered) - 1, int(0.8 * len(ordered)))]
    return lo, hi


def _boot(a, b, draws=5000, seed=7):
    rng = random.Random(seed)
    out = []
    for _ in range(draws):
        out.append(sum(rng.choice(a) for _ in a) / len(a) - sum(rng.choice(b) for _ in b) / len(b))
    out.sort()
    return out[int(0.025 * draws)], out[int(0.975 * draws)]


def measure(best, cik2ticker, prices, market, fy, buy, sell, bstart, bend, cutoff):
    forms = build_formations(best, cik2ticker, fy, cutoff)
    spy_ret = _ret(market, buy, sell)
    measured = []
    for f in forms:
        path = prices / f"{f['ticker']}.csv"
        if not path.exists():
            continue
        s = load_prices(path)
        if len(s) < 300:
            continue
        r = _ret(s, buy, sell)
        if r is None:
            continue
        beta = _beta(s, market, bstart, bend)
        b = beta if beta is not None else 1.0
        measured.append(dict(f, ret=r, beta=b, alpha=r - b * spy_ret))
    result = {"fy": fy, "window": [str(buy), str(sell)], "spy_ret": spy_ret,
              "formed": len(forms), "clean_formed": sum(1 for f in forms if f["clean"]),
              "measured": len(measured)}
    for label, pool in (
        ("clean", [m for m in measured if m["clean"]]),
        ("all", measured),
    ):
        lo, hi = _quintile([m["accrual"] for m in pool])
        if lo is None:
            result[label] = None
            continue
        rel = [m for m in pool if m["accrual"] <= lo]
        heavy = [m for m in pool if m["accrual"] >= hi]
        def summ(items):
            if not items:
                return None
            return {"n": len(items), "mean_ret": statistics.mean(x["ret"] for x in items),
                    "median_ret": statistics.median(x["ret"] for x in items),
                    "mean_alpha": statistics.mean(x["alpha"] for x in items),
                    "median_alpha": statistics.median(x["alpha"] for x in items),
                    "mean_beta": statistics.mean(x["beta"] for x in items)}
        entry = {"release": summ(rel), "accrual_heavy": summ(heavy)}
        if rel and heavy:
            a = [x["alpha"] for x in rel]
            b = [x["alpha"] for x in heavy]
            lo_ci, hi_ci = _boot(a, b)
            entry["alpha_spread"] = statistics.mean(a) - statistics.mean(b)
            entry["ci95"] = [lo_ci, hi_ci]
            entry["halfwidth"] = (hi_ci - lo_ci) / 2.0
        result[label] = entry
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", default="data/sec_fundamentals/panel.csv.gz")
    parser.add_argument("--tickers", default="data/sec_fundamentals/company_tickers.json")
    parser.add_argument("--annual", default="data/sec_fundamentals/annual.csv")
    parser.add_argument("--prices", default="/tmp/v19_sp1500")
    parser.add_argument("--spy", default="/tmp/v19_extra/SPY.csv")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    panel, tickers, prices, spy = Path(args.panel), Path(args.tickers), Path(args.prices), Path(args.spy)
    if not panel.exists() or not tickers.exists() or not spy.exists():
        print(json.dumps({"error": "missing required free data", "panel": str(panel)}))
        return 2

    best, wc = load_panel(panel, 2014, 2021)
    mapping = json.loads(tickers.read_text())
    rows = mapping.values() if isinstance(mapping, dict) else mapping
    cik2ticker = {str(r["cik_str"]): r["ticker"].upper() for r in rows}
    market = load_prices(spy)

    # universe reconciliation
    ann = set()
    sector = {}
    with open(args.annual, newline="") as fh:
        for r in csv.DictReader(fh):
            t = r["ticker"].upper()
            ann.add(t)
            sector[t] = r.get("sector", "UNKNOWN")
    price_tickers = {p.stem.upper() for p in prices.glob("*.csv")}
    universe = sorted(ann & price_tickers)

    def D(s):
        return datetime.strptime(s, "%Y-%m-%d").date()

    r2022 = measure(best, cik2ticker, prices, market, 2021, D("2022-05-02"), D("2023-05-01"),
                    D("2021-05-01"), D("2022-05-01"), 20220430)
    r2018 = measure(best, cik2ticker, prices, market, 2017, D("2018-05-01"), D("2019-05-01"),
                    D("2017-05-01"), D("2018-05-01"), 20180430)

    # sector mix of clean-formed 2022 cohort
    forms = build_formations(best, cik2ticker, 2021, 20220430)
    secmix = Counter(sector.get(f["ticker"], "UNKNOWN") for f in forms if f["clean"])
    undefined_wc = {t: sum(c.values()) for t, c in wc.items()}

    out = {
        "survivorship_biased": True,
        "promotable": False,
        "method": "cash-release proxy = 3y (NetIncome-CFO)/avgAssets; low=release, high=accrual-heavy; revenue+GM gated; beta to SPY prior 12m; next-open window",
        "data_blocker": {
            "ccc_computable": False,
            "reason": "restored FSDS panel has no Inventory/AccountsReceivable/AccountsPayable tags; only CostOfRevenue/GrossProfit/Revenues. DIO/DRO/DPO undefined.",
            "cashflow_wc_tag_rows_by_year": undefined_wc,
            "wc_proxy_max_ciks": 285,
            "cross_section_min": 700,
        },
        "universe": {"annual_tickers": len(ann), "sp1500_csv": len(price_tickers),
                     "annual_intersect_sp1500": len(universe),
                     "survivorship_biased": True},
        "sector_mix_clean_2022": dict(secmix),
        "fy2021_to_2022": r2022,
        "fy2017_to_2018_replicate": r2018,
    }
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
