"""V9 research loop — iteration 2 (pre-registered 2026-12-25).

Hypotheses (docs/v9_research_decision.md, committed before this script ran):

  H6  E5 execution — per-name no-trade band b in {5%, 10%, 20%} of NAV
  H7  name-level trailing stop, X in {10, 15, 20}% x mode in {refill, cash}
  H8  E7 tail hedge — rolling 3m SPY put / put spread through the cashflow hook

Every build is one engine pass of the frozen four-cap headline recipe with a
single change.  Writes results/v9_iter2.json and appends every trial to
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
from sharpe_lab import C, SPY, bs_put  # noqa: E402
from v9_iter1 import DEV_END, bar_check, evaluate  # noqa: E402

OUT = os.path.join(HB.RESULTS, "v9_iter2.json")
LEDGER = os.path.join(HB.RESULTS, "v9_trial_ledger.json")


# --------------------------------------------------------------------------- #
# H6 — no-trade band (patches V8.size_targets for the duration of one build)
# --------------------------------------------------------------------------- #
def band_build(band):
    """Trade a name only when |target - current| >= band (fraction of NAV)."""
    orig = V8.size_targets

    def f(pos, pv, weights, cost_bps, *, max_lev=None):
        limit = V8.MAX_LEV if max_lev is None else max_lev
        mn = limit / HB.TOPN
        cur = {t: float(d) / pv for t, d in pos.items()}
        adj = {}
        # sorted: the band can leave a >top_n book, and select_names truncates
        # `keep` in pos order, so the iteration order must be deterministic.
        for t in sorted(set(weights.index) | set(cur)):
            wt = float(weights.get(t, 0.0))
            wc = cur.get(t, 0.0)
            if abs(wt - wc) < band and wc <= mn + 1e-12:
                adj[t] = wc
            else:
                adj[t] = wt
        s = sum(adj.values())
        if s > limit:
            k = limit / s * (1.0 - 1e-12)
            adj = {t: v * k for t, v in adj.items()}
        w = pd.Series(adj, dtype=float)
        return orig(pos, pv, w, cost_bps, max_lev=max_lev)

    V8.size_targets = f
    try:
        return HB.headline()
    finally:
        V8.size_targets = orig


# --------------------------------------------------------------------------- #
# H7 — name-level trailing stop
# --------------------------------------------------------------------------- #
class _MaskedILoc:
    def __init__(self, p):
        self._p = p

    def __getitem__(self, k):
        row = self._p._comp.iloc[k]
        if k == self._p._j:
            row = row.copy()
            row[self._p._names] = np.nan
        return row


class _MaskedComp:
    """comp proxy whose row j has the stopped names set to NaN."""

    def __init__(self, comp, j, names):
        self._comp, self._j, self._names = comp, j, list(names)

    @property
    def iloc(self):
        return _MaskedILoc(self)


def stop_sel(base_sel, x, mode, cell=None):
    """A held name >= x below its 60-session high is ineligible at the rebalance."""

    def sel(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n):
        picks = base_sel(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n)
        if not picks:
            if cell is not None:
                cell["n"] = 0
            return picks
        lo = max(0, j - 59)
        hi = C_.iloc[lo:j + 1][picks].max()
        px = C_.iloc[j][picks]
        stopped = [t for t in picks if px[t] < (1.0 - x) * hi[t]]
        if not stopped:
            if cell is not None:
                cell["n"] = len(picks)
            return picks
        if mode == "cash":
            out = [t for t in picks if t not in stopped]
        else:
            pos2 = {t: v for t, v in pos.items() if t not in stopped}
            out = base_sel(C_, V, member, _MaskedComp(comp, j, stopped),
                           sma200, dvol, atrp, pos2, j, top_n)
        if cell is not None:
            cell["n"] = len(out)
        return out

    return sel


def compose_expo(extra):
    caps = HB.caps_expo()

    def f(j, e):
        return float(caps(j, e)) * float(extra(j, e))

    return f


# --------------------------------------------------------------------------- #
# H8 — tail hedge
# --------------------------------------------------------------------------- #
def hedge_pnl(spy, tenor=63, k_long=0.10, k_short=None, vol_look=60,
              r=0.0, vol_add=0.0):
    """Daily P&L of a rolling 3m put (or put spread) per unit of spot notional."""
    S = spy.to_numpy(dtype=float)
    n = len(S)
    lr = np.diff(np.log(S), prepend=np.log(S[0]))
    vol = pd.Series(lr).rolling(vol_look).std().to_numpy() * np.sqrt(252.0)
    vol = np.where(np.isfinite(vol) & (vol > 0.05), vol, 0.20) + vol_add
    P = np.zeros(n)
    start = 0
    while start < n - 1:
        end = min(start + tenor, n - 1)
        Kl = (1.0 - k_long) * S[start]
        Ks = (1.0 - k_short) * S[start] if k_short is not None else None
        for t in range(start, end):
            tau = (end - t) / 252.0
            v = bs_put(S[t], Kl, tau, r, vol[t])
            if Ks is not None:
                v -= bs_put(S[t], Ks, tau, r, vol[t])
            P[t] = v
        start = end
    pnl = np.zeros(n)
    pnl[:-1] = (P[1:] - P[:-1]) / S[:-1]
    return pnl


def hedge_cf(pnl, frac):
    def f(j, pv):
        return pv * frac * float(pnl[j])

    return f


# --------------------------------------------------------------------------- #
def main():
    t0 = time.time()
    base = HB.cached()
    base_m = evaluate(base, base)
    print(f"base n={len(base)} cagr {base_m['cagr']} sharpe {base_m['sharpe']} "
          f"dd {base_m['maxdd']}", flush=True)

    out = {"iteration": 2, "base": base_m, "runs": {}, "trials": []}
    dev_mask = base.index <= pd.Timestamp(DEV_END)

    def record(group, name, r, info=None, extra=None):
        m = evaluate(r, base)
        m["bar"] = bar_check(m, base_m)
        m["dev"] = HB.summary(r.reindex(base.index)[dev_mask])
        if info is not None:
            m["turnover_per_rebal"] = round(float(info["turnover_per_rebal"]), 4)
            m["avg_gross"] = round(float(info["avg_gross"]), 4)
            m["avg_lev"] = round(float(info["avg_lev"]), 4)
            m["over_name_fills"] = int(info["over_name_fills"])
            m["over_cap_fills"] = int(info["over_cap_fills"])
        if extra:
            m.update(extra)
        out["runs"][f"{group}:{name}"] = m
        out["trials"].append(dict(
            iteration=2, source=f"v9_iter2_{group}", name=name,
            sharpe=m["sharpe"], cagr=m["cagr"], maxdd=m["maxdd"],
        ))
        print(f"{group:4s} {name:22s} cagr {m['cagr']:6.2f}  sharpe {m['sharpe']:.4f}  "
              f"dd {m['maxdd']:6.2f}  uw {m['time_underwater_pct']:5.1f}%  "
              f"long {m['longest_underwater']:4d}  w12 {m['worst_12m']:6.2f}  "
              f"p5 {m['boot']['p5']:+.4f}  to {m.get('turnover_per_rebal', 0):.3f}  "
              f"pass {m['bar']['all_pass']}",
              flush=True)
        return m

    # ---- 0. the new cashflow hook must be a no-op by default -------------- #
    HB.caps_expo()  # cache the unbanded caps before any band patch is active
    r0, _, _ = HB.headline()
    d = float(np.max(np.abs(r0.reindex(base.index).to_numpy() - base.to_numpy())))
    out["rebuild_max_abs_diff"] = d
    print(f"rebuild vs cached max|diff| = {d:.3e}", flush=True)
    assert d < 1e-12, "the cashflow hook changed the default path"

    # ---- H6 no-trade band -------------------------------------------------- #
    for b in (0.05, 0.10, 0.20):
        r, _, info = band_build(b)
        record("H6", f"band{int(b * 100)}", r, info)

    # ---- H7 trailing stop -------------------------------------------------- #
    base_sel = HB._sel()
    for x in (0.10, 0.15, 0.20):
        for mode in ("refill", "cash"):
            cell = {"n": HB.TOPN}
            sel = stop_sel(base_sel, x, mode, cell)
            if mode == "cash":
                expo = compose_expo(lambda j, e, c=cell: c["n"] / HB.TOPN)
                r, _, info = HB.build(lev=HB.LEV, expo2=expo, sel=sel)
            else:
                r, _, info = HB.headline(sel=sel)
            record("H7", f"stop{int(x * 100)}_{mode}", r, info)

    # ---- H8 tail hedge ----------------------------------------------------- #
    assert len(SPY) == len(C), "SPY must be on the panel index"
    hedge_specs = [
        ("spread10_25_f25", dict(k_long=0.10, k_short=0.25), 0.25, 0.0),
        ("spread10_25_f50", dict(k_long=0.10, k_short=0.25), 0.50, 0.0),
        ("spread10_25_f100", dict(k_long=0.10, k_short=0.25), 1.00, 0.0),
        ("put10_f50", dict(k_long=0.10, k_short=None), 0.50, 0.0),
        ("put10_f100", dict(k_long=0.10, k_short=None), 1.00, 0.0),
        ("spread10_25_f100_vol3", dict(k_long=0.10, k_short=0.25), 1.00, 0.03),
    ]
    pnl_cache = {}
    for name, kw, frac, vadd in hedge_specs:
        key = (kw["k_long"], kw["k_short"], vadd)
        if key not in pnl_cache:
            pnl_cache[key] = hedge_pnl(SPY, vol_add=vadd, **kw)
        pnl = pnl_cache[key]
        r, _, info = HB.headline(cashflow=hedge_cf(pnl, frac))
        record("H8", name, r, info, extra={
            "hedge_frac": frac,
            "hedge_bleed_per_yr": round(float(pnl.sum()) / (len(pnl) / 252.0), 4),
        })

    # ---- dev-window screen (holdout NOT read) ------------------------------ #
    out["dev_window"] = {"end": DEV_END, "n": int(dev_mask.sum()),
                         "base": HB.summary(base[dev_mask])}
    out["elapsed_s"] = round(time.time() - t0, 1)

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT} ({time.time() - t0:.0f}s)", flush=True)

    # ---- ledger: append, never overwrite ----------------------------------- #
    if os.path.exists(LEDGER):
        with open(LEDGER) as fh:
            led = json.load(fh)
    else:
        led = {"iteration": 1, "trials": []}
    led["trials"] = [t for t in led["trials"] if t.get("iteration") != 2]
    led["trials"].extend(out["trials"])
    led["iteration"] = 2
    with open(LEDGER, "w") as fh:
        json.dump(led, fh, indent=1)
    print(f"wrote {LEDGER} ({len(led['trials'])} trials)", flush=True)


if __name__ == "__main__":
    main()
