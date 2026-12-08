"""Deterministic runner for V19 PLANK (post-liquidation opening-auction rebound).

Reproduce on the committed 17-ETF snapshot::

    python tools/v19_plank.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 --hardfail

23/5 arms and ablation table::

    python tools/v19_plank.py --arms
    python tools/v19_plank.py --ablation
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_plank import (  # noqa: E402
    PlankConfig,
    RISK_TICKERS,
    run_plank,
)


def _load(data_dir: Path, start, end, hardfail):
    bars = {}
    for t in RISK_TICKERS:
        path = data_dir / f"{t}.csv"
        if not path.exists():
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: missing {path}")
            continue
        b = [x for x in load_yahoo_csv(path) if start <= x.date <= end]
        b = [x for x in b if x.close > 0 and 0.1 < x.open < 100_000]
        if len(b) < 260:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {t} only {len(b)} bars in window")
            continue
        bars[t] = b
    return bars


def _fmt(tag, r):
    return (f"{tag:16s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"rec> {r['recovery_days']:5d}d  entries {r['n_entries']:4d}  "
            f"cost ${r['cost_total']:9,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--drop", type=float, default=0.020)
    ap.add_argument("--volx", type=float, default=2.0)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--arm", default="intraday",
                    choices=["intraday", "flatten_at_open", "session"])
    ap.add_argument("--no-vol-gate", action="store_true")
    ap.add_argument("--inv-vol", action="store_true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    bars = _load(Path(args.data), start, end, args.hardfail)

    base = PlankConfig(drop_pct=args.drop, vol_mult=args.volx,
                       cost_mult=args.cost_mult, overnight_extra_bps=args.carry_bps,
                       use_vol_gate=not args.no_vol_gate, inv_vol=args.inv_vol)

    if args.arms or args.ablation:
        print(f"PLANK  {start}..{end}  drop<={-args.drop:.3f}  volx>={args.volx}  "
              f"cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp/night")
        arms = [("intraday", base), ("flatten_at_open", base), ("session", base)]
        for arm, cfg in arms:
            r = run_plank(bars, cfg, arm=arm, start=start, end=end,
                          capital=args.capital)
            print(_fmt(arm, r))
            print(f"    overnight P&L ${r['overnight_pnl']:,.0f}  "
                  f"intraday P&L ${r['intraday_pnl']:,.0f}  "
                  f"yearly {json.dumps(r['yearly'])}")
        if args.ablation:
            print("\n-- ablation (intraday arm) --")
            variants = {
                "base": base,
                "no_vol_gate": PlankConfig(drop_pct=args.drop, vol_mult=args.volx,
                                           cost_mult=args.cost_mult,
                                           overnight_extra_bps=args.carry_bps,
                                           use_vol_gate=False),
                "inv_vol": PlankConfig(drop_pct=args.drop, vol_mult=args.volx,
                                       cost_mult=args.cost_mult,
                                       overnight_extra_bps=args.carry_bps,
                                       inv_vol=True),
                "cost_1x": PlankConfig(drop_pct=args.drop, vol_mult=args.volx,
                                       cost_mult=1.0,
                                       overnight_extra_bps=args.carry_bps),
                "loose_drop_1pct": PlankConfig(drop_pct=0.010,
                                               vol_mult=args.volx,
                                               cost_mult=args.cost_mult,
                                               overnight_extra_bps=args.carry_bps),
                "strict_drop_3pct": PlankConfig(drop_pct=0.030,
                                                vol_mult=args.volx,
                                                cost_mult=args.cost_mult,
                                                overnight_extra_bps=args.carry_bps),
            }
            for name, cfg in variants.items():
                r = run_plank(bars, cfg, arm="intraday", start=start, end=end,
                              capital=args.capital)
                print(_fmt(name, r))
        return 0

    r = run_plank(bars, base, arm=args.arm, start=start, end=end,
                  capital=args.capital)
    if args.json:
        out = {k: v for k, v in r.items() if k not in ("equity_curve", "dates")}
        print(json.dumps(out, indent=2, default=str))
        return 0
    print(f"PLANK  {start}..{end}  arm {args.arm}  drop<={-args.drop:.3f}  "
          f"volx>={args.volx}  cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp/night")
    print(_fmt("PLANK", r))
    print(f"overnight P&L ${r['overnight_pnl']:,.0f}  "
          f"intraday P&L ${r['intraday_pnl']:,.0f}")
    print(f"yearly {json.dumps(r['yearly'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
