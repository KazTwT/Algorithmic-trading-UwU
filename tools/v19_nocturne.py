"""Deterministic runner for V19 NOCTURNE (overnight-vs-intraday variance share).

Reproduce on the committed ETF snapshot::

    python tools/v19_nocturne.py --data data/yahoo \
        --start 2010-01-04 --end 2026-12-02 --train-end 2023-12-29 \
        --capital 250000 --exclude TLT,GLD --hardfail

Diagnostic on the survivorship-biased stock snapshot (non-promotable)::

    git archive origin/loop/v11-stocks data/yahoo_stocks | tar -x -C /tmp/noct
    python tools/v19_nocturne.py --data /tmp/noct/data/yahoo_stocks \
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
from trading.services.strategy_v19_nocturne import (  # noqa: E402
    NocturneConfig,
    _corr,
    build_asset,
    run_nocturne,
)


def _load(data_dir, tickers, start, end, hardfail, cfg=None):
    cfg = cfg or NocturneConfig()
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


def _pooled_corr(assets, field_a, field_b):
    xs, ys = [], []
    for a in assets.values():
        for i in range(len(a.dates)):
            x = getattr(a, field_a)[i]
            y = getattr(a, field_b)[i]
            if math.isfinite(x) and math.isfinite(y):
                xs.append(x)
                ys.append(y)
    return _corr(xs, ys)


def _beta_to(assets, r, start, end):
    spy = assets.get("SPY")
    if not spy:
        return None
    eq = r["equity_curve"]
    if len(eq) < 30:
        return None
    by_date = {d: eqv for d, eqv in eq}
    s = {}
    for i in range(1, len(spy.dates)):
        d = spy.dates[i]
        if d in by_date and d > start and d <= end:
            prev = spy.dates[i - 1]
            if prev in by_date and spy.close[i - 1] > 0:
                s[d] = (spy.close[i] / spy.close[i - 1] - 1.0,
                        by_date[d] / by_date[prev] - 1.0)
    if len(s) < 30:
        return None
    mx = sum(v[0] for v in s.values()) / len(s)
    my = sum(v[1] for v in s.values()) / len(s)
    cov = sum((v[0] - mx) * (v[1] - my) for v in s.values())
    var = sum((v[0] - mx) ** 2 for v in s.values())
    return cov / var if var > 0 else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/yahoo")
    ap.add_argument("--start", default="2010-01-04")
    ap.add_argument("--end", default="2026-12-02")
    ap.add_argument("--train-end", default="2023-12-29")
    ap.add_argument("--capital", type=float, default=250000.0)
    ap.add_argument("--tickers", default=None)
    ap.add_argument("--exclude", default=None)
    ap.add_argument("--arms", default="next_open,close_hold,overnight,intraday")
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

    print(f"# V19 NOCTURNE  data={data_dir}  {start}..{end}  cap=${args.capital:,.0f}")
    print(f"# {len(assets)} names  (stock snapshot, if used, is survivorship-biased)")
    print("# weekly Friday overnight-variance-share signal -> next-open fill (1-session delay);")
    print("# 2x costs; overnight arm pays +15bps/side on both fills")
    print(f"# corr(onshare,ret20)={_pooled_corr(assets,'on_share','ret20'):+.3f}  "
          f"corr(onshare,on_var)={_pooled_corr(assets,'on_share','on_var'):+.3f}  "
          f"corr(onshare,vol63)={_pooled_corr(assets,'on_share','vol_ann'):+.3f}\n")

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
        r = run_nocturne(assets, arm=arm, start=start, end=end,
                         capital=args.capital, cfg=NocturneConfig())
        results[arm] = {k: v for k, v in r.items() if k != "equity_curve"}
        results[arm]["beta_spy"] = _beta_to(assets, r, start, end)
        print(f"{arm:<13}{_fmt(r, args.capital)}")

    print("\n# Ablations (next_open) -- each component must add return or DD after costs")
    ablations = {
        "raw_noresid": {"use_residual": False},
        "sign_flip": {"sign_flip": True},
        "no_invvol": {"invvol": False},
        "top3": {"top_n": 3},
        "top8": {"top_n": 8},
        "on_var_level": {"on_var_level": True},
        "share_w21": {"share_window": 21},
        "share_w126": {"share_window": 126},
        "carry15": {"night_carry_bps": 15.0},
    }
    base = results.get("next_open")
    for name, over in ablations.items():
        cfg = NocturneConfig(**over)
        use_assets = assets
        if "share_window" in over:
            use_assets = _load(data_dir, tickers, start, end, args.hardfail, cfg)
        r = run_nocturne(use_assets, arm="next_open", start=start, end=end,
                         capital=args.capital, cfg=cfg)
        dc = (r["cagr"] - base["cagr"]) * 100 if base else 0.0
        dd = (r["max_drawdown"] - base["max_drawdown"]) * 100 if base else 0.0
        print(f"{name:<13}{_fmt(r, args.capital)}   dCAGR={dc:+.2f}pp dDD={dd:+.2f}pp")
        results[name] = {k: v for k, v in r.items() if k != "equity_curve"}

    print("\n# TRAIN / TEST split (frozen config, next_open)")
    for label, (a, b) in {"train": (start, train_end),
                          "test": (max(start, date(2024, 1, 2)), end)}.items():
        r = run_nocturne(assets, arm="next_open", start=a, end=b,
                         capital=args.capital, cfg=NocturneConfig())
        beta = _beta_to(assets, r, a, b)
        print(f"next_open {label:<5} {_fmt(r, args.capital)}  beta_spy={beta}")
        results[f"next_open_{label}"] = {k: v for k, v in r.items()
                                         if k != "equity_curve"}
        results[f"next_open_{label}"]["beta_spy"] = beta

    print("\nJSON:")
    print(json.dumps(results, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
