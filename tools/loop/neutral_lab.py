"""Does the edge live in the cross-section or in market beta?

Post-hoc transformation of the audited delivered config's daily returns:
estimate rolling beta vs SPY, subtract beta * SPY, charge hedge carry, then
re-scale to the baseline's realised vol so CAGR and maxDD are comparable.

If beta-neutral Sharpe is materially above the long-only Sharpe, the book is
carrying uncompensated market beta and hedging is a real lever. If it collapses,
the return *is* beta and there is nothing to hedge.
"""
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ens_final as EF
import v8_trend as V8

BETA_LOOK = 60
HEDGE_CARRY = 0.015  # SPY dividend yield forgone when short, rf = 0


def curve(r):
    return (1.0 + r.fillna(0.0)).cumprod()


def report(r, label):
    eq = curve(r)
    m = V8.metrics(eq, label)
    return m


def main():
    args, votes = EF.load_inputs()
    spy = args[4]
    eq, info = EF.final_curve()
    r = V8.sample_returns(eq)
    spy_r = spy.pct_change(fill_method=None).reindex(r.index)

    beta = (r.rolling(BETA_LOOK).cov(spy_r)
            / spy_r.rolling(BETA_LOOK).var()).shift(1)
    beta = beta.bfill()
    base_vol = float(r.std() * np.sqrt(252))
    corr = float(r.corr(spy_r))

    print("baseline vol=%.3f%%  beta(mean)=%.3f  corr(SPY)=%.3f"
          % (base_vol * 100, beta.mean(), corr))

    out = {"baseline": report(r, "baseline"),
           "beta_mean": float(beta.mean()), "corr_spy": corr,
           "hedges": {}}

    for target_beta in (1.0, 0.75, 0.5, 0.25, 0.0):
        hedge = (beta - target_beta).clip(lower=0.0)
        hr = r - hedge * spy_r - hedge * (HEDGE_CARRY / 252.0)
        hv = float(hr.std() * np.sqrt(252))
        scaled = hr * (base_vol / hv) if hv > 0 else hr
        m = report(scaled, "beta=%.2f" % target_beta)
        out["hedges"][target_beta] = m
        print("  beta->%.2f  cagr=%6.2f%%  sharpe=%.3f  dd=%6.2f%%  vol=%.2f%%"
              % (target_beta, m["cagr"] * 100, m["sharpe"],
                 m["max_dd"] * 100, m["vol"] * 100))

    b = out["baseline"]
    print("  baseline   cagr=%6.2f%%  sharpe=%.3f  dd=%6.2f%%  vol=%.2f%%"
          % (b["cagr"] * 100, b["sharpe"], b["max_dd"] * 100, b["vol"] * 100))

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))), "results", "neutral_lab.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print("wrote", path)


if __name__ == "__main__":
    main()
