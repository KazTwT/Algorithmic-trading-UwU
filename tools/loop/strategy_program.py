"""Strategy excellence program -- items 3, 4, 5 and the item-9 stress replays.

All four tests run on the adopted four-cap V8 headline book (``headline_book``)
and write one JSON each:

  results/core_satellite.json   item 3  defensive redeployment + static blends
  results/sleeve_blend.json     item 4  second sleeve (TSMOM ETF) blend
  results/frontier_menu.json    item 5  target-vol / leverage frontier + Reg T
  results/stress_replay.json    item 9  crisis windows + margin-call gap math

Every variant is a return-series overlay on the same headline path, so the
comparison is paired by construction.  The redeployment overlay assumes the
idle-cash sleeve is re-set to the target weight each session (the book itself
only rebalances every 7); the drift between rebalances is second order and is
flagged in the report.
"""

from __future__ import annotations

import json
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import headline_book as HB  # noqa: E402
from honest_ladder import survival  # noqa: E402
from sharpe_lab import C, G, SPY  # noqa: E402

OUT = HB.RESULTS
TSMOM = os.path.join(OUT, "tsmom_blend", "blend_returns.csv")


def _metrics(r, spy_r=None):
    r = r.dropna()
    s = HB.summary(r)
    fm = HB.flat_metrics(r, spy_r)
    return dict(
        **s,
        roll12m_min=fm["roll12m"]["min"],
        roll12m_frac_neg=fm["roll12m"]["frac_neg"],
        roll12m_frac_lt5=fm["roll12m"]["frac_lt5"],
        roll6m_min=fm["roll6m"]["min"],
        longest_uw=fm["longest_underwater"][0]["sessions"] if fm["longest_underwater"] else 0,
        longest_uw_depth=fm["longest_underwater"][0]["depth"] if fm["longest_underwater"] else 0.0,
        time_underwater_pct=fm["time_underwater_pct"],
        dd_lt10=fm["dd_time"]["lt10"],
    )


def _surv(r, n_boot=3000):
    ok, med, p10 = survival(np.asarray(r.dropna(), dtype=float), n_boot=n_boot)
    return dict(surv=round(float(ok) * 100.0, 1), med=round(float(med), 0),
                p10=round(float(p10), 0))


def _boot(a, b):
    return HB.paired_boot(a, b)


# --------------------------------------------------------------------------
# item 3 -- defensive redeployment / core-satellite
# --------------------------------------------------------------------------

def core_satellite(base, lev_full, spy_r, qqq_r, tbill_r):
    r = base
    cash_w = (1.0 - lev_full).clip(lower=0.0).shift(1).reindex(r.index).fillna(0.0)
    sma200 = SPY.rolling(200).mean()
    trend = (SPY > sma200).astype(float).shift(1).reindex(r.index).fillna(0.0)
    g = G.reindex(r.index).fillna(0.0)
    # "defensive but trend intact": the vote is below full but SPY is above its
    # 200-day mean -- the state the flat-stretch study called the gate working.
    defensive = (g < 0.999).astype(float)
    variants = {
        "redeploy_spy_all": r + cash_w * spy_r,
        "redeploy_spy_trend": r + cash_w * trend * spy_r,
        "redeploy_qqq_trend": r + cash_w * trend * qqq_r,
        "redeploy_spy_trend_half": r + 0.5 * cash_w * trend * spy_r,
        "redeploy_spy_defensive_trend": r + cash_w * trend * defensive * spy_r,
        "redeploy_tbill": r + cash_w * tbill_r,
    }
    for w in (0.10, 0.20, 0.30):
        variants[f"blend_spy_{int(w * 100)}"] = (1.0 - w) * r + w * spy_r
        variants[f"blend_qqq_{int(w * 100)}"] = (1.0 - w) * r + w * qqq_r
        variants[f"blend_tbill_{int(w * 100)}"] = (1.0 - w) * r + w * tbill_r
    out = {
        "base": _metrics(r, spy_r),
        "cash_weight_mean": round(float(cash_w.mean()), 3),
        "trend_share": round(float(trend.mean()) * 100.0, 1),
        "defensive_trend_share": round(float((trend * defensive).mean()) * 100.0, 1),
        "variants": {},
    }
    for name, x in variants.items():
        m = _metrics(x, spy_r)
        m["d_cagr"] = round(m["cagr"] - out["base"]["cagr"], 2)
        m["d_sharpe"] = round(m["sharpe"] - out["base"]["sharpe"], 4)
        m["d_maxdd"] = round(m["maxdd"] - out["base"]["maxdd"], 2)
        m["boot"] = _boot(x, r)
        out["variants"][name] = m
        print(f"  {name:30s} cagr {m['cagr']:6.2f} ({m['d_cagr']:+.2f}) "
              f"sharpe {m['sharpe']:.4f} ({m['d_sharpe']:+.4f}) "
              f"dd {m['maxdd']:6.2f} ({m['d_maxdd']:+.2f}) "
              f"r12 {m['roll12m_min']:6.2f} uw {m['longest_uw']:4d} "
              f"p5 {m['boot']['p5']:+.4f}", flush=True)
    return out


# --------------------------------------------------------------------------
# item 4 -- second sleeve
# --------------------------------------------------------------------------

def sleeve_blend(base, spy_r):
    b = pd.read_csv(TSMOM, index_col=0, parse_dates=True).reindex(base.index)
    out = {"base": _metrics(base, spy_r), "sleeves": {}, "blends": {}}
    for col in ("ETF", "ex_equity"):
        x = b[col].fillna(0.0)
        out["sleeves"][col] = dict(
            **_metrics(x, spy_r),
            corr=round(float(x.corr(base)), 3),
        )
    for col in ("ETF", "ex_equity"):
        x = b[col].fillna(0.0)
        for w in (0.05, 0.10, 0.15, 0.20, 0.30):
            y = (1.0 - w) * base + w * x
            m = _metrics(y, spy_r)
            m["d_cagr"] = round(m["cagr"] - out["base"]["cagr"], 2)
            m["d_sharpe"] = round(m["sharpe"] - out["base"]["sharpe"], 4)
            m["d_maxdd"] = round(m["maxdd"] - out["base"]["maxdd"], 2)
            m["boot"] = _boot(y, base)
            out["blends"][f"{col}_{int(w * 100)}"] = m
            print(f"  {col:10s} w={w:.2f} cagr {m['cagr']:6.2f} ({m['d_cagr']:+.2f}) "
                  f"sharpe {m['sharpe']:.4f} ({m['d_sharpe']:+.4f}) "
                  f"dd {m['maxdd']:6.2f} ({m['d_maxdd']:+.2f}) "
                  f"r12 {m['roll12m_min']:6.2f} uw {m['longest_uw']:4d} "
                  f"p5 {m['boot']['p5']:+.4f}", flush=True)
    return out


# --------------------------------------------------------------------------
# item 5 -- frontier menu
# --------------------------------------------------------------------------

def frontier(base, spy_r):
    out = {"base": _metrics(base, spy_r), "target_vol": {}, "leverage": {}}
    for tv in (0.50, 0.70, 0.85, 0.99, 1.15, 1.30):
        r, eq, info = HB.headline(target_vol=tv)
        r = r.reindex(base.index)
        m = _metrics(r, spy_r)
        m["mean_lev"] = round(float(np.mean(info["lev"])), 3)
        m["peak_lev"] = round(float(np.max(info["lev"])), 3)
        m.update(_surv(r, n_boot=600))
        out["target_vol"][f"{tv:.2f}"] = m
        print(f"  tv {tv:.2f} cagr {m['cagr']:6.2f} sharpe {m['sharpe']:.4f} "
              f"dd {m['maxdd']:6.2f} r12 {m['roll12m_min']:6.2f} "
              f"uw {m['longest_uw']:4d} surv {m['surv']:.1f} lev {m['mean_lev']:.2f}",
              flush=True)
    for lv in (2.0, 2.5, 3.0, 3.5, 4.0):
        r, eq, info = HB.headline(lev=lv)
        r = r.reindex(base.index)
        m = _metrics(r, spy_r)
        m["mean_lev"] = round(float(np.mean(info["lev"])), 3)
        m["peak_lev"] = round(float(np.max(info["lev"])), 3)
        m.update(_surv(r, n_boot=600))
        out["leverage"][f"{lv:.1f}"] = m
        print(f"  lev {lv:.1f} cagr {m['cagr']:6.2f} sharpe {m['sharpe']:.4f} "
              f"dd {m['maxdd']:6.2f} r12 {m['roll12m_min']:6.2f} "
              f"uw {m['longest_uw']:4d} surv {m['surv']:.1f} lev {m['mean_lev']:.2f}",
              flush=True)
    # Reg T: 50% initial margin -> 2.0x overnight gross ceiling for a retail
    # margin account.  Maintenance 25% -> the adverse move that triggers a call.
    out["reg_t"] = {
        "max_overnight_gross": 2.0,
        "maintenance_25_gap_pct": {
            f"{g:.1f}": round((1.0 - 0.25 * g) / (g * 0.75) * 100.0, 2)
            for g in (2.0, 2.5, 3.0, 3.5, 4.0)
        },
        "note": "Reg T caps overnight gross at 2.0x; 3.5x needs portfolio margin.",
    }
    return out


# --------------------------------------------------------------------------
# item 9 -- stress replays
# --------------------------------------------------------------------------

WINDOWS = [
    ("covid_2020", "2020-02-19", "2020-03-23"),
    ("covid_recovery", "2020-03-23", "2020-08-18"),
    ("q4_2018", "2018-09-20", "2018-12-24"),
    ("bear_2022", "2022-01-03", "2022-10-12"),
    ("momentum_crash", "2023-12-01", "2024-03-31"),
    ("flat_2025", "2025-02-13", "2025-07-18"),
    ("flat_2021_23", "2021-09-08", "2023-03-02"),
]


def stress(base, spy_r, lev_full):
    out = {"windows": {}, "gap": {}}
    for name, a, b in WINDOWS:
        x = base.loc[a:b]
        s = spy_r.loc[a:b]
        if not len(x):
            continue
        eq = (1.0 + x).cumprod()
        dd = float((eq / eq.cummax() - 1.0).min())
        out["windows"][name] = dict(
            start=a, end=b, sessions=int(len(x)),
            ret_pct=round(float((1.0 + x).prod() - 1.0) * 100.0, 2),
            spy_pct=round(float((1.0 + s).prod() - 1.0) * 100.0, 2),
            maxdd_pct=round(dd * 100.0, 2),
            worst_day_pct=round(float(x.min()) * 100.0, 2),
            mean_lev=round(float(lev_full.reindex(x.index).mean()), 2),
        )
        print(f"  {name:16s} {a}..{b} ret {out['windows'][name]['ret_pct']:7.2f}% "
              f"spy {out['windows'][name]['spy_pct']:7.2f}% "
              f"dd {out['windows'][name]['maxdd_pct']:7.2f}% "
              f"worst {out['windows'][name]['worst_day_pct']:6.2f}% "
              f"lev {out['windows'][name]['mean_lev']:.2f}", flush=True)
    worst = base.nsmallest(5)
    out["gap"] = {
        "worst_days": [
            {"date": str(d.date()), "ret_pct": round(float(v) * 100.0, 2)}
            for d, v in worst.items()
        ],
        "worst_day_pct": round(float(base.min()) * 100.0, 2),
        "peak_lev": round(float(lev_full.max()), 2),
        "margin_call_gap_pct": {
            f"{g:.1f}": round((1.0 - 0.25 * g) / (g * 0.75) * 100.0, 2)
            for g in (2.0, 2.5, 3.0, 3.5, 4.0)
        },
        "note": "adverse move that puts equity at the 25% maintenance floor",
    }
    return out


def main():
    t0 = time.time()
    base = HB.cached()
    spy_r = HB.spy_returns(base.index)
    qqq_r = HB.qqq_returns(base.index)
    tbill_r = HB.tbill_returns(base.index)
    print("rebuilding headline for the leverage path ...", flush=True)
    r, eq, info = HB.headline()
    lev_full = pd.Series(info["lev"], index=C.index)
    print(f"  rebuilt in {time.time() - t0:.0f}s  peak lev {lev_full.max():.2f}", flush=True)

    print("item 3 core-satellite", flush=True)
    cs = core_satellite(base, lev_full, spy_r, qqq_r, tbill_r)
    with open(os.path.join(OUT, "core_satellite.json"), "w") as fh:
        json.dump(cs, fh, indent=1)

    print("item 4 sleeve blend", flush=True)
    sb = sleeve_blend(base, spy_r)
    with open(os.path.join(OUT, "sleeve_blend.json"), "w") as fh:
        json.dump(sb, fh, indent=1)

    print("item 9 stress", flush=True)
    st = stress(base, spy_r, lev_full)
    with open(os.path.join(OUT, "stress_replay.json"), "w") as fh:
        json.dump(st, fh, indent=1)

    print("item 5 frontier", flush=True)
    fr = frontier(base, spy_r)
    with open(os.path.join(OUT, "frontier_menu.json"), "w") as fh:
        json.dump(fr, fh, indent=1)

    print(f"done in {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
