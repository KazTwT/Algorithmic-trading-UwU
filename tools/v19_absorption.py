"""Deterministic runner for V19 ABSORPTION (systemic-correlation fragility).

Reproduce on the committed 17-ETF snapshot::

    python tools/v19_absorption.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 --hardfail

23/5 arms and ablation table::

    python tools/v19_absorption.py --arms
    python tools/v19_absorption.py --ablation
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
from trading.services.strategy_v19_absorption import (  # noqa: E402
    AbsorptionConfig,
    SECTORS,
    run_absorption,
)


def _load(data_dir: Path, start, end, hardfail):
    bars = {}
    for t in SECTORS:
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
            f"rec> {r['recovery_days']:5d}d  rebal {r['n_rebal']:4d}  "
            f"gross {r['mean_gross']:.2f}  cost ${r['cost_total']:9,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--z-slope", type=float, default=0.5)
    ap.add_argument("--max-gross", type=float, default=1.5)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--arm", default="session",
                    choices=["session", "intraday", "overnight"])
    ap.add_argument("--no-signal", action="store_true")
    ap.add_argument("--sign-flip", action="store_true")
    ap.add_argument("--equal-weight", action="store_true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    bars = _load(Path(args.data), start, end, args.hardfail)

    base = AbsorptionConfig(
        z_slope=args.z_slope, max_gross=args.max_gross,
        cost_mult=args.cost_mult, overnight_extra_bps=args.carry_bps,
        use_signal=not args.no_signal, sign_flip=args.sign_flip,
        inv_vol=not args.equal_weight,
    )

    if args.arms or args.ablation:
        print(f"ABSORPTION  {start}..{end}  z_slope {args.z_slope}  "
              f"max_gross {args.max_gross}  cost x{args.cost_mult}  "
              f"carry {args.carry_bps:.0f}bp/night")
        for arm in ("session", "intraday", "overnight"):
            r = run_absorption(bars, base, arm=arm, start=start, end=end,
                               capital=args.capital)
            print(_fmt(arm, r))
            print(f"    overnight P&L ${r['overnight_pnl']:,.0f}  "
                  f"intraday P&L ${r['intraday_pnl']:,.0f}  "
                  f"meanARz {r['mean_ar_z']:+.2f}  "
                  f"yearly {json.dumps(r['yearly'])}")
        if args.ablation:
            print("\n-- ablation (session arm) --")
            variants = {
                "base": base,
                "no_signal": AbsorptionConfig(
                    z_slope=args.z_slope, max_gross=args.max_gross,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, use_signal=False),
                "sign_flip": AbsorptionConfig(
                    z_slope=args.z_slope, max_gross=args.max_gross,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, sign_flip=True),
                "equal_weight": AbsorptionConfig(
                    z_slope=args.z_slope, max_gross=args.max_gross,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, inv_vol=False),
                "cost_1x": AbsorptionConfig(
                    z_slope=args.z_slope, max_gross=args.max_gross,
                    cost_mult=1.0,
                    overnight_extra_bps=args.carry_bps),
                "gross_1x": AbsorptionConfig(
                    z_slope=args.z_slope, max_gross=1.0,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps),
            }
            for name, cfg in variants.items():
                r = run_absorption(bars, cfg, arm="session", start=start,
                                   end=end, capital=args.capital)
                print(_fmt(name, r))
        return 0

    r = run_absorption(bars, base, arm=args.arm, start=start, end=end,
                       capital=args.capital)
    if args.json:
        out = {k: v for k, v in r.items() if k not in ("equity_curve", "dates")}
        print(json.dumps(out, indent=2, default=str))
        return 0
    print(f"ABSORPTION  {start}..{end}  arm {args.arm}  z_slope {args.z_slope}  "
          f"max_gross {args.max_gross}  cost x{args.cost_mult}  "
          f"carry {args.carry_bps:.0f}bp/night")
    print(_fmt("ABSORPTION", r))
    print(f"overnight P&L ${r['overnight_pnl']:,.0f}  "
          f"intraday P&L ${r['intraday_pnl']:,.0f}  "
          f"meanARz {r['mean_ar_z']:+.2f}")
    print(f"yearly {json.dumps(r['yearly'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
