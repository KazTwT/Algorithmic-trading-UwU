"""The only lever left: leverage. What does 35% CAGR actually cost in drawdown?

Scales the audited daily return series by k (rf = 0, so no financing drag) and
reports CAGR / vol / maxDD. This is exact for the CAGR-DD trade-off, not an
extrapolation.
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ens_final as EF
import v8_trend as V8


def stats(r, k):
    x = r * k
    eq = (1.0 + x.fillna(0.0)).cumprod()
    years = len(x) / 252.0
    cagr = float(eq.iloc[-1] ** (1.0 / years) - 1.0)
    vol = float(x.std() * np.sqrt(252))
    dd = float((eq / eq.cummax() - 1.0).min())
    sharpe = float(x.mean() / x.std() * np.sqrt(252))
    return cagr, vol, dd, sharpe


def main():
    eq, info = EF.final_curve()
    r = V8.sample_returns(eq)

    out = {"frontier": {}}
    print("%6s %8s %8s %8s %7s" % ("lev", "cagr", "vol", "maxdd", "sharpe"))
    for k in (1.0, 1.2, 1.32, 1.4, 1.6, 1.8, 2.0, 2.4):
        c, v, d, s = stats(r, k)
        out["frontier"][k] = {"cagr": c, "vol": v, "max_dd": d, "sharpe": s}
        print("%6.2f %7.2f%% %7.2f%% %7.2f%% %7.3f"
              % (k, c * 100, v * 100, d * 100, s))

    # solve for the leverage that hits 35% and 50% CAGR
    lo, hi = 0.5, 6.0
    for target in (0.35, 0.50):
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if stats(r, mid)[0] < target:
                lo = mid
            else:
                hi = mid
        k = 0.5 * (lo + hi)
        c, v, d, s = stats(r, k)
        out["target_%.2f" % target] = {"lev": k, "cagr": c, "vol": v,
                                       "max_dd": d, "sharpe": s}
        print("-> %.0f%% CAGR needs lev %.2fx: vol %.1f%%, maxDD %.1f%%"
              % (target * 100, k, v * 100, d * 100))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "leverage_frontier.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
