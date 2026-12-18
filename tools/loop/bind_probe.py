"""bind_probe.py -- how often does the sector cap actually truncate?

honest_audit2.py showed cap6 == uncapped exactly (52.96 / 1.200 / -38.70 /
2.122), so the "cap6 baseline" is not a cap at all. This counts, per cap,
how many rebalances the cap removed names from the ranked list.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import v8_trend as V8
from sharpe_lab import C, RET
from sector_lab import cluster_labels, capped_select
from lookahead_lab import build2

FIN = 0.025
LEV = 5.00
YEARS = sorted({d.year for d in RET.index if d >= pd.Timestamp(V8.START)})


def annual_px(seed=0):
    px = C.pct_change()
    out = {}
    for y in YEARS:
        hist = px.loc[:pd.Timestamp(f"{y - 1}-12-31")]
        out[y] = cluster_labels(hist, seed=seed) if len(hist) >= 300 else None
    return out


def main():
    t0 = time.time()
    by = annual_px(0)
    out = {}
    for cap in (6, 5, 4, 3, 2):
        st = dict(calls=0, truncated=0, dropped=0, sizes=[])
        base = capped_select(by[max(by)], cap)

        def probe(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n,
                  _b=base, _s=st):
            got = _b(C_, V, member, comp, sma200, dvol, atrp, pos, j, top_n)
            _s["calls"] += 1
            _s["sizes"].append(len(got))
            row = comp.iloc[j]
            elig = (row.notna() & (C_.iloc[j] > sma200.iloc[j])
                    & (dvol.iloc[j] > V8.MIN_DOLLAR_VOL)
                    & (atrp.iloc[j] > 0) & (V.iloc[j] > 0))
            if member is not None:
                elig &= member.iloc[j]
            want = min(top_n, int(elig.sum()))
            if len(got) < want:
                _s["truncated"] += 1
                _s["dropped"] += want - len(got)
            return got

        build2(lev=LEV, sel=probe, fin_spread=FIN)
        n = max(1, st["calls"])
        print(f"  cap{cap}: {st['calls']} rebalances, {st['truncated']} truncated "
              f"({100.0 * st['truncated'] / n:.1f}%), {st['dropped']} names dropped, "
              f"mean book {np.mean(st['sizes']):.1f}", flush=True)
        out[f"cap{cap}"] = dict(calls=st["calls"], truncated=st["truncated"],
                                dropped=st["dropped"],
                                mean_size=round(float(np.mean(st["sizes"])), 2))

    out["secs"] = round(time.time() - t0, 1)
    with open(os.path.join("results", "bind_probe.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nwrote results/bind_probe.json ({out['secs']}s)", flush=True)


if __name__ == "__main__":
    main()
