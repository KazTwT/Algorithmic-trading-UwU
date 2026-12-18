"""Nested selection test: is the 10-30 hump real, or a fitted peak?

regime_fast_ablation2.json shows a hump - fast pairs beat base8, 10/30 is best,
5/15 and 20/50 are worse. But the windows were chosen by looking at the same
2017-2025 window they are scored on. The honest question is not "is 10/30 best"
but "does picking the best fast variant on one part of the sample beat base8 on
the part it was not picked on".

Four folds, each selects the best variant by CAGR on the train slice and reports
that variant's CAGR/Sharpe on the held-out slice next to base8's. If selection
generalises, the held-out column beats base8 in every fold. If it is a fit, the
held-out column is a coin flip.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8
from sector_lab import capped_select, cluster_labels
from signal_weights import make_comp

FLOOR = 1e8
CAP = 2
W = (0, 0, 1, 0, 0, 0)
LEV = 2.00
SLOW8 = [100, 125, 150, 175, 200, 225, 250, 300]
VARIANTS = {
    "base8": SLOW8,
    "fast10_20_50": [20, 50] + SLOW8,
    "pair_5_15": [5, 15] + SLOW8,
    "pair_8_20": [8, 20] + SLOW8,
    "pair_10_30": [10, 30] + SLOW8,
    "pair_12_25": [12, 25] + SLOW8,
    "triple_10_30_60": [10, 30, 60] + SLOW8,
    "ladder_5_10_20_30_50": [5, 10, 20, 30, 50] + SLOW8,
}
# (name, train_frac_start, train_frac_end, test_frac_start, test_frac_end)
FOLDS = [
    ("first_half->second", 0.0, 0.5, 0.5, 1.0),
    ("second_half->first", 0.5, 1.0, 0.0, 0.5),
    ("first60->last40", 0.0, 0.6, 0.6, 1.0),
    ("last60->first40", 0.4, 1.0, 0.0, 0.4),
]


def stats(r):
    r = r.dropna()
    if len(r) < 30:
        return dict(cagr=0.0, sharpe=0.0, max_dd=0.0)
    eq = (1.0 + r).cumprod()
    yrs = len(r) / 252.0
    return dict(cagr=float(eq.iloc[-1] ** (1.0 / yrs) - 1.0),
                sharpe=float(r.mean() / r.std() * np.sqrt(252.0)),
                max_dd=float((eq / eq.cummax() - 1.0).min()))


def sma_votes(spy, windows):
    vs = []
    for n in windows:
        ma = spy.rolling(n).mean()
        vs.append((spy > ma).astype(float).where(ma.notna()))
    return sum(vs) / float(len(vs))


def slice_frac(r, a, b):
    n = len(r)
    return r.iloc[int(round(a * n)):int(round(b * n))]


def main():
    args, _ = EF.load_inputs()
    C = args[0]
    ret = args[11]
    member = args[6]
    member["ABMD"] = False
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    labels = cluster_labels(ret.loc[V8.START:])
    comps = V8.build_signals(C, args[1], args[2], args[3], member)["components"]

    base_lev, base_dv, base_sel = V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names
    curves = {}
    try:
        V8.MIN_DOLLAR_VOL = FLOOR
        V8.select_names = capped_select(labels, CAP)
        V8.MAX_LEV = LEV
        a = list(args)
        a[7] = make_comp(comps, W)
        for name, windows in VARIANTS.items():
            g = sma_votes(spy, windows).fillna(0.0)
            eq, info = EH.engine(*a, top_n=EF.TOP_N, max_name=LEV / EF.TOP_N,
                                 target_vol=0.99, regime_series=g)
            curves[name] = V8.sample_returns(eq)
            print("  ran %-22s n=%d" % (name, len(curves[name])), flush=True)
    finally:
        V8.MAX_LEV, V8.MIN_DOLLAR_VOL, V8.select_names = base_lev, base_dv, base_sel

    out = {"lev": LEV, "folds": {}}
    print("")
    for fname, ta, tb, sa, sb in FOLDS:
        train = {k: stats(slice_frac(v, ta, tb)) for k, v in curves.items()}
        test = {k: stats(slice_frac(v, sa, sb)) for k, v in curves.items()}
        best = max(train, key=lambda k: train[k]["cagr"])
        b8 = test["base8"]
        sel = test[best]
        out["folds"][fname] = dict(
            picked=best, train_cagr=train[best]["cagr"],
            test_cagr=sel["cagr"], test_sharpe=sel["sharpe"],
            base8_test_cagr=b8["cagr"], base8_test_sharpe=b8["sharpe"],
            beats_base8=sel["cagr"] > b8["cagr"],
            train_rank=[(k, train[k]["cagr"]) for k in
                        sorted(train, key=lambda k: -train[k]["cagr"])])
        print("%-20s picked %-22s train %6.2f%%  test %6.2f%% / %.3f   "
              "base8 test %6.2f%% / %.3f   beats=%s" % (
                  fname, best, train[best]["cagr"] * 100, sel["cagr"] * 100,
                  sel["sharpe"], b8["cagr"] * 100, b8["sharpe"],
                  sel["cagr"] > b8["cagr"]), flush=True)

    wins = sum(1 for f in out["folds"].values() if f["beats_base8"])
    print("\nselection beat base8 in %d/%d folds" % (wins, len(FOLDS)))
    # how often does the train-best land in the top-3 on test?
    for fname, ta, tb, sa, sb in FOLDS:
        test = {k: stats(slice_frac(v, sa, sb)) for k, v in curves.items()}
        order = sorted(test, key=lambda k: -test[k]["cagr"])
        print("  %-20s test order: %s" % (fname, " > ".join(order[:4])))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "regime_wf.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path, flush=True)


if __name__ == "__main__":
    main()
