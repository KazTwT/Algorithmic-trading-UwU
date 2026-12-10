"""V19 conditioned overnight cross-section -- the honest 23/5 falsifier.

The session decomposition (``v19_session_decomp.py``) measured the *long-only
equal-weight* overnight drift, which is dominated by market beta.  VOLCLOCK is a
dollar-neutral book, so the object it can actually harvest is the *cross-
sectional* overnight spread: each session rank names by the prior intraday move
(open->close, the daily proxy for the first-30-minute signal when minute bars are
absent), then hold long winners / short losers from close into the next open.

This tool computes that long-minus-short spread, both continuation and fade,
gross and net of a true overnight round trip.  It is a *diagnostic*: the 69-name
snapshot is current survivors, so every number is survivorship-biased and
non-promotable.  It exists to answer one question with one number: is the
conditioned overnight L/S spread large enough to clear the round-trip cost?

Reproduce::

    python tools/v19_session_xsec.py --data /tmp/v19_stocks \
        --k 5 --charge-bps 40 --json
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import statistics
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
MIN_NAMES_PER_DAY = 30


def _load(data_dir: str) -> dict[str, dict[date, tuple[float, float]]]:
    data: dict[str, dict[date, tuple[float, float]]] = {}
    for path in sorted(glob.glob(str(Path(data_dir) / "*.csv"))):
        ticker = Path(path).stem
        bars = {}
        for b in load_yahoo_csv(Path(path)):
            if b.close > 0 and b.open > 0:
                bars[b.date] = (b.open, b.close)
        data[ticker] = bars
    return data


def _dates(data, start: date, end: date) -> list[date]:
    counts: dict[date, int] = {}
    for bars in data.values():
        for d in bars:
            if start <= d <= end:
                counts[d] = counts.get(d, 0) + 1
    return sorted(d for d, c in counts.items() if c >= MIN_NAMES_PER_DAY)


def _spread(data, dates, k: int) -> tuple[list[float], int]:
    """Per-day gross continuation spread (long prior winners, short losers)."""
    out: list[float] = []
    for i in range(len(dates) - 1):
        d, nd = dates[i], dates[i + 1]
        rec = []
        for bars in data.values():
            if d in bars and nd in bars:
                o, c = bars[d]
                no, _nc = bars[nd]
                rec.append((math.log(c / o), math.log(no / c)))
        if len(rec) < 2 * k:
            continue
        rec.sort(key=lambda x: x[0])
        w = 0.5 / k
        gross = sum(w * x[1] for x in rec[-k:]) - sum(w * x[1] for x in rec[:k])
        out.append(gross)
    return out, len(out)


def _summary(xs: list[float], charge_bps: float) -> dict:
    if not xs:
        return {}
    cost = charge_bps / 1e4
    gross_mu = statistics.mean(xs)
    net = [x - cost for x in xs]
    net_mu = statistics.mean(net)
    sd = statistics.pstdev(net) or 1e-12
    return {
        "obs": len(xs),
        "gross_bp_day": round(1e4 * gross_mu, 3),
        "net_bp_day": round(1e4 * net_mu, 3),
        "net_sharpe": round(net_mu / sd * 252 ** 0.5, 3),
        "net_cagr": round((1.0 + net_mu) ** 252 - 1.0, 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_stocks")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--charge-bps", type=float, default=40.0,
                    help="total overnight round trip: 2*side + overnight extra")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data = _load(args.data)
    if not data:
        print(json.dumps({"verdict": "DATA_BLOCKER", "reason": f"no CSVs under {args.data}"}))
        return 3

    out = {
        "strategy": "SESSION_XSEC",
        "verdict": "DIAGNOSTIC_ONLY",
        "survivorship_biased": True,
        "data": args.data,
        "names": len(data),
        "k": args.k,
        "charge_bps": args.charge_bps,
        "windows": {},
    }
    for tag, (start, end) in WINDOWS.items():
        ds = _dates(data, start, end)
        gross, _n = _spread(data, ds, args.k)
        cont = _summary(gross, args.charge_bps)
        fade = _summary([-g for g in gross], args.charge_bps)
        out["windows"][tag] = {"continuation": cont, "fade": fade, "dates": len(ds)}

    if args.json:
        print(json.dumps(out, indent=2))
    else:
        for tag, res in out["windows"].items():
            c, f = res["continuation"], res["fade"]
            print(f"{tag}: cont gross={c.get('gross_bp_day')}bp net={c.get('net_bp_day')}bp "
                  f"| fade gross={f.get('gross_bp_day')}bp net={f.get('net_bp_day')}bp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
