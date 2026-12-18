"""Three-stream Sharpe test.

Stream A: V8 screened trend book (concentrated, regime-filtered, long-only)
Stream B: long-only multi-signal decile combo, walk-forward weighted
Stream C: market-neutral long-short multi-signal combo, walk-forward weighted

B and C are built from the same 12 signals but B is long-only (market beta)
and C is dollar-neutral (no market beta). If C really is beta-free it should
be uncorrelated to both A and B, and the three-way blend should beat any
pair.

Equal-weight N uncorrelated streams of Sharpe S gives S*sqrt(N), so the
question is purely how many genuinely independent streams exist.

Writes results/sharpe_three.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import sharpe_lab as SL

OUT = os.path.join(V8.ROOT, "results", "sharpe_three.json")
VOL_TARGET = 0.16
MAX_LEV = 1.25
TOPK = 5
LS_DECILE = 0.05


def vol_target(pr, target=VOL_TARGET, max_lev=MAX_LEV, lookback=60):
    rv = pr.rolling(lookback).std() * np.sqrt(252)
    lev = (target / rv).clip(upper=max_lev).shift(1).fillna(0.0)
    return pr * lev


def walk_forward(R, rf, topk=TOPK, min_hist=400):
    """Re-select top-k by trailing Sharpe each calendar year, equal weight."""
    parts, picks = [], {}
    for y in sorted(set(R.index.year)):
        hist = R[R.index.year < y]
        fwd = R[R.index.year == y]
        if len(hist) < min_hist or len(fwd) < 20:
            continue
        h = hist.sub(rf.reindex(hist.index).fillna(0.0), axis=0) \
            if rf is not None else hist
        sh = h.mean() * 252 / (h.std() * np.sqrt(252))
        top = sh.sort_values(ascending=False).head(topk).index.tolist()
        picks[str(y)] = top
        parts.append(fwd[top].mean(axis=1))
    if not parts:
        return None, {}
    oos = pd.concat(parts).sort_index()
    return oos[~oos.index.duplicated()], picks


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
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

    # ---- stream B: long-only deciles
    lo = {}
    for n, s in lib.items():
        pr = SL.portfolio_returns(s, ret, elig, long_only=True)
        if len(pr) > 500:
            lo[n] = pr
    RB = pd.DataFrame(lo).dropna()

    # ---- stream C: dollar-neutral long-short, tighter decile
    ls = {}
    for n, s in lib.items():
        pr = SL.portfolio_returns(s, ret, elig, long_only=False,
                                  decile=LS_DECILE)
        if len(pr) > 500:
            ls[n] = pr
    RC = pd.DataFrame(ls).dropna()

    print(f"B streams {RB.shape[1]}  C streams {RC.shape[1]}  "
          f"days {len(RB)}")

    B, picksB = walk_forward(RB, rf)
    Cc, picksC = walk_forward(RC, rf)
    if B is None or Cc is None:
        print("walk-forward failed")
        return

    # ---- stream A: V8 screened
    eq, _ = V8.run(C, H, L, V, spy, rf, member, top_n=10, max_name=0.10)
    A = eq.pct_change().dropna()

    idx = B.index.intersection(Cc.index).intersection(A.index)
    A, B, Cc = A.reindex(idx), B.reindex(idx), Cc.reindex(idx)
    print(f"common window {idx[0].date()} .. {idx[-1].date()}  {len(idx)}d")

    res = {"streams": {}, "corr": {}, "beta": {}}
    for nm, s in (("A_v8", A), ("B_longonly", B), ("C_longshort", Cc)):
        res["streams"][nm] = SL.stats(s, nm, rf)
        st = res["streams"][nm]
        print(f"{nm:14s} cagr={st['cagr']*100:6.2f}% sh={st['sharpe']:5.2f} "
              f"dd={st['max_dd']*100:6.1f}% vol={st['vol']*100:5.1f}%")

    M = pd.DataFrame({"A": A, "B": B, "C": Cc})
    print("\ncorrelation:")
    print(M.corr().round(3).to_string())
    res["corr"] = M.corr().round(4).to_dict()

    # beta of each stream to SPY, to confirm C is really market-neutral
    spyr = spy.pct_change().reindex(idx)
    for nm in ("A", "B", "C"):
        cov = np.cov(M[nm].dropna(), spyr.reindex(M[nm].dropna().index))
        res["beta"][nm] = float(cov[0, 1] / cov[1, 1])
    print("\nbeta to SPY:", {k: round(v, 3) for k, v in res["beta"].items()})

    # ---- blends, equal weight, vol-targeted
    def blend(cols, label):
        s = M[cols].mean(axis=1)
        vt = vol_target(s)
        st = SL.stats(vt, label, rf)
        res[label] = st
        print(f"{label:16s} cagr={st['cagr']*100:6.2f}% sh={st['sharpe']:5.2f} "
              f"dd={st['max_dd']*100:6.1f}%")
        return st

    blend(["A", "B"], "blend_AB")
    blend(["A", "C"], "blend_AC")
    blend(["B", "C"], "blend_BC")
    blend(["A", "B", "C"], "blend_ABC")

    # ---- max-Sharpe weights over the three, non-negative
    best = None
    for wa in np.arange(0, 1.01, 0.1):
        for wb in np.arange(0, 1.01 - wa, 0.1):
            wc = 1.0 - wa - wb
            s = wa * M["A"] + wb * M["B"] + wc * M["C"]
            st = SL.stats(vol_target(s), "grid", rf)
            if st and (best is None or st["sharpe"] > best[0]["sharpe"]):
                best = (st, (round(wa, 2), round(wb, 2), round(wc, 2)))
    if best:
        res["best_grid"] = best[0]
        res["best_weights"] = best[1]
        print(f"\nBEST GRID w={best[1]} cagr={best[0]['cagr']*100:.2f}% "
              f"sh={best[0]['sharpe']:.2f} dd={best[0]['max_dd']*100:.1f}%")

    res["picks_B"] = picksB
    res["picks_C"] = picksC
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(res, f, indent=2)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
