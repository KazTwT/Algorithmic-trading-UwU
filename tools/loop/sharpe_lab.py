"""Sharpe levers A-D, measured end-to-end in EH.engine at 2.50x.

The ask: keep 51.25% CAGR / 1.233 Sharpe and cut maxDD from -39.15%.
maxDD scales as 1/Sharpe at fixed CAGR, so -30% needs Sharpe 1.61.

A  convex SPY put hedge   rolling 3m 10% OTM puts, Black-Scholes repriced on the
                          SPY path, charged as a real cash flow inside the engine
                          via the new cashflow hook. Not a return-series overlay.
B  hard beta cap          trailing 15d book beta to SPY capped at an absolute
                          level, applied as an expo2 multiplier off the baseline
                          beta path so vol-target feedback stays live.
C  name-level inverse vol weight_fn = 1/atrp and 1/sqrt(atrp).
D  diversification        weight_fn = 1/mean pairwise corr, and cluster cap 1.

Nothing here touches the realised return series. Every number comes out of the
engine, so vol-target feedback, fills and costs are all live.

Writes results/sharpe_lab.json.
"""
import json
import os
import sys
import time
from math import erf, exp, log, sqrt

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import survival
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

LEV = 2.50
N_BOOT = 1000
OUT = os.path.join("results", "sharpe_lab.json")

# ------------------------------------------------------------------ load once
ARGS, _ = EF.load_inputs()
C = ARGS[0]
MEMBER = ARGS[6]
MEMBER["ABMD"] = False
SPY = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
RET = ARGS[11]
LABELS = cluster_labels(RET.loc[V8.START:])
COMPS = V8.build_signals(C, ARGS[1], ARGS[2], ARGS[3], MEMBER)["components"]
G = sma_votes(SPY, WINDOWS).fillna(0.0).clip(0.0, 1.0)
COMP = make_comp(COMPS, W)


# ------------------------------------------------------------------- one build
def build(lev=LEV, weight_fn=None, cashflow=None, expo2=None, cap=CAP, sel=None):
    bl, bd, bs = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = sel if sel is not None else capped_select(LABELS, cap)
        V8.MAX_LEV = lev
        a = list(ARGS)
        a[7] = COMP
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                             target_vol=0.99, regime_series=G,
                             weight_fn=weight_fn, cashflow=cashflow, expo2=expo2)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = bl, bd, bs
    return r, eq, info


def measure(name, **kw):
    t0 = time.time()
    r, eq, info = build(**kw)
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               med=round(med), p10=round(p10),
               gross=round(float(info["avg_gross"]), 3),
               secs=round(time.time() - t0, 1))
    print(f"{name:<22} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} "
          f"gross {row['gross']:>5} ({row['secs']}s)", flush=True)
    return row, eq


# ------------------------------------------------------- A: convex put hedge
def _ncdf(x):
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def bs_put(S, K, tau, r, sig):
    if tau <= 0 or sig <= 0 or S <= 0:
        return max(K - S, 0.0)
    st = sig * sqrt(tau)
    d1 = (log(S / K) + (r + 0.5 * sig * sig) * tau) / st
    d2 = d1 - st
    return K * exp(-r * tau) * _ncdf(-d2) - S * _ncdf(-d1)


def put_pnl(spy, tenor=63, otm=0.10, vol_look=60, r=0.0):
    """Daily P&L of a rolling 3m 10%-OTM put, as a fraction of spot."""
    S = spy.to_numpy(dtype=float)
    n = len(S)
    lr = np.diff(np.log(S), prepend=np.log(S[0]))
    vol = pd.Series(lr).rolling(vol_look).std().to_numpy() * sqrt(252.0)
    vol = np.where(np.isfinite(vol) & (vol > 0.05), vol, 0.20)
    P = np.zeros(n)
    start = 0
    while start < n - 1:
        end = min(start + tenor, n - 1)
        K = (1.0 - otm) * S[start]
        for t in range(start, end):
            P[t] = bs_put(S[t], K, (end - t) / 252.0, r, vol[t])
        start = end
    pnl = np.zeros(n)
    pnl[:-1] = (P[1:] - P[:-1]) / S[:-1]
    return pnl


def put_hedge(frac, pnl):
    def f(j, pv):
        return pv * frac * pnl[j]
    return f


# ------------------------------------------------------------ B: beta cap
def beta_path(eqr, spy, look=15):
    rs = spy.pct_change()
    b = eqr.rolling(look).cov(rs) / rs.rolling(look).var()
    return b.replace([np.inf, -np.inf], np.nan)


def beta_cap(b, cap):
    arr = b.to_numpy(dtype=float)

    def f(j, eq):
        x = arr[j] if 0 <= j < len(arr) else np.nan
        if not np.isfinite(x) or x <= 1e-6:
            return 1.0
        return min(1.0, cap / x)

    return f


# ------------------------------------------------- C/D: weight functions
def safe(fn):
    def g(picks, j, atrp, C_, V_):
        w = fn(picks, j, atrp, C_, V_)
        w = pd.Series(w, index=picks).astype(float)
        w = w.replace([np.inf, -np.inf], np.nan).fillna(0.0)
        if not np.isfinite(w.sum()) or w.sum() <= 0:
            return pd.Series(1.0, index=picks)
        return w

    return g


def w_invvol(picks, j, atrp, C_, V_):
    a = atrp.iloc[j].reindex(picks).astype(float)
    return 1.0 / a.where(a > 0)


def w_invsqrt(picks, j, atrp, C_, V_):
    a = atrp.iloc[j].reindex(picks).astype(float)
    return 1.0 / np.sqrt(a.where(a > 0))


def w_invcorr(picks, j, atrp, C_, V_):
    lo = max(0, j - 125)
    R = RET.iloc[lo:j + 1].reindex(columns=picks).dropna(axis=1)
    if R.shape[1] < 2:
        return pd.Series(1.0, index=picks)
    M = np.array(R.corr().to_numpy(), dtype=float, copy=True)
    np.fill_diagonal(M, np.nan)
    mc = pd.Series(np.nanmean(M, axis=0), index=R.columns)
    w = 1.0 / mc.clip(lower=0.05)
    return w.reindex(picks).fillna(float(w.median()))


# ---------------------------------------------------------------------- main
def main():
    rows = []

    base, eq_base = measure("baseline 2.50x")
    rows.append(base)

    pnl10 = put_pnl(SPY, otm=0.10)
    pnl05 = put_pnl(SPY, otm=0.05)
    pnl00 = put_pnl(SPY, otm=0.00)
    for tag, p in (("10%otm", pnl10), ("5%otm", pnl05), ("atm", pnl00)):
        print(f"put bleed {tag} at frac=1.0: {p.mean() * 252 * 100:.2f}%/yr",
              flush=True)
    for tag, p, frac in (("10%otm", pnl10, 0.30),
                         ("5%otm", pnl05, 0.50),
                         ("5%otm", pnl05, 1.00),
                         ("atm", pnl00, 0.50),
                         ("atm", pnl00, 1.00)):
        row, _ = measure(f"A put {tag} f{frac:.2f}",
                         cashflow=put_hedge(frac, p))
        rows.append(row)

    b = beta_path(eq_base.pct_change(), SPY, 15)
    print(f"baseline beta: med {b.median():.2f} p90 {b.quantile(0.9):.2f} "
          f"max {b.max():.2f}", flush=True)
    for cap in (1.5, 2.0, 2.5):
        row, _ = measure(f"B beta cap {cap:.1f}", expo2=beta_cap(b, cap))
        rows.append(row)

    row, _ = measure("C inv-vol 1/atrp", weight_fn=safe(w_invvol))
    rows.append(row)
    row, _ = measure("C inv-sqrt 1/sqrt", weight_fn=safe(w_invsqrt))
    rows.append(row)

    row, _ = measure("D inv-corr weight", weight_fn=safe(w_invcorr))
    rows.append(row)
    row, _ = measure("D cluster cap 1", cap=1)
    rows.append(row)

    # combinations of the two levers that actually moved Sharpe
    row, _ = measure("B2.0 + C inv-sqrt", expo2=beta_cap(b, 2.0),
                     weight_fn=safe(w_invsqrt))
    rows.append(row)
    row, _ = measure("B1.5 + C inv-sqrt", expo2=beta_cap(b, 1.5),
                     weight_fn=safe(w_invsqrt))
    rows.append(row)

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=2)

    print("\nrequired Sharpe at fixed CAGR: -30% -> 1.61, -25% -> 1.93, "
          "-20% -> 2.41", flush=True)
    best = max(rows, key=lambda x: x["sharpe"])
    print(f"best Sharpe: {best['name']} {best['sharpe']} "
          f"(cagr {best['cagr']} dd {best['maxdd']})", flush=True)
    print(f"wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
