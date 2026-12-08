"""Deterministic runner for the V19 REFLUX flow-rotation engine.

Reproduce::

    python tools/v19_reflux.py --data data/yahoo \
        --start 2019-01-02 --end 2026-12-02 --capital 250000

Data is loaded through ``load_yahoo_csv`` (handles the repository adjclose /
volume header swap).  No downloads, no broker.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_reflux import (  # noqa: E402
    DEF_TICKERS,
    RISK_TICKERS,
    RefluxConfig,
    build_panel,
    run_reflux,
)

UNIVERSE = tuple(DEF_TICKERS) + tuple(RISK_TICKERS)


def _load(data_dir, start, end):
    bars = {}
    for t in UNIVERSE:
        path = Path(data_dir) / f"{t}.csv"
        if not path.exists():
            raise SystemExit(f"DATA BLOCKER: missing {path}")
        b = [x for x in load_yahoo_csv(path) if start <= x.date <= end]
        b = [x for x in b if x.close > 0 and 0.1 < x.open < 100_000]
        if len(b) < 80:
            raise SystemExit(f"DATA BLOCKER: {t} only {len(b)} bars in window")
        bars[t] = b
    return bars


def _fmt(r, capital):
    return (
        f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
        f"{r['worst_day']*100:7.2f}% {r['worst_month']*100:8.2f}% "
        f"{r['sharpe']:6.2f} {r['calmar']:6.2f} {r['recovery_months']:6.1f} "
        f"{r['trades']:4d} ovn>{r['overnight_pnl']/capital*100:+6.2f}% "
        f"intra>{r['intraday_pnl']/capital*100:+6.2f}%"
    )


HDR = (f"{'arm':<22}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
       f"{'Sharpe':>7}{'Calmar':>7}{'RecMo':>7}{'nReb':>5} {'overnight':>12} {'intraday':>12}")


def _run(panel, arm, cfg, start, end, capital):
    return run_reflux(panel, arm=arm, cfg=cfg, capital=capital, start=start, end=end)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2019-01-02")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--train-end", default="2023-12-29")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--blotter", default=None)
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    train_end = date.fromisoformat(args.train_end)

    bars = _load(args.data, start, end)
    panel = build_panel(bars, UNIVERSE)
    cfg = RefluxConfig()

    print(f"# V19 REFLUX  data={args.data}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# universe {len(UNIVERSE)}: DEF={','.join(DEF_TICKERS)} | RISK={','.join(RISK_TICKERS)}")
    print(f"# one-session delay, next-open fills, 2x half-spread+impact, "
          f"+{cfg.overnight_extra_bps:.0f}bps overnight\n")

    print(f"{'window':<14}{'arm':<22}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
          f"{'Sharpe':>7}{'Calmar':>7}{'RecMo':>7}{'nReb':>5}")
    print("-" * 128)

    results = {}
    windows = [("FULL", start, end), ("TRAIN", start, train_end), ("TEST", train_end, end)]
    arms = ["next_open", "overnight", "intraday"]
    for wname, ws, we in windows:
        for arm in arms:
            r = _run(panel, arm, cfg, ws, we, args.capital)
            results[f"{wname}:{arm}"] = {k: v for k, v in r.items() if k != "equity_curve"}
            print(f"{wname:<14}{arm:<22}{_fmt(r, args.capital)}")
            if args.blotter and wname == "FULL" and arm == "next_open":
                with open(args.blotter, "w", encoding="utf-8") as fh:
                    fh.write("date,equity\n")
                    for d, e in r["equity_curve"]:
                        fh.write(f"{d},{e:.2f}\n")
        print()

    print("# Ablations on FULL next_open (each component must add after costs)")
    base = _run(panel, "next_open", cfg, start, end, args.capital)
    ablations = {
        "no_flow_gate": {"use_flow_gate": False},
        "no_stop": {"use_stop": False},
        "no_vol_target": {"use_vol_target": False},
        "daily_rebal": {"use_weekly": False},
    }
    for name, override in ablations.items():
        c2 = replace(cfg, **override)
        r = _run(panel, "next_open", c2, start, end, args.capital)
        dc = (r["cagr"] - base["cagr"]) * 100
        dd = (r["max_drawdown"] - base["max_drawdown"]) * 100
        print(f"{name:<22}{_fmt(r, args.capital)}   dCAGR={dc:+.2f}pp dMaxDD={dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2))


if __name__ == "__main__":
    main()
