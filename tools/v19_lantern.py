"""Deterministic runner for V19 LANTERN (defensive-bid lead into risk complex).

Reproduce on the committed 17-ETF snapshot::

    python tools/v19_lantern.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --capital 250000 \
        --exclude TLT,GLD --hardfail

Strict 23/5 billing (per-night carry on held gross)::

    python tools/v19_lantern.py --night-carry-bps 15 --hardfail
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
from trading.services.strategy_v19_lantern import (  # noqa: E402
    DEF_TICKERS,
    LanternConfig,
    RISK_TICKERS,
    _metrics,
    build_asset,
    run_lantern,
)


def _load(data_dir: Path, tickers, start, end, hardfail):
    cfg = LanternConfig()
    assets = {}
    for t in tickers:
        path = data_dir / f"{t}.csv"
        if not path.exists():
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: missing {path}")
            continue
        bars = [b for b in load_yahoo_csv(path) if start <= b.date <= end]
        bars = [b for b in bars if b.close > 0 and 0.1 < b.open < 100_000]
        if len(bars) < 260:
            if hardfail:
                raise SystemExit(f"DATA BLOCKER: {t} only {len(bars)} bars")
            continue
        assets[t] = build_asset(t, bars, cfg)
    return assets


def _fmt(tag, r):
    return (f"{tag:14s} CAGR {r['cagr']*100:7.2f}%  DD {r['max_drawdown']*100:7.2f}%  "
            f"WDay {r['worst_day']*100:7.2f}%  WMon {r['worst_month_true']*100:7.2f}%  "
            f"Sharpe {r['sharpe']:5.2f}  Calmar {r['calmar']:5.2f}  "
            f"rec> {r['recovery_days']:5d}d  entries {r['n_entries']:3d}  "
            f"cost ${r['cost_total']:9,.0f}")


def _buy_hold(assets, start, end):
    rets = []
    for a in assets.values():
        ci = [i for i, d in enumerate(a.dates) if start <= d <= end]
        if len(ci) < 2 or a.close[ci[0]] <= 0:
            continue
        rets.append(a.close[ci[-1]] / a.close[ci[0]] - 1.0)
    if not rets:
        return None
    years = max((end - start).days / 365.25, 1e-9)
    mean_cum = sum(rets) / len(rets)
    cagr = (1.0 + mean_cum) ** (1.0 / years) - 1.0 if mean_cum > -1 else -1.0
    return {"cagr": cagr, "mean_cum": mean_cum, "years": years}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--capital", type=float, default=250_000.0)
    ap.add_argument("--exclude", default="TLT,GLD")
    ap.add_argument("--night-carry-bps", type=float, default=0.0)
    ap.add_argument("--enter-bid", type=float, default=0.005)
    ap.add_argument("--exit-bid", type=float, default=0.001)
    ap.add_argument("--bid-window", type=int, default=3)
    ap.add_argument("--dd-breaker", type=float, default=0.0)
    ap.add_argument("--no-invvol", action="store_true")
    ap.add_argument("--arm", default="next_open", choices=["next_open", "intraday"])
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    exclude = {x.strip() for x in args.exclude.split(",") if x.strip()}
    universe = [t for t in RISK_TICKERS if t not in exclude]
    universe += list(DEF_TICKERS)  # defensive complex always needed for the signal
    assets = _load(Path(args.data), universe, start, end, args.hardfail)

    cfg = LanternConfig(night_carry_bps=args.night_carry_bps,
                        enter_bid=args.enter_bid, exit_bid=args.exit_bid,
                        bid_window=args.bid_window,
                        dd_breaker=args.dd_breaker, invvol=not args.no_invvol)
    res = run_lantern(assets, arm=args.arm, start=start, end=end,
                      capital=args.capital, cfg=cfg)
    bh = _buy_hold({t: assets[t] for t in RISK_TICKERS if t in assets}, start, end)

    if args.json:
        out = {k: v for k, v in res.items() if k != "equity_curve"}
        out["buy_hold"] = bh
        print(json.dumps(out, indent=2, default=str))
        return 0

    print(f"window {start} .. {end}  capital ${args.capital:,.0f}  "
          f"arm {args.arm}  carry {args.night_carry_bps:.0f}bp/night  "
          f"enter {args.enter_bid} exit {args.exit_bid} w{args.bid_window}")
    print(_fmt("LANTERN", res))
    if bh:
        print(f"{'B&H(risk)':14s} CAGR {bh['cagr']*100:7.2f}%")
    print(f"overnight P&L ${res['overnight_pnl']:,.0f}  "
          f"intraday P&L ${res['intraday_pnl']:,.0f}  "
          f"yearly {json.dumps(res.get('yearly', {}), default=str)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
