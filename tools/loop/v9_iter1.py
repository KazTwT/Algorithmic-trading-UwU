"""V9 research loop — iteration 1 (pre-registered 2026-12-25).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H1  rebalance-phase spread + k-tranche phase-diversified book (k = 2, 3, 7)
  H2  E2 vol estimator: EWMA20 / EWMA40 / asymmetric max(EWMA20, 60d)
  H3  E4 regime quality: breadth and credit votes added to the 11-window SPY vote
  H4  E3 idiosyncratic-vol parity weighting (w ~ 1/sigma_i, 60d)
  H5  E6 after-tax measurement for V8 and the sweep variant

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter1.json and appends every trial to
results/v9_trial_ledger.json.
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
import v8_trend as V8  # noqa: E402
from sharpe_lab import ARGS, C, FLOOR, G, SPY  # noqa: E402
from triple_plan import WINDOWS, sma_votes  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter1.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")
DEV_END = "2023-12-29"
HOLD_START = "2024-01-02"


# --------------------------------------------------------------------------- #
# metrics + bar
# --------------------------------------------------------------------------- #
def evaluate(r, base):
    r = r.reindex(base.index)
    s = HB.summary(r)
    fm = HB.flat_metrics(r, HB.spy_returns(r.index))
    uw = fm["longest_underwater"][0]
    return dict(
        **s,
        time_underwater_pct=fm["time_underwater_pct"],
        longest_underwater=uw["sessions"],
        longest_underwater_span=f"{uw['peak']}..{uw['recovered']}",
        worst_12m=fm["roll12m"]["min"],
        worst_6m=fm["roll6m"]["min"],
        worst_3m=fm["roll3m"]["min"],
        boot=HB.paired_boot(r, base),
    )


def bar_check(m, base_m):
    """The five binding clauses, evaluated on the full sample."""
    b1 = m["cagr"] > base_m["cagr"]
    b2 = m["maxdd"] >= base_m["maxdd"]
    rel = {
        "time_underwater": (base_m["time_underwater_pct"] - m["time_underwater_pct"])
        / base_m["time_underwater_pct"],
        "longest_underwater": (base_m["longest_underwater"] - m["longest_underwater"])
        / base_m["longest_underwater"],
        "worst_12m": (m["worst_12m"] - base_m["worst_12m"]) / abs(base_m["worst_12m"]),
    }
    worse = any(
        m[k] > base_m[k]
        for k in ("time_underwater_pct", "longest_underwater")
    ) or m["worst_12m"] < base_m["worst_12m"]
    b3 = (sum(v >= 0.20 for v in rel.values()) >= 2) and not worse
    b4 = m["sharpe"] >= base_m["sharpe"]
    b5 = m["boot"]["p5"] > 0  # cost/capacity/stress clause is checked separately
    return dict(
        B1_cagr=b1, B2_maxdd=b2, B3_flat=b3, B4_sharpe=b4, B5_boot=b5,
        flat_rel={k: round(v, 3) for k, v in rel.items()},
        all_pass=bool(b1 and b2 and b3 and b4 and b5),
    )


# --------------------------------------------------------------------------- #
# H1 — rebalance phase
# --------------------------------------------------------------------------- #
def build_phase(k):
    """Shift the 5-session rebalance grid by k sessions (V8.START moves)."""
    dates = C.index
    i0 = int(np.searchsorted(dates.values, np.datetime64(V8.START)))
    old = V8.START
    V8.START = str(dates[i0 + k].date())
    try:
        return HB.headline()
    finally:
        V8.START = old


# --------------------------------------------------------------------------- #
# H2 — vol estimator
# --------------------------------------------------------------------------- #
def ewma_fn(hl):
    def f(port_r, j):
        return float(port_r.ewm(halflife=hl).std().iloc[-1] * np.sqrt(252.0))
    return f


def asym_fn(port_r, j):
    e = float(port_r.ewm(halflife=20).std().iloc[-1] * np.sqrt(252.0))
    s = float(port_r.iloc[-60:].std() * np.sqrt(252.0))
    return max(e, s)


# --------------------------------------------------------------------------- #
# H3 — regime quality
# --------------------------------------------------------------------------- #
def breadth_series():
    sma200, dvol, member, V = ARGS[8], ARGS[9], ARGS[6], ARGS[3]
    elig = member & (dvol > FLOOR) & C.notna() & sma200.notna() & (C > 0) & (V > 0)
    above = (C > sma200) & elig
    n = elig.sum(axis=1).replace(0, np.nan)
    return (above.sum(axis=1) / n).fillna(0.0).clip(0.0, 1.0)


def credit_series():
    hyg = V8.load_series(os.path.join(V8.TSMOM, "HYG.csv"), C.index, strict=True)
    ma = hyg.rolling(200).mean()
    return (hyg > ma).astype(float).where(ma.notna()).fillna(0.0)


# --------------------------------------------------------------------------- #
# H4 — idiosyncratic-vol parity
# --------------------------------------------------------------------------- #
def idio_w(picks, j, atrp, C_, V_):
    look = ARGS[11].iloc[max(0, j - 60):j][picks]
    sd = look.std()
    return 1.0 / sd


# --------------------------------------------------------------------------- #
# H5 — after-tax
# --------------------------------------------------------------------------- #
def after_tax(r):
    """Two simple tax models on the same return path.

    annual_st37: every year's gain is realised and taxed at 37% (the book
                 rebalances every 7 sessions, so holds are short-term).
    deferred_lt20: no tax until the end, then 20% long-term on the total gain.
    """
    yrs = len(r) / 252.0
    g = float((1.0 + r).prod())
    cagr = g ** (1.0 / yrs) - 1.0
    at_annual = (1.0 + 0.63 * cagr) ** yrs
    at_deferred = 1.0 + 0.80 * (g - 1.0)
    return dict(
        pre_cagr=round(cagr * 100.0, 2),
        annual_st37_cagr=round((at_annual ** (1.0 / yrs) - 1.0) * 100.0, 2),
        deferred_lt20_cagr=round((at_deferred ** (1.0 / yrs) - 1.0) * 100.0, 2),
    )


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 1, "base": base_m, "runs": {}, "trials": []}

    dev_mask = base.index <= pd.Timestamp(DEV_END)

    def record(group, name, r, extra=None):
        m = evaluate(r, base)
        m["bar"] = bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=1, source=f"v9_iter1_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:6s} {name:22s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the hook must be a no-op by default -------------------------- #
    r0, _, _ = HB.headline()
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the vol_fn hook changed the default path"

    # ---- H1 phase -------------------------------------------------------- #
    phases = {0: base}
    for k in range(1, 7):
        rk, _, _ = build_phase(k)
        phases[k] = rk.reindex(base.index)
        record("H1", f"phase{k}", phases[k])
    ph = pd.DataFrame(phases)
    out["H1_phase_spread"] = {
        "cagr": {str(k): round(HB.summary(ph[k])["cagr"], 2) for k in ph.columns},
        "sharpe": {str(k): round(HB.summary(ph[k])["sharpe"], 4) for k in ph.columns},
        "maxdd": {str(k): round(HB.summary(ph[k])["maxdd"], 2) for k in ph.columns},
        "cagr_mean": round(float(np.mean([HB.summary(ph[k])["cagr"] for k in ph.columns])), 2),
        "cagr_min": round(float(min(HB.summary(ph[k])["cagr"] for k in ph.columns)), 2),
        "cagr_max": round(float(max(HB.summary(ph[k])["cagr"] for k in ph.columns)), 2),
        "sharpe_mean": round(float(np.mean([HB.summary(ph[k])["sharpe"] for k in ph.columns])), 4),
        "sharpe_min": round(float(min(HB.summary(ph[k])["sharpe"] for k in ph.columns)), 4),
        "sharpe_max": round(float(max(HB.summary(ph[k])["sharpe"] for k in ph.columns)), 4),
    }
    for k in (2, 3, 7):
        record("H1", f"phase_div{k}", ph[list(range(k))].mean(axis=1))

    # ---- H2 vol estimator ------------------------------------------------ #
    for name, fn, look in (
        ("ewma20", ewma_fn(20), 120),
        ("ewma40", ewma_fn(40), 120),
        ("asym20_60", asym_fn, 120),
    ):
        r, _, _ = HB.headline(vol_fn=fn, vol_look=look)
        record("H2", name, r)

    # ---- H3 regime quality ----------------------------------------------- #
    g = G.reindex(C.index).fillna(0.0)
    b = breadth_series()
    cr = credit_series()
    out["H3_inputs"] = {
        "breadth_mean": round(float(b.mean()), 3),
        "breadth_2017_2023": round(float(b.loc["2017":"2023"].mean()), 3),
        "credit_mean": round(float(cr.mean()), 3),
        "corr_breadth_vote": round(float(b.corr(g)), 3),
        "corr_credit_vote": round(float(cr.corr(g)), 3),
    }
    regs = {
        "vote_breadth": ((11.0 * g + b) / 12.0).clip(0.0, 1.0),
        "vote_breadth_credit": ((11.0 * g + b + cr) / 13.0).clip(0.0, 1.0),
        "breadth_only": b,
        "gate_min": np.minimum(g, b),
    }
    for name, series in regs.items():
        r, _, _ = HB.headline(regime=series)
        record("H3", name, r)

    # ---- H4 idio-vol parity ---------------------------------------------- #
    r, _, _ = HB.headline(weight_fn=idio_w)
    record("H4", "idio_vol_parity", r)

    # ---- H5 after-tax ----------------------------------------------------- #
    rf = HB.bill_rates(C.index)
    r_sw, _, _ = HB.headline(rf=rf, rf_positive_only=True)
    out["H5_after_tax"] = {
        "v8": after_tax(base),
        "v8_sweep": after_tax(r_sw.reindex(base.index)),
    }
    print("H5 after-tax", json.dumps(out["H5_after_tax"]), flush=True)

    # ---- dev-window screen (holdout NOT read) ----------------------------- #
    out["dev_window"] = {"end": DEV_END, "n": int(dev_mask.sum()),
                         "base": HB.summary(base[dev_mask])}
    out["elapsed_s"] = round(time.time() - t0, 1)

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT} ({time.time() - t0:.0f}s)", flush=True)

    # ---- ledger ----------------------------------------------------------- #
    led = {"iteration": 1, "trials": out["trials"]}
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(out['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
