"""Multi-sleeve test: does combining uncorrelated return sources raise Sharpe?

The 36% mandate is unreachable at Sharpe 0.67. But CAGR is not the free variable --
Sharpe is. If three genuinely different sleeves combine to Sharpe ~1.0, then the same
vol target delivers more return at a better drawdown.

Sleeves (all on the same 17-ETF panel, monthly rebalance, 5bps):
  1. TSMOM  - time-series momentum, sign of 12m return, vol-scaled per asset
  2. XSMOM  - cross-sectional momentum, long top / short bottom by 12m return
  3. STR    - short-term reversal, long 1m losers / short 1m winners

Each sleeve is normalised to unit gross exposure, then equal-weighted, then the
portfolio is vol-targeted. Reports Sharpe of each sleeve and of the combination.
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


def load() -> pd.DataFrame:
    cols = {}
    for t in UNIVERSE:
        p = os.path.join(CACHE, f"{t}.csv")
        if not os.path.exists(p):
            continue
        s = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0]
        cols[t] = s.astype(float)
    px = pd.DataFrame(cols).sort_index()
    px = px.loc["2004-01-01":]
    return px.dropna(how="all")


def month_ends(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    s = pd.Series(idx, index=idx)
    return pd.DatetimeIndex(s.groupby([idx.year, idx.month]).last().values)


def sleeve_weights(px: pd.DataFrame, kind: str) -> pd.DataFrame:
    """Return a DataFrame of target weights indexed by rebalance date."""
    ret = px.pct_change()
    me = month_ends(px.index)
    rows = {}
    for d in me:
        hist = px.loc[:d]
        if len(hist) < 260:
            continue
        r12 = hist.iloc[-1] / hist.iloc[-252] - 1.0
        r1 = hist.iloc[-1] / hist.iloc[-21] - 1.0
        vol = ret.loc[:d].iloc[-63:].std() * np.sqrt(252)
        vol = vol.replace(0, np.nan)

        if kind == "tsmom":
            w = np.sign(r12) / vol
        elif kind == "xsmom":
            rank = r12.rank()
            n = len(rank)
            w = pd.Series(0.0, index=rank.index)
            w[rank > n - 5] = 1.0
            w[rank <= 5] = -1.0
            w = w / vol
        elif kind == "str":
            rank = r1.rank()
            n = len(rank)
            w = pd.Series(0.0, index=rank.index)
            w[rank <= 5] = 1.0
            w[rank > n - 5] = -1.0
            w = w / vol
        elif kind == "value":
            # long-term reversal: 5y return, long losers / short winners
            if len(hist) < 1300:
                continue
            r5 = hist.iloc[-1] / hist.iloc[-1260] - 1.0
            rank = r5.rank()
            n = len(rank)
            w = pd.Series(0.0, index=rank.index)
            w[rank <= 5] = 1.0
            w[rank > n - 5] = -1.0
            w = w / vol
        else:
            raise ValueError(kind)

        w = w.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        gross = w.abs().sum()
        if gross > 0:
            w = w / gross
        rows[d] = w
    return pd.DataFrame(rows).T


def run_sleeve(px: pd.DataFrame, w: pd.DataFrame, target_vol: float) -> pd.Series:
    ret = px.pct_change().fillna(0.0)
    idx = px.index
    w = w.reindex(idx).ffill().fillna(0.0)
    # shift so weights are applied from the next day
    w = w.shift(1).fillna(0.0)
    gross_ret = (w * ret).sum(axis=1)

    # ex-ante vol targeting using trailing 63d realised vol of the sleeve
    rv = gross_ret.rolling(63).std() * np.sqrt(252)
    scale = (target_vol / rv).replace([np.inf, -np.inf], np.nan).clip(upper=12.0)
    scale = scale.shift(1).fillna(0.0)

    pos = w.mul(scale, axis=0)
    port = (pos * ret).sum(axis=1)
    turnover = pos.diff().abs().sum(axis=1).fillna(0.0)
    port = port - turnover * COST
    return port


def stats(r: pd.Series) -> dict:
    r = r.dropna()
    if len(r) < 100:
        return {}
    eq = (1 + r).cumprod()
    yrs = (r.index[-1] - r.index[0]).days / 365.25
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sharpe = (r.mean() * 252) / vol if vol > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return {
        "cagr": round(float(cagr), 4),
        "vol": round(float(vol), 4),
        "sharpe": round(float(sharpe), 3),
        "max_dd": round(float(dd), 4),
        "after_tax_cagr": round(float(cagr * (1 - TAX)), 4),
        "terminal_x": round(float(eq.iloc[-1]), 2),
    }


def main() -> None:
    px = load()
    print(f"panel {px.shape} {px.index[0].date()}..{px.index[-1].date()}")

    out = {"panel": list(px.shape), "sleeves": {}, "combo": {}}
    series = {}
    for kind in ("tsmom", "xsmom", "str", "value"):
        w = sleeve_weights(px, kind)
        r = run_sleeve(px, w, 0.10)
        series[kind] = r
        out["sleeves"][kind] = stats(r)
        print(kind, out["sleeves"][kind])

    combo = pd.concat(series, axis=1).mean(axis=1)
    out["combo"]["equal_weight"] = stats(combo)
    print("combo_all_equal", out["combo"]["equal_weight"])

    # only sleeves with positive standalone Sharpe, weighted by Sharpe
    good = {k: v for k, v in out["sleeves"].items() if v.get("sharpe", 0) > 0.2}
    if len(good) >= 2:
        wts = {k: v["sharpe"] for k, v in good.items()}
        tot = sum(wts.values())
        wts = {k: v / tot for k, v in wts.items()}
        sel = pd.concat({k: series[k] for k in good}, axis=1)
        combo2 = (sel * pd.Series(wts)).sum(axis=1)
        out["combo"]["sharpe_weighted"] = stats(combo2)
        out["combo"]["weights"] = wts
        print("combo_sharpe_weighted", wts, out["combo"]["sharpe_weighted"])
        combo = combo2

    # correlation matrix
    corr = pd.concat(series, axis=1).corr().round(3)
    out["corr"] = corr.to_dict()
    print(corr)

    # vol ladder on the combo
    ladder = {}
    for tv in (0.10, 0.15, 0.20, 0.25, 0.30, 0.35):
        rv = combo.rolling(63).std() * np.sqrt(252)
        scale = (tv / rv).replace([np.inf, -np.inf], np.nan).clip(upper=12.0).shift(1).fillna(0.0)
        lev = combo * scale
        ladder[f"tv{tv}"] = stats(lev)
        print(f"tv{tv}", ladder[f"tv{tv}"])
    out["combo"]["ladder"] = ladder

    os.makedirs("results", exist_ok=True)
    with open("results/multisleve.json", "w") as f:
        json.dump(out, f, indent=2)
    print("wrote results/multisleve.json")


if __name__ == "__main__":
    main()
