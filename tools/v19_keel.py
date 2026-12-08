"""Deterministic runner for V19 KEEL (realized-skewness tail book).

Reproduce on the committed ETF snapshot (equity sleeves only, TLT/GLD excluded
to avoid cross-asset direction contamination)::

    python tools/v19_keel.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --train-end 2023-12-29 \
        --capital 250000 --exclude TLT,GLD

Diagnostic on the survivorship-biased stock snapshot (non-promotable)::

    git archive origin/loop/v11-stocks data/yahoo_stocks | tar -x -C /tmp
    python tools/v19_keel.py --data /tmp/data/yahoo_stocks \
        --start 2016-01-04 --end 2026-12-07 --train-end 2023-12-29
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402
from trading.services.strategy_v19_keel import (  # noqa: E402
    KeelConfig,
    _corr,
    build_asset,
    run_keel,
)


def _load(data_dir, tickers, start, end, hardfail):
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
        assets[t] = build_asset(t, bars, KeelConfig())
    return assets


def _fmt(r, capital):
    return (f"{r['cagr']*100:7.2f}% {r['max_drawdown']*100:8.2f}% "
            f"{r['worst_day']*100:7.2f}% {r['worst_month']*100:8.2f}% "
            f"{r['sharpe']:6.2f} {r['calmar']:6.2f} {r['n_rebal']:4d} "
            f"rec>{r['recovery_days']:5d}d "
            f"ovn>{r['overnight_pnl']/capital*100:+6.2f}% "
            f"intra>{r['intraday_pnl']/capital*100:+6.2f}%")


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


def _corr_skew_ret(assets):
    xs, ys = [], []
    for a in assets.values():
        for i in range(len(a.dates)):
            if math.isfinite(a.skew[i]) and math.isfinite(a.ret[i]):
                xs.append(a.skew[i])
                ys.append(a.ret[i])
    return _corr(xs, ys)


def _corr_skew_vol(assets):
    xs, ys = [], []
    for a in assets.values():
        for i in range(len(a.dates)):
            if math.isfinite(a.skew[i]) and a.vol_ann[i] > 0:
                xs.append(a.skew[i])
                ys.append(a.vol_ann[i])
    return _corr(xs, ys)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--train-end", default="2023-12-29")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--tickers", default=None)
    ap.add_argument("--exclude", default=None)
    ap.add_argument("--arms", default="next_open,overnight,intraday")
    ap.add_argument("--hardfail", action="store_true")
    args = ap.parse_args(argv)

    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    train_end = date.fromisoformat(args.train_end)
    data_dir = Path(args.data)
    exclude = {t.strip().upper() for t in (args.exclude or "").split(",") if t.strip()}
    if args.tickers:
        tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    else:
        tickers = sorted(p.stem.upper() for p in data_dir.glob("*.csv"))
    tickers = [t for t in tickers if t not in exclude]
    if not tickers:
        raise SystemExit(f"DATA BLOCKER: no CSVs in {data_dir}")

    assets = _load(data_dir, tickers, start, end, args.hardfail)
    if not assets:
        raise SystemExit("DATA BLOCKER: no usable series")

    print(f"# V19 KEEL  data={data_dir}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# {len(assets)} names  (stock snapshot, if used, is survivorship-biased)")
    print("# weekly Friday realized-skew signal -> next-open fill (1-session delay);")
    print("# 2x costs; +15bps/side on every overnight-carried leg")
    print(f"# corr(skew,ret20)={_corr_skew_ret(assets):+.3f}  "
          f"corr(skew,vol63)={_corr_skew_vol(assets):+.3f}\n")

    bh = _buy_hold(assets, start, end)
    if bh:
        print(f"equal-weight buy&hold (no cost): CAGR {bh['cagr']*100:7.2f}%  "
              f"(mean cum {bh['mean_cum']*100:8.1f}% over {bh['years']:.2f}y)\n")

    results = {}
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    header = (f"{'arm':<13}{'CAGR':>9}{'MaxDD':>10}{'WorstD':>9}{'WorstM':>10}"
              f"{'Sharpe':>8}{'Calmar':>8}{'nReb':>6} {'recov':>9} {'overnight':>10} {'intraday':>10}")
    print(header)
    print("-" * len(header))
    for arm in arms:
        r = run_keel(assets, arm=arm, start=start, end=end,
                     capital=args.capital, cfg=KeelConfig())
        results[arm] = {k: v for k, v in r.items() if k != "equity_curve"}
        print(f"{arm:<13}{_fmt(r, args.capital)}")

    print("\n# Ablations (next_open) -- each component must add return or DD after costs")
    ablations = {
        "raw_noresid": {"use_residual": False},
        "no_invvol": {"invvol": False},
        "high_skew": {"high_skew": True},
        "top3": {"top_n": 3},
        "top8": {"top_n": 8},
    }
    base = results.get("next_open")
    for name, over in ablations.items():
        r = run_keel(assets, arm="next_open", start=start, end=end,
                     capital=args.capital, cfg=KeelConfig(**over))
        dc = (r["cagr"] - base["cagr"]) * 100 if base else 0.0
        dd = (r["max_drawdown"] - base["max_drawdown"]) * 100 if base else 0.0
        print(f"{name:<13}{_fmt(r, args.capital)}   dCAGR={dc:+.2f}pp dDD={dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\n# TRAIN / TEST split (frozen config, next_open)")
    for label, (a, b) in {"train": (start, train_end),
                          "test": (max(start, date(2024, 1, 2)), end)}.items():
        r = run_keel(assets, arm="next_open", start=a, end=b,
                     capital=args.capital, cfg=KeelConfig())
        print(f"next_open {label:<5} {_fmt(r, args.capital)}")
        results[f"next_open_{label}"] = {k: v for k, v in r.items()
                                         if k != "equity_curve"}

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
