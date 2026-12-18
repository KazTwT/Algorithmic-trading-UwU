"""Coverage item: 90.68% of member-days have data. Where is the other 9.32%,
and does it bias selection?

1. Rebuild the per-ticker audit (ens_final.coverage) and split the missing days
   into: no price column at all, gap inside the listing window, zero-volume day.
2. Is the missingness concentrated in illiquid / short-lived names?
3. Bias test: trailing-250d coverage of the names the strategy actually picks
   vs the eligible universe at the same rebalances.
4. Robustness: re-run the headline with a hard filter that drops names whose
   trailing-250d coverage is below 0.95 / 0.99.

NOTE: `EF.coverage` emits one row per membership interval, so a ticker that was
added, dropped and re-added appears several times. Everything downstream
aggregates by ticker first.

NOTE: the beta path comes from `build2`'s returned `r` (n=2260), never from
`eq.pct_change()` - `eq` carries the 2015-16 warmup and those zeros silently
disable the cap for the first 85 sessions.

Writes results/coverage_lab.json.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ens_final as EF
import v8_trend as V8
from sharpe_lab import (ARGS, C, SPY, RET, COMP, beta_path, beta_cap,
                        stats, survival, N_BOOT)
from lookahead_lab import build2, sel_hist
from sector_lab import cluster_labels

V = ARGS[3]
FIN = 0.025
LEV = 5.00
LOOK = 85
BCAP, FCAP, HCAP = 0.95, 1.25, 0.75
OUT = os.path.join("results", "coverage_lab.json")


def annual(seed=0):
    years = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})
    out = {}
    for y in years:
        hist = RET.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def resid(ticker):
    px = V8.load_series(os.path.join(V8.TSMOM, f"{ticker}.csv"), C.index, strict=True)
    r = px.pct_change()
    rs = SPY.pct_change()
    b = r.rolling(LOOK).cov(rs) / rs.rolling(LOOK).var()
    return (r - b * rs).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def beta_to(eqr, f, look=LOOK):
    return eqr.rolling(look).cov(f) / f.rolling(look).var()


def run(name, lev, sel, expo=None):
    t0 = time.time()
    r, eq, info = build2(lev=lev, sel=sel, fin_spread=FIN, expo2=expo)
    s = stats(r)
    surv, med, p10 = survival(r, n_boot=N_BOOT)
    row = dict(name=name,
               cagr=round(s["cagr"] * 100, 2),
               sharpe=round(s["sharpe"], 3),
               maxdd=round(s["max_dd"] * 100, 2),
               surv=round(surv * 100, 1),
               gross=round(float(info["avg_gross"]), 3),
               secs=round(time.time() - t0, 1))
    print(f"{name:<26} cagr {row['cagr']:>7} sh {row['sharpe']:>6} "
          f"dd {row['maxdd']:>7} surv {row['surv']:>5} gross {row['gross']:>5} "
          f"({row['secs']}s)", flush=True)
    return row, r


def audit():
    Cs, Vs = C.loc[V8.START:], V.loc[V8.START:]
    aud = EF.coverage(Cs, Vs)
    req = int(aud["required"].sum())
    tr = int(aud["tradable"].sum())
    no_col = aud[aud["price_symbol"] == ""]
    has = aud[aud["price_symbol"] != ""]
    gap = int((has["required"] - has["quoted"]).sum())
    zerov = int((has["quoted"] - has["tradable"]).sum())
    out = {
        "member_days_required": req,
        "tradable": tr,
        "coverage": round(tr / req, 4),
        "missing_total": req - tr,
        "missing_no_price_column": int(no_col["required"].sum()),
        "missing_gap_inside_window": gap,
        "missing_zero_volume": zerov,
        "n_interval_rows": int(len(aud)),
        "n_tickers": int(aud["ticker"].nunique()),
        "n_tickers_no_column": int(no_col["ticker"].nunique()),
    }
    # one row per ticker: sum the intervals
    per = (aud.groupby("ticker", as_index=False)[["required", "quoted", "tradable"]]
           .sum())
    per["missing"] = per["required"] - per["tradable"]
    per["miss_frac"] = per["missing"] / per["required"].clip(lower=1)
    out["tickers_fully_covered"] = int((per["miss_frac"] == 0).sum())
    out["tickers_over_50pct_missing"] = int((per["miss_frac"] > 0.5).sum())
    out["worst"] = (per.sort_values("miss_frac", ascending=False)
                    .head(10)[["ticker", "required", "tradable", "miss_frac"]]
                    .round(3).to_dict("records"))
    # is missingness concentrated in illiquid names?
    dv = (C * V).loc[V8.START:].mean()
    both = pd.concat([per.set_index("ticker")["miss_frac"].rename("miss"),
                      dv.rename("dv")], axis=1).dropna()
    out["corr_missfrac_vs_log_dollar_vol"] = round(
        float(both["miss"].corr(np.log10(both["dv"].clip(lower=1)))), 3)
    out["median_dv_fully_covered"] = float(
        dv.reindex(per.loc[per["miss_frac"] == 0, "ticker"]).median())
    out["median_dv_over_50pct_missing"] = float(
        dv.reindex(per.loc[per["miss_frac"] > 0.5, "ticker"]).median())
    return out, per


def main():
    out = {}
    print("--- coverage audit ---", flush=True)
    a, per = audit()
    out["audit"] = a
    for k, v in a.items():
        if k != "worst":
            print(f"  {k}: {v}")
    print("  worst:", [(r["ticker"], r["miss_frac"]) for r in a["worst"][:6]])

    print("\n--- headline reference + coverage-filtered variants ---", flush=True)
    by_year = annual(0)
    sel6 = sel_hist(by_year, 6)
    _, r_u = run("cap6 2.50x unc", 2.50, sel6)
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, BCAP), beta_cap(f_res, FCAP), beta_cap(h_res, HCAP)]
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])

    # bias probe: log what the strategy picks, then compare its coverage
    picks = []

    def logging(base):
        def sel(C_, V_, member, comp, sma200, dvol, atrp, pos, j, top_n):
            o = base(C_, V_, member, comp, sma200, dvol, atrp, pos, j, top_n)
            picks.append((j, list(o)))
            return o
        return sel

    row, _ = run("headline (cap6)", LEV, logging(sel6), expo)
    out["headline"] = row

    covf = C.notna().rolling(250, min_periods=1).mean()
    pick_cov, univ_cov = [], []
    for j, o in picks:
        if not o:
            continue
        pick_cov.append(float(covf.iloc[j].reindex(o).mean()))
        elig = COMP.iloc[j].dropna().index.unique()
        univ_cov.append(float(covf.iloc[j].reindex(elig).mean()))
    out["bias"] = {
        "n_rebalances": len(pick_cov),
        "mean_trailing_coverage_picked": round(float(np.mean(pick_cov)), 4),
        "mean_trailing_coverage_universe": round(float(np.mean(univ_cov)), 4),
        "gap": round(float(np.mean(pick_cov) - np.mean(univ_cov)), 4),
    }
    print("  bias:", out["bias"])

    for thr in (0.95, 0.99):
        comp_m = COMP.where(covf >= thr)
        base = sel_hist(by_year, 6)

        def sel_f(C_, V_, member, comp, sma200, dvol, atrp, pos, j, top_n,
                  b=base, cm=comp_m):
            return b(C_, V_, member, cm, sma200, dvol, atrp, pos, j, top_n)

        row, _ = run(f"headline cov>={thr}", LEV, sel_f, expo)
        out[f"cov_{thr}"] = row

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
