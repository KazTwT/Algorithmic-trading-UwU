"""Sector neutralisation, tested with a correlation-cluster proxy.

No sector labels exist in data/refs, so clusters are built from the correlation
profile of each name's daily returns (k-means on normalised correlation rows).
That recovers sector-like groups without external data.

Then the delivered config is re-run with a hard cap on how many names may come
from any one cluster. cap=6 is the unconstrained baseline; cap=1 is fully
sector-neutral.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge_hunt as EH
import ens_final as EF
import v8_trend as V8

K = 11
SEED = 0


def cluster_labels(ret, k=K, seed=SEED):
    R = ret.corr(min_periods=200)
    cols = list(R.columns)
    M = np.nan_to_num(R.to_numpy(), nan=0.0)
    nrm = np.linalg.norm(M, axis=1, keepdims=True)
    nrm[nrm == 0] = 1.0
    X = M / nrm
    rng = np.random.default_rng(seed)
    cent = X[rng.choice(len(X), k, replace=False)].copy()
    lab = np.zeros(len(X), dtype=int)
    for _ in range(60):
        d = ((X[:, None, :] - cent[None, :, :]) ** 2).sum(axis=2)
        lab = d.argmin(axis=1)
        for c in range(k):
            m = lab == c
            if m.any():
                cent[c] = X[m].mean(axis=0)
    return dict(zip(cols, lab))


def capped_select(labels, cap):
    def sel(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        if not (C.iloc[j].gt(0) & V.iloc[j].gt(0)).any():
            raise ValueError("no market data")
        row = comp.iloc[j]
        elig = (row.notna() & (C.iloc[j] > sma200.iloc[j])
                & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
                & (atrp.iloc[j] > 0) & (V.iloc[j] > 0))
        if member is not None:
            elig &= member.iloc[j]
        ranked = list(row[elig].sort_values(ascending=False).index)
        keep = [t for t in pos if t in ranked[:V8.RANK_BUFFER]]
        out, counts = [], {}
        for t in keep + ranked[:top_n * 5]:
            if t in out:
                continue
            g = labels.get(t, -1)
            if counts.get(g, 0) >= cap:
                continue
            out.append(t)
            counts[g] = counts.get(g, 0) + 1
            if len(out) == top_n:
                break
        return out
    return sel


def main():
    args, votes = EF.load_inputs()
    C = args[0]
    ret = args[11]
    labels = cluster_labels(ret.loc[V8.START:])
    sizes = pd.Series(list(labels.values())).value_counts().sort_index()
    print("clusters:", dict(sizes))

    base = V8.select_names
    out = {"cluster_sizes": {int(k): int(v) for k, v in sizes.items()}, "caps": {}}
    try:
        for cap in (6, 4, 3, 2, 1):
            V8.select_names = capped_select(labels, cap)
            eq, info = EH.engine(*args, top_n=EF.TOP_N,
                                 max_name=V8.MAX_LEV / EF.TOP_N,
                                 target_vol=0.50,
                                 regime_series=0.5 + 0.5 * votes)
            m = V8.metrics(eq, "cap=%d" % cap)
            out["caps"][cap] = m
            print("  cap=%d  cagr=%6.2f%%  sharpe=%.3f  dd=%6.2f%%  vol=%.2f%%"
                  % (cap, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                     m["vol"] * 100))
    finally:
        V8.select_names = base

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "sector_lab.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
