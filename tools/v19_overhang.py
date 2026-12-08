"""Deterministic runner for the V19 OVERHANG volume-at-price book.

Reproduce (stock snapshot is on the ``loop/v11-stocks`` branch)::

    git show origin/loop/v11-stocks:data/yahoo_stocks/AAPL.csv > /tmp/stocks/AAPL.csv
    # ... for all 69 tickers ...
    python tools/v19_overhang.py --data /tmp/stocks \
        --start 2016-01-04 --end 2026-12-07 --train-end 2023-12-29 \
        --capital 250000 --blotter out_overhang.csv

All data loads through ``load_yahoo_csv`` which detects the repository's
adjclose/volume header swap.  Survivorship-biased snapshot -- diagnostic only.
No downloads, no broker, no live code.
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
from trading.services.strategy_v19_overhang import (  # noqa: E402
    OverhangConfig,
    build_stock,
    run_overhang,
)


def _load(data_dir: Path, tickers, start, end, hardfail):
    stocks = {}
    for t in tickers:
        path = data_dir / f"{t}.csv"
        if not path.exists():
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: missing {path}")
            continue
        bars = [b for b in load_yahoo_csv(path) if start <= b.date <= end]
        bars = [b for b in bars if b.close > 0 and 0.1 < b.open < 100_000]
        if len(bars) < 200:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {t} only {len(bars)} bars")
            continue
        stocks[t] = build_stock(t, bars, OverhangConfig())
    return stocks


def _fmt(r, capital):
    return (f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
            f"{r['worst_day']*100:7.2f}% {r['worst_month']*100:8.2f}% "
            f"{r['sharpe']:6.2f} {r['calmar']:6.2f} {r['n_rebal']:4d} "
            f"ovn>{r['overnight_pnl']/capital*100:+6.2f}% "
            f"intra>{r['intraday_pnl']/capital*100:+6.2f}%")


def _buy_hold(stocks, start, end):
    eq = []
    rets = []
    for t, s in stocks.items():
        ci = [i for i, d in enumerate(s.dates) if start <= d <= end]
        if len(ci) < 2:
            continue
        rets.append(s.close[ci[-1]] / s.close[ci[0]] - 1.0)
    if not rets:
        return None
    eq = sum(rets) / len(rets)
    years = 1.0
    return {"cagr": eq, "n": len(rets)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo_stocks")
    ap.add_argument("--start", default="2016-01-04")
    ap.add_argument("--end", default="2026-12-07")
    ap.add_argument("--train-end", default="2023-12-29")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--tickers", default=None)
    ap.add_argument("--universe-prefix", default="")
    ap.add_argument("--arms", default="next_open,overnight,intraday")
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--blotter", default=None)
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    train_end = date.fromisoformat(args.train_end)
    data_dir = Path(args.data)
    if args.tickers:
        tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    else:
        tickers = sorted(p.stem.upper() for p in data_dir.glob("*.csv"))
    if not tickers:
        raise SystemExit(f"DATA BLOCKER: no CSVs in {data_dir}")

    stocks = _load(data_dir, tickers, start, end, args.hardfail)
    if not stocks:
        raise SystemExit("DATA BLOCKER: no usable stock series")

    print(f"# V19 OVERHANG  data={data_dir}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# {len(stocks)} names (survivorship-biased snapshot -- DIAGNOSTIC ONLY)")
    print("# weekly Friday signal -> next-open fill (1-session delay); "
          "2x costs; +15bps overnight\n")

    bh = _buy_hold(stocks, start, end)
    if bh:
        print(f"equal-weight universe buy&hold (no cost): {bh['cagr']*100:7.2f}%\n")

    header = (f"{'arm':<14}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
              f"{'Sharpe':>8}{'Calmar':>8}{'nReb':>6} {'overnight':>12} {'intraday':>12}")
    print(header)
    print("-" * len(header))

    cfg = OverhangConfig()
    results = {}
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    for arm in arms:
        r = run_overhang(stocks, arm=arm, start=start, end=end, capital=args.capital, cfg=cfg)
        results[arm] = {k: v for k, v in r.items() if k != "equity_curve"}
        print(f"{arm:<14}{_fmt(r, args.capital)}")

    print("\n# Ablations (next_open) -- each component must add return or DD after costs")
    ablations = {
        "no_overhead": {"use_overhead": False},
        "no_support": {"use_support": False},
        "no_invvol": {"use_invvol": False},
        "no_dd_stop": {"use_dd_stop": False},
        "top5": {"top_n": 5},
        "top20": {"top_n": 20},
    }
    base = results.get("next_open")
    for name, over in ablations.items():
        c = OverhangConfig(**over)
        r = run_overhang(stocks, arm="next_open", start=start, end=end,
                         capital=args.capital, cfg=c)
        dc = (r["cagr"] - base["cagr"]) * 100 if base else 0.0
        dd = (r["max_drawdown"] - base["max_drawdown"]) * 100 if base else 0.0
        print(f"{name:<14}{_fmt(r, args.capital)}   dCAGR={dc:+.2f}pp dDD={dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\n# TRAIN / TEST split (frozen config)")
    for label, (a, b) in {"train": (start, train_end),
                          "test": (max(start, date(2024, 1, 2)), end)}.items():
        r = run_overhang(stocks, arm="next_open", start=a, end=b,
                         capital=args.capital, cfg=cfg)
        print(f"next_open {label:<5} {_fmt(r, args.capital)}")
        results[f"next_open_{label}"] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
