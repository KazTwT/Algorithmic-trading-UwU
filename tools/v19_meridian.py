"""Deterministic runner for V19 MERIDIAN (macro-financial impulse lead-lag).

Stock snapshot (survivorship-biased, NON-PROMOTABLE until a point-in-time
membership file exists)::

    python tools/v19_meridian.py --stocks /tmp/v19_stocks --macro /tmp/v19_macro \
        --start 2010-01-04 --end 2026-12-08 --capital 100000 --hardfail

23/5 arms::

    python tools/v19_meridian.py --arms

Ablation table (signal vs no-signal beta control, sign flip, inv-vol vs equal
weight, VIX overlay, ATR stop, leverage)::

    python tools/v19_meridian.py --ablation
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
from trading.services.strategy_v19_meridian import (  # noqa: E402
    MeridianConfig,
    run_meridian,
)


def _load(stock_dir: Path, start, end, hardfail, full_history=True):
    bars = {}
    late = []
    for path in sorted(stock_dir.glob("*.csv")):
        try:
            b = [x for x in load_yahoo_csv(path) if start <= x.date <= end]
        except Exception as exc:  # noqa: BLE001
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: cannot read {path}: {exc}")
            continue
        b = [x for x in b if x.close > 0 and 0.1 < x.open < 100_000]
        if not b:
            continue
        if full_history and b[0].date > start:
            late.append(path.stem)
            continue
        if len(b) < 300:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {path.stem} only {len(b)} bars")
            continue
        bars[path.stem] = b
    return bars, late


def _fmt(tag, r):
    return (f"{tag:18s} CAGR {r['cagr']*100:8.2f}%  DD {r['max_drawdown']*100:8.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"rec> {r['recovery_days']:5d}d  rebal {r['n_rebal']:4d}  "
            f"cost ${r['cost_total']:9,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stocks", default="/tmp/v19_stocks")
    ap.add_argument("--macro", default="/tmp/v19_macro")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-08")
    ap.add_argument("--capital", type=float, default=100_000.0)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--leverage", type=float, default=1.0)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--arm", default="session",
                    choices=["session", "intraday", "overnight"])
    ap.add_argument("--no-macro", action="store_true")
    ap.add_argument("--sign-flip", action="store_true")
    ap.add_argument("--equal-weight", action="store_true")
    ap.add_argument("--vix-overlay", action="store_true")
    ap.add_argument("--stop-atr", action="store_true")
    ap.add_argument("--full-history-only", default="true")
    ap.add_argument("--arms", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    full = args.full_history_only.lower() in ("1", "true", "yes")
    bars, late = _load(Path(args.stocks), start, end, args.hardfail, full)
    if not bars:
        raise SystemExit("DATA BLOCKER: no stock bars loaded")
    if late:
        print(f"[universe] {len(bars)} full-history names; dropped late "
              f"starters: {', '.join(sorted(late))}")

    base = MeridianConfig(
        top_k=args.top_k, leverage=args.leverage, cost_mult=args.cost_mult,
        overnight_extra_bps=args.carry_bps, use_macro=not args.no_macro,
        sign_flip=args.sign_flip, inv_vol=not args.equal_weight,
        vix_overlay=args.vix_overlay, stop_atr=args.stop_atr,
    )

    def run(cfg, arm):
        return run_meridian(bars, cfg, arm=arm, start=start, end=end,
                            capital=args.capital, macro_dir=args.macro)

    if args.arms or args.ablation:
        print(f"MERIDIAN  {len(bars)} names  {start}..{end}  top_k {args.top_k}  "
              f"leverage {args.leverage}  cost x{args.cost_mult}  "
              f"carry {args.carry_bps:.0f}bp/night")
        rows = {}
        for arm in ("session", "intraday", "overnight"):
            r = run(base, arm)
            rows[arm] = r
            print(_fmt(arm, r))
            print(f"    overnight P&L ${r['overnight_pnl']:,.0f}  "
                  f"intraday P&L ${r['intraday_pnl']:,.0f}  "
                  f"yearly {json.dumps(r['yearly'])}")
        if args.ablation:
            print(f"\n-- ablation ({args.arm} arm) --")
            variants = {
                "base": base,
                "no_signal_beta": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, use_macro=False),
                "sign_flip": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, sign_flip=True),
                "equal_weight": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, inv_vol=False),
                "vix_overlay": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, vix_overlay=True),
                "stop_atr": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage,
                    cost_mult=args.cost_mult,
                    overnight_extra_bps=args.carry_bps, stop_atr=True),
                "cost_1x": MeridianConfig(
                    top_k=args.top_k, leverage=args.leverage, cost_mult=1.0,
                    overnight_extra_bps=args.carry_bps),
            }
            for name, cfg in variants.items():
                r = run(cfg, args.arm)
                print(_fmt(name, r))
                rows[name] = r
        if args.json:
            print("\n" + json.dumps(
                {k: {kk: vv for kk, vv in v.items() if kk != "equity"}
                 for k, v in rows.items()}, indent=2))
        return

    r = run(base, args.arm)
    print(_fmt(args.arm, r))
    print(f"overnight P&L ${r['overnight_pnl']:,.0f}  "
          f"intraday P&L ${r['intraday_pnl']:,.0f}  "
          f"yearly {json.dumps(r['yearly'])}")
    if args.json:
        print(json.dumps({k: v for k, v in r.items() if k != "equity"},
                         indent=2))


if __name__ == "__main__":
    main()
