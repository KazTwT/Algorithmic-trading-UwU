"""Breadth / rebalance sweep on the V8 engine.

The one lever that raises Sharpe without needing new information is breadth:
for a cross-sectional signal, Sharpe scales roughly with sqrt(N) at fixed
information coefficient. V8 holds top_n=10 out of ~350 names, which is very
concentrated. This sweeps top_n, weighting, regime filter and rebalance
frequency to find where the Sharpe actually peaks.

Writes results/breadth.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8

ROOT = V8.ROOT
OUT = os.path.join(ROOT, "results", "breadth.json")


def metrics(eq, label):
    eq = eq[eq.index >= pd.Timestamp(V8.START)]
    r = eq.pct_change().dropna()
    if len(r) < 120:
        return {"label": label, "n": int(len(r))}
    yrs = len(r) / 252.0
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sh = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return {"label": label, "n": int(len(r)), "cagr": float(cagr),
            "sharpe": float(sh), "dd": float(dd), "vol": float(vol)}


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(ROOT, "data", "tsmom", "SPY.csv"), C.index)
    rf = V8.load_series(os.path.join(ROOT, "data", "tsmom", "SHY.csv"), C.index)
    rf = rf.pct_change().fillna(0.0)          # bill proxy as a RETURN, not a price
    member = V8.load_membership(C.index, C.columns)
    print(f"panel {C.shape[0]}x{C.shape[1]}  REBAL={V8.REBAL}  MAX_LEV={V8.MAX_LEV}")

    out = {"panel": list(C.shape), "rebal_default": int(V8.REBAL), "runs": []}
    rows = []

    def go(tag, **kw):
        eq, info = V8.run(C, H, L, V, spy, rf, member, **kw)
        m = metrics(eq, tag)
        m.update({k: (float(v) if isinstance(v, (int, float, np.floating)) else v)
                  for k, v in info.items()})
        m["params"] = {k: (float(v) if isinstance(v, (int, float, np.floating)) else v)
                       for k, v in kw.items()}
        out["runs"].append(m)
        rows.append(m)
        print(f"  {tag:<34} sh={m.get('sharpe',0):+.3f} cagr={m.get('cagr',0):+.2%} "
              f"dd={m.get('dd',0):+.1%} vol={m.get('vol',0):.1%} "
              f"turn={m.get('turnover_per_rebal',0):.2f} gross={m.get('avg_gross',0):.2f}")
        return m

    print("\n--- baseline (top_n=10, equal_w, regime) ---")
    base = go("base_top10", top_n=10)

    print("\n--- breadth sweep, equal weight, regime on ---")
    for n in (5, 10, 15, 20, 30, 50, 75, 100):
        go(f"eq_top{n}", top_n=n, equal_w=True)

    print("\n--- breadth sweep, inverse-vol weight, regime on ---")
    for n in (10, 20, 30, 50, 75, 100):
        go(f"iv_top{n}", top_n=n, equal_w=False)

    print("\n--- regime filter off, equal weight ---")
    for n in (10, 20, 30, 50, 75):
        go(f"noreg_top{n}", top_n=n, equal_w=True, use_regime=False)

    print("\n--- rebalance frequency, equal weight ---")
    for reb in (1, 5, 10, 21):
        V8.REBAL = reb
        for n in (20, 50):
            go(f"reb{reb}_top{n}", top_n=n, equal_w=True)
    V8.REBAL = out["rebal_default"]

    best = max((r for r in rows if "sharpe" in r), key=lambda r: r["sharpe"])
    out["best"] = best
    print(f"\nBEST: {best['label']}  sh={best['sharpe']:.3f} cagr={best['cagr']:.2%} dd={best['dd']:.1%}")
    print(f"  params {best['params']}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
