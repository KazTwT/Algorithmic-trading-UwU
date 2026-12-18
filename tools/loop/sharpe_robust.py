"""Robustness of the A+B blend (V8 trend + long-only signal combo).

The blend showed Sharpe 1.08-1.09 out-of-sample with correlation -0.076.
Before believing it, check:
  1. rolling 2-year correlation -- is the decorrelation stable or one episode?
  2. sub-period Sharpe -- does it work in both halves?
  3. drop the suspicious overnight_60 signal -- is the result driven by it?
  4. why is B's beta negative? decompose B's beta by signal.

Writes results/sharpe_robust.json
"""
import json
import os

import numpy as np
import pandas as pd

import v8_trend as V8
import sharpe_lab as SL
import sharpe_three as ST

OUT = os.path.join(V8.ROOT, "results", "sharpe_robust.json")


def main():
    C, H, L, V = V8.load_panel()
    spy = V8.load_series(os.path.join(V8.DATA, "SPY.csv"), C.index)
    if spy is None:
        spy = V8.load_series(os.path.join(V8.TSMOM, "SPY.csv"), C.index)
    shy = V8.load_series(os.path.join(V8.TSMOM, "SHY.csv"), C.index)
    rf = shy.pct_change() if shy is not None else None
    member = V8.load_membership(C.index, C.columns)

    ret = C.pct_change()
    dvol = (C * V).rolling(60).mean()
    elig = (dvol > V8.MIN_DOLLAR_VOL) & (C > C.rolling(200).mean())
    if member is not None:
        elig = elig & member
    elig = elig & C.notna()

    lib = SL.build_library(C, H, L, V)
    lo = {}
    for n, s in lib.items():
        pr = SL.portfolio_returns(s, ret, elig, long_only=True)
        if len(pr) > 500:
            lo[n] = pr
    RB = pd.DataFrame(lo).dropna()

    eq, _ = V8.run(C, H, L, V, spy, rf, member, top_n=10, max_name=0.10)
    A = eq.pct_change().dropna()

    res = {}

    # ---- 1. per-signal beta to SPY, to explain B's negative beta
    spyr = spy.pct_change()
    betas = {}
    for n in RB.columns:
        s = RB[n].dropna()
        sp = spyr.reindex(s.index)
        ok = s.notna() & sp.notna()
        if ok.sum() > 250:
            betas[n] = float(np.cov(s[ok], sp[ok])[0, 1] / np.var(sp[ok]))
    res["signal_beta"] = betas
    print("per-signal beta to SPY:")
    for k, v in sorted(betas.items(), key=lambda x: x[1]):
        print(f"  {k:16s} {v:+.3f}")

    # ---- 2. walk-forward B, with and without overnight_60
    def wf(cols):
        s, _ = ST.walk_forward(RB[cols], rf)
        return s

    B_all = wf(list(RB.columns))
    no_on = [c for c in RB.columns if c != "overnight_60"]
    B_no = wf(no_on)

    idx = A.index.intersection(B_all.index).intersection(B_no.index)
    A, B_all, B_no = A.reindex(idx), B_all.reindex(idx), B_no.reindex(idx)

    def blend(b, w=0.6):
        s = w * A + (1 - w) * b
        return ST.vol_target(s)

    for nm, b in (("B_all", B_all), ("B_no_overnight", B_no)):
        st = SL.stats(blend(b), f"blend_{nm}", rf)
        res[f"blend_{nm}"] = st
        print(f"\nblend {nm:16s} cagr={st['cagr']*100:6.2f}% "
              f"sh={st['sharpe']:5.2f} dd={st['max_dd']*100:6.1f}%")

    # ---- 3. rolling 2-year correlation A vs B
    roll = A.rolling(504).corr(B_all).dropna()
    res["roll_corr"] = dict(
        mean=float(roll.mean()), min=float(roll.min()),
        max=float(roll.max()), pct_negative=float((roll < 0).mean()))
    print(f"\nrolling 2y corr A vs B: mean={roll.mean():+.3f} "
          f"min={roll.min():+.3f} max={roll.max():+.3f} "
          f"neg={100*(roll<0).mean():.0f}% of days")

    # ---- 4. sub-periods
    print("\nsub-periods (blend vs A alone):")
    for lo_y, hi_y in ((2017, 2020), (2021, 2025)):
        m = (idx.year >= lo_y) & (idx.year <= hi_y)
        bl = blend(B_all)[m]
        aa = A[m]
        s1 = SL.stats(bl, "blend", rf)
        s2 = SL.stats(aa, "A", rf)
        res[f"sub_{lo_y}_{hi_y}"] = {"blend": s1, "A": s2}
        print(f"  {lo_y}-{hi_y}  blend sh={s1['sharpe']:5.2f} "
              f"cagr={s1['cagr']*100:6.2f}%   A sh={s2['sharpe']:5.2f} "
              f"cagr={s2['cagr']*100:6.2f}%")

    # ---- 5. weight sensitivity
    print("\nweight sensitivity (A weight -> blend Sharpe):")
    ws = {}
    for w in np.arange(0.0, 1.01, 0.1):
        st = SL.stats(blend(B_all, w), "x", rf)
        ws[round(float(w), 1)] = round(st["sharpe"], 3)
        print(f"  A={w:.1f}  sh={st['sharpe']:.2f}  cagr={st['cagr']*100:.2f}%")
    res["weight_sweep"] = ws

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(res, f, indent=2)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
