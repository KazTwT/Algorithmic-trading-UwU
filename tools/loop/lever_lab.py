"""Levers 2-7 of the Sharpe table, run through the one audited engine.

Baseline is ens_final --single: top_n=6, max_name=1.25/6, target_vol=0.32,
regime = 0.5 + 0.5*votes, REBAL=5, MIN_DOLLAR_VOL=5e6, equal weight.

Every variant changes exactly one thing. A lever only counts if it raises
Sharpe (and survival) without adding leverage or weakening the audit.

ABMD is excluded from membership for every run, baseline included. It has a
known mid-life data gap (ticker reuse after the J&J deal) and V8.mark_positions
correctly refuses to guess. The baseline never selects it, so excluding it
changes nothing there and keeps every variant comparable.
"""
import os
import sys
import json
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import edge_hunt as EH
from signal_weights import make_comp
from honest_ladder import survival

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "lever_lab.json")
BASE_VOL = 0.50
TOP_N = 6
ALL8 = [100, 125, 150, 175, 200, 225, 250, 300]
KEYS = ["mom_12_1", "mom_6_1", "tstat", "ker", "dist_high", "volcon"]


def load():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V, member)
    votes = []
    for n in ALL8:
        ma = spy.rolling(n).mean()
        votes.append((spy > ma).astype(float).where(ma.notna()))
    v = sum(votes) / float(len(votes))
    return C, H, L, V, spy, member, S, v


def regime_series(kind, C, member, S, votes):
    if kind == "votes":
        return 0.5 + 0.5 * votes
    if kind == "off":
        return pd.Series(1.0, index=C.index)
    if kind == "sma200":
        return None
    if kind == "votes75":
        return 0.75 + 0.25 * votes
    if kind == "confirmed":
        breadth = (C > S["sma200"]).where(member).mean(axis=1)
        hyg = V8.load_series(os.path.join(V8.TSMOM, "HYG.csv"), C.index, strict=True)
        lqd = V8.load_series(os.path.join(V8.TSMOM, "LQD.csv"), C.index, strict=True)
        ratio = hyg / lqd
        cond = (breadth < 0.5) & (ratio < ratio.rolling(200).mean())
        return (1.0 - 0.5 * cond.astype(float)).where(breadth.notna())
    raise ValueError(kind)


def w_equal(picks, j, atrp, C, V):
    return pd.Series(1.0 / max(1, len(picks)), index=picks)


def w_inv_atr(picks, j, atrp, C, V):
    inv = 1.0 / atrp.iloc[j][picks]
    return inv / inv.sum()


def make_inv_vol(ret):
    def fn(picks, j, atrp, C, V):
        look = V8.risk_window(ret, j, picks, 60)
        sd = look.std()
        inv = 1.0 / sd.replace(0.0, np.nan)
        inv = inv.fillna(inv.mean())
        return inv / inv.sum()
    return fn


def run(ctx, label, comp, target_vol=BASE_VOL, regime="votes", rebal=5,
        weight=None, min_dv=None, n_boot=500):
    C, H, L, V, spy, member, S, votes = ctx
    old = V8.MIN_DOLLAR_VOL
    if min_dv is not None:
        V8.MIN_DOLLAR_VOL = min_dv
    try:
        rs = regime_series(regime, C, member, S, votes)
        eq, info = EH.engine(C, H, L, V, spy, None, member, comp,
                             S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"],
                             top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                             target_vol=target_vol, rebal=rebal,
                             regime_series=rs, weight_fn=weight)
    finally:
        V8.MIN_DOLLAR_VOL = old
    m = V8.metrics(eq, label)
    r = V8.sample_returns(eq)
    surv = survival(r, n_boot=n_boot)[0]
    return dict(label=label, cagr=m["cagr"], vol=m["vol"], sharpe=m["sharpe"],
                max_dd=m["max_dd"], survival=surv,
                avg_gross=info["avg_gross"], turnover=info["turnover_per_rebal"],
                rebalances=info["rebalances"])


def main():
    print("loading...", flush=True)
    ctx = load()
    C, H, L, V, spy, member, S, votes = ctx
    comps = S["components"]
    base = make_comp(comps, (1, 1, 1, 0, 0, 0))
    rows = []

    def add(tag, **kw):
        try:
            r = run(ctx, tag, **kw)
        except Exception as exc:  # noqa: BLE001 - a crash is a result, not a stop
            r = dict(label=tag, error=f"{type(exc).__name__}: {exc}")
        rows.append(r)
        if "error" in r:
            print(f"  {tag:26s} ERROR {r['error'][:70]}", flush=True)
        else:
            print(f"  {tag:26s} cagr={r['cagr']*100:6.2f}% sh={r['sharpe']:5.3f} "
                  f"dd={r['max_dd']*100:7.2f}% vol={r['vol']*100:5.1f}% "
                  f"surv={r['survival']*100:5.1f}% g={r['avg_gross']:.3f} "
                  f"to={r['turnover']:.3f}", flush=True)

    print("audit: reproduce the delivered baseline (ABMD still in membership)", flush=True)
    add("baseline_audit", comp=base)
    if "ABMD" in member:
        member["ABMD"] = False
    print("baseline (ABMD excluded from membership)", flush=True)
    add("baseline", comp=base)

    print("lever 2: within-book weighting", flush=True)
    add("w_inv_atr", comp=base, weight=w_inv_atr)
    add("w_inv_vol60", comp=base, weight=make_inv_vol(S["ret"]))

    print("lever 3: universe size", flush=True)
    for dv in (1e7, 2e7, 5e7, 1e8):
        add(f"mindv_{dv:.0e}", comp=base, min_dv=dv)

    print("lever 4: rebalance cadence", flush=True)
    for rb in (1, 10, 21):
        add(f"rebal_{rb}", comp=base, rebal=rb)

    print("lever 5: regime layer", flush=True)
    for rg in ("off", "sma200", "votes75", "confirmed"):
        add(f"regime_{rg}", comp=base, regime=rg)

    print("lever 6: vol target", flush=True)
    for tv in (0.32, 0.40, 0.60, 0.70):
        add(f"vol_{int(tv*100)}", comp=base, target_vol=tv)

    print("lever 7: signal blend", flush=True)
    blends = {
        "mom12_only": (1, 0, 0, 0, 0, 0),
        "mom6_only": (0, 1, 0, 0, 0, 0),
        "tstat_only": (0, 0, 1, 0, 0, 0),
        "mom12_mom6": (1, 1, 0, 0, 0, 0),
        "mom_heavy": (2, 1, 1, 0, 0, 0),
        "mom6_heavy": (1, 2, 1, 0, 0, 0),
        "tstat_heavy": (1, 1, 2, 0, 0, 0),
        "add_ker": (1, 1, 1, 1, 0, 0),
        "add_dist_high": (1, 1, 1, 0, 1, 0),
        "add_volcon": (1, 1, 1, 0, 0, 1),
        "all6": (1, 1, 1, 1, 1, 1),
    }
    for name, w in blends.items():
        add(f"blend_{name}", comp=make_comp(comps, w))

    with open(OUT, "w") as fh:
        json.dump(rows, fh, indent=1)
    print(f"\nwrote {OUT}", flush=True)

    ok = [r for r in rows if "error" not in r]
    b = [r for r in ok if r["label"] == "baseline"][0]
    print("\ndelta vs baseline (sorted by sharpe):")
    for r in sorted(ok[1:], key=lambda x: -x["sharpe"])[:12]:
        print(f"  {r['label']:26s} dsh={r['sharpe']-b['sharpe']:+.3f} "
              f"dcagr={(r['cagr']-b['cagr'])*100:+6.2f}% "
              f"dsurv={(r['survival']-b['survival'])*100:+5.1f}% "
              f"dd={r['max_dd']*100:7.2f}% g={r['avg_gross']:.3f}")


if __name__ == "__main__":
    main()
