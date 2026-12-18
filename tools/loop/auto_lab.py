"""Local experiment worker + out-of-sample adoption gate.

Runs entirely on this machine. No model calls, no network, no tokens.
The agent reads `results/auto_lab_digest.txt` (10 lines) instead of the repo.

Why this exists
---------------
Running an agent 24/7 the naive way costs ~150 MB/day because every tool call
re-sends the whole conversation. Almost all of that is spent re-reading the
same history. This script moves the inner loop off the model entirely: it
runs experiments locally, scores them, and writes a tiny digest. The model
only wakes when the digest says ACTION.

The gate
--------
In-sample performance is recorded but NEVER used to adopt. A candidate is
adopted only if, on the HOLDOUT window (2023-01-01 onward):

  * holdout Sharpe improves by >= MIN_SHARPE_GAIN, AND
  * holdout CAGR improves by >= MIN_CAGR_GAIN pp, AND
  * holdout maxDD is no worse than incumbent by more than MAX_DD_GIVE

The minimum-gain bars exist because without them the gate adopts noise.
Today's cap3 result was a 16pp seed lottery; a gate with no bar would have
adopted it.

Usage
-----
    python tools/loop/auto_lab.py            # run the queue, write digest
    python tools/loop/auto_lab.py --digest   # just print the last digest
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sharpe_lab import SPY, beta_path, beta_cap, stats
from lookahead_lab import build2, sel_hist
from lev50_dd import annual, resid, beta_to

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
STATE = os.path.join(ROOT, "results", "auto_lab_state.json")
DIGEST = os.path.join(ROOT, "results", "auto_lab_digest.txt")

FIN = 0.025
LOOK = 85
OOS_START = pd.Timestamp("2023-01-01")

# Adoption bars. Deliberately strict: the point is to reject noise.
MIN_SHARPE_GAIN = 0.05
MIN_CAGR_GAIN = 1.0
MAX_DD_GIVE = 2.0

# The incumbent: the only config in the family that reproduces bit-for-bit.
INCUMBENT = dict(name="cap6 base", cap=6, lev=5.00, fin=FIN,
                 bcap=0.95, fcap=1.25, hcap=0.75, icap=None)

# Queue. Each entry overrides one or two fields of the incumbent.
QUEUE = [
    dict(name="iwm0.50", icap=0.50),
    dict(name="iwm0.75", icap=0.75),
    dict(name="cap4", cap=4),
    dict(name="cap5", cap=5),
    dict(name="lev4.50", lev=4.50),
    dict(name="lev5.50", lev=5.50),
    dict(name="bcap0.90", bcap=0.90),
    dict(name="bcap1.00", bcap=1.00),
]


def cfg_of(over):
    c = dict(INCUMBENT)
    c.update(over)
    return c


def build(cfg, by_year):
    """Return the daily return series for one config."""
    sel = sel_hist(by_year, cfg["cap"])
    r_u, _, _ = build2(lev=2.50, sel=sel, fin_spread=cfg["fin"])
    bp = beta_path(r_u, SPY, LOOK)
    f_res = beta_to(r_u, resid("QQQ")).replace([np.inf, -np.inf], np.nan)
    h_res = beta_to(r_u, resid("HYG")).replace([np.inf, -np.inf], np.nan)
    caps = [beta_cap(bp, cfg["bcap"]),
            beta_cap(f_res, cfg["fcap"]),
            beta_cap(h_res, cfg["hcap"])]
    if cfg["icap"] is not None:
        i_res = beta_to(r_u, resid("IWM")).replace([np.inf, -np.inf], np.nan)
        caps.append(beta_cap(i_res, cfg["icap"]))
    expo = lambda j, e, cs=caps: np.prod([c(j, e) for c in cs])
    r, _, info = build2(lev=cfg["lev"], sel=sel, fin_spread=cfg["fin"], expo2=expo)
    return r, float(info["avg_gross"])


def score(r, gross):
    """Full-sample and holdout stats, in percent."""
    oos = r.loc[r.index >= OOS_START]
    s, o = stats(r), stats(oos)
    return dict(cagr=round(s["cagr"] * 100, 2),
                sharpe=round(s["sharpe"], 3),
                maxdd=round(s["max_dd"] * 100, 2),
                oos_cagr=round(o["cagr"] * 100, 2),
                oos_sharpe=round(o["sharpe"], 3),
                oos_maxdd=round(o["max_dd"] * 100, 2),
                gross=round(gross, 3))


def gate(cand, inc):
    """Adopt only on holdout improvement. Returns (adopt, reason)."""
    d_sh = cand["oos_sharpe"] - inc["oos_sharpe"]
    d_cg = cand["oos_cagr"] - inc["oos_cagr"]
    d_dd = cand["oos_maxdd"] - inc["oos_maxdd"]   # negative = worse
    if d_sh < MIN_SHARPE_GAIN:
        return False, f"holdout Sharpe +{d_sh:.3f} < {MIN_SHARPE_GAIN}"
    if d_cg < MIN_CAGR_GAIN:
        return False, f"holdout CAGR +{d_cg:.2f}pp < {MIN_CAGR_GAIN}"
    if d_dd < -MAX_DD_GIVE:
        return False, f"holdout DD {d_dd:.2f}pp worse than {MAX_DD_GIVE} allowed"
    return True, f"holdout Sharpe +{d_sh:.3f}, CAGR +{d_cg:.2f}pp, DD {d_dd:+.2f}pp"


def main():
    t0 = time.time()
    by_year = annual(0)

    inc_r, inc_g = build(INCUMBENT, by_year)
    inc = score(inc_r, inc_g)
    print(f"incumbent {INCUMBENT['name']:<12} {inc}", flush=True)

    rows, adopted = [], []
    for over in QUEUE:
        cfg = cfg_of(over)
        try:
            r, g = build(cfg, by_year)
        except Exception as exc:                      # noqa: BLE001
            rows.append(dict(name=cfg["name"], error=str(exc)[:120]))
            print(f"  {cfg['name']:<12} ERROR {exc}", flush=True)
            continue
        s = score(r, g)
        ok, why = gate(s, inc)
        s.update(name=cfg["name"], adopted=ok, reason=why)
        rows.append(s)
        if ok:
            adopted.append(s)
        print(f"  {cfg['name']:<12} oos sh {s['oos_sharpe']:>6} "
              f"cagr {s['oos_cagr']:>7} dd {s['oos_maxdd']:>7}  "
              f"{'ADOPT' if ok else 'reject'} ({why})", flush=True)

    state = dict(ts=time.strftime("%Y-%m-%d %H:%M:%S"),
                 incumbent=dict(name=INCUMBENT["name"], **inc),
                 rows=rows,
                 adopted=[a["name"] for a in adopted],
                 secs=round(time.time() - t0, 1))
    with open(STATE, "w") as fh:
        json.dump(state, fh, indent=1)

    lines = [f"AUTO_LAB {state['ts']}  ({state['secs']}s, local only, 0 tokens)",
             f"incumbent {INCUMBENT['name']}  OOS sh {inc['oos_sharpe']} "
             f"cagr {inc['oos_cagr']} dd {inc['oos_maxdd']}",
             f"tested {len(rows)}  adopted {len(adopted)}"]
    for a in adopted[:3]:
        lines.append(f"ADOPTED {a['name']}  OOS sh {a['oos_sharpe']} "
                     f"cagr {a['oos_cagr']} dd {a['oos_maxdd']}")
    best = max((r for r in rows if "oos_sharpe" in r),
               key=lambda r: r["oos_sharpe"], default=None)
    if best and not best["adopted"]:
        lines.append(f"best rejected {best['name']}  OOS sh {best['oos_sharpe']} "
                     f"({best['reason']})")
    lines.append(f"ACTION: {'review adoptions' if adopted else 'none'}")
    with open(DIGEST, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    if "--digest" in sys.argv:
        print(open(DIGEST).read() if os.path.exists(DIGEST) else "no digest yet")
    else:
        main()
