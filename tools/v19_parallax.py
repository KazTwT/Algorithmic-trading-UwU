"""Deterministic runner for V19 PARALLAX (flow-origin relative-value fade).

Reproduce on the committed 69-stock snapshot (survivorship-biased,
non-promotable) plus the committed sector-ETF daily set::

    git archive origin/loop/v11-stocks data/yahoo_stocks | tar -x -C /tmp/px
    python tools/v19_parallax.py \
        --stock-data /tmp/px/data/yahoo_stocks --etf-data data/yahoo \
        --start 2018-06-19 --end 2026-12-02 --train-end 2023-12-29 \
        --capital 250000 --hardfail

The 69-name list is current survivors; every result here is a diagnostic and is
NOT investable until a point-in-time membership file exists.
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
from trading.services.strategy_v19_parallax import (  # noqa: E402
    SECTOR_ETF,
    SECTOR_OF,
    ParallaxConfig,
    beta_to_spy,
    build_asset,
    run_parallax,
)


def _load_dir(data_dir, tickers, start, end, hardfail):
    out = {}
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
        out[t] = build_asset(t, bars)
    return out


def _fmt(r, capital):
    return (f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
            f"{r['worst_day']*100:7.2f}% {r['worst_month_true']*100:8.2f}% "
            f"{r['sharpe']:6.2f} {r['calmar']:6.2f} {r['n_rebal']:5d} "
            f"rec>{r['recovery_days']:5d}d "
            f"L>{r['long_pnl']/capital*100:+6.2f}% "
            f"S>{r['short_pnl']/capital*100:+6.2f}% "
            f"ovn>{r['overnight_pnl']/capital*100:+6.2f}%")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock-data", default="/tmp/v19_stocks")
    ap.add_argument("--etf-data", default="data/yahoo")
    ap.add_argument("--start", default="2018-06-19")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--train-end", default="2023-12-29")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--hardfail", action="store_true")
    ap.add_argument("--arms", default="session,intraday,overnight")
    ap.add_argument("--rebalance-every", type=int, default=2)
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    train_end = date.fromisoformat(args.train_end)

    stock_dir = Path(args.stock_data)
    etf_dir = Path(args.etf_data)
    stock_tickers = sorted(p.stem.upper() for p in stock_dir.glob("*.csv"))
    etf_tickers = sorted({v for v in SECTOR_ETF.values()}
                         | {"SPY"})

    stocks = _load_dir(stock_dir, stock_tickers, start, end, args.hardfail)
    etfs = _load_dir(etf_dir, etf_tickers, start, end, args.hardfail)
    assets = {}
    assets.update(stocks)
    assets.update(etfs)
    if not assets or "SPY" not in assets:
        raise SystemExit("DATA BLOCKER: no usable series / missing SPY")

    print(f"# V19 PARALLAX  stocks={stock_dir} etfs={etf_dir}")
    print(f"# window {start}..{end}  cap=${args.capital:,.0f}  train_end={train_end}")
    print(f"# {len(stocks)} stocks + {len(etfs)} ETFs; 69-name list is "
          "survivorship-biased -> NON-PROMOTABLE diagnostic")
    print("# every-2-week Fri close signal -> next-open fill (1-session delay); 2x base "
          "costs; +15bps/side overnight; night financing only in carry25 ablation\n")

    results = {}
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    header = (f"{'arm':<11}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
              f"{'Sharpe':>8}{'Calmar':>8}{'nReb':>6} {'recov':>9} "
              f"{'longLeg':>9}{'shortLeg':>9}{'overnight':>10}")
    print(header)
    print("-" * len(header))
    for arm in arms:
        r = run_parallax(assets, arm=arm, start=start, end=end,
                         capital=args.capital,
                         cfg=ParallaxConfig(rebalance_every=args.rebalance_every))
        results[arm] = {k: v for k, v in r.items() if k != "equity_curve"}
        results[arm]["beta_spy_full"] = beta_to_spy(assets, r, start, end)
        results[arm]["beta_spy_2020"] = beta_to_spy(
            assets, r, date(2020, 2, 19), date(2020, 4, 30))
        results[arm]["beta_spy_2022"] = beta_to_spy(
            assets, r, date(2022, 1, 1), date(2022, 12, 31))
        print(f"{arm:<11}{_fmt(r, args.capital)}")
        print(f"           beta_spy full={results[arm]['beta_spy_full']:+.3f} "
              f"2020={results[arm]['beta_spy_2020']:+.3f} "
              f"2022={results[arm]['beta_spy_2022']:+.3f}")

    print("\n# Ablations (session arm) -- each component must add return or DD "
          "after costs")
    ablations = {
        "no_flow_gate": {"use_flow_gate": False},
        "continuation": {"fade": False},
        "no_hedge": {"use_hedge": False},
        "no_invvol": {"use_invvol": False},
        "top_frac35": {"top_frac": 0.35},
        "top_frac10": {"top_frac": 0.10},
        "maxnames5": {"max_names": 5},
        "thr_lo": {"disp_thr": 1.0, "flow_thr": 0.5},
        "thr_hi": {"disp_thr": 2.0, "flow_thr": 1.0},
        "no_breaker": {"use_breaker": False},
        "carry25": {"night_carry_bps": 25.0},
        "weekly": {"rebalance_every": 1},
    }
    base = results.get("session")
    for name, over in ablations.items():
        cfg = ParallaxConfig(**{"rebalance_every": args.rebalance_every, **over})
        r = run_parallax(assets, arm="session", start=start, end=end,
                         capital=args.capital, cfg=cfg)
        dc = (r["cagr"] - base["cagr"]) * 100 if base else 0.0
        dd = (r["max_drawdown"] - base["max_drawdown"]) * 100 if base else 0.0
        print(f"{name:<14}{_fmt(r, args.capital)}   "
              f"dCAGR={dc:+.2f}pp dDD={dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\n# TRAIN / TEST split (frozen config, session arm)")
    for label, (a, b) in {"train": (start, train_end),
                          "test": (max(start, date(2024, 1, 2)), end)}.items():
        r = run_parallax(assets, arm="session", start=a, end=b,
                         capital=args.capital,
                         cfg=ParallaxConfig(rebalance_every=args.rebalance_every))
        beta = beta_to_spy(assets, r, a, b)
        print(f"session {label:<6} {_fmt(r, args.capital)}  beta_spy={beta:+.3f}")
        results[f"session_{label}"] = {k: v for k, v in r.items()
                                       if k != "equity_curve"}
        results[f"session_{label}"]["beta_spy"] = beta

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
