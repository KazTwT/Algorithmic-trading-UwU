"""S&P 500 index add/delete event study + tradeable long-only book.

Data is entirely local: data/refs/membership.csv holds start_date (inclusion
effective date) and end_date (deletion effective date) per ticker.

Two questions:
  1. Is there an abnormal return around the effective date? (event study)
  2. Can it be traded as a standalone stream, and is it correlated to V8?

Entry conventions tested:
  eff      enter at the close of the effective date (conservative: index funds
           have already rebalanced by then)
  eff-5    enter 5 sessions before the effective date (proxy for the public
           announcement, which S&P publishes ~5 business days ahead)

Writes results/index_events.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8

ROOT = V8.ROOT
REFS = os.path.join(ROOT, "data", "refs")
OUT = os.path.join(ROOT, "results", "index_events.json")
SPY_PATH = os.path.join(ROOT, "data", "tsmom", "SPY.csv")
TARGET_VOL = 0.16
COST_BPS = 2.5


def load_events():
    m = pd.read_csv(os.path.join(REFS, "membership.csv"))
    m["start_date"] = pd.to_datetime(m["start_date"], errors="coerce")
    m["end_date"] = pd.to_datetime(m["end_date"], errors="coerce")
    return m


def metrics(eq, label):
    r = eq.pct_change().dropna()
    if len(r) < 60:
        return {"label": label, "n": int(len(r))}
    yrs = len(r) / 252.0
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(252)
    sh = r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0.0
    dd = (eq / eq.cummax() - 1).min()
    return {"label": label, "n": int(len(r)), "cagr": float(cagr),
            "sharpe": float(sh), "dd": float(dd), "vol": float(vol)}


def event_study(C, spy, events, side, windows):
    """Mean cumulative abnormal return over each window, per event."""
    idx = C.index
    pos = {d: i for i, d in enumerate(idx)}
    res = {w: [] for w in windows}
    used = 0
    for _, r in events.iterrows():
        t = r["ticker"]
        if t not in C.columns:
            continue
        d = r["start_date"] if side == "add" else r["end_date"]
        if pd.isna(d):
            continue
        # first session on/after the effective date
        i = idx.searchsorted(d)
        if i <= 0 or i >= len(idx) - 1:
            continue
        used += 1
        for w in windows:
            a, b = w
            i0, i1 = i + a, i + b
            if i0 < 0 or i1 >= len(idx):
                continue
            p0, p1 = C[t].iloc[i0], C[t].iloc[i1]
            s0, s1 = spy.iloc[i0], spy.iloc[i1]
            if not np.isfinite(p0) or not np.isfinite(p1) or p0 <= 0:
                continue
            if not np.isfinite(s0) or not np.isfinite(s1) or s0 <= 0:
                continue
            res[w].append((p1 / p0 - 1) - (s1 / s0 - 1))
    out = {}
    for w, v in res.items():
        if not v:
            continue
        v = np.array(v)
        out[f"{w[0]}_{w[1]}"] = {
            "n": int(len(v)),
            "mean": float(v.mean()),
            "median": float(np.median(v)),
            "t": float(v.mean() / (v.std(ddof=1) / np.sqrt(len(v)))) if len(v) > 2 and v.std(ddof=1) > 0 else 0.0,
            "hit": float((v > 0).mean()),
        }
    return out, used


def build_book(C, spy, events, side, hold, offset, top_n=None):
    """Equal-weight long book of names inside their event window."""
    idx = C.index
    pos = {d: i for i, d in enumerate(idx)}
    # entry index and exit index per event
    spans = []
    for _, r in events.iterrows():
        t = r["ticker"]
        if t not in C.columns:
            continue
        d = r["start_date"] if side == "add" else r["end_date"]
        if pd.isna(d):
            continue
        i = idx.searchsorted(d) + offset
        if i < 0 or i + hold >= len(idx):
            continue
        spans.append((t, i, i + hold))
    if not spans:
        return None
    W = pd.DataFrame(0.0, index=idx, columns=C.columns)
    for t, i0, i1 in spans:
        W.iloc[i0:i1 + 1, W.columns.get_loc(t)] = 1.0
    n = W.sum(axis=1)
    W = W.div(n.replace(0, np.nan), axis=0).fillna(0.0)
    if top_n:
        pass
    ret = C.pct_change()
    pr = (W.shift(1) * ret).sum(axis=1)
    turn = (W - W.shift(1)).abs().sum(axis=1)
    pr = pr - turn * COST_BPS / 1e4
    # vol target
    rv = pr.rolling(60).std() * np.sqrt(252)
    lev = (TARGET_VOL / rv).clip(upper=1.5).shift(1).fillna(0.0)
    pr = pr * lev
    eq = (1 + pr.fillna(0)).cumprod()
    return eq, pr, W, len(spans)


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(SPY_PATH, C.index)
    ev = load_events()
    print(f"panel {C.shape[0]}x{C.shape[1]}  {C.index[0].date()}..{C.index[-1].date()}")
    print(f"membership rows {len(ev)}  tickers {ev['ticker'].nunique()}")

    adds = ev[ev["start_date"].notna()].copy()
    dels = ev[ev["end_date"].notna()].copy()
    cov_a = adds["ticker"].isin(C.columns).mean()
    cov_d = dels["ticker"].isin(C.columns).mean()
    print(f"adds {len(adds)} (in panel {cov_a:.1%})   dels {len(dels)} (in panel {cov_d:.1%})")

    windows = [(-20, -1), (0, 5), (0, 20), (0, 60), (0, 120), (0, 250)]
    out = {"panel": list(C.shape), "coverage": {"adds": float(cov_a), "dels": float(cov_d)},
           "n_adds": int(len(adds)), "n_dels": int(len(dels))}

    for side, evs in (("add", adds), ("del", dels)):
        es, used = event_study(C, spy, evs, side, windows)
        out[f"event_{side}"] = es
        out[f"event_{side}_used"] = int(used)
        print(f"\n--- {side} events (used {used}) ---")
        for k, v in es.items():
            print(f"  {k:>9}  n={v['n']:4d}  mean={v['mean']:+.2%}  med={v['median']:+.2%}  t={v['t']:+.2f}  hit={v['hit']:.0%}")

    # tradeable books
    print("\n--- tradeable long-only books ---")
    books = {}
    for side in ("add", "del"):
        for hold in (20, 60, 120):
            for offset, tag in ((0, "eff"), (-5, "eff-5")):
                r = build_book(C, spy, adds if side == "add" else dels, side, hold, offset)
                if r is None:
                    continue
                eq, pr, W, n = r
                m = metrics(eq, f"{side}_{tag}_h{hold}")
                m["events"] = n
                m["avg_names"] = float(W.sum(axis=1).replace(0, np.nan).mean())
                books[m["label"]] = m
                print(f"  {m['label']:<18} sh={m.get('sharpe',0):+.2f} cagr={m.get('cagr',0):+.2%} "
                      f"dd={m.get('dd',0):+.1%} vol={m.get('vol',0):.1%} names={m['avg_names']:.1f}")

    # correlation of the best add book to V8
    best = None
    for k, m in books.items():
        if k.startswith("add") and "sharpe" in m:
            if best is None or m["sharpe"] > books[best]["sharpe"]:
                best = k
    if best:
        side, tag, hold = best.split("_")
        hold = int(hold[1:])
        offset = 0 if tag == "eff" else -5
        eq, pr, W, n = build_book(C, spy, adds, "add", hold, offset)
        member = V8.load_membership(C.index, C.columns)
        rf = V8.load_series(os.path.join(ROOT, "data", "tsmom", "SHY.csv"), C.index)
        rf = rf.pct_change().fillna(0.0)          # bill proxy as a RETURN, not a price
        veq, _ = V8.run(C, H, L, V, spy, rf, member)
        vr = veq.pct_change()
        j = pd.concat([pr.rename("idx"), vr.rename("v8")], axis=1).dropna()
        j = j.loc[V8.START:]
        out["best_book"] = best
        out["corr_vs_v8"] = float(j["idx"].corr(j["v8"]))
        out["beta_vs_v8"] = float(np.polyfit(j["v8"], j["idx"], 1)[0])
        print(f"\nbest add book {best}: corr vs V8 = {out['corr_vs_v8']:+.3f}  beta = {out['beta_vs_v8']:+.3f}")
        # blend
        for w in (0.2, 0.3, 0.4, 0.5):
            b = (1 - w) * j["v8"] + w * j["idx"]
            eqb = (1 + b).cumprod()
            m = metrics(eqb, f"blend_{w}")
            out[f"blend_{w}"] = m
            print(f"  blend V8 {1-w:.0%} / idx {w:.0%}  sh={m['sharpe']:+.2f} cagr={m['cagr']:+.2%} dd={m['dd']:+.1%}")

    out["books"] = books
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
