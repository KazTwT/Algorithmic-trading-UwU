#!/usr/bin/env python3
"""Deterministic runner for V19 SHRINK (share-supply contraction / buyback flow).

Diagnostic Stage-A only: the 69-name snapshot is survivorship-biased and the
price files are mislabeled (last column = adjusted close).  NON-PROMOTABLE.

Reproduce::

    python tools/v19_shrink.py --start 2011-07-01 --end 2024-12-31 \
        --cost-bps 10 --cost-multiplier 2.0 --ablation --arms --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.strategy_v19_shrink import (  # noqa: E402
    DEFAULT_PANEL, DEFAULT_STOCKS, equal_weight_control, run_once,
)


def _fmt(tag: str, s: dict) -> str:
    return (f"{tag:28s} CAGR {s['cagr']*100:8.2f}%  DD {s['max_drawdown']*100:8.2f}%  "
            f"WDay {s['worst_day']*100:7.2f}%  WMon {s['worst_month']*100:7.2f}%  "
            f"rec {s['recovery_months']:5.1f}mo")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", default=str(DEFAULT_STOCKS))
    ap.add_argument("--panel", default=str(DEFAULT_PANEL))
    ap.add_argument("--start", default="2011-07-01")
    ap.add_argument("--end", default="2024-12-31")
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--cost-bps", type=float, default=10.0)
    ap.add_argument("--cost-multiplier", type=float, default=1.0)
    ap.add_argument("--arm", choices=["session", "overnight", "intraday"],
                    default="session")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    stocks = Path(args.stocks)
    panel = Path(args.panel)
    out: dict = {"window": [args.start, args.end], "cost_bps": args.cost_bps,
                 "cost_multiplier": args.cost_multiplier, "k": args.k,
                 "survivorship_biased": True, "promotable": False}

    print(f"V19_SHRINK {args.start}..{args.end}  cost {args.cost_bps:.0f}bp "
          f"x{args.cost_multiplier}  K={args.k}")

    base = run_once(stocks, panel, args.start, args.end, K=args.k,
                    cost_bps=args.cost_bps,
                    cost_multiplier=args.cost_multiplier, arm=args.arm)
    print(_fmt(f"SHRINK {args.arm}", base.stats))
    out[args.arm] = base.stats

    ctrl = equal_weight_control(stocks, args.start, args.end,
                                cost_bps=args.cost_bps,
                                cost_multiplier=args.cost_multiplier)
    print(_fmt("EW69 control", ctrl.stats))
    out["ew69"] = ctrl.stats

    if args.arms:
        print("\n-- 23/5 arms (structural; no continuous tape) --")
        for arm in ("session", "overnight", "intraday"):
            r = run_once(stocks, panel, args.start, args.end, K=args.k,
                         cost_bps=args.cost_bps,
                         cost_multiplier=args.cost_multiplier, arm=arm)
            print(_fmt(arm, r.stats))
            out[arm] = r.stats

    if args.ablation:
        print("\n-- ablation --")
        rows = {
            "durability gate (CFO/da)": run_once(stocks, panel, args.start, args.end,
                                                K=args.k, cost_bps=args.cost_bps,
                                                cost_multiplier=args.cost_multiplier,
                                                arm=args.arm, durability=True),
            "faux-shrink short leg": run_once(stocks, panel, args.start, args.end,
                                              K=args.k, cost_bps=args.cost_bps,
                                              cost_multiplier=args.cost_multiplier,
                                              arm=args.arm, leg="faux"),
            "1x cost": run_once(stocks, panel, args.start, args.end, K=args.k,
                                cost_bps=args.cost_bps, cost_multiplier=1.0,
                                arm=args.arm),
        }
        for tag, r in rows.items():
            print(_fmt(tag, r.stats))
            out[tag] = r.stats

    if args.json:
        print("\nJSON " + json.dumps(out, default=str))


if __name__ == "__main__":
    main()
