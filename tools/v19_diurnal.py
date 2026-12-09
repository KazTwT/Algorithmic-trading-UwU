"""Deterministic runner for V19 DIURNAL (session-attribution intraday book).

Reproduce on the committed 17-ETF snapshot::

    python tools/v19_diurnal.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 --hardfail

23/5 arms, ablation and JSON::

    python tools/v19_diurnal.py --arms
    python tools/v19_diurnal.py --ablation
    python tools/v19_diurnal.py --json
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
from trading.services.strategy_v19_diurnal import (  # noqa: E402
    DiurnalConfig,
    EQUITY_TICKERS,
    run_diurnal,
)


def _load(data_dir: Path, start, end, hardfail):
    bars = {}
    for t in EQUITY_TICKERS:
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
    return (f"{tag:18s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"rec> {r['recovery_days']:5d}d  entries {r['n_entries']:4d}  "
            f"cost ${r['cost_total']:9,.0f}")


def _summary(r):
    return {
        "cagr": r["cagr"], "dd": r["max_drawdown"], "worst_day": r["worst_day"],
        "worst_month": r["worst_month_true"], "sharpe": r["sharpe"],
        "calmar": r["calmar"], "recovery_days": r["recovery_days"],
        "n_entries": r["n_entries"], "cost_total": r["cost_total"],
        "overnight_pnl": r["overnight_pnl"], "intraday_pnl": r["intraday_pnl"],
        "yearly": r["yearly"], "final_equity": r["final_equity"],
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--window", type=int, default=20)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--vpc-gate", type=float, default=0.0)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--arm", default="intraday",
                    choices=["intraday", "flatten_at_open", "session"])
    ap.add_argument("--no-vpc-gate", action="store_true")
    ap.add_argument("--resid", action="store_true")
    ap.add_argument("--sign", type=int, default=1, choices=[1, -1])
    ap.add_argument("--gap-sign", type=int, default=0, choices=[0, 1, -1])
    ap.add_argument("--vol-overlay", action="store_true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    bars = _load(Path(args.data), start, end, args.hardfail)

    base = DiurnalConfig(
        window=args.window, k=args.k, vpc_gate=args.vpc_gate,
        use_vpc_gate=not args.no_vpc_gate, residualize=args.resid,
        gap_sign=args.gap_sign,
        sign=args.sign, cost_mult=args.cost_mult,
        overnight_extra_bps=args.carry_bps, use_vol_overlay=args.vol_overlay,
    )

    if args.arms or args.ablation:
        print(f"DIURNAL  {start}..{end}  window {args.window}  k {args.k}  "
              f"vpc>={args.vpc_gate}  cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp/night")
        for arm in ("intraday", "flatten_at_open", "session"):
            r = run_diurnal(bars, base, arm=arm, start=start, end=end, capital=args.capital)
            print(_fmt(arm, r))
            print(f"    overnight P&L ${r['overnight_pnl']:,.0f}  "
                  f"intraday P&L ${r['intraday_pnl']:,.0f}")
        if args.ablation:
            print("\n-- ablation (intraday arm) --")
            variants = {
                "base": base,
                "always_on": DiurnalConfig(window=args.window, k=len(EQUITY_TICKERS),
                                           sign=1, cost_mult=args.cost_mult,
                                           overnight_extra_bps=args.carry_bps),
                "no_vpc_gate": DiurnalConfig(window=args.window, k=args.k,
                                             use_vpc_gate=False,
                                             cost_mult=args.cost_mult,
                                             overnight_extra_bps=args.carry_bps),
                "resid_mom_vol": DiurnalConfig(window=args.window, k=args.k,
                                               residualize=True,
                                               cost_mult=args.cost_mult,
                                               overnight_extra_bps=args.carry_bps),
                "sign_flip": DiurnalConfig(window=args.window, k=args.k, sign=-1,
                                           cost_mult=args.cost_mult,
                                           overnight_extra_bps=args.carry_bps),
                "vol_overlay": DiurnalConfig(window=args.window, k=args.k,
                                             use_vol_overlay=True,
                                             cost_mult=args.cost_mult,
                                             overnight_extra_bps=args.carry_bps),
                "cost_1x": DiurnalConfig(window=args.window, k=args.k,
                                         cost_mult=1.0,
                                         overnight_extra_bps=args.carry_bps),
            }
            for tag, cfg in variants.items():
                r = run_diurnal(bars, cfg, arm="intraday", start=start, end=end,
                                capital=args.capital)
                print(_fmt(tag, r))

    r = run_diurnal(bars, base, arm=args.arm, start=start, end=end, capital=args.capital)
    print(_fmt(f"FINAL[{args.arm}]", r))
    if args.json:
        print(json.dumps({
            "strategy": "DIURNAL", "arm": args.arm,
            "start": args.start, "end": args.end, "capital": args.capital,
            "config": base.__dict__, "result": _summary(r),
        }, indent=2))


if __name__ == "__main__":
    main()
