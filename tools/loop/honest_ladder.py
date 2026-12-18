r"""
The honest strategy, and what it actually does to the tuition plan.

edge_hunt.py proved two things:
  1. the SPY regime filter was never wired (data\refs\spy.csv missing), so the
     published -34.0% drawdown was completely unmitigated;
  2. wiring it costs ~3pp of CAGR but cuts the drawdown to -23.5% at an
     unchanged Sharpe of 1.035.

Because Sharpe is unchanged, the regime filter is a pure de-risking: it lowers
vol, not quality. That means the vol target can be raised back up to recover the
lost CAGR while keeping the smaller drawdown. This script walks that ladder and
then runs the tuition survival simulation on the honest curves.

Output: results/honest_ladder.json
"""
import os
import sys
import json
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import make_comp
import edge_hunt as EH

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "honest_ladder.json")

BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
VOLS = [0.32, 0.36, 0.40, 0.44, 0.50]

CAPITAL = 100_000.0
PAYMENT = 50_000.0
N_PAY = 8
GROWTH_YRS = 3.75
N_BOOT = 3000
MEAN_BLOCK = 20
SEED = 11


def stationary_idx(n, rng, mean_block=MEAN_BLOCK, *, length=None):
    """Draw length indices from a circular history of n observations."""
    length = n if length is None else length
    if n < 1 or length < 1 or not np.isfinite(mean_block) or mean_block < 1:
        raise ValueError("Require positive history, path length and mean block >= 1")
    p = 1.0 / mean_block
    idx = np.empty(length, dtype=np.int64)
    # Preserve the original seed stream for same-length CI draws.
    i = rng.integers(0, n)
    for k in range(length):
        if k == 0 or rng.random() < p:
            i = rng.integers(0, n)
        else:
            i = (i + 1) % n
        idx[k] = i
    return idx


def survival(rets, n_boot=N_BOOT, seed=SEED):
    """$100k, grow GROWTH_YRS, then 8 x $50k every 6 months. Fraction that pays all 8."""
    r = np.asarray(rets, dtype=float)
    if (r.ndim != 1 or not r.size or not np.isfinite(r).all()
            or (r < -1).any() or n_boot < 1):
        raise ValueError("Require finite daily returns >= -1 and positive path count")
    n = len(r)
    rng = np.random.default_rng(seed)
    grow_days = int(round(GROWTH_YRS * 252))
    step = 126
    total = grow_days + step * N_PAY
    due = range(grow_days, total, step)
    ok = 0
    finals = np.empty(n_boot)
    for b in range(n_boot):
        idx = stationary_idx(n, rng, length=total)
        path = r[idx]
        cap = CAPITAL
        alive = True
        for elapsed, daily_return in enumerate(path, 1):
            cap *= (1.0 + daily_return)
            if elapsed in due:
                if cap < PAYMENT:
                    alive = False
                    break
                cap -= PAYMENT
        finals[b] = cap if alive else 0.0
        ok += int(alive)
    return ok / n_boot, float(np.median(finals)), float(np.percentile(finals, 10))


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    out = {"vols": {}, "note": "regime ON (SPY=data\\tsmom\\SPY.csv), rf=0%, no financing"}
    print("regime ON, rf=0%, financing=0\n")
    print("%-10s %7s %6s %7s %6s %7s %7s" % ("config", "cagr", "sharpe", "maxdd", "vol", "gross", "surv"))

    curves = {}
    for tv in VOLS:
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp, sma200, dvol, atrp, ret,
                             top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N, target_vol=tv)
        m = V8.metrics(eq, "vol%.0f" % (tv * 100))
        r = V8.sample_returns(eq)
        surv, med, p10 = survival(r)
        key = "vol%d" % round(tv * 100)
        curves[key] = r
        out["vols"][key] = {
            "target_vol": tv, "cagr": round(m["cagr"], 4), "sharpe": round(m["sharpe"], 4),
            "max_dd": round(m["max_dd"], 4), "vol": round(m["vol"], 4),
            "avg_gross": round(info["avg_gross"], 4),
            "survival": round(surv, 4), "median_final": round(med, 0),
            "p10_final": round(p10, 0),
        }
        print("%-10s %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%% %6.1f%%" % (
            key, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
            m["vol"] * 100, info["avg_gross"] * 100, surv * 100))

    # reference: the published (regime-off) curve, for the survival comparison
    eq0, info0 = EH.engine(C, H, L, V, None, None, member, comp, sma200, dvol, atrp, ret,
                           top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N, target_vol=0.32)
    m0 = V8.metrics(eq0, "published")
    r0 = V8.sample_returns(eq0)
    surv0, med0, p100 = survival(r0)
    out["published_regime_off"] = {
        "cagr": round(m0["cagr"], 4), "sharpe": round(m0["sharpe"], 4),
        "max_dd": round(m0["max_dd"], 4), "vol": round(m0["vol"], 4),
        "survival": round(surv0, 4), "median_final": round(med0, 0),
    }
    print("\npublished (regime OFF, vol32): cagr %.2f%%  sh %.3f  dd %.1f%%  surv %.1f%%" % (
        m0["cagr"] * 100, m0["sharpe"], m0["max_dd"] * 100, surv0 * 100))

    best = max(out["vols"].items(), key=lambda kv: kv[1]["survival"])
    out["verdict"] = {
        "best_survival": best[0],
        "survival": best[1]["survival"],
        "cagr": best[1]["cagr"],
        "sharpe": best[1]["sharpe"],
        "max_dd": best[1]["max_dd"],
        "vs_published_survival": round(best[1]["survival"] - surv0, 4),
    }
    print("\nVERDICT: %s -> survival %.1f%% (published %.1f%%, %+.1fpp)  cagr %.2f%%  sh %.3f  dd %.1f%%" % (
        best[0], best[1]["survival"] * 100, surv0 * 100,
        (best[1]["survival"] - surv0) * 100, best[1]["cagr"] * 100,
        best[1]["sharpe"], best[1]["max_dd"] * 100))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
