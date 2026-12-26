"""Tracked builder for the adopted four-cap V8 headline book.

The headline (adopted 2026-12-14) is TOP_N=4, 3.50x gross ceiling, target vol
0.99, four beta caps SPY 0.95 / QQQ-res 1.25 / HYG-res 0.75 / IWM-res 0.50,
financing 2.5% on the borrowed part, 2.5bp/side.  The caps are derived from
the book's OWN 2.50x uncapped return series (``beta_path`` / ``beta_to`` /
``beta_cap``), exactly as ``tmp/walkforward_top4.py::build3`` did.

This module exists so the strategy-excellence scripts (cash sweep, core-
satellite, sleeve blend, frontier, stress) all rebuild the same book from a
clean checkout instead of importing the untracked ``tmp/`` scripts.

``results/headline4_returns.csv`` is the cached clean series (2260 sessions,
2017-01-04..2025-12-30).  ``build()`` reproduces it; ``cached()`` reads it.
"""

from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import edge_hunt as EH  # noqa: E402
import ens_final as EF  # noqa: E402
import v8_trend as V8  # noqa: E402
from lookahead_lab import sel_hist  # noqa: E402
from sector_headline import LOOK, annual, beta_to, resid  # noqa: E402
from sharpe_lab import (  # noqa: E402
    ARGS,
    C,
    COMP,
    FLOOR,
    G,
    SPY,
    beta_cap,
    beta_path,
    stats,
)

ROOT = os.path.dirname(os.path.dirname(HERE))
RESULTS = os.path.join(ROOT, "results")

TOPN = 4
LEV = 3.50
FIN = 0.025
CAPS = (0.95, 1.25, 0.75, 0.50)
TARGET_VOL = 0.99
CACHE = os.path.join(RESULTS, "headline4_returns.csv")
RATES = os.path.join(ROOT, "data", "sec_tenders", "treasury_rates.csv")

_SEL = None
_EXPO = None


def _sel():
    global _SEL
    if _SEL is None:
        _SEL = sel_hist(annual(0), 6)  # cap6 == no sector constraint
    return _SEL


def build(lev=LEV, expo2=None, rf=None, rf_positive_only=False, fin_spread=FIN,
          plans=None, target_vol=TARGET_VOL, regime=None, force_rebal=None,
          sel=None, vol_fn=None, vol_look=60, weight_fn=None, cashflow=None):
    """One engine pass of the headline recipe.  Returns (r, eq, info)."""
    mn = lev / TOPN
    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    old_n = EF.TOP_N
    try:
        EF.TOP_N = TOPN
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = _sel() if sel is None else sel
        V8.MAX_LEV = lev
        a = list(ARGS)
        a[5] = rf
        a[7] = COMP
        eq, info = EH.engine(
            *a,
            top_n=TOPN,
            max_name=mn,
            target_vol=target_vol,
            regime_series=G if regime is None else regime,
            expo2=expo2,
            fin_spread=fin_spread,
            plans=plans,
            rf_positive_only=rf_positive_only,
            force_rebal=force_rebal,
            vol_fn=vol_fn,
            vol_look=vol_look,
            weight_fn=weight_fn,
            cashflow=cashflow,
        )
        r = V8.sample_returns(eq)
    finally:
        EF.TOP_N = old_n
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, eq, info


def caps_expo():
    """The four-cap expo2 hook, derived from the 2.50x uncapped book."""
    global _EXPO
    if _EXPO is None:
        r_u, _, _ = build(lev=2.50)
        bp = beta_path(r_u, SPY, LOOK)
        cs = [beta_cap(bp, CAPS[0])]
        for tk, cap in zip(("QQQ", "HYG", "IWM"), CAPS[1:]):
            f = beta_to(r_u, resid(tk)).replace([np.inf, -np.inf], np.nan)
            cs.append(beta_cap(f, cap))

        def expo(j, e):
            return np.prod([c_(j, e) for c_ in cs])

        _EXPO = expo
    return _EXPO


def headline(lev=LEV, **kw):
    """The headline book: four caps on top of the 3.50x ceiling."""
    return build(lev=lev, expo2=caps_expo(), **kw)


def cached():
    """The cached clean headline return series (2260 sessions)."""
    return pd.read_csv(CACHE, index_col=0, parse_dates=True)["ret"]


def bill_rates(index=None):
    """Daily T-bill accrual from the 3-month Treasury yield path.

    ``data/sec_tenders/treasury_rates.csv`` carries annualised decimal yields
    (y3m, y1y) per business day, 2011-01-03..2025-12-31.  The daily accrual is
    y3m / 252, forward-filled onto ``index`` (the panel's session dates).
    """
    df = pd.read_csv(RATES, parse_dates=["date"]).set_index("date").sort_index()
    y = df["y3m"].astype(float) / 252.0
    if index is None:
        return y
    return y.reindex(index).ffill().fillna(0.0)


def spy_returns(index):
    return SPY.pct_change().reindex(index).fillna(0.0)


def qqq_returns(index):
    px = V8.load_series(os.path.join(V8.TSMOM, "QQQ.csv"), C.index, strict=True)
    return px.pct_change().reindex(index).fillna(0.0)


def tbill_returns(index):
    """Compounded daily T-bill return series (same length as ``index``)."""
    return bill_rates(index)


def sixty_forty(index):
    """60% SPY / 40% T-bills, rebalanced daily."""
    return 0.6 * spy_returns(index) + 0.4 * tbill_returns(index)


def rolling(r, w):
    return (1.0 + r).rolling(w).apply(np.prod, raw=True) - 1.0


def underwater_episodes(r):
    """Every peak->recovery episode: depth, sessions, dates."""
    eq = (1.0 + r).cumprod()
    dd = eq / eq.cummax() - 1.0
    out, i, n = [], 0, len(dd)
    while i < n:
        if dd.iloc[i] >= 0:
            i += 1
            continue
        j = i
        while j + 1 < n and dd.iloc[j + 1] < 0:
            j += 1
        seg = dd.iloc[i:j + 1]
        out.append(
            dict(
                peak=str(dd.index[max(0, i - 1)].date()),
                trough=str(seg.idxmin().date()),
                recovered=str(dd.index[j + 1].date()) if j + 1 < n else None,
                depth=round(float(seg.min()) * 100.0, 2),
                sessions=int(j - i + 1),
            )
        )
        i = j + 1
    return out


def flat_metrics(r, spy_r=None):
    """The opportunity-cost numbers: worst rolling 3/6/12m, underwater, etc."""
    r = r.dropna()
    out = {"n": int(len(r)), "start": str(r.index[0].date()),
           "end": str(r.index[-1].date())}
    for w, label in ((63, "3m"), (126, "6m"), (252, "12m")):
        rr = rolling(r, w).dropna()
        out[f"roll{label}"] = dict(
            min=round(float(rr.min()) * 100.0, 2),
            min_date=str(rr.idxmin().date()),
            p10=round(float(rr.quantile(0.10)) * 100.0, 2),
            med=round(float(rr.median()) * 100.0, 2),
            frac_neg=round(float((rr < 0).mean()) * 100.0, 1),
            frac_lt5=round(float((rr < 0.05).mean()) * 100.0, 1),
        )
        if spy_r is not None:
            ss = rolling(spy_r.reindex(r.index).fillna(0.0), w).dropna()
            out[f"roll{label}"]["frac_lt_spy"] = round(
                float((rr < ss.reindex(rr.index)).mean()) * 100.0, 1
            )
    uw = underwater_episodes(r)
    out["underwater_episodes"] = len(uw)
    out["longest_underwater"] = sorted(uw, key=lambda x: -x["sessions"])[:5]
    out["time_underwater_pct"] = round(
        float(sum(w["sessions"] for w in uw)) / len(r) * 100.0, 1
    )
    eq = (1.0 + r).cumprod()
    dd = eq / eq.cummax() - 1.0
    out["dd_time"] = {
        f"lt{int(t * 100)}": round(float((dd < -t).mean()) * 100.0, 1)
        for t in (0.05, 0.10, 0.15, 0.20)
    }
    return out


def paired_boot(a, b, n_boot=2000, mean_block=20, seed=20260101):
    """Paired stationary block bootstrap of the Sharpe difference a - b."""
    from honest_ladder import stationary_idx

    x = np.asarray(a.dropna(), dtype=float)
    y = np.asarray(b.reindex(a.dropna().index).fillna(0.0), dtype=float)
    n = len(x)
    rng = np.random.default_rng(seed)
    d = np.empty(n_boot)
    for k in range(n_boot):
        idx = stationary_idx(n, rng, mean_block=mean_block, length=n)
        d[k] = _sharpe(x[idx]) - _sharpe(y[idx])
    return dict(
        p5=round(float(np.percentile(d, 5)), 4),
        p50=round(float(np.percentile(d, 50)), 4),
        p95=round(float(np.percentile(d, 95)), 4),
        p_gt0=round(float((d > 0).mean()), 4),
    )


def _sharpe(v):
    s = v.std()
    return float(v.mean() / s * np.sqrt(252.0)) if s > 0 else 0.0


def ann(x):
    x = x.dropna()
    return float(((1.0 + x).prod() ** (252.0 / len(x)) - 1.0) * 100.0)


def summary(r):
    s = stats(r)
    return dict(
        cagr=round(s["cagr"] * 100.0, 2),
        sharpe=round(s["sharpe"], 4),
        maxdd=round(s["max_dd"] * 100.0, 2),
        vol=round(float(r.std() * np.sqrt(252.0)) * 100.0, 2),
    )


__all__ = [
    "CAPS", "CACHE", "FIN", "LEV", "RATES", "RESULTS", "TARGET_VOL", "TOPN",
    "ann", "bill_rates", "build", "cached", "caps_expo", "flat_metrics",
    "headline", "paired_boot", "qqq_returns", "rolling", "sixty_forty",
    "spy_returns", "summary", "tbill_returns", "underwater_episodes",
]
