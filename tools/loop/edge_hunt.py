"""
Edge hunt round 2.

Three questions, one harness:

  A. FINANCING AUDIT. v8_trend charges only trading cost (cost_bps on traded
     notional). Leverage above 1.0 is free. Charge a real margin spread on
     (gross-1)+ daily and see what the headline actually is.

  B. MOMENTUM-CRASH BRAKE (Daniel & Moskowitz 2016). Momentum crashes happen in
     "panic" states: bear market AND high volatility. Scale exposure down only
     when both hold. This is the canonical fix for the -34% drawdown and it is
     NOT in the dead-ends list.

  C. DISPERSION TIMING. Cross-sectional dispersion of the signal is the
     opportunity set. Scale exposure up when dispersion is unusually wide,
     down when it is narrow.

Historical sweep. Checks its regime-off curve against v8_trend.run.
Use ens_final.py --single for the delivered V8 research configuration.
"""
import os
import json
import numpy as np
import pandas as pd

import v8_trend as V8
from signal_weights import make_comp

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "..", "results", "edge_hunt.json")

BEST = (1, 1, 1, 0, 0, 0)
TOP_N = 6
MAX_NAME = V8.MAX_LEV / TOP_N
VOL_T = 0.32


def engine(C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret,
           top_n=TOP_N, max_name=MAX_NAME, target_vol=VOL_T,
           fin_spread=0.0, expo=None, rf_const=0.0,
           vol_look=60, rebal=None, regime_gross=0.5, sma_len=200,
           regime_series=None, force_rebal=None, weight_fn=None, plans=None,
           expo2=None, cashflow=None, rf_positive_only=False, vol_fn=None):
    """Research harness. Gross and name limits constrain plans, fills can gap.

    ``vol_fn(port_r, j) -> float`` replaces the 60-day realised-std vol estimate
    (annualised) used by the vol target.  Default None keeps the original
    ``port_r.std() * sqrt(252)`` exactly.

    ``rf_positive_only`` applies the ``rf`` rate to idle (positive) cash only,
    leaving borrowed cash on the flat ``fin_spread`` charge.  That is the
    idle-cash sweep: the book's cash earns the bill rate, the margin loan is
    still priced by ``fin_spread``.  Default False keeps the original
    behaviour (rf on the whole cash balance, positive or negative).
    """
    rebal = V8.REBAL if rebal is None else rebal
    spy_sma = spy.rolling(sma_len).mean() if spy is not None else None
    dates = C.index
    n = len(dates)
    i0 = int(np.searchsorted(dates.values, np.datetime64(V8.START)))

    pos, cash = {}, 1.0
    equity = np.ones(n)
    gross_hist, lev_hist, fill_lev, fill_name = [], [], [], []
    turnover = 0.0

    for i in range(n):
        decision_pos = pos
        if i > 0:
            if rf is not None:
                r = rf.iat[i]
                if np.isfinite(r) and (not rf_positive_only or cash > 0):
                    cash *= (1.0 + r)
            elif rf_const:
                cash *= (1.0 + rf_const / 252.0)
        if i > 0:
            pos, cash = V8.mark_positions(pos, C, ret, i, cash)
        pv = cash + sum(pos.values())
        if fin_spread > 0 and i > 0:
            lev = sum(pos.values()) / max(pv, 1e-9) - 1.0
            if lev > 0:
                fee = pv * lev * fin_spread / 252.0
                cash -= fee
                pv -= fee
        equity[i] = pv

        # cashflow(j, pv) is the cash-flow hook: it lets a real instrument (a
        # put premium, a hedge mark) move money in and out of the book instead
        # of being approximated as a return-series overlay.
        if cashflow is not None and i > 1:
            cf = float(cashflow(i - 1, pv))
            if np.isfinite(cf) and cf != 0.0:
                cash += cf
                pv += cf
                equity[i] = pv

        lev_hist.append(sum(pos.values()) / max(pv, 1e-9))

        if i < max(V8.WARMUP, i0 + 1):
            continue
        j = i - 1
        if (i - i0 - 1) % rebal != 0 and not (force_rebal is not None and bool(force_rebal.iat[j])):
            continue
        if j < V8.WARMUP:
            continue

        gross = 1.0
        if regime_series is not None:
            g = regime_series.iat[j]
            gross = float(g) if np.isfinite(g) else regime_gross
        elif spy is not None:
            s_now, s_ma = spy.iat[j], spy_sma.iat[j]
            if not (np.isfinite(s_now) and np.isfinite(s_ma)) or s_now < s_ma:
                gross = regime_gross

        picks = V8.select_names(C, V, member, comp, sma200, dvol, atrp, pos, j, top_n)

        if weight_fn is None or not picks:
            w = pd.Series(1.0 / max(1, len(picks)), index=picks)
        else:
            w = weight_fn(picks, j, atrp, C, V)
            w = w / w.sum()
        look = V8.risk_window(ret, j, picks, vol_look)
        if len(look) > 20:
            port_r = (look * w).sum(axis=1)
            rv = (port_r.std() * np.sqrt(252) if vol_fn is None
                  else float(vol_fn(port_r, j)))
            if np.isfinite(rv) and rv > 1e-6:
                gross *= float(np.clip(target_vol / rv, 0.2, V8.MAX_LEV))
        gross = min(gross, V8.MAX_LEV)

        if expo is not None:
            gross = min(gross * float(expo(j)), V8.MAX_LEV)

        # expo2(j, equity[j]) is the path-aware hook: it sees the realised
        # equity at the decision close, so a drawdown brake can be implemented
        # exactly instead of being approximated on a return series.
        if expo2 is not None:
            gross = min(gross * float(expo2(j, equity[j])), V8.MAX_LEV)

        w = (w * gross).clip(upper=max_name)
        if plans is not None:
            plans[dates[j]] = w.copy()
        planned = V8.size_targets(decision_pos, equity[j], w, V8.COST_BPS)
        pos, equity[i], cash, traded = V8.settle(C, V, j, i, pos, planned, pv, V8.COST_BPS)
        turnover += traded / pv
        gross_hist.append(float(w.sum()))
        lev_hist[-1] = sum(pos.values()) / equity[i]
        fill_lev.append(lev_hist[-1])
        fill_name.append(max(pos.values(), default=0.0) / equity[i])

    eq = pd.Series(equity, index=dates)
    daily = np.asarray(lev_hist[i0:])
    return eq, dict(avg_gross=float(np.mean(gross_hist)) if gross_hist else 0.0,
                    rebalances=len(gross_hist),
                    turnover_per_rebal=turnover / max(1, len(gross_hist)),
                    avg_lev=float(daily.mean()) if daily.size else 0.0,
                    peak_lev=float(daily.max(initial=0)),
                    over_cap_days=int((daily > V8.MAX_LEV + 1e-12).sum()),
                    over_cap_fills=int((np.asarray(fill_lev) > V8.MAX_LEV + 1e-12).sum()),
                    over_name_fills=int((np.asarray(fill_name) > max_name + 1e-12).sum()),
                    peak_fill_name=float(max(fill_name, default=0.0)),
                    lev=lev_hist)


def main():
    C, H, L, V = V8.load_panel()
    # data\refs\spy.csv and data\refs\rf.csv do not exist. The only SPY series on
    # disk is data\tsmom\SPY.csv (total return, 2004-2025). data\stage_a\RF.csv is
    # NOT a cash rate -- it is a 36%-vol equity series (20.9%/yr) -- so it cannot
    # be used as rf. Cash therefore earns 0% in the base case; rf_const=0.02 is a
    # sensitivity, not the headline.
    spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index, strict=True)
    rf = None
    member = V8.load_membership(C.index, C.columns)

    S = V8.build_signals(C, H, L, V, member)
    comp = make_comp(S["components"], BEST)
    sma200, dvol, atrp, ret = S["sma200"], S["dollar_vol"], S["atr_pct"], S["ret"]

    # ---- precompute timing state (all trailing, no look-ahead) ----
    spy_ret = spy.pct_change()
    spy_24m = spy / spy.shift(504) - 1.0
    spy_vol = spy_ret.rolling(126).std() * np.sqrt(252)
    vol_thr = spy_vol.expanding(min_periods=252).quantile(0.80)

    disp = comp.std(axis=1)
    disp_z = (disp - disp.rolling(252).mean()) / disp.rolling(252).std()

    def val(s, j):
        v = s.iat[j]
        return float(v) if np.isfinite(v) else np.nan

    def make_dm(mult, need_bear=True, need_vol=True):
        def f(j):
            bear = val(spy_24m, j)
            hv = val(spy_vol, j)
            th = val(vol_thr, j)
            if not np.isfinite(bear) or not np.isfinite(hv) or not np.isfinite(th):
                return 1.0
            if need_bear and bear >= 0:
                return 1.0
            if need_vol and hv <= th:
                return 1.0
            return mult
        return f

    def make_disp(slope, lo, hi):
        def f(j):
            z = val(disp_z, j)
            if not np.isfinite(z):
                return 1.0
            return float(np.clip(1.0 + slope * z, lo, hi))
        return f

    out = {"baseline": None, "baseline_noregime": None, "regime_rf": [],
           "financing": [], "crash_brake": [], "dispersion": [], "combo": [],
           "state": {}}

    def go(label, spy_=spy, **kw):
        eq, info = engine(C, H, L, V, spy_, rf, member, comp, sma200, dvol, atrp, ret, **kw)
        if label == "baseline_noregime":
            reference, _ = V8.run(C, H, L, V, None, rf, member, top_n=TOP_N,
                                  max_name=MAX_NAME, target_vol=VOL_T, comp_override=comp,
                                  fin_spread=0.0)
            np.testing.assert_allclose(eq, reference, atol=1e-12, rtol=1e-12)
        m = V8.metrics(eq, label)
        lev = np.asarray(info["lev"], dtype=float)[eq.index >= pd.Timestamp(V8.START)]
        return dict(label=label, cagr=m["cagr"], sharpe=m["sharpe"], max_dd=m["max_dd"],
                    vol=m["vol"], avg_gross=info["avg_gross"], avg_lev=info["avg_lev"],
                    pct_lev_gt1=float(np.mean(lev > 1.0)))

    def show(r, base=None):
        d = "" if base is None else "  d_sh %+.3f" % (r["sharpe"] - base["sharpe"])
        print("%-22s cagr %6.2f%%  sh %.3f  dd %6.1f%%  vol %5.1f%%  gross %5.1f%%%s" % (
            r["label"], r["cagr"] * 100, r["sharpe"], r["max_dd"] * 100,
            r["vol"] * 100, r["avg_gross"] * 100, d))

    # The archived headline predates the data and accounting corrections.
    b0 = go("baseline_noregime", spy_=None)
    out["baseline_noregime"] = b0
    show(b0)
    print("SELF-CHECK PASS")

    # ---- the honest baseline: SPY regime filter actually wired ----
    print("\n-- 0. regime filter wired (SPY = data\\tsmom\\SPY.csv) --")
    b = go("baseline_regime")
    out["baseline"] = b
    show(b, b0)
    r = go("regime_rf2pct", rf_const=0.02)
    out["regime_rf"] = [r]
    show(r, b0)

    out["state"] = {
        "avg_lev": b0["avg_lev"],
        "pct_days_lev_gt_1": b0["pct_lev_gt1"],
        "spy_24m_neg_frac": float(np.nanmean((spy_24m < 0).values)),
        "disp_z_mean": float(np.nanmean(disp_z.values)),
        "spy_loaded": bool(spy is not None),
        "spy_first": str(spy.first_valid_index().date()) if spy is not None else None,
    }

    # ---- A. financing audit ----
    print("\n-- A. financing cost on leverage above 1.0 --")
    for sp in (0.015, 0.030):
        r = go("fin_%.1f%%" % (sp * 100), fin_spread=sp)
        out["financing"].append(r)
        show(r, b)

    # ---- B. crash brake ----
    print("\n-- B. Daniel-Moskowitz crash brake --")
    for mult in (0.0, 0.25, 0.50):
        r = go("dm_bear+vol_%.2f" % mult, expo=make_dm(mult))
        out["crash_brake"].append(r)
        show(r, b)
    r = go("dm_bear_only_0.50", expo=make_dm(0.50, need_vol=False))
    out["crash_brake"].append(r)
    show(r, b)
    r = go("dm_vol_only_0.50", expo=make_dm(0.50, need_bear=False))
    out["crash_brake"].append(r)
    show(r, b)

    # ---- C. dispersion timing ----
    print("\n-- C. dispersion timing --")
    for slope, lo, hi in ((0.25, 0.60, 1.25), (0.50, 0.50, 1.25), (0.50, 0.75, 1.25)):
        r = go("disp_s%.2f_%.2f-%.2f" % (slope, lo, hi), expo=make_disp(slope, lo, hi))
        out["dispersion"].append(r)
        show(r, b)

    # ---- D. best brake + best dispersion ----
    print("\n-- D. combo --")
    best_dm = max(out["crash_brake"], key=lambda r: r["sharpe"])
    best_dp = max(out["dispersion"], key=lambda r: r["sharpe"])
    print("best brake=%s  best disp=%s" % (best_dm["label"], best_dp["label"]))

    dm_map = {"dm_bear+vol_0.00": make_dm(0.0), "dm_bear+vol_0.25": make_dm(0.25),
              "dm_bear+vol_0.50": make_dm(0.50),
              "dm_bear_only_0.50": make_dm(0.50, need_vol=False),
              "dm_vol_only_0.50": make_dm(0.50, need_bear=False)}
    dp_map = {"disp_s0.25_0.60-1.25": make_disp(0.25, 0.60, 1.25),
              "disp_s0.50_0.50-1.25": make_disp(0.50, 0.50, 1.25),
              "disp_s0.50_0.75-1.25": make_disp(0.50, 0.75, 1.25)}

    fdm, fdp = dm_map[best_dm["label"]], dp_map[best_dp["label"]]
    r = go("combo", expo=lambda j: fdm(j) * fdp(j))
    out["combo"].append(r)
    show(r, b)

    allr = out["crash_brake"] + out["dispersion"] + out["combo"]
    best = max(allr, key=lambda r: r["sharpe"])
    out["verdict"] = {
        "best_label": best["label"],
        "best_sharpe": best["sharpe"],
        "delta_vs_baseline": best["sharpe"] - b["sharpe"],
        "passes_0.05_threshold": bool(best["sharpe"] - b["sharpe"] >= 0.05),
        "best_dd": best["max_dd"],
        "dd_improvement": best["max_dd"] - b["max_dd"],
    }
    print("\nVERDICT: best=%s  d_sharpe=%+.3f  d_dd=%+.1fpp  passes=%s" % (
        best["label"], best["sharpe"] - b["sharpe"],
        (best["max_dd"] - b["max_dd"]) * 100, out["verdict"]["passes_0.05_threshold"]))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
