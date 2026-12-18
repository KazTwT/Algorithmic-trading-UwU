"""Can a drawdown brake cut the 2.50x -39% maxDD without giving back the CAGR?

The 2.50x triple_10_30_60 path returns 51.25% CAGR but eats a -39.15% drawdown.
Two DD fixes are already dead: vol targeting is de-levering with extra steps
(Addendum 5), and the regime vote is already inside the path. What has NOT been
tested is a path-dependent brake on the strategy's OWN equity curve: cut gross
when the account is X% below its high-water mark, restore when it recovers.

This is causal and implementable - the brake only reads realised equity, and the
decision at the close of day i-1 is applied to day i's return.

Because position sizing in EH.engine is weight-based (max_name = LEV/TOP_N) and
fin_spread=0, the daily return series is scale-invariant. So applying the brake
as a multiplier on the realised daily returns is exact, not an approximation.

Variants
  hard  - exposure x mult while dd <= -trig, back to 1.0 once dd >= -rec
  ramp  - linear de-risk between t0 and t1, floor at m_min
  ma    - exposure x mult while equity < its own n-day MA (classic trend brake)
"""
import os
import sys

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
N_BOOT = 500
N_BOOT_FINAL = 3000


def hard(r, trig, mult, rec=None):
    if rec is None:
        rec = trig * 0.5
    x = np.asarray(r, dtype=float)
    out = np.empty_like(x)
    eq = peak = 1.0
    m = 1.0
    for i, v in enumerate(x):
        dd = eq / peak - 1.0
        if m == 1.0 and dd <= -trig:
            m = mult
        elif m < 1.0 and dd >= -rec:
            m = 1.0
        out[i] = v * m
        eq *= 1.0 + out[i]
        peak = max(peak, eq)
    return pd.Series(out, index=r.index)


def ramp(r, t0, t1, m_min):
    x = np.asarray(r, dtype=float)
    out = np.empty_like(x)
    eq = peak = 1.0
    for i, v in enumerate(x):
        d = -(eq / peak - 1.0)
        if d <= t0:
            m = 1.0
        elif d >= t1:
            m = m_min
        else:
            m = 1.0 - (d - t0) / (t1 - t0) * (1.0 - m_min)
        out[i] = v * m
        eq *= 1.0 + out[i]
        peak = max(peak, eq)
    return pd.Series(out, index=r.index)


def hard_confirm(r, trig, mult, k=5, rec=None):
    """Same as hard() but the trigger must hold for k consecutive days."""
    if rec is None:
        rec = trig * 0.5
    x = np.asarray(r, dtype=float)
    out = np.empty_like(x)
    eq = peak = 1.0
    m = 1.0
    run = 0
    for i, v in enumerate(x):
        dd = eq / peak - 1.0
        run = run + 1 if dd <= -trig else 0
        if m == 1.0 and run >= k:
            m = mult
        elif m < 1.0 and dd >= -rec:
            m = 1.0
        out[i] = v * m
        eq *= 1.0 + out[i]
        peak = max(peak, eq)
    return pd.Series(out, index=r.index)


def hard_regime(r, trig, mult, vote, rec=None):
    """Brake only when the regime vote is also bearish (conjunction)."""
    if rec is None:
        rec = trig * 0.5
    x = np.asarray(r, dtype=float)
    vv = np.asarray(vote.reindex(r.index).ffill().fillna(1.0), dtype=float)
    out = np.empty_like(x)
    eq = peak = 1.0
    m = 1.0
    for i, v in enumerate(x):
        dd = eq / peak - 1.0
        if m == 1.0 and dd <= -trig and vv[i] < 0.5:
            m = mult
        elif m < 1.0 and dd >= -rec:
            m = 1.0
        out[i] = v * m
        eq *= 1.0 + out[i]
        peak = max(peak, eq)
    return pd.Series(out, index=r.index)


def ma_brake(r, n=200, mult=0.5):
    x = np.asarray(r, dtype=float)
    out = np.empty_like(x)
    eq = 1.0
    hist = []
    for i, v in enumerate(x):
        m = 1.0
        if len(hist) >= n and eq < float(np.mean(hist[-n:])):
            m = mult
        out[i] = v * m
        eq *= 1.0 + out[i]
        hist.append(eq)
    return pd.Series(out, index=r.index)


def episodes(r, k=3):
    eq = (1.0 + r).cumprod()
    peak = eq.cummax()
    dd = eq / peak - 1.0
    out = []
    for _ in range(k):
        if dd.empty:
            break
        t = dd.idxmin()
        v = float(dd.loc[t])
        if v >= -0.01:
            break
        pk = eq.loc[:t].idxmax()
        rec = eq.loc[t:]
        rec = rec[rec >= eq.loc[pk]]
        out.append((pk, t, rec.index[0] if len(rec) else None, v))
        dd = dd.loc[:pk]
    return out


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(args[11].loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        V8.MAX_LEV = LEV
        eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                             target_vol=0.99, regime_series=g)
        r = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    s = stats(r)
    print("BASE %.2fx  %6.2f%% / %.3f / %7.2f%%  gross %.3f  n=%d" % (
        LEV, s["cagr"] * 100, s["sharpe"], s["max_dd"] * 100,
        info["avg_gross"], len(r)))
    print("  DD episodes:")
    for pk, tr, rc, v in episodes(r):
        print("    peak %s  trough %s  recovered %s  %6.2f%%" % (
            pk.date(), tr.date(), rc.date() if rc is not None else "never", v * 100))
    print("")

    cfgs = []
    for trig in (0.10, 0.15, 0.20, 0.25):
        for mult in (0.0, 0.25, 0.5):
            cfgs.append(("hard t%.2f m%.2f" % (trig, mult),
                         lambda x, t=trig, m=mult: hard(x, t, m)))
    for t0, t1, mm in ((0.05, 0.25, 0.25), (0.10, 0.30, 0.25), (0.10, 0.20, 0.5)):
        cfgs.append(("ramp %.2f-%.2f m%.2f" % (t0, t1, mm),
                     lambda x, a0=t0, a1=t1, m=mm: ramp(x, a0, a1, m)))
    for n, mult in ((100, 0.5), (200, 0.5), (200, 0.0)):
        cfgs.append(("ma%d m%.2f" % (n, mult),
                     lambda x, nn=n, m=mult: ma_brake(x, nn, m)))
    for trig, mult, k in ((0.10, 0.5, 5), (0.15, 0.5, 5), (0.20, 0.5, 10)):
        cfgs.append(("conf%d t%.2f m%.2f" % (k, trig, mult),
                     lambda x, t=trig, m=mult, kk=k: hard_confirm(x, t, m, kk)))
    for trig, mult in ((0.10, 0.5), (0.15, 0.5), (0.20, 0.5)):
        cfgs.append(("reg t%.2f m%.2f" % (trig, mult),
                     lambda x, t=trig, m=mult: hard_regime(x, t, m, g)))

    print("cfg                     CAGR    Sharpe    maxDD    surv   avg_exp")
    rows = []
    for name, fn in cfgs:
        rb = fn(r)
        sb = stats(rb)
        sv = survival(rb, n_boot=N_BOOT, seed=11)[0]
        expo = float((rb / r.replace(0.0, np.nan)).mean())
        rows.append((name, sb, sv, expo))
        print("%-22s %6.2f%%   %.3f   %7.2f%%   %5.1f%%   %.3f" % (
            name, sb["cagr"] * 100, sb["sharpe"], sb["max_dd"] * 100,
            sv * 100, expo), flush=True)

    # finalists: best CAGR among those with maxDD better than -30%
    ok = [x for x in rows if x[1]["max_dd"] > -0.30]
    ok.sort(key=lambda x: -x[1]["cagr"])
    print("")
    print("FINALISTS (maxDD better than -30 pct), n_boot=%d" % N_BOOT_FINAL)
    for name, sb, _, _ in ok[:3]:
        fn = dict(cfgs)[name]
        rb = fn(r)
        sv = survival(rb, n_boot=N_BOOT_FINAL, seed=11)[0]
        mid = rb.index[len(rb) // 2]
        h1 = stats(rb.loc[:mid])
        h2 = stats(rb.loc[mid:])
        loo = [stats(rb[rb.index.year != y])["cagr"] * 100 for y in sorted(set(rb.index.year))]
        print("%-22s %6.2f%% / %.3f / %7.2f%%  surv %5.1f%%" % (
            name, sb["cagr"] * 100, sb["sharpe"], sb["max_dd"] * 100, sv * 100))
        print("   h1 %6.2f%% / %.3f / %7.2f%%   h2 %6.2f%% / %.3f / %7.2f%%" % (
            h1["cagr"] * 100, h1["sharpe"], h1["max_dd"] * 100,
            h2["cagr"] * 100, h2["sharpe"], h2["max_dd"] * 100))
        print("   LOO min %5.2f%%  max %5.2f%%  all_positive %s" % (
            min(loo), max(loo), all(c > 0 for c in loo)), flush=True)


if __name__ == "__main__":
    main()
