"""Deterministic runner for V19 RIFT -- opening-auction liquidity provision.

Committed 17-ETF panel (regular-session OHLCV only)::

    python tools/v19_rift.py --data data/yahoo --hardfail

Expect an exact DATA BLOCKER: the snapshot has no opening-auction print,
no MOC/LOO imbalance and no overnight tape.  The daily proxy (regular open
substituted for auction open) is non-promotable and is run with --proxy.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_rift import (  # noqa: E402
    RiftConfig, run_daily_proxy, run_rift,
)

TICKERS = ("SPY", "QQQ", "IWM", "EFA", "XLK", "XLY", "XLF", "XLI",
           "XLB", "XLE", "XLP", "XLU", "XLV")


def _load(data_dir: Path, start, end, hardfail):
    bars = {}
    for t in TICKERS:
        p = data_dir / f"{t}.csv"
        if not p.exists():
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: missing {p}")
            continue
        b = [x for x in load_yahoo_csv(p) if start <= x.date <= end]
        b = [x for x in b if x.close > 0]
        if len(b) < 260:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {t} only {len(b)} bars")
            continue
        bars[t] = b
    return bars


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=100_000.0)
    ap.add_argument("--imb", type=float, default=1.0)
    ap.add_argument("--clv", type=float, default=0.30)
    ap.add_argument("--arm", default="intraday",
                    choices=["intraday", "flatten_at_open"])
    ap.add_argument("--proxy", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    args = ap.parse_args(argv)

    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    bars = _load(Path(args.data), start, end, args.hardfail)
    cfg = RiftConfig(imb=args.imb, clv_thr=args.clv, min_bar=60)

    if args.proxy:
        r = run_daily_proxy(bars, cfg, arm=args.arm, start=start, end=end,
                            capital=args.capital)
        print(f"RIFT-DAILY-PROXY (NON-PROMOTABLE) {start}..{end} arm={args.arm} "
              f"imb={args.imb} clv={args.clv}")
        print(f"  CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
              f"WDay {r['worst_day']*100:6.2f}%  Sharpe {r['sharpe']:5.2f}  "
              f"final ${r['final_equity']:,.0f}")
        return 0

    run_rift(bars, cfg, arm=args.arm)  # raises the exact DATA BLOCKER
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
