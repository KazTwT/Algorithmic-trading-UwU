"""Deterministic runner for V19 RELAY (peer-relative overnight news underreaction).

Reproduce on the free 69-stock snapshot (survivorship-biased, non-promotable):

    python tools/v19_relay.py --data /tmp/v19_stocks \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 --hardfail

Build / holdout split and ablations:

    python tools/v19_relay.py --data /tmp/v19_stocks --holdout 2025-01-01
    python tools/v19_relay.py --data /tmp/v19_stocks --ablation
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
from trading.services.strategy_v19_relay import RelayConfig, run_relay  # noqa: E402


def load_universe(data_dir: Path, start, end, hardfail):
    bars = {}
    for path in sorted(data_dir.glob("*.csv")):
        t = path.stem
        if t.startswith("^") or t in ("sectors",):
            continue
        b = load_yahoo_csv(path)
        b = [x for x in b if x.close > 0 and 0.1 < x.open < 100_000]
        if not b:
            continue
        # require a full history from early 2010 so the cross-section is common
        if b[0].date > date(2010, 1, 10):
            continue
        b = [x for x in b if start <= x.date <= end]
        if len(b) < 260:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {t} only {len(b)} bars")
            continue
        bars[t] = b
    if len(bars) < 20:
        raise SystemExit(f"DATA BLOCKER: only {len(bars)} names")
    return bars, sorted(bars)


def _fmt(tag, r):
    return (f"{tag:14s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"rec> {r['recovery_days']:4d}d  cost ${r['cost_total']:9,.0f}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="/tmp/v19_stocks")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--holdout", default=None)
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--hold-days", type=int, default=5)
    ap.add_argument("--top-frac", type=float, default=0.20)
    ap.add_argument("--cost-mult", type=float, default=2.0)
    ap.add_argument("--carry-bps", type=float, default=15.0)
    ap.add_argument("--signal", default="gap",
                    choices=["gap", "mom", "gap_fade", "abs_gap"])
    ap.add_argument("--equal-weight", action="store_true")
    ap.add_argument("--ablation", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--hardfail", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    bars, tickers = load_universe(Path(args.data), start, end, args.hardfail)
    holdout = date.fromisoformat(args.holdout) if args.holdout else None

    def cfg(signal="gap", inv_vol=None, cost_mult=None):
        return RelayConfig(
            hold_days=args.hold_days, top_frac=args.top_frac,
            signal=signal,
            inv_vol=(not args.equal_weight) if inv_vol is None else inv_vol,
            cost_mult=args.cost_mult if cost_mult is None else cost_mult,
            overnight_extra_bps=args.carry_bps,
        )

    def run(c, s, e):
        return run_relay(bars, tickers, c, start=s, end=e, capital=args.capital)

    print(f"RELAY  names {len(tickers)}  {start}..{end}  hold {args.hold_days}d  "
          f"top {args.top_frac:.0%}  cost x{args.cost_mult}  carry {args.carry_bps:.0f}bp")

    if args.ablation:
        variants = [
            ("gap (base)", cfg("gap")),
            ("momentum", cfg("mom")),
            ("gap_fade", cfg("gap_fade")),
            ("abs_gap", cfg("abs_gap")),
            ("equal_wt", cfg("gap", inv_vol=False)),
            ("cost_1x", cfg("gap", cost_mult=1.0)),
        ]
        for name, c in variants:
            print(_fmt(name, run(c, start, end)))
        return 0

    r = run(cfg(args.signal), start, end)
    if args.json:
        print(json.dumps({k: v for k, v in r.items()
                          if k not in ("equity_curve", "dates")}, indent=2, default=str))
        return 0
    print(_fmt("RELAY", r))
    print(f"overnight P&L ${r['overnight_pnl']:,.0f}  intraday P&L ${r['intraday_pnl']:,.0f}  "
          f"rebal {r['n_rebal']}  names {r['n_names']}")
    print(f"yearly {json.dumps(r['yearly'])}")

    if holdout:
        print("\n-- build / holdout --")
        print(_fmt("build", run(cfg(args.signal), start, date.fromordinal(holdout.toordinal() - 1))))
        print(_fmt("holdout", run(cfg(args.signal), holdout, end)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
