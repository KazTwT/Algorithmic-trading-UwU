"""Deterministic runner for V19 LATTICE (crash-comovement / coskewness premium).

Reproduce on the committed 17-ETF snapshot::

    python tools/v19_lattice.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 --hardfail

23/5 arms, ablation and the 30%-DD leverage frontier::

    python tools/v19_lattice.py --arms
    python tools/v19_lattice.py --ablation
    python tools/v19_lattice.py --frontier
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
from trading.services.strategy_v19_lattice import (  # noqa: E402
    SECTORS,
    LatticeConfig,
    run_frontier,
    run_lattice,
)


def _load(data_dir: Path, tickers, start, end, hardfail):
    bars = {}
    for t in tickers:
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
    b = "n/a" if r["beta"] != r["beta"] else f"{r['beta']:+.2f}"
    return (f"{tag:16s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"beta~{b}  rec {r['recovery_days']:5d}d  rebal {r['n_rebal']:4d}  "
            f"gross {r['mean_gross']:.2f}  cost ${r['cost_total']:9,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--max-gross", type=float, default=1.0)
    ap.add_argument("--leverage", type=float, default=1.0)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--gap-weight", type=float, default=0.35)
    ap.add_argument("--arm", default="session",
                    choices=["session", "intraday", "overnight"])
    ap.add_argument("--no-signal", action="store_true")
    ap.add_argument("--no-coskew", action="store_true")
    ap.add_argument("--no-gapfill", action="store_true")
    ap.add_argument("--sign-flip", action="store_true")
    ap.add_argument("--equal-weight", action="store_true")
    ap.add_argument("--raw-noresid", action="store_true")
    ap.add_argument("--hold-carry", action="store_true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--frontier", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    tickers = tuple(SECTORS) + ("SPY",)
    bars = _load(Path(args.data), tickers, start, end, args.hardfail)

    base = LatticeConfig(
        max_gross=args.max_gross, leverage=args.leverage,
        cost_mult=args.cost_mult, overnight_extra_bps=args.carry_bps,
        gap_weight=args.gap_weight,
        use_coskew=not args.no_coskew, use_gapfill=not args.no_gapfill,
        sign_flip=args.sign_flip, inv_vol=not args.equal_weight,
        residualise=not args.raw_noresid, hold_carry=args.hold_carry,
    )
    if args.no_signal:
        base = LatticeConfig(**{**base.__dict__, "use_coskew": False,
                                "use_gapfill": False})

    if args.frontier:
        print(f"LATTICE FRONTIER  {start}..{end}  no-signal inv-vol book, "
              f"explicit financed leverage, cost x{args.cost_mult}, "
              f"carry {args.carry_bps:.0f}bp")
        res = run_frontier(bars, base, start, end, args.capital, dd_budget=0.30)
        best = res["best"]
        print(_fmt("frontier<=30DD", best))
        print(f"    max net CAGR at DD<=30% = {best['cagr']*100:.2f}%  "
              f"(leverage {best['leverage']:.2f}x, DD {best['max_drawdown']*100:.2f}%)")
        print(f"    gap to 35% = {(0.35-best['cagr'])*100:.2f}pp  "
              f"to 40% = {(0.40-best['cagr'])*100:.2f}pp")
        for lev in (0.78, 1.0, 1.25, 1.5, 2.0):
            row = min(res["rows"], key=lambda x: abs(x[0] - lev))
            print(f"    lev {row[0]:.2f}x  CAGR {row[1]*100:6.2f}%  DD {row[2]*100:7.2f}%")
        return 0

    if args.arms or args.ablation:
        print(f"LATTICE  {start}..{end}  max_gross {args.max_gross}  "
              f"cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp  "
              f"gap_w {args.gap_weight}")
        for arm in ("session", "intraday", "overnight"):
            r = run_lattice(bars, base, arm=arm, start=start, end=end,
                            capital=args.capital)
            print(_fmt(arm, r))
            print(f"    overnight P&L ${r['overnight_pnl']:,.0f}  "
                  f"intraday P&L ${r['intraday_pnl']:,.0f}  "
                  f"carry ${r['carry_total']:,.0f}  "
                  f"yearly {json.dumps(r['yearly'])}")
        if args.ablation:
            print("\n-- ablation (session arm) --")
            variants = {
                "base": base,
                "no_signal": LatticeConfig(**{**base.__dict__, "use_coskew": False,
                                              "use_gapfill": False}),
                "coskew_off": LatticeConfig(**{**base.__dict__, "use_coskew": False,
                                               "use_gapfill": True}),
                "gapfill_off": LatticeConfig(**{**base.__dict__, "use_coskew": True,
                                                "use_gapfill": False}),
                "raw_noresid": LatticeConfig(**{**base.__dict__, "residualise": False}),
                "sign_flip": LatticeConfig(**{**base.__dict__, "sign_flip": True}),
                "equal_weight": LatticeConfig(**{**base.__dict__, "inv_vol": False}),
                "cost_1x": LatticeConfig(**{**base.__dict__, "cost_mult": 1.0}),
            }
            for name, cfg in variants.items():
                r = run_lattice(bars, cfg, arm="session", start=start, end=end,
                                capital=args.capital)
                print(_fmt(name, r))
        return 0

    r = run_lattice(bars, base, arm=args.arm, start=start, end=end,
                    capital=args.capital)
    if args.json:
        out = {k: v for k, v in r.items() if k not in ("equity_curve", "dates")}
        print(json.dumps(out, indent=2, default=str))
        return 0
    print(f"LATTICE  {start}..{end}  arm {args.arm}  max_gross {args.max_gross}  "
          f"cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp")
    print(_fmt("LATTICE", r))
    print(f"overnight P&L ${r['overnight_pnl']:,.0f}  "
          f"intraday P&L ${r['intraday_pnl']:,.0f}  carry ${r['carry_total']:,.0f}")
    print(f"yearly {json.dumps(r['yearly'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
