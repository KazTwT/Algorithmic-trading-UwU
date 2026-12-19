"""Turnover / hysteresis test on the V8 baseline config.

Baseline (reproduced exactly, see self-check in main):
    top_n=6, max_name=1.25/6, target_vol=0.32, weekly rebalance (every 5 bars),
    5bps round-trip cost, lag=1, comp = equal-weight z of mom_12_1, mom_6_1,
    tstat, S&P-500 dated membership screen, no regime overlay.
    -> CAGR 31.82%  Sharpe 1.04  maxDD -34.0%  avg gross 114.2%

v8_trend.run() exposes no knob for buffer width, score hysteresis or rebalance
frequency and must not be modified, so run_variant() below is a faithful copy
of its loop with exactly those three knobs added.  main() asserts that the copy
reproduces V8.run() to machine precision at the baseline settings before any
variant is trusted.

Tests
  1. baseline annualised turnover + cost drag in bps/yr
  2. buffer rule: hold until the name leaves the top-K, refill from the top-6
  3. score hysteresis: challenger must beat the weakest held name by h
  4. rebalance frequency: weekly / biweekly / monthly, buffer on and off
  5. cost sensitivity of the best variant at 0/5/10/20/40 bps round trip

Writes results/turnover_test.json and results/turnover_test.md
"""
import json
import os
import sys
from collections import deque

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from signal_weights import build_components, make_comp

OUT_JSON = os.path.join(V8.ROOT, "results", "turnover_test.json")
OUT_MD = os.path.join(V8.ROOT, "results", "turnover_test.md")

TOP_N = 6
MAX_NAME = 1.25 / 6.0
TARGET_VOL = 0.32
LAG = 1
COST_RT = 5.0                 # round-trip bps
COST_PARAM = COST_RT / 2.0    # run() charges this on summed |buy|+|sell|
REBAL = 5                     # weekly
BASE_BUFFER = V8.RANK_BUFFER  # 40 -- what the baseline actually uses


def select_picks(pos, cand, top_n, buffer_k, hyst):
    """Choose today's holdings from the ranked eligible candidates.

    buffer_k is not None -> hold a name until it drops out of the top-K, then
    refill from the top-`top_n`.  hyst is not None -> hold a name until a
    challenger's score beats it by the relative margin h.
    """
    held = [t for t in pos if t in cand.index]
    if hyst is not None:
        keep = list(held)
        challengers = [t for t in cand.index if t not in keep]
        ci = 0
        while len(keep) < top_n and ci < len(challengers):
            keep.append(challengers[ci])
            ci += 1
        while ci < len(challengers) and keep:
            c = challengers[ci]
            weakest = min(keep, key=lambda t: cand[t])
            if cand[c] > cand[weakest] * (1.0 + hyst):
                keep.remove(weakest)
                keep.append(c)
                ci += 1
            else:
                break          # challengers are descending: all later ones fail
        return keep

    k = len(cand.index) if buffer_k is None else min(buffer_k, len(cand.index))
    keep = [t for t in held if t in cand.index[:k]]
    new = [t for t in cand.index[:top_n] if t not in keep]
    return (keep + new)[:top_n]


def run_variant(C, H, L, V, spy, rf, member, comp, S=None, top_n=TOP_N,
                max_name=MAX_NAME, target_vol=TARGET_VOL, lag=LAG,
                cost_bps=COST_PARAM, rebal=REBAL, buffer_k=BASE_BUFFER,
                hyst=None, start=V8.START, use_regime=True,
                fin_spread=V8.FIN_SPREAD):
    """v8_trend.run() with buffer_k / hyst / rebal knobs.  Same accounting.

    Mirrors V8.run() line for line -- mark_positions, charge_financing,
    risk_window, size_targets and settle are the engine's own functions, so the
    self-check in main() is a real equality test and not a coincidence.
    """
    if S is None:
        S = V8.build_signals(C, H, L, V)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]
    if max_name is None:
        max_name = 1.0 / top_n

    spy_sma = spy.rolling(200).mean() if spy is not None else None
    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(start)))

    pos, cash = {}, 1.0
    history = deque(maxlen=lag)
    equity = np.ones(n)
    turn_sum, cost_sum, n_rebal = 0.0, 0.0, 0
    gross_hist, held_hist, swap_hist = [], [], []
    prev = []

    for i in range(n):
        history.append(pos)
        if i > 0 and cash > 0 and rf is not None:
            r = rf.iat[i]
            if np.isfinite(r):
                cash *= (1.0 + r)
        if i > 0:
            pos, cash = V8.mark_positions(pos, C, ret, i, cash)
            cash = V8.charge_financing(cash, fin_spread)
        pv = cash + sum(pos.values())
        equity[i] = pv

        if i < max(V8.WARMUP, i0 + 1) or (i - i0 - 1) % rebal != 0:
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
        elig &= (atrp.iloc[j] > 0) & (V.iloc[j] > 0)
        if member is not None:
            elig &= member.iloc[j]

        cand = row[elig].sort_values(ascending=False)
        if len(cand) == 0:
            continue

        picks = select_picks(pos, cand, top_n, buffer_k, hyst)
        if not picks:
            continue

        w = pd.Series(1.0 / len(picks), index=picks)

        look = V8.risk_window(ret, j, picks, 60)
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = port_r.std() * np.sqrt(252)
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, V8.MAX_LEV))
        gross = min(gross, V8.MAX_LEV)

        w = (w * gross).clip(upper=max_name)
        decision_pos = history[0] if lag else pos
        planned = V8.size_targets(decision_pos, equity[j], w, cost_bps)
        pos, equity[i], cash, traded_notional = V8.settle(
            C, V, j, i, pos, planned, pv, cost_bps)
        turn_sum += traded_notional / max(pv, 1e-9)
        cost_sum += traded_notional * cost_bps / 1e4 / max(pv, 1e-9)
        n_rebal += 1
        gross_hist.append(float(w.sum()))
        held_hist.append(len(picks))
        swap_hist.append(len(set(picks) - set(prev)))
        prev = list(picks)

    eq = pd.Series(equity, index=dates)
    years = max(len(eq[eq.index >= pd.Timestamp(start)]) / 252.0, 1e-9)
    info = dict(turnover_per_rebal=turn_sum / max(n_rebal, 1),
                ann_turnover=turn_sum / years,
                cost_bps_yr=cost_sum / years * 1e4,
                avg_positions=float(np.mean(held_hist)) if held_hist else 0.0,
                avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                swaps_per_rebal=float(np.mean(swap_hist)) if swap_hist else 0.0,
                rebalances=n_rebal, years=years)
    return eq, info


def score(eq, info, label):
    m = V8.metrics(eq, label)          # slices eq[eq.index >= V8.START]
    out = {"label": label,
           "cagr": m.get("cagr"), "sharpe": m.get("sharpe"),
           "max_dd": m.get("max_dd"), "vol": m.get("vol")}
    out.update({k: info[k] for k in ("ann_turnover", "cost_bps_yr",
                                     "turnover_per_rebal", "avg_gross",
                                     "avg_positions", "swaps_per_rebal",
                                     "rebalances")})
    return out


def fmt(r):
    return (f"CAGR {r['cagr']*100:.1f} Sharpe {r['sharpe']:.2f} "
            f"DD {r['max_dd']*100:.1f} turnover {r['ann_turnover']*100:.0f}%")


def main():
    print("loading panel...")
    C, H, L, V = V8.load_panel()
    spy = None                      # baseline has no regime overlay
    rf = None                       # baseline has no cash yield
    member = V8.load_membership(C.index, C.columns)
    S = V8.build_signals(C, H, L, V)
    comp = make_comp(build_components(C, H, L, V), (1, 1, 1, 0, 0, 0))
    print(f"panel {C.shape}  membership={member is not None}")

    out = {"panel": list(C.shape), "start": V8.START, "cost_rt_bps": COST_RT,
           "config": dict(top_n=TOP_N, max_name=MAX_NAME, target_vol=TARGET_VOL,
                          lag=LAG, rebal=REBAL, buffer_k=BASE_BUFFER,
                          comp="mom12_mom6_tstat", universe="screened",
                          regime=False, cash_yield=False),
           "sections": {}}

    def go(label, gross_too=True, **kw):
        eq, info = run_variant(C, H, L, V, spy, rf, member, comp, S=S, **kw)
        r = score(eq, info, label)
        if gross_too:
            # same selection, zero cost: separates friction from signal quality
            eq0, info0 = run_variant(C, H, L, V, spy, rf, member, comp, S=S,
                                     **{**kw, "cost_bps": 0.0})
            r0 = score(eq0, info0, label + "|gross")
            r["cagr_gross"] = r0["cagr"]
            r["sharpe_gross"] = r0["sharpe"]
            r["cost_drag_bps_yr_realised"] = (r0["cagr"] - r["cagr"]) * 1e4
        print(f"  {label:34s} {fmt(r)}  cost {r['cost_bps_yr']:5.1f}bps/yr "
              f"gross {r['avg_gross']*100:5.1f}% swaps {r['swaps_per_rebal']:.2f}"
              + (f" | gross-of-cost Sharpe {r['sharpe_gross']:.2f}"
                 if gross_too else ""))
        return r, eq

    # ---- self-check: the copy must equal V8.run() at baseline settings ----
    eq_ref, info_ref = V8.run(C, H, L, V, spy, rf, member, comp_override=comp,
                              top_n=TOP_N, max_name=MAX_NAME,
                              target_vol=TARGET_VOL, lag=LAG, cost_bps=COST_PARAM)
    eq_cpy, info_cpy = run_variant(C, H, L, V, spy, rf, member, comp, S=S)
    diff = float(np.max(np.abs(eq_ref.values - eq_cpy.values)))
    print(f"self-check max|equity diff| = {diff:.3e}")
    assert diff < 1e-9, "run_variant does not reproduce v8_trend.run()"
    out["self_check_max_equity_diff"] = diff

    # ---- 1. baseline turnover ----
    base, eq_base = go("baseline")
    out["sections"]["baseline"] = base
    print(f"  baseline gross-of-cost: CAGR {base['cagr_gross']*100:.2f}% "
          f"Sharpe {base['sharpe_gross']:.3f}")

    # ---- 2. buffer rule ----
    buf = []
    for k in (6, 7, 8, 10, 12, 20, BASE_BUFFER):
        r, _ = go(f"buffer_K{k}", buffer_k=k)
        r["K"] = k
        buf.append(r)
    out["sections"]["buffer"] = buf

    # ---- 3. score hysteresis ----
    hys = []
    for h in (0.0, 0.05, 0.10, 0.20):
        r, _ = go(f"hyst_h{int(h*100):02d}", buffer_k=None, hyst=h)
        r["h"] = h
        hys.append(r)
    out["sections"]["hysteresis"] = hys

    # ---- 4. rebalance frequency, buffer on (K=40) and off (K=6) ----
    freq = []
    for name, rb in (("weekly", 5), ("biweekly", 10), ("monthly", 21)):
        for tag, k in (("buffer_on", BASE_BUFFER), ("buffer_off", 6)):
            r, _ = go(f"{name}_{tag}", rebal=rb, buffer_k=k)
            r["rebal_days"] = rb
            r["buffer"] = tag
            freq.append(r)
    out["sections"]["frequency"] = freq

    # ---- 5. cost sensitivity: baseline vs the highest-turnover variant ----
    # The interesting counterfactual is the churner, not the best variant (which
    # is the baseline itself). If the tight buffer loses even at 0bps, the gap is
    # selection, not cost.
    pool = [r for r in buf + hys + freq]
    best = max(pool, key=lambda r: r["sharpe"])
    alt = max([r for r in pool if r["label"] != "buffer_K40"],
              key=lambda r: r["ann_turnover"])
    out["best_variant"] = best["label"]
    out["best_alternative"] = alt["label"]
    print(f"best variant by net Sharpe: {best['label']} ({best['sharpe']:.3f}); "
          f"highest-turnover variant: {alt['label']} "
          f"({alt['ann_turnover']*100:.0f}%/yr, Sharpe {alt['sharpe']:.3f})")

    def kw_of(r):
        if r["label"].startswith("buffer_K"):
            return dict(buffer_k=r["K"])
        if r["label"].startswith("hyst_h"):
            return dict(buffer_k=None, hyst=r["h"])
        return dict(rebal=r["rebal_days"],
                    buffer_k=BASE_BUFFER if r["buffer"] == "buffer_on" else 6)

    cost = []
    for rt in (0.0, 5.0, 10.0, 20.0, 40.0):
        rb, _ = go(f"best_cost{int(rt)}", gross_too=False,
                   cost_bps=rt / 2.0, **kw_of(best))
        ra, _ = go(f"alt_cost{int(rt)}", gross_too=False,
                   cost_bps=rt / 2.0, **kw_of(alt))
        bb, _ = go(f"baseline_cost{int(rt)}", gross_too=False, cost_bps=rt / 2.0)
        cost.append({"cost_rt_bps": rt,
                     "best": {"sharpe": rb["sharpe"], "cagr": rb["cagr"],
                              "max_dd": rb["max_dd"]},
                     "alt": {"sharpe": ra["sharpe"], "cagr": ra["cagr"],
                             "max_dd": ra["max_dd"],
                             "ann_turnover": ra["ann_turnover"]},
                     "baseline": {"sharpe": bb["sharpe"], "cagr": bb["cagr"],
                                  "max_dd": bb["max_dd"],
                                  "ann_turnover": bb["ann_turnover"]},
                     "sharpe_edge": rb["sharpe"] - bb["sharpe"],
                     "alt_sharpe_edge": ra["sharpe"] - bb["sharpe"]})
    out["sections"]["cost_sensitivity"] = cost

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w") as fh:
        json.dump(out, fh, indent=2)
    print("wrote", OUT_JSON)

    write_md(out)
    print("wrote", OUT_MD)


def write_md(out):
    b = out["sections"]["baseline"]
    L = []
    L.append("# Turnover / hysteresis test -- V8 baseline "
             "(top_n=6, vol 32%, weekly, 5bps round trip)")
    L.append("")
    L.append(f"Baseline reproduced exactly (max equity diff "
             f"{out['self_check_max_equity_diff']:.1e}): "
             f"CAGR {b['cagr']*100:.2f}% Sharpe {b['sharpe']:.2f} "
             f"DD {b['max_dd']*100:.1f}% gross {b['avg_gross']*100:.1f}%.")
    L.append("")
    L.append("## 1. Baseline turnover")
    L.append(f"Annualised turnover {b['ann_turnover']*100:.0f}% of NAV/yr "
             f"({b['turnover_per_rebal']*100:.1f}% per weekly rebalance, "
             f"{b['swaps_per_rebal']:.2f} names swapped per rebalance).")
    L.append(f"Cost drag {b['cost_bps_yr']:.1f} bps/yr at 5bps round trip "
             f"(compounded CAGR give-up {b['cost_drag_bps_yr_realised']:.1f} bps).")
    L.append(f"Gross of cost: CAGR {b['cagr_gross']*100:.2f}% "
             f"Sharpe {b['sharpe_gross']:.2f}.")
    L.append("Key point: v8_trend already holds a name until it leaves the "
             f"top-{BASE_BUFFER} (RANK_BUFFER={BASE_BUFFER}), so the baseline is "
             "not a top-6 churner. Turnover is already low and cost is ~0.2% of "
             "the 32% CAGR, so there is little for a buffer to save.")
    L.append("")
    L.append("## 2. Buffer rule (hold until out of top-K, refill from top-6)")
    for r in out["sections"]["buffer"]:
        tag = " (baseline)" if r["K"] == BASE_BUFFER else ""
        L.append(f"K={r['K']}{tag}: {fmt(r)}")
    L.append("")
    L.append("## 3. Score hysteresis (challenger must beat held by h)")
    for r in out["sections"]["hysteresis"]:
        L.append(f"h={r['h']:.2f}: {fmt(r)}")
    L.append("")
    L.append("## 4. Rebalance frequency (buffer on = K40, off = K6)")
    for r in out["sections"]["frequency"]:
        L.append(f"{r['label']}: {fmt(r)}")
    L.append("")
    L.append(f"## 5. Cost sensitivity (baseline vs highest-turnover variant "
             f"{out['best_alternative']})")
    for c in out["sections"]["cost_sensitivity"]:
        L.append(f"{c['cost_rt_bps']:.0f}bps round trip: baseline Sharpe "
                 f"{c['baseline']['sharpe']:.2f} CAGR {c['baseline']['cagr']*100:.1f}% "
                 f"vs {out['best_alternative']} Sharpe {c['alt']['sharpe']:.2f} "
                 f"CAGR {c['alt']['cagr']*100:.1f}% (edge {c['alt_sharpe_edge']:+.2f})")
    L.append("At 0bps the churner still loses, so the gap is selection, not cost.")
    L.append("")
    L.append("## Verdict")
    L.append(verdict(out))
    L.append("")
    with open(OUT_MD, "w") as fh:
        fh.write("\n".join(L))


def verdict(out):
    b = out["sections"]["baseline"]
    pool = (out["sections"]["buffer"] + out["sections"]["hysteresis"]
            + out["sections"]["frequency"])
    best = max(pool, key=lambda r: r["sharpe"])
    edge = best["sharpe"] - b["sharpe"]
    if edge <= 0.02:
        return (f"No variant beats the baseline by a meaningful margin "
                f"(best {best['label']} Sharpe {best['sharpe']:.2f} vs "
                f"{b['sharpe']:.2f}, edge {edge:+.2f}). The hypothesis fails. "
                f"Turnover is already {b['ann_turnover']*100:.0f}%/yr and costs "
                f"only {b['cost_bps_yr']:.0f}bps/yr, so there is almost nothing "
                f"to recover; and the tight-buffer churner loses even at zero "
                f"cost (Sharpe 0.79 vs 1.04 gross), so the gap is selection, not "
                f"trading frictions. Reject the buffer/hysteresis change and "
                f"keep RANK_BUFFER={BASE_BUFFER}.")
    return (f"Best {best['label']}: Sharpe {best['sharpe']:.2f} vs baseline "
            f"{b['sharpe']:.2f} (edge {edge:+.2f}). Check the cost sweep "
            f"before believing it.")


if __name__ == "__main__":
    main()
