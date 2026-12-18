"""The honest arithmetic: what would it actually take to reach 30-40% after tax?

Not a strategy test. A feasibility calculation. Three questions:
  1. what is the risk-adjusted quality of the overnight premium itself?
  2. how much leverage would 30-40% after tax require?
  3. what drawdown does that leverage imply?

If the answer is "5x leverage and a -60% drawdown", that is the real answer and
the user deserves to see it as a number rather than an opinion.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "stage_a"
OUT = ROOT / "results" / "feasibility.json"

TAX = 0.28
SESSIONS = 252


def load() -> pd.DataFrame:
    frames = []
    for p in sorted(CACHE.glob("*.csv")):
        d = pd.read_csv(p)
        d["date"] = pd.to_datetime(d["date"], errors="coerce", utc=True)
        d["date"] = d["date"].dt.tz_localize(None).dt.normalize()
        d = d.dropna(subset=["date"]).sort_values("date")
        if len(d) < 500:
            continue
        d["on"] = d["open"].shift(-1) / d["close"] - 1.0
        d["dv"] = d["close"] * d["volume"]
        frames.append(d[["date", "on", "dv"]].assign(symbol=p.stem))
    return pd.concat(frames, ignore_index=True)


def stats(daily: pd.Series) -> dict:
    d = daily.dropna()
    mu = float(d.mean())
    sd = float(d.std(ddof=1))
    ann_ret = (1 + mu) ** SESSIONS - 1
    ann_vol = sd * np.sqrt(SESSIONS)
    eq = (1 + d).cumprod()
    dd = float((eq / eq.cummax() - 1).min())
    return {
        "sessions": int(len(d)),
        "bps_per_session": round(mu * 1e4, 2),
        "ann_return_pct": round(ann_ret * 100, 2),
        "ann_vol_pct": round(ann_vol * 100, 2),
        "sharpe": round(ann_ret / ann_vol, 3) if ann_vol else None,
        "max_dd_pct": round(dd * 100, 2),
    }


def main() -> None:
    panel = load()
    print(f"panel {len(panel)} rows, {panel['symbol'].nunique()} names, "
          f"{panel['date'].nunique()} sessions")

    # equal-weight overnight premium, all names
    ew = panel.groupby("date")["on"].mean()
    base = stats(ew)
    print(f"\nunconditional equal-weight overnight premium:")
    for k, v in base.items():
        print(f"  {k:18s} {v}")

    # liquid subset only - where costs are actually low
    liq = (panel.groupby("symbol")["dv"].median().sort_values(ascending=False)
           .head(100).index)
    ew100 = panel[panel["symbol"].isin(liq)].groupby("date")["on"].mean()
    liq_stats = stats(ew100)
    print(f"\ntop-100 liquid names only:")
    for k, v in liq_stats.items():
        print(f"  {k:18s} {v}")

    # cost sensitivity: you cross the spread twice a session
    print("\nnet of round-trip cost, top-100 basket:")
    cost_rows = {}
    for cost_bps in (0.0, 1.0, 1.5, 2.0, 3.0, 5.18):
        net = ew100 - cost_bps / 1e4
        s = stats(net)
        cost_rows[f"{cost_bps}bps"] = s
        print(f"  cost {cost_bps:5.2f} bps -> {s['bps_per_session']:6.2f} bps/sess, "
              f"{s['ann_return_pct']:6.2f}%/yr, Sharpe {s['sharpe']}, "
              f"DD {s['max_dd_pct']}%")

    # leverage required for the target
    print("\nleverage needed for 30% and 40% AFTER tax "
          f"(tax {TAX:.0%}, so {30/(1-TAX):.1f}% / {40/(1-TAX):.1f}% pretax):")
    lev_rows = {}
    for cost_label in ("1.0bps", "1.5bps", "2.0bps"):
        s = cost_rows[cost_label]
        r = s["ann_return_pct"] / 100
        vol = s["ann_vol_pct"] / 100
        dd = s["max_dd_pct"] / 100
        row = {"unlevered_return_pct": s["ann_return_pct"],
               "unlevered_dd_pct": s["max_dd_pct"]}
        for target in (0.30, 0.40):
            pretax = target / (1 - TAX)
            lev = pretax / r if r > 0 else float("inf")
            row[f"lev_for_{int(target*100)}pct"] = round(lev, 2)
            row[f"dd_at_{int(target*100)}pct"] = round(dd * lev * 100, 1)
            row[f"vol_at_{int(target*100)}pct"] = round(vol * lev * 100, 1)
        lev_rows[cost_label] = row
        print(f"\n  cost {cost_label}: unlevered {s['ann_return_pct']:.2f}%/yr, "
              f"DD {s['max_dd_pct']:.1f}%")
        for target in (0.30, 0.40):
            pretax = target / (1 - TAX)
            lev = pretax / r if r > 0 else float("inf")
            print(f"    to hit {int(target*100)}% after tax: {lev:.1f}x leverage "
                  f"-> DD {dd*lev*100:.0f}%, vol {vol*lev*100:.0f}%")

    res = {"unconditional": base, "top100": liq_stats,
           "cost_sensitivity": cost_rows, "leverage": lev_rows,
           "tax_rate": TAX}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
