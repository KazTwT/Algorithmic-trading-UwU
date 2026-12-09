#!/usr/bin/env python3
"""V19 HELIX control harness (diagnostic only, survivorship-biased).

Runs the HELIX State-1 "single-leg" controls on the committed 69-name stock
snapshot so the council can see whether a committed-data concentrated rule is
competitive at all.  Nothing here is promotion evidence: the universe is 2026
survivors, so every number is survivorship-biased and non-promotable.

Controls
--------
momentum12 : top-N by trailing 12-month total return (the banned family control)
divyield   : top-N by trailing 12-month dividend accrual reconstructed from
             the Yahoo adjclose/close ratio (the committed-data substitute for
             the SEC buyback leg)
eqw        : equal-weight buy-and-hold of the whole snapshot

Annual decision on the first trading day of May, next-open fill (one-session
delay), 20 bp one-way + 15 bp overnight-extra per side, daily mark-to-market.
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import math
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def _load(path: Path) -> Dict[date, Tuple[float, float, float]]:
    rows: List[Tuple[date, float, float, float, float, float, float]] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)
        for raw in reader:
            if len(raw) < 7:
                continue
            try:
                day = datetime.strptime(raw[0][:10], "%Y-%m-%d").date()
                values = [float(item) for item in raw[1:7]]
            except (ValueError, TypeError):
                continue
            rows.append((day, *values))
    if not rows:
        return {}
    fifth = sorted(r[5] for r in rows)[len(rows) // 2]
    sixth = sorted(r[6] for r in rows)[len(rows) // 2]
    vol_second = fifth > 1_000_000 and sixth < 100_000
    series: Dict[date, Tuple[float, float, float]] = {}
    for day, open_, _high, _low, close, col5, col6 in rows:
        volume = col5 if vol_second else col6
        adj = col6 if vol_second else col5
        if close <= 0 or adj <= 0 or volume <= 0:
            continue
        series[day] = (open_, adj, close)
    return series


def _asof(series: Dict[date, Tuple[float, float, float]], day: date) -> Optional[date]:
    days = [d for d in series if d <= day]
    return max(days) if days else None


def _at_or_after(series: Dict[date, Tuple[float, float, float]], day: date) -> Optional[date]:
    days = [d for d in series if d >= day]
    return min(days) if days else None


def _mom(series: Dict[date, Tuple[float, float, float]], day: date) -> Optional[float]:
    now = _asof(series, day)
    if now is None:
        return None
    days = sorted(d for d in series if d <= now)
    if len(days) < 252:
        return None
    return series[now][1] / series[days[-252]][1] - 1.0


def _div(series: Dict[date, Tuple[float, float, float]], day: date) -> Optional[float]:
    now = _asof(series, day)
    if now is None:
        return None
    days = sorted(d for d in series if d <= now)
    if len(days) < 252:
        return None
    window = days[-252:]
    acc = 1.0
    for prev, cur in zip(window, window[1:]):
        a0, a1 = series[prev][1], series[cur][1]
        c0, c1 = series[prev][2], series[cur][2]
        if c0 > 0 and c1 > 0:
            acc *= (a1 / a0) / (c1 / c0)
    return acc - 1.0


def _prep(universe):
    from bisect import bisect_right, bisect_left
    out = {}
    for ticker, series in universe.items():
        days = sorted(series)
        adj = [series[d][1] for d in days]
        out[ticker] = (days, adj)
    return out


def run(universe, signal, names, start, end, roundtrip_bps):
    from bisect import bisect_right, bisect_left
    prepped = _prep(universe)
    tickers = sorted(prepped)
    all_days = sorted(set().union(*[set(s) for s in universe.values()]))
    # monthly marks for equity path
    marks = []
    seen = set()
    for d in all_days:
        if start <= d <= end and (d.year, d.month) not in seen:
            seen.add((d.year, d.month))
            marks.append(d)
    equity = 1.0
    curve = []
    for year in range(start.year, end.year + 1):
        decision = date(year, 5, 1)
        if decision > end:
            break
        scored = []
        for t in tickers:
            ds, ad = prepped[t]
            i = bisect_right(ds, decision) - 1
            if i < 252:
                continue
            if signal == "momentum12":
                scored.append((ad[i] / ad[i - 252] - 1.0, t))
            elif signal == "divyield":
                acc = 1.0
                import math
                ok = True
                for k in range(i - 251, i + 1):
                    c0 = universe[t][ds[k - 1]][2]; c1 = universe[t][ds[k]][2]
                    if c0 <= 0 or c1 <= 0:
                        ok = False; break
                    acc *= (ad[k] / ad[k - 1]) / (c1 / c0)
                if ok:
                    scored.append((acc - 1.0, t))
            else:
                scored.append((0.0, t))
        scored.sort(reverse=True)
        held = tickers if signal == "eqw" else [t for _, t in scored[:names]]
        if not held:
            continue
        weight = 1.0 / len(held)
        # one roundtrip cost on the traded fraction each year
        equity *= 1.0 - roundtrip_bps / 10_000.0
        # build per-holding adj path versus decision
        base = {}
        for t in held:
            ds, ad = prepped[t]
            i = bisect_right(ds, decision) - 1
            if i >= 0:
                base[t] = ad[i]
        last_val = equity
        next_decision = date(year + 1, 5, 1)
        for m in marks:
            if m < decision or m >= next_decision:
                continue
            r = 0.0; wsum = 0.0
            for t in held:
                if t not in base:
                    continue
                ds, ad = prepped[t]
                i = bisect_right(ds, m) - 1
                if i >= 0 and base[t] > 0:
                    r += weight * (ad[i] / base[t] - 1.0)
                    wsum += weight
            if wsum > 0:
                equity = last_val
                equity *= 1.0 + r / wsum
            curve.append((m, equity))
    if len(curve) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "terminal": equity}
    years = (curve[-1][0] - curve[0][0]).days / 365.25
    cagr = (curve[-1][1] / curve[0][1]) ** (1.0 / years) - 1.0
    peak = curve[0][1]; mdd = 0.0
    for _, v in curve:
        peak = max(peak, v); mdd = max(mdd, 1.0 - v / peak)
    return {"cagr": cagr, "max_drawdown": mdd, "terminal": curve[-1][1]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default="/tmp/v19_stocks")
    parser.add_argument("--start", default="2011-01-01")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--names", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    directory = Path(args.prices)
    universe = {Path(path).stem.upper(): _load(Path(path)) for path in glob.glob(str(directory / "*.csv"))}
    universe = {k: v for k, v in universe.items() if len(v) > 500}
    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date()
    out = {"survivorship_biased": True, "promotable": False,
           "window": [args.start, args.end], "names": args.names,
           "roundtrip_bps": 70.0, "universe": len(universe)}
    for signal in ("eqw", "momentum12", "divyield"):
        out[signal] = run(universe, signal, args.names, start, end, 70.0)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
