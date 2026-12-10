"""V19 session decomposition -- free 23/5 diagnostic on a daily O/C snapshot.

Decomposes each name's close-to-close return into an overnight leg
(prev close -> open) and an intraday leg (open -> close), then reports the
equal-weight mean of each leg in basis points per day.  This is the cheapest
honest test of the 23/5 mandate: it needs no minute bars, only daily open and
close, which every committed snapshot carries.

It is a *diagnostic*, not a candidate.  The snapshot is current survivors, so
every number is survivorship-biased and non-promotable.

The overnight leg is charged ``--overnight-extra-bps`` (default 20, the midpoint
of the mandate's +10..+25 bp extra) and the intraday leg is charged
``2 * --side-bps`` for a round trip.

Reproduce::

    python tools/v19_session_decomp.py --data /tmp/v19_stocks \
        --overnight-extra-bps 20 --side-bps 10 --json
"""
from __future__ import annotations

import argparse
import glob
import json
import math
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402

WINDOWS = {
    "full": (date(2010, 1, 4), date(2026, 12, 2)),
    "dev": (date(2020, 8, 1), date(2022, 12, 30)),
    "hold": (date(2023, 1, 3), date(2024, 12, 31)),
}


def _series(path: Path, start: date, end: date):
    bars = [b for b in load_yahoo_csv(path) if start <= b.date <= end]
    bars = [b for b in bars if b.close > 0 and b.open > 0]
    bars.sort(key=lambda b: b.date)
    return bars


def decompose(path: Path, start: date, end: date) -> dict:
    bars = _series(path, start, end)
    if len(bars) < 250:
        return {}
    overnight, intraday = [], []
    for prev, cur in zip(bars, bars[1:]):
        if cur.date == prev.date:
            continue
        overnight.append(math.log(cur.open / prev.close))
        intraday.append(math.log(cur.close / cur.open))
    if not overnight:
        return {}
    return {"overnight": overnight, "intraday": intraday}


def summarize(legs: dict, extra_bps: float, side_bps: float) -> dict:
    on, idr = legs["overnight"], legs["intraday"]
    n = len(on)
    mean_on = 1e4 * sum(on) / n
    mean_id = 1e4 * sum(idr) / n

    def tstat(xs):
        m = sum(xs) / len(xs)
        var = sum((x - m) ** 2 for x in xs) / (len(xs) - 1)
        return m / math.sqrt(var / len(xs))

    return {
        "obs": n,
        "overnight_bp": round(mean_on, 3),
        "overnight_t": round(tstat(on), 2),
        "intraday_bp": round(mean_id, 3),
        "intraday_t": round(tstat(idr), 2),
        "overnight_net_bp": round(mean_on - extra_bps, 3),
        "intraday_net_bp": round(mean_id - 2.0 * side_bps, 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_stocks")
    ap.add_argument("--overnight-extra-bps", type=float, default=20.0)
    ap.add_argument("--side-bps", type=float, default=10.0)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    files = sorted(glob.glob(str(Path(args.data) / "*.csv")))
    if not files:
        print(json.dumps({"verdict": "DATA_BLOCKER", "reason": f"no CSVs under {args.data}"}))
        return 3

    out = {
        "strategy": "SESSION_DECOMP",
        "verdict": "DIAGNOSTIC_ONLY",
        "survivorship_biased": True,
        "data": args.data,
        "names": len(files),
        "overnight_extra_bps": args.overnight_extra_bps,
        "side_bps": args.side_bps,
        "windows": {},
    }
    for tag, (start, end) in WINDOWS.items():
        pooled = {"overnight": [], "intraday": []}
        per_name_on = []
        names = 0
        for path in files:
            legs = decompose(Path(path), start, end)
            if not legs:
                continue
            pooled["overnight"].extend(legs["overnight"])
            pooled["intraday"].extend(legs["intraday"])
            per_name_on.append(1e4 * sum(legs["overnight"]) / len(legs["overnight"]))
            names += 1
        if not names:
            continue
        res = summarize(pooled, args.overnight_extra_bps, args.side_bps)
        res["names"] = names
        res["ew_overnight_bp"] = round(sum(per_name_on) / len(per_name_on), 3)
        res["frac_names_overnight_pos"] = round(
            sum(1 for x in per_name_on if x > 0) / len(per_name_on), 3
        )
        out["windows"][tag] = res

    if args.json:
        print(json.dumps(out, indent=2))
    else:
        for tag, res in out["windows"].items():
            print(f"{tag}: names={res['names']} overnight EW={res['ew_overnight_bp']}bp "
                  f"(net {res['overnight_net_bp']}) intraday pool={res['intraday_bp']}bp "
                  f"(net {res['intraday_net_bp']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
