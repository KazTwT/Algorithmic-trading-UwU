"""Deterministic runner for the V19 UNDERTOW liquidity-cascade engine.

Reproduce with::

    python tools/v19_undertow.py --data data/yahoo \
        --start 2019-01-02 --end 2026-12-02 --capital 250000

All data is loaded through ``load_yahoo_csv`` (total-return adjusted, handles
the repository's adjclose/volume header swap).  No downloads, no broker.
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
from trading.services.strategy_v19_undertow import (  # noqa: E402
    DEFAULT_CONFIG,
    OVERNIGHT_EXTRA_BPS,
    build_series,
    run_arm,
)

UNIVERSE = ["SPY", "QQQ", "IWM", "EFA", "TLT", "GLD",
            "XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU",
            "XLB", "XLRE", "XLY", "XLC"]


def _load(data_dir, start, end, tickers):
    series = {}
    for t in tickers:
        path = Path(data_dir) / f"{t}.csv"
        if not path.exists():
            raise SystemExit(f"DATA BLOCKER: missing {path}")
        bars = [b for b in load_yahoo_csv(path) if start <= b.date <= end]
        bars = [b for b in bars if b.close > 0 and 0.1 < b.open < 100_000]
        if len(bars) < 80:
            raise SystemExit(f"DATA BLOCKER: {t} has only {len(bars)} bars in window")
        series[t] = build_series(t, bars, DEFAULT_CONFIG)
    return series


def _buy_hold(series, start, end, capital):
    s = series["QQQ"]
    bars = [i for i, d in enumerate(s.dates) if start <= d <= end]
    if not bars:
        return None
    first, last = s.close[bars[0]], s.close[bars[-1]]
    years = max((s.dates[bars[-1]] - s.dates[bars[0]]).days / 365.25, 1e-9)
    cagr = (last / first) ** (1.0 / years) - 1.0
    peak, mdd = first, 0.0
    for i in bars:
        peak = max(peak, s.close[i])
        mdd = min(mdd, s.close[i] / peak - 1.0)
    return {"cagr": cagr, "max_drawdown": mdd}


def _fmt(r, capital):
    return (
        f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
        f"{r['worst_day']*100:7.2f}% {r['worst_month']*100:8.2f}% "
        f"{r['sharpe']:6.2f} {r['calmar']:6.2f} "
        f"{r['trades']:5d} ovn>{r['overnight_pnl']/capital*100:+6.2f}% "
        f"intra>{r['intraday_pnl']/capital*100:+6.2f}%"
    )


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2019-01-02")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--tickers", default=",".join(UNIVERSE))
    ap.add_argument("--arms", default="next_open,close_hold,overnight,intraday")
    ap.add_argument("--blotter", default=None)
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    series = _load(args.data, start, end, tickers)

    print(f"# V19 UNDERTOW  data={args.data}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# universe {len(tickers)} ETFs: {','.join(tickers)}")
    print(f"# one-session delay, next-open/close fills, 2x half-spread+impact, "
          f"+{OVERNIGHT_EXTRA_BPS}bps overnight\n")

    bh = _buy_hold(series, start, end, args.capital)
    if bh:
        print(f"QQQ buy&hold (close-close, no cost)      "
              f"{bh['cagr']*100:7.2f}% {bh['max_drawdown']*100:8.2f}%")

    header = f"{'arm':<26}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}{'Sharpe':>7}{'Calmar':>7}{'nTrad':>6} {'overnight':>12} {'intraday':>12}"
    print(header)
    print("-" * len(header))

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    results = {}
    for arm in arms:
        r = run_arm(series, arm=arm, start=start, end=end, capital=args.capital)
        results[arm] = {k: v for k, v in r.items() if k != "trade_log"}
        print(f"{arm:<26}{_fmt(r, args.capital)}")
        if args.blotter and arm == "next_open":
            with open(args.blotter, "w", encoding="utf-8") as fh:
                fh.write("ticker,entry_date,exit_date,entry_price,exit_price,ret,reason,pnl\n")
                for t in r["trade_log"]:
                    fh.write(f"{t.ticker},{t.entry_date},{t.exit_date},{t.entry_price:.4f},"
                             f"{t.exit_price:.4f},{t.ret:.6f},{t.reason},{t.pnl:.2f}\n")

    print("\n# Ablations on next_open (each component must add value after costs)")
    ablations = {
        "no_vol_gate": {"use_vol_gate": 0.0},
        "no_recovery": {"use_recovery": 0.0},
        "no_stop": {"use_stop": 0.0},
        "no_invvol": {"use_invvol": 0.0},
    }
    base = results.get("next_open")
    for name, override in ablations.items():
        cfg = dict(DEFAULT_CONFIG, **override)
        r = run_arm(series, arm="next_open", start=start, end=end,
                    capital=args.capital, cfg=cfg)
        d_cagr = (r["cagr"] - base["cagr"]) * 100 if base else 0.0
        d_dd = (r["max_drawdown"] - base["max_drawdown"]) * 100 if base else 0.0
        print(f"{name:<26}{_fmt(r, args.capital)}   dCAGR={d_cagr:+.2f}pp dMaxDD={d_dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "trade_log"}

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2))


if __name__ == "__main__":
    main()
