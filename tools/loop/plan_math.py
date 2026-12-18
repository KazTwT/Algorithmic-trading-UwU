"""What the 1e8 liquidity floor does to the tuition arithmetic.

lever_confirm says the dollar-volume floor lifts CAGR 16.48% -> 23.23% and
survival 17.2% -> 32.7%. This turns that into the three numbers that actually
matter: capital needed today, payment size affordable, years of growth needed.
Also prints year-by-year returns so the gain is not one lucky year.
"""
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
import lever_lab as LL
import honest_ladder as HL
from signal_weights import make_comp

CAPITAL = HL.CAPITAL
PAYMENT = HL.PAYMENT
N_PAY = HL.N_PAY
START_Y = 3.75          # first bill due 3.75 years in
STEP = 0.5              # every six months


def annuity_factor(r):
    """PV at t=START_Y of N_PAY payments, first one at START_Y+STEP."""
    return sum((1.0 + r) ** -(START_Y + STEP * (k + 1)) for k in range(N_PAY))


def plan_math(r, label):
    pv = PAYMENT * annuity_factor(r)
    need_cap = pv
    # payment size affordable if we start with CAPITAL
    grow = CAPITAL * (1.0 + r) ** START_Y
    pay = grow / sum((1.0 + r) ** -(STEP * (k + 1)) for k in range(N_PAY))
    # years of growth needed before the first bill
    target = PAYMENT * sum((1.0 + r) ** -(STEP * (k + 1)) for k in range(N_PAY))
    years = np.log(target / CAPITAL) / np.log(1.0 + r)
    print(f"\n{label}  (CAGR {r*100:.2f}%)")
    print(f"  account needed at t={START_Y}y      ${pv:,.0f}")
    print(f"  capital needed today            ${need_cap:,.0f}")
    print(f"  payment affordable each         ${pay:,.0f}  (need ${PAYMENT:,.0f})")
    print(f"  years of growth before bill 1   {years:.2f}y  (plan says {START_Y:.2f}y)")
    return dict(label=label, cagr=r, pv=pv, capital=need_cap, payment=pay, years=years)


def yearly(eq):
    r = V8.sample_returns(eq)
    return (1.0 + r).groupby(r.index.year).prod() - 1.0


def main():
    print("loading...", flush=True)
    ctx = LL.load()
    C, H, L, V, spy, member, S, votes = ctx
    member["ABMD"] = False
    base = make_comp(S["components"], (1, 1, 1, 0, 0, 0))

    rows = []
    curves = {}
    for tag, floor in (("baseline", None), ("dv1e8", 1e8)):
        old = V8.MIN_DOLLAR_VOL
        if floor is not None:
            V8.MIN_DOLLAR_VOL = floor
        try:
            rs = LL.regime_series("votes", C, member, S, votes)
            eq, info = LL.EH.engine(C, H, L, V, spy, None, member, base,
                                    S["sma200"], S["dollar_vol"], S["atr_pct"],
                                    S["ret"], top_n=LL.TOP_N,
                                    max_name=V8.MAX_LEV / LL.TOP_N,
                                    target_vol=0.50, rebal=5,
                                    regime_series=rs, weight_fn=None)
        finally:
            V8.MIN_DOLLAR_VOL = old
        m = V8.metrics(eq, tag)
        curves[tag] = yearly(eq)
        rows.append(plan_math(m["cagr"], tag))

    print("\nyear-by-year return")
    df = pd.DataFrame(curves)
    df["diff"] = df["dv1e8"] - df["baseline"]
    for y, row in df.iterrows():
        print(f"  {y}  base={row['baseline']*100:7.2f}%  dv1e8={row['dv1e8']*100:7.2f}%"
              f"  diff={row['diff']*100:+7.2f}%")
    print(f"  years dv1e8 wins: {(df['diff'] > 0).sum()} / {len(df)}")


if __name__ == "__main__":
    main()
