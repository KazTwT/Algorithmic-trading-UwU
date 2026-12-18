"""
Frog-in-the-Pan / information discreteness (Da, Gurun & Warachka 2014, JFE).

ID = sign(PRET) * (frac_neg - frac_pos) over the formation window.
Low ID = smooth, continuous drift ("frog in the pan") -> stronger continuation.
High ID = jumpy, discrete news -> faster reversal.

Tested as a TIE-BREAKER inside the top-POOL by mom_12_1, not as a standalone signal.
Kill threshold: must beat baseline Sharpe by >= 0.05.

Writes results/frog_pan.json
"""
import os
import json
import numpy as np
import pandas as pd

import v8_trend as V8
from signal_weights import build_components, make_comp

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "..", "results", "frog_pan.json")

BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
MAX_NAME = V8.MAX_LEV / TOP_N
VOL_T = 0.32
FORM = 252      # formation window for ID
SKIP = 21       # skip most recent month, same as mom_12_1


def zscore(df):
    return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, np.nan), axis=0)


def build_id(C):
    """Information discreteness over trailing 252d, skipping last 21d."""
    ret = C.pct_change()
    win = ret.shift(SKIP).rolling(FORM, min_periods=int(FORM * 0.8))
    pos = win.apply(lambda x: np.nan)  # placeholder, replaced below
    # vectorised fractions
    r = ret.shift(SKIP)
    posf = r.gt(0).astype(float).rolling(FORM, min_periods=int(FORM * 0.8)).mean()
    negf = r.lt(0).astype(float).rolling(FORM, min_periods=int(FORM * 0.8)).mean()
    pret = C.shift(SKIP) / C.shift(SKIP + FORM) - 1.0
    sgn = np.sign(pret)
    return sgn * (negf - posf)


def gated_score(base, mom, idz, pool):
    """Top-`pool` by mom_12_1, then rank inside by LOW id (continuous drift)."""
    rank = mom.rank(axis=1, ascending=False)
    inside = rank <= pool
    score = -idz.where(inside)
    score = score.fillna(-1e6)
    return score


def soft_score(base, idz, lam):
    return base - lam * idz


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.REFS, "spy.csv"), C.index)
    rf = V8.load_series(os.path.join(V8.REFS, "rf.csv"), C.index)
    member = V8.load_membership(C.index, C.columns)

    comps = build_components(C, H, L, V)
    base = make_comp(comps, BEST)
    idz = zscore(build_id(C))
    mom = comps["mom_12_1"]

    out = {"baseline": None, "gated": [], "soft": [], "id_stats": {}}

    def go(label, comp):
        eq, info = V8.run(C, H, L, V, spy, rf, member, top_n=TOP_N,
                          max_name=MAX_NAME, target_vol=VOL_T, comp_override=comp)
        m = V8.metrics(eq, label)
        return dict(label=label, cagr=m["cagr"], sharpe=m["sharpe"],
                    max_dd=m["max_dd"], vol=m["vol"],
                    avg_gross=info.get("avg_gross"),
                    turnover=info.get("turnover_per_rebal"))

    # --- self check: must reproduce the headline exactly ---
    b = go("baseline", base)
    out["baseline"] = b
    print("baseline  cagr %6.2f%%  sh %.3f  dd %6.1f%%  gross %5.1f%%" % (
        b["cagr"] * 100, b["sharpe"], b["max_dd"] * 100, b["avg_gross"] * 100))

    # --- ID sanity: correlation with mom_12_1, coverage ---
    both = pd.concat([idz.stack().rename("id"), mom.stack().rename("mom")], axis=1).dropna()
    out["id_stats"] = {
        "corr_with_mom12": float(both["id"].corr(both["mom"])),
        "n_obs": int(len(both)),
        "mean": float(idz.stack().mean()),
        "std": float(idz.stack().std()),
    }
    print("ID corr(mom12)=%.3f  n=%d" % (out["id_stats"]["corr_with_mom12"],
                                         out["id_stats"]["n_obs"]))

    # --- gated tie-breaker ---
    for pool in (12, 20, 30):
        r = go(f"gate_pool{pool}", gated_score(base, mom, idz, pool))
        out["gated"].append(r)
        print("gate pool%-3d cagr %6.2f%%  sh %.3f  dd %6.1f%%  gross %5.1f%%  d_sh %+.3f" % (
            pool, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100,
            r["avg_gross"] * 100, r["sharpe"] - b["sharpe"]))

    # --- soft tilt ---
    for lam in (0.10, 0.25, 0.50):
        r = go(f"soft_{lam}", soft_score(base, idz, lam))
        out["soft"].append(r)
        print("soft lam%-4.2f cagr %6.2f%%  sh %.3f  dd %6.1f%%  gross %5.1f%%  d_sh %+.3f" % (
            lam, r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100,
            r["avg_gross"] * 100, r["sharpe"] - b["sharpe"]))

    best = max(out["gated"] + out["soft"], key=lambda r: r["sharpe"])
    out["verdict"] = {
        "best_label": best["label"],
        "best_sharpe": best["sharpe"],
        "delta_vs_baseline": best["sharpe"] - b["sharpe"],
        "passes_0.05_threshold": bool(best["sharpe"] - b["sharpe"] >= 0.05),
    }
    print("\nVERDICT: best=%s  d_sharpe=%+.3f  passes=%s" % (
        best["label"], best["sharpe"] - b["sharpe"],
        out["verdict"]["passes_0.05_threshold"]))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
