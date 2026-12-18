"""V9 -- earnings-surprise overlay on the V8 trend engine.

Signal (all from free SEC EDGAR company facts, no analyst consensus):
  u[q]    = EPS[q] - EPS[q-4]                      (seasonal random walk)
  SUE[q]  = u[q] / std(u[q-8:q])                   (prior 8, current excluded)
  react   = stock return from last close before the filing date to the first
            close on/after it, minus SPY over the same window
  bonus   = +1 if SUE>0 and react>0, -1 if SUE<0 and react<0, else 0

The bonus is added to the V8 composite score with weight W, and only for names
whose most recent filing is within FRESH sessions.

Writes results/v9_surprise.json
"""
import glob
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8

ROOT = V8.ROOT
EPSDIR = os.path.join(ROOT, "data", "sec", "eps")
OUT = os.path.join(ROOT, "results", "v9_surprise.json")
FRESH = 63          # sessions a filing stays "fresh"
WINSOR = 5.0


def load_eps():
    rows = []
    for f in glob.glob(os.path.join(EPSDIR, "*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        t = d["ticker"]
        for r in d["quarterly"]:
            rows.append((t, r["end"], r["filed"], r["val"]))
    df = pd.DataFrame(rows, columns=["ticker", "end", "filed", "eps"])
    df["end"] = pd.to_datetime(df["end"], errors="coerce")
    df["filed"] = pd.to_datetime(df["filed"], errors="coerce")
    return df.dropna().sort_values(["ticker", "end"])


def build_sue(df):
    """Per ticker: SUE and the raw surprise, indexed by period end."""
    out = []
    for t, g in df.groupby("ticker", sort=False):
        g = g.reset_index(drop=True)
        eps = g["eps"].to_numpy()
        n = len(eps)
        sue = np.full(n, np.nan)
        raw = np.full(n, np.nan)
        for k in range(4, n):
            u = eps[k] - eps[k - 4]
            # split / restatement guard: a >5x jump in the seasonal difference
            # is almost always a share-count change, not a surprise
            base = abs(eps[k - 4]) if eps[k - 4] != 0 else np.nan
            if np.isfinite(base) and base > 0 and abs(u) > 5.0 * base:
                continue
            raw[k] = u
            hist = raw[max(0, k - 8):k]
            hist = hist[np.isfinite(hist)]
            if len(hist) >= 4:
                sd = hist.std(ddof=1)
                if sd > 1e-9:
                    sue[k] = u / sd
        g = g.assign(sue=sue, raw=raw)
        out.append(g[["ticker", "end", "filed", "sue", "raw"]])
    r = pd.concat(out, ignore_index=True)
    r["sue"] = r["sue"].clip(-WINSOR, WINSOR)
    return r.dropna(subset=["sue"])


def build_bonus(sue, C, spy, dates):
    """Daily bonus matrix: +1/-1/0 per ticker, valid for FRESH sessions."""
    bonus = pd.DataFrame(0.0, index=dates, columns=C.columns)
    idx = dates.values
    spy_r = spy.pct_change()

    for t, g in sue.groupby("ticker", sort=False):
        if t not in C.columns:
            continue
        px = C[t]
        for _, r in g.iterrows():
            filed = r["filed"]
            # last close strictly before the filing, first close on/after it
            j0 = int(np.searchsorted(idx, np.datetime64(filed), side="left")) - 1
            j1 = int(np.searchsorted(idx, np.datetime64(filed), side="left"))
            if j0 < 1 or j1 >= len(idx):
                continue
            p0, p1 = px.iat[j0], px.iat[j1]
            if not (np.isfinite(p0) and np.isfinite(p1)) or p0 <= 0:
                continue
            s0, s1 = spy.iat[j0], spy.iat[j1]
            if not (np.isfinite(s0) and np.isfinite(s1)) or s0 <= 0:
                continue
            react = (p1 / p0 - 1.0) - (s1 / s0 - 1.0)
            s = r["sue"]
            b = 1.0 if (s > 0 and react > 0) else (-1.0 if (s < 0 and react < 0) else 0.0)
            if b == 0.0:
                continue
            lo = j1
            hi = min(j1 + FRESH, len(idx))
            bonus.iloc[lo:hi, bonus.columns.get_loc(t)] = b
    return bonus


def run_with_bonus(C, H, L, V, spy, rf, member, bonus, w_bonus=1.0, **kw):
    """V8 engine with the surprise bonus added to the composite score."""
    S = V8.build_signals(C, H, L, V)
    comp = S["comp"] + w_bonus * bonus
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]
    retf = ret.fillna(0.0)

    top_n = kw.get("top_n", 10)
    max_name = kw.get("max_name", 1.0 / top_n)
    use_regime = kw.get("use_regime", True)
    lag = kw.get("lag", 1)
    cost_bps = kw.get("cost_bps", V8.COST_BPS)
    target_vol = kw.get("target_vol", V8.TARGET_VOL)
    start = kw.get("start", V8.START)

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))

    pos, cash = {}, 1.0
    equity = np.ones(n)
    turnover_total, n_rebal = 0.0, 0
    gross_hist, held_hist = [], []

    for i in range(n):
        if i > 0 and cash > 0 and rf is not None:
            r = rf.iat[i]
            if np.isfinite(r):
                cash *= (1.0 + r)
        if i > 0:
            for t in list(pos):
                pos[t] *= (1.0 + retf.iat[i, C.columns.get_loc(t)])
        pv = cash + sum(pos.values())
        equity[i] = pv

        if i < max(V8.WARMUP, i0) or i % V8.REBAL != 0:
            continue
        j = i - lag
        if j < V8.WARMUP:
            continue

        gross = 1.0
        if use_regime and spy_sma is not None:
            s_now, s_ma = spy.iat[j], spy_sma.iat[j]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = 0.5

        row = comp.iloc[j]
        elig = row.notna() & (C.iloc[j] > sma200.iloc[j]) & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
        elig &= atrp.iloc[j].notna() & (atrp.iloc[j] > 0)
        if member is not None:
            elig &= member.iloc[j]

        cand = row[elig].sort_values(ascending=False)
        if len(cand) == 0:
            continue
        keep = [t for t in pos if t in cand.index[:V8.RANK_BUFFER]]
        new = [t for t in cand.index[:top_n] if t not in keep]
        picks = (keep + new)[:top_n]
        if not picks:
            continue

        w = pd.Series(1.0 / len(picks), index=picks)
        look = retf.iloc[max(0, j - 60):j][picks]
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, V8.MAX_LEV))
        gross = min(gross, V8.MAX_LEV)

        w = (w * gross).clip(upper=max_name)
        if w.sum() > 0:
            w = w / w.sum() * min(w.sum(), V8.MAX_LEV)

        target = {t: pv * float(w[t]) for t in w.index}
        traded = set(target) | set(pos)
        notional = sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in traded)
        cost = notional * cost_bps / 1e4
        turnover_total += notional / max(pv, 1e-9)
        n_rebal += 1
        gross_hist.append(float(w.sum()))
        held_hist.append(len(picks))
        pos = target
        cash = pv - sum(pos.values()) - cost

    eq = pd.Series(equity, index=dates)
    return eq, dict(turnover_per_rebal=turnover_total / max(n_rebal, 1),
                    avg_positions=float(np.mean(held_hist)) if held_hist else 0.0,
                    avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                    rebalances=n_rebal)


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
    shy = V8.load_series(os.path.join(V8.TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = V8.load_membership(C.index, C.columns)

    eps = load_eps()
    sue = build_sue(eps)
    print(f"eps rows={len(eps)}  sue rows={len(sue)}  tickers={sue['ticker'].nunique()}")

    bonus = build_bonus(sue, C, spy, C.index)
    nz = (bonus != 0).sum().sum()
    print(f"bonus cells nonzero={nz}  coverage={nz/(bonus.shape[0]*bonus.shape[1]):.3f}")

    out = {"eps_rows": int(len(eps)), "sue_rows": int(len(sue)),
           "sue_tickers": int(sue["ticker"].nunique()),
           "bonus_nonzero": int(nz), "runs": []}

    for universe, mem in (("fixed", None), ("screened", member)):
        for w in (0.0, 0.5, 1.0, 2.0):
            eq, info = run_with_bonus(C, H, L, V, spy, rf, mem, bonus,
                                      w_bonus=w, top_n=10, max_name=0.10)
            m = V8.metrics(eq, f"w{w}|{universe}")
            m.update(info)
            m["universe"] = universe
            m["w_bonus"] = w
            out["runs"].append(m)
            print(f"{universe:9s} w={w:4.1f}  cagr={m.get('cagr',0)*100:6.2f}% "
                  f"sh={m.get('sharpe',0):5.2f} dd={m.get('max_dd',0)*100:6.1f}%")

    if spy is not None:
        out["spy"] = V8.metrics(spy, "SPY")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
