"""Second-generation alpha search.

The first five axes (beta-neutral, long/short, reversal, sector, hedging) all
failed because the composite momentum score has no cross-sectional alpha: its
excess over the equal-weight eligible universe is 5.03% CAGR at Sharpe 0.318.

So this lab stops re-arranging the same score and tests genuinely different
signals, all on the identical harness (same eligibility, same 5-day rebalance,
same 2.5bp/side costs, point-in-time membership ON):

  1. residual (idiosyncratic) momentum -- Blitz/Huij/Martens. Regress each
     name on the equal-weight market over 252d, accumulate the residual over
     126d/252d, rank on that. Documented to roughly double raw-momentum Sharpe.
  2. risk-adjusted momentum -- composite divided by trailing 126d vol.
  3. 52-week-high proximity -- George/Hwang. C / rolling 252d max.
  4. blend of residual momentum and 52w-high.
  5. momentum restricted to the low-volatility half.
  6. residual momentum with the sector cap that already worked (cap=1).
  7. Barroso/Santa-Clara volatility scaling applied to the best series.

Stage 1 screens every signal with the fast equal-weight harness and reports
excess over the universe. Stage 2 re-runs the survivors through the real
engine (vol targeting + regime filter) so the numbers are comparable to the
17.34% / 0.640 baseline.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alpha_control as AC
import edge_hunt as EH
import ens_final as EF
import sector_lab as SL
import v8_trend as V8

ANN = 252.0
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "results", "alpha2_lab.json")


def zs(df):
    return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1), axis=0)


def top_by(score, k):
    def pick(j, elig):
        row = score.iloc[j]
        e = elig & row.notna()
        return list(row[e].sort_values(ascending=False).index[:k])
    return pick


def capped_top(score, labels, cap, k):
    def pick(j, elig):
        row = score.iloc[j]
        e = elig & row.notna()
        ranked = list(row[e].sort_values(ascending=False).index)
        out, counts = [], {}
        for t in ranked:
            g = labels.get(t, -1)
            if counts.get(g, 0) >= cap:
                continue
            out.append(t)
            counts[g] = counts.get(g, 0) + 1
            if len(out) == k:
                break
        return out
    return pick


def volscale(s, target=0.16, win=63, cap=2.0):
    """Barroso/Santa-Clara: scale exposure by lagged realised vol."""
    rv = s.rolling(win, min_periods=40).std().shift(1) * np.sqrt(ANN)
    lev = (target / rv).clip(upper=cap)
    return s * lev.fillna(0.0)


def boot_ci(s, n=2000, block=20, seed=0):
    r = pd.Series(s).dropna().to_numpy(dtype=float)
    if len(r) < 100:
        return None
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(r) / block))
    out = np.empty(n)
    for b in range(n):
        starts = rng.integers(0, len(r) - block, nb)
        idx = np.concatenate([np.arange(x, x + block) for x in starts])[:len(r)]
        x = r[idx]
        sd = x.std()
        out[b] = x.mean() / sd * np.sqrt(ANN) if sd > 0 else 0.0
    return {"sharpe_lo": round(float(np.percentile(out, 5)), 3),
            "sharpe_hi": round(float(np.percentile(out, 95)), 3),
            "p_sharpe_gt_0": round(float((out > 0).mean()), 3)}


def main():
    (C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret), votes = EF.load_inputs()
    dates = C.index
    i0 = int(np.searchsorted(dates.values, np.datetime64(V8.START)))
    out = {"start": str(dates[i0].date()), "end": str(dates[-1].date())}

    # ---- signal construction ------------------------------------------------
    m = ret.mean(axis=1)                      # equal-weight market proxy
    W = 252
    s_rm = ret.mul(m, axis=0).rolling(W, min_periods=200).sum()
    s_r = ret.rolling(W, min_periods=200).sum()
    s_m = m.rolling(W, min_periods=200).sum()
    s_mm = (m * m).rolling(W, min_periods=200).sum()
    cov = (s_rm - s_r.mul(s_m, axis=0) / W) / (W - 1)
    var_m = (s_mm - s_m ** 2 / W) / (W - 1)
    beta = cov.div(var_m, axis=0)
    resid = ret - beta.shift(1).mul(m, axis=0)

    resid126 = resid.rolling(126, min_periods=100).sum()
    resid252 = resid.rolling(252, min_periods=200).sum()
    vol126 = ret.rolling(126, min_periods=100).std()
    high52 = C / C.rolling(252, min_periods=200).max()
    mom_ra = comp / vol126
    blend = zs(resid126) + zs(high52)
    print("signals built", flush=True)

    labels = SL.cluster_labels(ret.loc[V8.START:])

    def lowvol_mom(j, elig):
        row, v = comp.iloc[j], vol126.iloc[j]
        e = elig & row.notna() & v.notna()
        if not e.any():
            return []
        cut = v[e].median()
        e = e & (v <= cut)
        return list(row[e].sort_values(ascending=False).index[:EF.TOP_N])

    tests = [
        ("comp", top_by(comp, EF.TOP_N)),
        ("resid126", top_by(resid126, EF.TOP_N)),
        ("resid252", top_by(resid252, EF.TOP_N)),
        ("mom_ra", top_by(mom_ra, EF.TOP_N)),
        ("high52", top_by(high52, EF.TOP_N)),
        ("blend", top_by(blend, EF.TOP_N)),
        ("lowvol_mom", lowvol_mom),
        ("resid126_cap1", capped_top(resid126, labels, 1, EF.TOP_N)),
        ("blend_cap1", capped_top(blend, labels, 1, EF.TOP_N)),
    ]

    series = {}
    for name, fn in tests:
        s = AC.run_sel(fn, ret, member, dvol, atrp, C, V, dates, i0)
        series[name] = s
        out[name] = AC.stats(s, name)
        print("%-14s cagr=%6.2f%% sharpe=%6.3f dd=%7.2f%% vol=%6.2f%%"
              % (name, 100 * out[name].get("cagr", 0), out[name].get("sharpe", 0),
                 100 * out[name].get("max_dd", 0), 100 * out[name].get("vol", 0)),
              flush=True)

    # excess over the equal-weight universe = the actual selection alpha
    univ = AC.run_sel(lambda j, e: list(comp.columns[e & comp.iloc[j].notna()]),
                      ret, member, dvol, atrp, C, V, dates, i0)
    series["universe_ew"] = univ
    out["universe_ew"] = AC.stats(univ, "universe_ew")
    for name, _ in tests:
        a, b = series[name].align(univ, join="inner")
        out[name + "_excess"] = AC.stats(a - b, name + "_excess")
        print("%-14s EXCESS cagr=%6.2f%% sharpe=%6.3f"
              % (name, 100 * out[name + "_excess"].get("cagr", 0),
                 out[name + "_excess"].get("sharpe", 0)), flush=True)

    # ---- Barroso/Santa-Clara vol scaling on the best raw series -------------
    for name in ("comp", "resid126", "blend", "resid126_cap1"):
        vs = volscale(series[name])
        out[name + "_volscaled"] = AC.stats(vs, name + "_volscaled")
        print("%-14s VOLSCALED cagr=%6.2f%% sharpe=%6.3f dd=%7.2f%%"
              % (name, 100 * out[name + "_volscaled"].get("cagr", 0),
                 out[name + "_volscaled"].get("sharpe", 0),
                 100 * out[name + "_volscaled"].get("max_dd", 0)), flush=True)

    # ---- stage 2: real engine on the survivors ------------------------------
    def make_sel(score, cap=None):
        def sel(C_, V_, member_, comp_, sma200_, dvol_, atrp_, pos, j, top_n):
            row = score.iloc[j]
            elig = (row.notna() & (C_.iloc[j] > sma200_.iloc[j])
                    & (dvol_.iloc[j] > V8.MIN_DOLLAR_VOL)
                    & (atrp_.iloc[j] > 0) & (V_.iloc[j] > 0))
            if member_ is not None:
                elig &= member_.iloc[j]
            ranked = list(row[elig].sort_values(ascending=False).index)
            keep = [t for t in pos if t in ranked[:V8.RANK_BUFFER]]
            outl, counts = [], {}
            for t in keep + ranked[:top_n * 5]:
                if t in outl:
                    continue
                if cap is not None:
                    g = labels.get(t, -1)
                    if counts.get(g, 0) >= cap:
                        continue
                    counts[g] = counts.get(g, 0) + 1
                outl.append(t)
                if len(outl) == top_n:
                    break
            return outl
        return sel

    base = V8.select_names
    out["engine"] = {}
    try:
        for name, score, cap in (("resid126", resid126, None),
                                 ("blend", blend, None),
                                 ("resid126_cap1", resid126, 1),
                                 ("blend_cap1", blend, 1)):
            V8.select_names = make_sel(score, cap)
            eq, info = EH.engine(*args_of(C, H, L, V, spy, rf, member, comp,
                                          sma200, dvol, atrp, ret),
                                 top_n=EF.TOP_N, max_name=V8.MAX_LEV / EF.TOP_N,
                                 target_vol=0.50,
                                 regime_series=0.5 + 0.5 * votes)
            mm = V8.metrics(eq, name)
            out["engine"][name] = mm
            print("ENGINE %-14s cagr=%6.2f%% sharpe=%.3f dd=%7.2f%% vol=%6.2f%%"
                  % (name, 100 * mm["cagr"], mm["sharpe"], 100 * mm["max_dd"],
                     100 * mm["vol"]), flush=True)
    finally:
        V8.select_names = base

    best = max(out["engine"], key=lambda k: out["engine"][k]["sharpe"])
    out["best_engine"] = best
    out["best_bootstrap"] = boot_ci(
        pd.Series(series.get(best, series["comp"])))
    print("best engine:", best, out["best_bootstrap"], flush=True)

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", OUT)


def args_of(C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret):
    return (C, H, L, V, spy, rf, member, comp, sma200, dvol, atrp, ret)


if __name__ == "__main__":
    main()
