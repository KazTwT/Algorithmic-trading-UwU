"""Deterministic runner for V19 SEAM (macro lane builder invention).

Duration-matched TIP/IEF inflation-expectation seam.  Data are the free committed
ETF + FRED snapshots (survivorship-biased stock snapshot is not used here; the
ETF wrappers are the macro instruments).  NON-PROMOTABLE: no point-in-time
membership file and no 23/5 continuous tape exist.

Reproduce::

    python tools/v19_seam.py --start 2011-01-01 --end 2024-12-31 \
        --cost-bps 20 --cost-multiplier 2.0 --ablation --arms --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_seam import (  # noqa: E402
    DEFAULT_EXTRAS,
    DEFAULT_MACRO,
    beta_to_spy,
    run_once,
    summarize,
)


def _fmt(tag: str, s: dict) -> str:
    return (f"{tag:26s} CAGR {s['cagr']*100:8.2f}%  DD {s['max_drawdown']*100:8.2f}%  "
            f"WDay {s['worst_day']*100:7.2f}%  WMon {s['worst_month']*100:7.2f}%  "
            f"rec {s.get('recovery_months', float('nan')):5.1f}mo")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extras", default=str(DEFAULT_EXTRAS))
    ap.add_argument("--macro", default=str(DEFAULT_MACRO))
    ap.add_argument("--start", default="2011-01-01")
    ap.add_argument("--end", default="2024-12-31")
    ap.add_argument("--cost-bps", type=float, default=20.0)
    ap.add_argument("--cost-multiplier", type=float, default=1.0)
    ap.add_argument("--entry", type=float, default=1.0)
    ap.add_argument("--exit", type=float, default=0.5)
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    extras, macro = Path(args.extras), Path(args.macro)

    def one(mode="session", use_oil=True, fixed=None, mult=None, cost=None,
            entry=None, exit_=None):
        return run_once(extras, macro, args.start, args.end,
                        cost_bps=args.cost_bps if cost is None else cost,
                        cost_multiplier=args.cost_multiplier if mult is None else mult,
                        use_oil=use_oil, mode=mode, entry=args.entry if entry is None else entry,
                        exit_=args.exit if exit_ is None else exit_,
                        fixed_weight=fixed)

    out: dict = {"window": [args.start, args.end],
                 "cost_bps": args.cost_bps,
                 "cost_multiplier": args.cost_multiplier}

    print(f"SEAM  {args.start}..{args.end}  cost {args.cost_bps:.0f}bp x{args.cost_multiplier}  "
          f"entry {args.entry} exit {args.exit}")
    seam = one(mode="session")
    print(_fmt("SEAM session", seam.stats))
    out["session"] = seam.stats
    out["beta_to_spy"] = beta_to_spy(extras, seam.equity.pct_change())

    if args.arms:
        print("\n-- 23/5 arms (no continuous tape; structural) --")
        for arm in ("overnight", "intraday"):
            r = one(mode=arm)
            print(_fmt(arm, r.stats))
            out[arm] = r.stats

    if args.ablation:
        print("\n-- ablation (session) --")
        rows = {
            "always_long_BE(+TIP-IEF)": one(fixed=1.0),
            "always_short_BE(-TIP+IEF)": one(fixed=-1.0),
            "seam_no_oil(z_be only)": one(use_oil=False),
            "seam_1x_cost": one(mult=1.0),
            "seam_no_condition(entry=0.1)": one(entry=0.1, exit_=0.05),
        }
        for tag, r in rows.items():
            print(_fmt(tag, r.stats))
            out[tag] = r.stats

    if args.json:
        print("\nJSON " + json.dumps(out, default=str))


if __name__ == "__main__":
    main()
