"""Item 6 -- trial ledger + deflated Sharpe across the research archive.

Reads every headline-era trial artifact, counts the trials, and computes the
Bailey & Lopez de Prado (2014) deflated Sharpe ratio for the adopted book:

    DSR = Phi( (SR - SR0) * sqrt(T - 1) / sqrt(1 - g3*SR + (g4 - 1)/4 * SR^2) )
    SR0 = sqrt(V) * [ (1 - g) * Phi^-1(1 - 1/N) + g * Phi^-1(1 - 1/(N*e)) ]

with SR the per-session Sharpe, T the session count, g3/g4 the skew and
kurtosis of the headline returns, V the variance of the per-session Sharpe
across the N trials and g = 0.5772 (Euler-Mascheroni).

Writes results/trial_ledger.json.
"""

from __future__ import annotations

import json
import math
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import headline_book as HB  # noqa: E402

OUT = os.path.join(HB.RESULTS, "trial_ledger.json")

# Trials already recorded in the wiki as rejected -- kept so they are not
# re-tried blindly.  (name, axis, verdict)
REJECTED = [
    ("alpha search: 6 new signal families", "signal", "all fail vs composite; best resid126 0.41% CAGR / 0.147 Sharpe"),
    ("high52 signal", "signal", "actively bad: -11.12% CAGR / -0.611 Sharpe"),
    ("vol targeting (DD overlay)", "risk", "DD falls, Sharpe flat-to-worse; de-levering with extra steps"),
    ("drawdown overlays at 2.50x", "risk", "dominated by simply using lower leverage"),
    ("dispersion overlay", "risk", "does not survive the engine"),
    ("IWM residual cap", "cap", "Sharpe dial, not a win (Addendum 26, retracted)"),
    ("UUP third factor", "signal", "actively bad: 49.4-51.3% CAGR, -60.8 to -61.7% DD"),
    ("fast4 regime (20/50/100/200)", "regime", "dominated at every leverage"),
    ("sector-neutral weighting", "weight", "closed, no bias, not a lever"),
    ("top8/top10/top12 names", "concentration", "46.03 / 34.47 / 33.45% CAGR -- worse"),
    ("per-name cap 0.65 / 0.50", "concentration", "48.99 / 42.83% CAGR -- just de-levers"),
    ("inverse-ATR weights", "weight", "47.55% CAGR / 1.163 Sharpe / -44.05% DD"),
    ("signal-dispersion brake", "risk", "54.34% / 1.287 / -44.40% DD"),
    ("static SPY short hedge 0.50x", "hedge", "42.85% / 1.080 / -37.89% -- 10pp CAGR for 0.8pp DD"),
    ("coverage filter cov>=0.95", "universe", "52.99% vs 52.96% -- no effect"),
    ("parameter neighbourhood (23 candidates, 6 axes)", "sweep", "nothing clears dSharpe p5>0; surface flat"),
    ("rebal 7", "rebalance", "58.40% / 1.592 but p5 -0.1725; date-alignment spike, 10 and 14 worse"),
    ("flat levers: flip75 / hyst / binary50 / TLT / IEF", "regime", "all dSharpe p5 < 0"),
    ("TSMOM risk-parity blend (9-fund)", "sleeve", "Sharpe 0.958 vs V8 0.639 at 1.25x but 5.95% CAGR -- fails the plan"),
]


def _rows():
    """Every headline-era trial row: (source, name, sharpe, cagr, maxdd)."""
    out = []

    def add(src, name, sharpe, cagr=None, maxdd=None):
        if sharpe is None:
            return
        out.append(dict(source=src, name=str(name), sharpe=float(sharpe),
                        cagr=None if cagr is None else float(cagr),
                        maxdd=None if maxdd is None else float(maxdd)))

    p = os.path.join(HB.RESULTS, "audit_sweep2.json")
    if os.path.exists(p):
        for r in json.load(open(p))["rows"]:
            add("audit_sweep2", r.get("name"), r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "audit_sweep2_fine.json")
    if os.path.exists(p):
        for r in json.load(open(p))["rows"]:
            add("audit_sweep2_fine", r.get("name"), r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "flat_test.json")
    if os.path.exists(p):
        for r in json.load(open(p))["variants"]:
            add("flat_test", r.get("name"), r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "cash_sweep.json")
    if os.path.exists(p):
        for k, r in json.load(open(p))["runs"].items():
            add("cash_sweep", k, r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "core_satellite.json")
    if os.path.exists(p):
        for k, r in json.load(open(p))["variants"].items():
            add("core_satellite", k, r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "sleeve_blend.json")
    if os.path.exists(p):
        for k, r in json.load(open(p))["blends"].items():
            add("sleeve_blend", k, r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    p = os.path.join(HB.RESULTS, "frontier_menu.json")
    if os.path.exists(p):
        for k, r in json.load(open(p))["target_vol"].items():
            add("frontier_tv", f"tv {k}", r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
        for k, r in json.load(open(p))["leverage"].items():
            add("frontier_lev", f"lev {k}", r.get("sharpe"), r.get("cagr"), r.get("maxdd"))
    return out


def _norm_cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p):
    # Acklam's inverse normal CDF.
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
               ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / \
                ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1)
    q = p - 0.5
    r = q * q
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / \
           (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def deflated(r, n_trials, var_sr):
    x = np.asarray(r.dropna(), dtype=float)
    T = len(x)
    sr = float(x.mean() / x.std())  # per-session
    g3 = float(pd.Series(x).skew())
    g4 = float(pd.Series(x).kurtosis() + 3.0)
    g = 0.5772156649
    sr0 = math.sqrt(var_sr) * (
        (1 - g) * _norm_ppf(1 - 1.0 / n_trials) + g * _norm_ppf(1 - 1.0 / (n_trials * math.e))
    )
    denom = math.sqrt(max(1e-12, 1 - g3 * sr + (g4 - 1) / 4.0 * sr * sr))
    z = (sr - sr0) * math.sqrt(T - 1) / denom
    return dict(
        T=T, sr_session=round(sr, 5), sr_annual=round(sr * math.sqrt(252), 4),
        skew=round(g3, 3), kurtosis=round(g4, 3),
        n_trials=int(n_trials), var_sr=round(var_sr, 8),
        sr0_session=round(sr0, 5), sr0_annual=round(sr0 * math.sqrt(252), 4),
        z=round(z, 3), dsr=round(_norm_cdf(z), 4),
    )


def main():
    rows = _rows()
    base = HB.cached()
    # candidate trials = every row that is not the incumbent baseline
    cand = [r for r in rows if "incumbent" not in r["name"].lower()
            and r["name"] not in ("base",)]
    sharpes = np.array([r["sharpe"] for r in cand], dtype=float)
    var_sr = float(np.var(sharpes / math.sqrt(252), ddof=1))  # per-session variance
    n = len(cand)
    d = deflated(base, n, var_sr)
    out = {
        "n_rows": len(rows),
        "n_trials": n,
        "sources": sorted({r["source"] for r in rows}),
        "sharpe_min": round(float(sharpes.min()), 4),
        "sharpe_max": round(float(sharpes.max()), 4),
        "sharpe_median": round(float(np.median(sharpes)), 4),
        "deflated": d,
        "rejected_archive": [
            dict(name=a, axis=b, verdict=c) for a, b, c in REJECTED
        ],
        "rows": rows,
    }
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"trials {n}  sharpe range {out['sharpe_min']}..{out['sharpe_max']} "
          f"median {out['sharpe_median']}")
    print(json.dumps(d, indent=1))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
