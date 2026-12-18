"""Walk-forward validation of the signal combination.

The in-sample max-Sharpe weights in sharpe_lab.py are almost certainly
overfit: 12 signals, 2766 days, and several negative weights. This tests
whether the combination survives honestly.

Rule under test (deliberately dumb, to limit overfitting):
  each year, rank signals by trailing 2-year Sharpe, keep the top K,
  equal-weight them, vol-target the result to 16%.

Also reports the correlation of the combo to the V8 trend book, because the
whole point is whether it is a genuinely independent bet.

Writes results/sharpe_wf.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import sharpe_lab as SL

OUT = os.path.join(V8.ROOT, "results", "sharpe_wf.json")
VOL_TARGET = 0.16
MAX_LEV = 1.25
TOPK = 5


def vol_target(pr, target=VOL_TARGET, max_lev=MAX_LEV, lookback=60):
    """Scale to target vol using only trailing information."""
    rv = pr.rolling(lookback).std() * np.sqrt(252)
    lev = (target / rv).clip(upper=max_lev).shift(1).fillna(0.0)
    return pr * lev


def main():
    C, H, L, V = V8.load_panel()
    shy = V8.load_series(os.path.join(V8.TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = V8.load_membership(C.index, C.columns)

    ret = C.pct_change()
    dvol = (C * V).rolling(60).mean()
    elig = (dvol > V8.MIN_DOLLAR_VOL) & (C > C.rolling(200).mean())
    if member is not None:
        elig = elig & member
    elig = elig & C.notna()

    lib = SL.build_library(C, H, L, V)
    series = {}
    for name, s in lib.items():
        pr = SL.portfolio_returns(s, ret, elig, long_only=True)
        if len(pr) > 500:
            series[name] = pr
    R = pd.DataFrame(series).dropna()
    print(f"streams {R.shape[1]}  days {len(R)}  "
          f"{R.index[0].date()} .. {R.index[-1].date()}")

    # ---- walk-forward: re-select and re-weight every calendar year
    years = sorted(set(R.index.year))
    oos_parts = []
    picks_log = {}
    for y in years:
        hist = R[R.index.year < y]
        fwd = R[R.index.year == y]
        if len(hist) < 400 or len(fwd) < 20:
            continue
        h = hist - (rf.reindex(hist.index).fillna(0.0).to_numpy()[:, None]
                    if rf is not None else 0.0)
        sh = h.mean() * 252 / (h.std() * np.sqrt(252))
        top = sh.sort_values(ascending=False).head(TOPK).index.tolist()
        picks_log[str(y)] = top
        oos_parts.append(fwd[top].mean(axis=1))
        print(f"{y}: {len(fwd):4d}d  picks={top}")

    if not oos_parts:
        print("no out-of-sample years")
        return
    oos = pd.concat(oos_parts).sort_index()
    oos = oos[~oos.index.duplicated()]

    res = {}
    res["oos_raw"] = SL.stats(oos, "oos_raw", rf)
    vt = vol_target(oos)
    res["oos_voltarget"] = SL.stats(vt, "oos_voltarget", rf)
    print(f"\nOOS raw        cagr={res['oos_raw']['cagr']*100:6.2f}% "
          f"sh={res['oos_raw']['sharpe']:.2f} dd={res['oos_raw']['max_dd']*100:6.1f}%")
    print(f"OOS vol-target cagr={res['oos_voltarget']['cagr']*100:6.2f}% "
          f"sh={res['oos_voltarget']['sharpe']:.2f} "
          f"dd={res['oos_voltarget']['max_dd']*100:6.1f}%")

    # ---- benchmark: V8 screened top10 equal cap10, same window
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
    try:
        eq, _ = V8.run(C, H, L, V, spy, rf, member, top_n=10, max_name=0.10)
        v8pr = eq.pct_change().dropna()
    except Exception as e:
        print("v8 run failed:", repr(e))
        v8pr = None

    if v8pr is not None:
        v8pr = v8pr.reindex(oos.index).dropna()
        common = oos.index.intersection(v8pr.index)
        res["v8"] = SL.stats(v8pr, "v8", rf)
        print(f"V8 screened    cagr={res['v8']['cagr']*100:6.2f}% "
              f"sh={res['v8']['sharpe']:.2f} dd={res['v8']['max_dd']*100:6.1f}%")
        corr = oos.reindex(common).corr(v8pr.reindex(common))
        res["corr_to_v8"] = float(corr)
        print(f"correlation combo vs V8: {corr:.3f}")

        # 50/50 blend, vol-targeted
        blend = 0.5 * oos.reindex(common) + 0.5 * v8pr.reindex(common)
        res["blend50"] = SL.stats(vol_target(blend), "blend50", rf)
        print(f"50/50 blend    cagr={res['blend50']['cagr']*100:6.2f}% "
              f"sh={res['blend50']['sharpe']:.2f} "
              f"dd={res['blend50']['max_dd']*100:6.1f}%")

    res["picks"] = picks_log
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(res, f, indent=2)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
