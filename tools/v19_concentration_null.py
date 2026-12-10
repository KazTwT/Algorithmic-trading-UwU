#!/usr/bin/env python3
"""Deterministic permutation-null feasibility test for concentrated names.

This is the ONE decisive experiment the V19 council named for the concentrated
handoff. It does not propose an alpha signal. It asks a prior question:

    On the committed large-cap snapshot, can ANY random 1-5 name
    selection-and-hold rule reach the plan bar (CAGR >= 0.4167 at
    max drawdown <= 0.30) after costs?

If the 95th percentile of random concentration cannot clear the bar, then no
selector built on the same universe is plausibly doing skill rather than
survivorship lottery, and the concentrated lane retires.

Data
----
/tmp/v19_stocks/*.csv -- 69 current large-cap Yahoo daily bars. The header is
mislabeled: the 6th numeric column is volume and the LAST column is the split-
adjusted close. We use the last column for returns.

Survivorship bias: this snapshot holds TODAY's survivors only. Every result is
exploratory and NON-PROMOTABLE. On a winners-only panel the null is biased
UPWARD, so a KILL here is conservative: an unconditioned universe would be
worse. A pass here would still need a point-in-time membership file before it
could be believed.

Costs / fills
-------------
Buy-and-hold entry is charged 10 bps one-way base + 15 bps extra overnight
spread = 25 bps, once, at the window's first adjusted close. The annual-
reselection variant pays that 25 bps on the full book every year. There is no
continuous 23/5 history, so the session-spanning arm is a structural cost
hypothesis, not a measured overnight edge.

Reproduce
---------
    python tools/v19_concentration_null.py --data-dir /tmp/v19_stocks \
        --draws 5000 --seed 19 --json
"""

from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

import numpy as np
import pandas as pd

BAR_CAGR = 0.4167
MAX_DD = 0.30
ENTRY_COST = 0.0025  # 10 bps base + 15 bps overnight, one-way


def load_panel(data_dir: str) -> pd.DataFrame:
    files = [f for f in sorted(glob.glob(str(Path(data_dir) / "*.csv")))
             if "sectors" not in Path(f).name]
    cols = {}
    for f in files:
        tick = Path(f).stem
        d = pd.read_csv(f)
        d["date"] = pd.to_datetime(d["date"])
        # last column is the true split-adjusted close
        adj = d.iloc[:, -1].astype(float)
        cols[tick] = pd.Series(adj.values, index=d["date"].values)
    panel = pd.DataFrame(cols).sort_index()
    return panel


def window_frame(panel: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    sub = panel.loc[(panel.index >= pd.Timestamp(start)) &
                    (panel.index <= pd.Timestamp(end))]
    sub = sub.ffill().dropna(how="all")
    # normalise each name to its first valid price
    base = sub.bfill().iloc[0]
    return sub / base


def max_drawdown(series: pd.Series) -> float:
    s = series.dropna()
    if s.empty:
        return 0.0
    peak = s.cummax()
    return float((s / peak - 1.0).min())


def cagr(series: pd.Series) -> float:
    s = series.dropna()
    if len(s) < 2:
        return float("nan")
    years = (s.index[-1] - s.index[0]).days / 365.25
    if years <= 0:
        return float("nan")
    return float(s.iloc[-1] ** (1.0 / years) - 1.0)


def compound_segments(norm: pd.DataFrame, windows, plans) -> pd.Series:
    """Compounding equity curve for a sequence of per-window member lists.

    Each window is renormalised to its own first close, charged the entry cost,
    and chained multiplicatively so no return is dropped or double counted.
    """
    pieces = []
    level = 1.0
    for (a, b), members in zip(windows, plans):
        seg = norm.loc[(norm.index >= a) & (norm.index <= b), list(members)]
        seg = seg.ffill().dropna(how="all")
        if seg.empty:
            continue
        seg = seg / seg.bfill().iloc[0]
        seg_equity = seg.mean(axis=1) * (1.0 - ENTRY_COST)
        pieces.append(seg_equity * level)
        level = float(pieces[-1].iloc[-1])
    if not pieces:
        return pd.Series(dtype=float)
    full = pd.concat(pieces).sort_index()
    return full[~full.index.duplicated(keep="first")]


def simulate_book(norm: pd.DataFrame, names) -> tuple[float, float]:
    """Equal-weight buy-and-hold book, net of one entry cost."""
    book = norm[list(names)].mean(axis=1).dropna()
    equity = book * (1.0 - ENTRY_COST)
    return cagr(equity), max_drawdown(equity)


def permutation_null(norm: pd.DataFrame, n: int, draws: int, seed: int,
                     annual: bool) -> dict:
    names = list(norm.columns)
    rng = np.random.default_rng(seed)
    windows = None
    if annual:
        years = sorted({d.year for d in norm.index})
        windows = []
        for y in years:
            a = norm.index[norm.index >= pd.Timestamp(f"{y}-01-01")][0]
            b = norm.index[norm.index <= pd.Timestamp(f"{y}-12-31")][-1]
            if a < b:
                windows.append((a, b))
    cs, dds = [], []
    for _ in range(draws):
        if annual:
            plans = [list(rng.choice(names, n, replace=False)) for _ in windows]
            full = compound_segments(norm, windows, plans)
            c = cagr(full)
            dd = max_drawdown(full)
        else:
            members = list(rng.choice(names, n, replace=False))
            c, dd = simulate_book(norm, members)
        if not np.isnan(c):
            cs.append(c)
            dds.append(dd)
    cs = np.array(cs)
    dds = np.array(dds)
    joint = float(np.mean((cs >= BAR_CAGR) & (dds <= -MAX_DD)))
    return {
        "n_names": n,
        "annual_reselect": annual,
        "draws": int(len(cs)),
        "cagr_median": round(float(np.median(cs)), 4),
        "cagr_p95": round(float(np.percentile(cs, 95)), 4),
        "cagr_max": round(float(cs.max()), 4),
        "dd_median": round(float(np.median(dds)), 4),
        "dd_deepest_5pct": round(float(np.percentile(dds, 5)), 4),
        "p_pass_joint": round(joint, 4),
    }


def diversified_control(norm: pd.DataFrame) -> dict:
    book = norm.mean(axis=1).dropna()
    equity = book * (1.0 - ENTRY_COST)
    return {
        "names": int(norm.shape[1]),
        "cagr": round(cagr(equity), 4),
        "max_drawdown": round(max_drawdown(equity), 4),
    }


def run(data_dir: str, draws: int, seed: int) -> dict:
    panel = load_panel(data_dir)
    dev = window_frame(panel, "2011-01-01", "2024-12-31")
    hold = window_frame(panel, "2025-01-01", "2026-12-09")
    out = {
        "bar_cagr": BAR_CAGR,
        "max_dd": MAX_DD,
        "cost_entry_one_way": ENTRY_COST,
        "survivorship_biased": True,
        "promotable": False,
        "universe": int(panel.shape[1]),
        "dev": {"window": ["2011-01-01", "2024-12-31"],
                "diversified": diversified_control(dev),
                "null": [permutation_null(dev, n, draws, seed + n, annual)
                         for n in (1, 5) for annual in (False, True)]},
        "holdout": {"window": ["2025-01-01", "2026-12-09"],
                    "diversified": diversified_control(hold),
                    "null": [permutation_null(hold, n, draws, seed + 100 + n, annual)
                             for n in (1, 5) for annual in (False, True)]},
    }
    dev_null = out["dev"]["null"]
    best = max(dev_null, key=lambda r: r["cagr_p95"])
    out["verdict"] = "KILL" if best["cagr_p95"] < BAR_CAGR or best["p_pass_joint"] < 0.05 else "REVIEW"
    out["verdict_basis"] = (
        f"best dev p95 CAGR {best['cagr_p95']:.4f} vs bar {BAR_CAGR:.4f}; "
        f"best joint pass prob {max(r['p_pass_joint'] for r in dev_null):.4f}"
    )
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/tmp/v19_stocks")
    ap.add_argument("--draws", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=19)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    result = run(args.data_dir, args.draws, args.seed)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
