"""10-year projection from $100k: growth, drawdown reality, and the tuition plan.

Deterministic tables at each validated rate, plus a block bootstrap of the
actual daily return series so the distribution (not just the mean) is visible.
"""
import os
import sys
import json

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp
from triple_plan import sma_votes, stats, WINDOWS, W, FLOOR, CAP

LEV = 2.00
CAPITAL = 100_000
PAYMENT = 50_000
N_PAY = 8
GROWTH_YRS = 3.75
SESS = 252
STEP = 126
HORIZON = 10
NBOOT = 3000

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "results", "ten_year_plan.json")

# validated rates (CAGR, Sharpe, maxDD, vol, survival) from prior runs
RATES = [
    ("plan bar",        0.2970, None,   None,    None,   None),
    ("2.00x h2 only",   0.3440, 1.065, -0.3220, 0.321, 0.581),
    ("1.75x full",      0.3554, 1.223, -0.2857, 0.281, 0.637),
    ("2.00x 5% fin",    0.3594, 1.117, -0.3240, 0.321, 0.607),
    ("2.00x full",      0.4079, 1.226, -0.3220, 0.321, 0.729),
    ("2.25x full",      0.4604, 1.230, -0.3573, 0.361, 0.783),
    ("2.50x full",      0.5125, 1.233, -0.3915, 0.401, 0.818),
]


def build():
    args, _ = EF.load_inputs()
    C, V, member, dvol, atrp, ret = args[0], args[3], args[6], args[9], args[10], args[11]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]
    g = sma_votes(spy, WINDOWS).fillna(0.0)

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    a = list(args)
    try:
        V8.MAX_LEV = LEV
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a[7] = make_comp(comps, W)
        eq, _ = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                          target_vol=0.99, regime_series=g)
        return V8.sample_returns(eq).dropna()
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel


def tuition_path(cagr, capital=CAPITAL):
    """Deterministic: grow, then 8 payments every 126 sessions, then to year 10."""
    d = (1 + cagr) ** (1.0 / SESS) - 1
    bal = float(capital)
    grow = int(GROWTH_YRS * SESS)
    for _ in range(grow):
        bal *= (1 + d)
    marks, ok = [], True
    for _ in range(N_PAY):
        if bal < PAYMENT:
            ok = False
            marks.append(0.0)
            bal = 0.0
        else:
            bal -= PAYMENT
            marks.append(bal)
        for _ in range(STEP):
            bal *= (1 + d)
    elapsed = grow + STEP * N_PAY
    for _ in range(int(HORIZON * SESS) - elapsed):
        bal *= (1 + d)
    return marks, bal, ok


def block_boot(r, n, rng, mean_block=20):
    r = np.asarray(r, dtype=float)
    p = 1.0 / mean_block
    out = np.empty(n)
    i = 0
    while i < n:
        s = int(rng.integers(0, len(r)))
        L = int(rng.geometric(p))
        for k in range(L):
            if i >= n:
                break
            out[i] = r[(s + k) % len(r)]
            i += 1
    return out


def sim(r, rng, with_tuition=True):
    """One bootstrap path over 10 years. Returns (final, paid_all, max_dd)."""
    n = int(HORIZON * SESS)
    d = block_boot(r, n, rng)
    grow = int(GROWTH_YRS * SESS)
    due = set(range(grow, grow + STEP * N_PAY, STEP))
    bal, peak, mdd, paid = CAPITAL, CAPITAL, 0.0, 0
    for t in range(n):
        bal *= (1 + d[t])
        if bal > peak:
            peak = bal
        dd = bal / peak - 1
        if dd < mdd:
            mdd = dd
        if with_tuition and t in due:
            if bal >= PAYMENT:
                bal -= PAYMENT
                paid += 1
            else:
                bal = 0.0
    return bal, paid == N_PAY, mdd


def main():
    r = build()
    mid = r.index[len(r) // 2]
    r_h2 = r[r.index >= mid]
    out = {"lev": LEV, "capital": CAPITAL, "payment": PAYMENT, "n_pay": N_PAY}

    print("=" * 78)
    print("RATES  (validated, 2.5bp/side, 2017-2025)")
    print("=" * 78)
    print("%-16s %8s %8s %9s %7s %8s" % ("config", "CAGR", "Sharpe", "maxDD", "vol", "surv"))
    for name, c, s, dd, v, sv in RATES:
        print("%-16s %7s%% %8s %9s %7s %8s" % (
            name,
            "%.2f" % (c * 100),
            "%.3f" % s if s else "-",
            "%.2f%%" % (dd * 100) if dd else "-",
            "%.1f%%" % (v * 100) if v else "-",
            "%.1f%%" % (sv * 100) if sv else "-"))

    print("")
    print("=" * 78)
    print("10-YEAR GROWTH FROM $100K, NO WITHDRAWALS")
    print("=" * 78)
    print("%-16s %10s %10s %10s %10s %10s" % ("rate", "y1", "y3", "y5", "y7", "y10"))
    growth = {}
    for name, c, *_ in RATES:
        row = [CAPITAL * (1 + c) ** y for y in (1, 3, 5, 7, 10)]
        growth[name] = [round(x, 0) for x in row]
        print("%-16s %10s %10s %10s %10s %10s" % (
            name, *["$%s" % format(int(x), ",") for x in row]))
    out["growth"] = growth

    print("")
    print("=" * 78)
    print("TUITION PLAN: 8 x $50K, FIRST AT YEAR 3.75, THEN EVERY 6 MONTHS")
    print("=" * 78)
    print("%-16s %9s %9s %9s %9s %9s %9s %9s %9s %10s %5s" % (
        "rate", "pay1", "pay2", "pay3", "pay4", "pay5", "pay6", "pay7", "pay8", "y10", "ok"))
    plan = {}
    for name, c, *_ in RATES:
        marks, final, ok = tuition_path(c)
        plan[name] = {"marks": [round(m, 0) for m in marks],
                      "final": round(final, 0), "survives": bool(ok)}
        print("%-16s %s %10s %5s" % (
            name,
            " ".join("%9s" % ("$%s" % format(int(m), ",")) for m in marks),
            "$%s" % format(int(final), ","),
            "yes" if ok else "NO"))
    out["plan"] = plan

    print("")
    print("=" * 78)
    print("DRAWDOWN REALITY  (actual 2.00x path, 2017-2025)")
    print("=" * 78)
    eq = (1 + r).cumprod()
    peak = eq.cummax()
    dd = eq / peak - 1
    trough = dd.idxmin()
    peak_date = eq.loc[:trough].idxmax()
    rec = eq.loc[trough:][eq.loc[trough:] >= eq.loc[peak_date]]
    rec_date = rec.index[0] if len(rec) else None
    print("  max drawdown      : %.2f%%" % (dd.min() * 100))
    print("  peak date         : %s" % peak_date.date())
    print("  trough date       : %s" % trough.date())
    print("  recovered         : %s" % (rec_date.date() if rec_date is not None else "not yet"))
    if rec_date is not None:
        print("  underwater        : %d sessions (%.1f months)" % (
            len(eq.loc[peak_date:rec_date]), len(eq.loc[peak_date:rec_date]) / 21.0))
    print("  $100k at trough   : $%s" % format(int(CAPITAL * (1 + dd.min())), ","))
    for thr in (-0.10, -0.20, -0.30):
        n = int((dd < thr).sum())
        print("  sessions below %3d%%: %4d (%.1f%% of history)" % (
            thr * 100, n, 100.0 * n / len(dd)))
    out["drawdown"] = {
        "max_dd": round(float(dd.min()), 4),
        "peak": str(peak_date.date()),
        "trough": str(trough.date()),
        "recovered": str(rec_date.date()) if rec_date is not None else None,
        "sessions_underwater": int(len(eq.loc[peak_date:rec_date])) if rec_date is not None else None,
        "dollars_at_trough": round(CAPITAL * (1 + float(dd.min())), 0),
    }

    print("")
    print("=" * 78)
    print("BOOTSTRAP: 10-YEAR OUTCOMES FROM $100K  (%d paths)" % NBOOT)
    print("=" * 78)
    boot = {}
    for label, series in (("full history", r), ("second half", r_h2)):
        rng = np.random.default_rng(11)
        finals, paid, mdds = [], 0, []
        for _ in range(NBOOT):
            f, ok, m = sim(series, rng, with_tuition=True)
            finals.append(f)
            mdds.append(m)
            paid += int(ok)
        finals = np.array(finals)
        mdds = np.array(mdds)
        q = np.percentile(finals, [10, 25, 50, 75, 90])
        boot[label] = {
            "survival": round(paid / NBOOT, 4),
            "p10": round(float(q[0]), 0), "p25": round(float(q[1]), 0),
            "median": round(float(q[2]), 0), "p75": round(float(q[3]), 0),
            "p90": round(float(q[4]), 0),
            "median_maxdd": round(float(np.median(mdds)), 4),
            "worst_maxdd": round(float(mdds.min()), 4),
        }
        print("  %-14s surv %5.1f%%   p10 $%9s  p25 $%9s  med $%9s  p75 $%9s  p90 $%9s" % (
            label, paid / NBOOT * 100,
            format(int(q[0]), ","), format(int(q[1]), ","), format(int(q[2]), ","),
            format(int(q[3]), ","), format(int(q[4]), ",")))
        print("  %-14s median maxDD %.2f%%   worst maxDD %.2f%%" % (
            "", np.median(mdds) * 100, mdds.min() * 100))
    out["bootstrap"] = boot

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
