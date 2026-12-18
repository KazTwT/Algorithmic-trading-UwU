"""Does a drawdown overlay buy back the leverage the -93% DD forbids?

The 36% mandate failed on drawdown, not on return: at Sharpe ~0.8 the return is
there at high vol, but the equity curve dies. So the question is whether an
equity-curve overlay (de-risk when the strategy itself is below trend) can cut
max drawdown enough that a higher vol target becomes survivable.

Two signal variants:
  single  - sign of 12m return (the original TSMOM)
  ens     - mean sign of 1m/3m/6m/12m returns (multi-horizon ensemble)

Three overlay variants:
  none    - always fully invested at the vol target
  half    - exposure x0.5 while strategy equity < its own 200d MA
  flat    - exposure x0.0 while strategy equity < its own 200d MA

Everything is causal: weights use only data up to the rebalance date, and the
overlay uses only the realised equity path up to that day.
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

CACHE = "data/tsmom"
UNIVERSE = [
    "SPY", "QQQ", "IWM", "MDY", "EFA", "EEM", "EWJ",
    "TLT", "IEF", "SHY", "LQD", "HYG",
    "GLD", "SLV", "DBC", "VNQ", "UUP",
]
COST = 0.0005
TAX = 0.28
LEV_CAP = 3.0


def load() -> pd.DataFrame:
    cols = {}
    for t in UNIVERSE:
        p = os.path.join(CACHE, f"{t}.csv")
        if not os.path.exists(p):
            continue
        s = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0]
        cols[t] = s.astype(float)
    px = pd.DataFrame(cols).sort_index().loc["2004-01-01":]
    return px.dropna(how="all")


def month_ends(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(idx, index=idx)
    return pd.DatetimeIndex(s.groupby([idx.year, idx.month]).last().values)


def base_weights(px: pd.DataFrame, kind: str) -> pd.DataFrame:
    """Unit-gross target weights at each month end (vol-scaled per asset)."""
    ret = px.pct_change()
    rows = {}
    for d in month_ends(px.index):
        hist = px.loc[:d]
        if len(hist) < 260:
            continue
        vol = ret.loc[:d].iloc[-63:].std() * np.sqrt(252)
        vol = vol.replace(0, np.nan)
        if kind == "single":
            sig = np.sign(hist.iloc[-1] / hist.iloc[-252] - 1.0)
        else:
            parts = []
            for lb in (21, 63, 126, 252):
                parts.append(np.sign(hist.iloc[-1] / hist.iloc[-lb] - 1.0))
            sig = sum(parts) / len(parts)
        w = sig / vol
        w = w.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        g = w.abs().sum()
        if g > 0:
            w = w / g
        rows[d] = w
    return pd.DataFrame(rows).T


def simulate(px: pd.DataFrame, w: pd.DataFrame, target_vol: float, overlay: str):
    ret = px.pct_change().fillna(0.0)
    dates = px.index
    # map each day to the most recent rebalance row
    wdates = w.index
    pos = -1
    cur = None
    eq = 1.0
    eq_hist = []
    out = []
    prev_w = pd.Series(0.0, index=px.columns)
    for i, d in enumerate(dates):
        while pos + 1 < len(wdates) and wdates[pos + 1] <= d:
            pos += 1
            cur = w.iloc[pos]
        if cur is None:
            out.append(0.0)
            eq_hist.append(eq)
            continue
        # realised portfolio vol over trailing 63d, using current weights
        if i >= 63:
            hist_r = ret.iloc[i - 63:i]
            pv = float((hist_r * cur).sum(axis=1).std() * np.sqrt(252))
        else:
            pv = np.nan
        lev = target_vol / pv if (pv and pv > 0) else 1.0
        lev = float(np.clip(lev, 0.0, LEV_CAP))

        mult = 1.0
        if overlay != "none" and len(eq_hist) >= 200:
            ma = float(np.mean(eq_hist[-200:]))
            if eq < ma:
                mult = 0.5 if overlay == "half" else 0.0

        tgt = cur * lev * mult
        turn = float((tgt - prev_w).abs().sum())
        r = float((tgt * ret.iloc[i]).sum()) - COST * turn
        prev_w = tgt
        eq *= (1.0 + r)
        out.append(r)
        eq_hist.append(eq)
    return pd.Series(out, index=dates)


def stats(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 250:
        return {}
    eq = (1 + r).cumprod()
    yrs = len(r) / 252.0
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sharpe = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = float((eq / eq.cummax() - 1).min())
    # crude after-tax: 28% haircut on the positive-return share of the total
    pos = r[r > 0].sum()
    tot = r.sum()
    frac = pos / tot if tot > 0 else 1.0
    at = cagr * (1 - TAX * min(frac, 1.0))
    return {
        "cagr": round(float(cagr) * 100, 2),
        "cagr_at": round(float(at) * 100, 2),
        "vol": round(float(vol) * 100, 2),
        "sharpe": round(float(sharpe), 3),
        "maxdd": round(dd * 100, 2),
        "final": round(float(eq.iloc[-1]), 3),
    }


def main():
    px = load()
    print(f"panel {px.shape} {px.index[0].date()}..{px.index[-1].date()}")
    res = {}
    for kind in ("single", "ens"):
        w = base_weights(px, kind)
        for overlay in ("none", "half", "flat"):
            for tv in (0.15, 0.25, 0.35):
                r = simulate(px, w, tv, overlay)
                s = stats(r)
                key = f"{kind}|{overlay}|{tv}"
                res[key] = s
                print(f"{key:24s} {s}")
    os.makedirs("results", exist_ok=True)
    with open("results/dd_overlay.json", "w") as f:
        json.dump(res, f, indent=2)
    print("wrote results/dd_overlay.json")


if __name__ == "__main__":
    main()
