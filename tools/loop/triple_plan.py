"""Deterministic tuition-plan outcome and leverage robustness for triple_10_30_60.

Answers three things the reports need as hard numbers:

  1. If the realized return path repeats exactly, how much is left after all 8
     payments, and what constant CAGR would be exactly enough?
  2. Do the two halves of the sample both hold up at 2.25x and 2.50x, or does the
     result only survive at 2.00x?
  3. Does leave-one-year-out stay positive at those higher leverages?

Schedule matches honest_ladder.survival: grow CAPITAL for GROWTH_YRS, then N_PAY
payments of PAYMENT every 126 sessions, first payment at exactly GROWTH_YRS.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from honest_ladder import CAPITAL, GROWTH_YRS, N_PAY, PAYMENT
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEVS = (2.00, 2.25, 2.50)
WINDOWS = [10, 30, 60, 100, 125, 150, 175, 200, 225, 250, 300]
EVERY = 126


def sma_votes(spy, windows):
    vs = []
    for n in windows:
        ma = spy.rolling(n).mean()
        vs.append((spy > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def stats(r):
    r = r.dropna()
    if len(r) < 30:
        return dict(cagr=0.0, sharpe=0.0, max_dd=0.0)
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    return dict(cagr=float(eq.iloc[-1] ** (1.0 / yrs) - 1.0),
                sharpe=float(r.mean() / r.std() * np.sqrt(252.0)),
                max_dd=float((eq / eq.cummax() - 1.0).min()))


def run_plan(rets):
    grow = int(round(GROWTH_YRS * 252))
    eq = CAPITAL
    for x in rets[:grow]:
        eq *= 1.0 + x
    low = eq
    paid = 0
    for k in range(N_PAY):
        if eq < PAYMENT:
            break
        eq -= PAYMENT
        paid += 1
        for x in rets[grow + k * EVERY: grow + (k + 1) * EVERY]:
            eq *= 1.0 + x
        low = min(low, eq)
    return eq, low, paid == N_PAY


def const_plan(g):
    d = (1.0 + g) ** (1.0 / 252.0) - 1.0
    grow = int(round(GROWTH_YRS * 252))
    eq = CAPITAL * (1.0 + d) ** grow
    for _ in range(N_PAY):
        if eq < PAYMENT:
            return -1.0
        eq = (eq - PAYMENT) * (1.0 + d) ** EVERY
    return eq


def required_cagr():
    lo, hi = 0.0, 1.5
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if const_plan(mid) < 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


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
    curves = {}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        a = list(args)
        a[7] = make_comp(comps, W)
        for lev in LEVS:
            V8.MAX_LEV = lev
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=lev / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            curves[lev] = V8.sample_returns(eq)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    for lev in LEVS:
        r = curves[lev]
        full = stats(r)
        mid = r.index[len(r) // 2]
        h1 = stats(r.loc[:mid])
        h2 = stats(r.loc[mid:])
        print("%.2fx  full %6.2f%% / %.3f / %7.2f%%" % (
            lev, full["cagr"] * 100, full["sharpe"], full["max_dd"] * 100))
        print("      h1 %6.2f%% / %.3f / %7.2f%%   h2 %6.2f%% / %.3f / %7.2f%%" % (
            h1["cagr"] * 100, h1["sharpe"], h1["max_dd"] * 100,
            h2["cagr"] * 100, h2["sharpe"], h2["max_dd"] * 100))
        loo = []
        for yr in sorted(set(r.index.year)):
            m = stats(r[r.index.year != yr])
            loo.append((yr, m["cagr"] * 100))
        print("      LOO " + "  ".join("%d:%5.2f" % (y, c) for y, c in loo))
        print("      LOO min %5.2f%%  max %5.2f%%  all_positive %s" % (
            min(c for _, c in loo), max(c for _, c in loo),
            all(c > 0 for _, c in loo)), flush=True)

    vals = curves[2.00].to_numpy(dtype=float)
    final, low, ok = run_plan(vals)
    need = required_cagr()
    print("")
    print("plan @ 2.00x  sessions=%d" % len(vals))
    print("  final after 8 payments : $%s" % format(round(final), ","))
    print("  lowest equity          : $%s" % format(round(low), ","))
    print("  all 8 paid             : %s" % ok)
    print("  required constant CAGR : %.2f%%" % (need * 100))
    print("  capital needed today   : $%s" % format(round(
        PAYMENT * sum((1.0 + 0.4079) ** (-(GROWTH_YRS + k * 0.5))
                      for k in range(N_PAY))), ","))


if __name__ == "__main__":
    main()
