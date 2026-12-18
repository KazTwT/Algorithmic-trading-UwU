"""Does the beta-capped book actually scale, or is it just lower volume?

ChatGPT's proposed test: beta cap 1.0 / 1.2 at target_vol 0.32 / 0.38 / 0.44 / 0.50.
If Sharpe holds ~0.99 while realized vol scales up, the beta-capped book at higher
vol beats the baseline on both CAGR and DD. If vol does NOT scale, the beta cap is
just a second, redundant vol constraint and the whole idea is dead.

Also reports P(surviving all 8 tuition withdrawals) per config, since that is the
actual objective.

Writes results/beta_cap_test.json
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import signal_weights as SW

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "beta_cap_test.json")

TOP_N = 6
MAX_NAME = 1.25 / TOP_N
COST_BPS = 2.5
START = V8.START


def run_beta(C, H, L, V, spy, rf, member, top_n=TOP_N, max_name=MAX_NAME,
             equal_w=True, use_regime=True, lag=1, cost_bps=COST_BPS,
             target_vol=0.32, start=START, comp_override=None, beta_cap=None):
    """V8.run with an optional portfolio-beta cap applied to gross exposure."""
    S = V8.build_signals(C, H, L, V)
    comp = comp_override if comp_override is not None else S["comp"]
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]
    retf = ret.fillna(0.0)
    if max_name is None:
        max_name = 1.0 / top_n

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    if beta_cap is not None:
        sr = spy.pct_change()
        beta = ret.rolling(252).cov(sr).div(sr.rolling(252).var(), axis=0)

    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))

    pos, cash = {}, 1.0
    equity = np.ones(n)
    turnover_total, n_rebal = 0.0, 0
    gross_hist, beta_hist, pinned = [], [], 0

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

        if equal_w:
            w = pd.Series(1.0 / len(picks), index=picks)
        else:
            inv = 1.0 / atrp.iloc[j][picks]
            w = inv / inv.sum()

        look = retf.iloc[max(0, j - 60):j][picks]
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, V8.MAX_LEV))
        gross = min(gross, V8.MAX_LEV)

        # --- beta cap: scale gross so book beta <= cap ---
        book_beta = np.nan
        if beta_cap is not None:
            b = beta.iloc[j][picks]
            if b.notna().all():
                book_beta = float((w * b).sum())
                if book_beta > 1e-6:
                    gross *= min(1.0, beta_cap / book_beta)
        beta_hist.append(book_beta)

        w = (w * gross).clip(upper=max_name)
        if w.sum() > 0:
            w = w / w.sum() * min(w.sum(), V8.MAX_LEV)

        target = {t: pv * float(w[t]) for t in w.index}
        traded = set(target) | set(pos)
        traded_notional = sum(abs(target.get(t, 0.0) - pos.get(t, 0.0)) for t in traded)
        cost = traded_notional * cost_bps / 1e4
        turnover_total += traded_notional / max(pv, 1e-9)
        n_rebal += 1
        gross_hist.append(float(w.sum()))
        if w.sum() >= V8.MAX_LEV - 1e-6:
            pinned += 1

        pos = target
        cash = pv - sum(pos.values()) - cost

    eq = pd.Series(equity, index=dates)
    return eq, dict(turnover_per_rebal=turnover_total / max(n_rebal, 1),
                    avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                    avg_beta=float(np.nanmean(beta_hist)) if beta_hist else float("nan"),
                    pct_pinned=100.0 * pinned / max(n_rebal, 1),
                    rebalances=n_rebal)


def survival(eq, n_paths=3000, block=20, seed=7):
    """P(funding all 8 x $50k tuition payments) from $100k, starting Sept 2030."""
    r = eq[eq.index >= pd.Timestamp(START)].pct_change().dropna().values
    rng = np.random.default_rng(seed)
    n = len(r)
    nb = int(np.ceil(252 * 7.75 / block)) + 5      # grow to Sept 2030, then 4 yrs of payments
    pay_days = [int(252 * (3.75 + 0.5 * k)) for k in range(8)]
    ok = 0
    finals = []
    for _ in range(n_paths):
        idx = rng.integers(0, n - block, size=nb + 40)
        path = np.concatenate([r[i:i + block] for i in idx])
        cap = 100_000.0
        paid = 0
        for d in pay_days:
            if d >= len(path):
                break
            seg = path[(pay_days[paid - 1] if paid else 0):d] if paid else path[:d]
            cap *= float(np.prod(1.0 + seg))
            if cap >= 50_000.0:
                cap -= 50_000.0
                paid += 1
            else:
                break
        if paid == 8:
            ok += 1
        finals.append(cap)
    return dict(p_survive=ok / n_paths, median_final=float(np.median(finals)))


def main():
    print("loading panel...")
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
    shy = V8.load_series(os.path.join(V8.TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = V8.load_membership(C.index, C.columns)
    print(f"panel {C.shape} member={member is not None}")

    z = SW.build_components(C, H, L, V)
    comp = SW.make_comp(z, (1, 1, 1, 0, 0, 0))
    comp6 = SW.make_comp(z, (1, 1, 1, 1, 1, 1))

    # --- calibrate: which settings reproduce the reported 31.82% / 1.04 / -34.0%? ---
    print("\ncalibration at vol32 (looking for cagr~31.8, sharpe~1.04, dd~-34.0):")
    calib = []
    for cname, cc in (("mom12_mom6_tstat", comp), ("equal6", comp6)):
        for reg in (True, False):
            for mem in (member, None):
                for cb in (2.5, 5.0):
                    e, _ = run_beta(C, H, L, V, spy, rf, mem, target_vol=0.32,
                                    comp_override=cc, use_regime=reg, cost_bps=cb)
                    m = V8.metrics(e, "calib")
                    calib.append(dict(comp=cname, regime=reg,
                                      member=mem is not None, cost_bps=cb, **m))
                    print(f"  {cname:16s} reg={str(reg):5s} mem={str(mem is not None):5s} "
                          f"cb={cb:4.1f} cagr={m['cagr']*100:6.2f}% sh={m['sharpe']:5.3f} "
                          f"dd={m['max_dd']*100:6.1f}%")

    out = {"panel": list(C.shape), "top_n": TOP_N, "cost_bps": COST_BPS,
           "calibration": calib, "runs": []}
    print(f"\n{'beta':>6} {'vol_t':>6} {'cagr':>7} {'sharpe':>7} {'vol':>6} "
          f"{'dd':>7} {'gross':>6} {'beta':>5} {'pin%':>5} {'P(surv)':>8}")
    for bc in (None, 1.0, 1.2):
        for tv in (0.32, 0.38, 0.44, 0.50):
            eq, info = run_beta(C, H, L, V, spy, rf, member,
                                target_vol=tv, comp_override=comp, beta_cap=bc)
            m = V8.metrics(eq, f"beta{bc}_vol{tv}")
            sv = survival(eq)
            row = dict(beta_cap=bc, target_vol=tv, **m, **info, **sv)
            out["runs"].append(row)
            print(f"{str(bc):>6} {tv:6.2f} {m['cagr']*100:6.2f}% {m['sharpe']:7.3f} "
                  f"{m['vol']*100:5.1f}% {m['max_dd']*100:6.1f}% {info['avg_gross']*100:5.1f}% "
                  f"{info['avg_beta']:5.2f} {info['pct_pinned']:5.1f} {sv['p_survive']*100:7.1f}%")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
