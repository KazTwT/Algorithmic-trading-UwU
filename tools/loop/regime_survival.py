"""
Does the regime ensemble actually buy tuition survival, or is it just a nicer
Sharpe number?

Runs the three candidate regime constructions at vol50 and vol32 through the same
3000-path stationary block bootstrap used in honest_ladder (seed 11, 20d blocks,
$100k, 3.75yr growth, then 8 x $50k). Same seed for every config so the paths are
comparable.

Output: results/regime_survival.json
"""
import os
import sys
import json

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import v8_trend as V8
from ens_final import TOP_N, load_inputs
import edge_hunt as EH
from honest_ladder import survival

OUT = os.path.join(os.path.dirname(HERE), "..", "results", "regime_survival.json")


def main():
    args, votes = load_inputs()
    ens = 0.5 + 0.5 * votes

    configs = [
        ("single200", dict(sma_len=200)),
        ("single150", dict(sma_len=150)),
        ("ens8_all", dict(regime_series=ens)),
    ]

    out = {"runs": [], "note": "regime ON, rf=0%, no financing, seed 11, 3000 paths"}
    print("%-12s %5s %7s %6s %7s %6s %7s %7s" % (
        "regime", "vol", "cagr", "sharpe", "maxdd", "vol", "gross", "surv"))
    for tv in (0.50, 0.32):
        for name, kw in configs:
            eq, info = EH.engine(*args,
                                 top_n=TOP_N, max_name=V8.MAX_LEV / TOP_N,
                                 target_vol=tv, **kw)
            m = V8.metrics(eq, name)
            r = V8.sample_returns(eq)
            surv, med, p10 = survival(r)
            out["runs"].append(dict(
                regime=name, target_vol=tv, cagr=round(m["cagr"], 4),
                sharpe=round(m["sharpe"], 4), max_dd=round(m["max_dd"], 4),
                vol=round(m["vol"], 4), avg_gross=round(info["avg_gross"], 4),
                survival=round(surv, 4), median_final=round(med, 0), p10_final=round(p10, 0)))
            print("%-12s %5.2f %6.2f%% %6.3f %6.1f%% %5.1f%% %6.1f%% %6.1f%%" % (
                name, tv, m["cagr"] * 100, m["sharpe"], m["max_dd"] * 100,
                m["vol"] * 100, info["avg_gross"] * 100, surv * 100))

    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
