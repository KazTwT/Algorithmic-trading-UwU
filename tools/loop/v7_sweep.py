"""Parameter sweep for V7 -- can any configuration push Sharpe meaningfully above 1.0?

Sharpe is the only lever that raises CAGR without ruinous drawdown, so this is
the honest test of whether a V6-style trend engine can carry a 30%+ target.
"""
import json
import os

import numpy as np

import v7_trend as V

ROOT = r"K:\Student\Documents\Algorithmic-trading-in-python"
OUT = os.path.join(ROOT, "results", "v7_sweep.json")

CONFIGS = [
    dict(label="base top20 w5 chand", top_n=20, rebal=5, use_chandelier=True),
    dict(label="top20 w5 nochand", top_n=20, rebal=5, use_chandelier=False),
    dict(label="top10 w5 nochand", top_n=10, rebal=5, use_chandelier=False),
    dict(label="top15 w5 nochand", top_n=15, rebal=5, use_chandelier=False),
    dict(label="top30 w5 nochand", top_n=30, rebal=5, use_chandelier=False),
    dict(label="top20 w10 nochand", top_n=20, rebal=10, use_chandelier=False),
    dict(label="top20 w21 nochand", top_n=20, rebal=21, use_chandelier=False),
    dict(label="top20 w5 nochand lowvol", top_n=20, rebal=5, use_chandelier=False, lowvol=True),
    dict(label="top15 w10 nochand lowvol", top_n=15, rebal=10, use_chandelier=False, lowvol=True),
    dict(label="top20 w5 nochand noregime", top_n=20, rebal=5, use_chandelier=False, use_regime=False),
    dict(label="top20 w5 nochand vol20", top_n=20, rebal=5, use_chandelier=False, target_vol=0.20),
    dict(label="top10 w10 nochand lowvol", top_n=10, rebal=10, use_chandelier=False, lowvol=True),
]


def main():
    C, H, L, Vv = V.load_panel()
    spy = V.load_spy(C.index)
    print(f"panel {C.shape[0]} x {C.shape[1]}")

    rows = []
    for cfg in CONFIGS:
        label = cfg.pop("label")
        eq, info = V.run(C, H, L, Vv, spy, **cfg)
        m = V.metrics(eq, label)
        m.update(info)
        rows.append(m)
        print(f"{label:<30} CAGR {m['cagr']*100:6.2f}%  vol {m['vol']*100:5.1f}%  "
              f"Sharpe {m['sharpe']:5.2f}  DD {m['max_dd']*100:6.1f}%  turn {info['turnover_per_rebal']:.2f}")

    if spy is not None:
        m = V.metrics(spy.dropna(), "SPY buy & hold")
        rows.append(m)
        print(f"{'SPY buy & hold':<30} CAGR {m['cagr']*100:6.2f}%  vol {m['vol']*100:5.1f}%  "
              f"Sharpe {m['sharpe']:5.2f}  DD {m['max_dd']*100:6.1f}%")

    best = max((r for r in rows if "sharpe" in r), key=lambda r: r["sharpe"])
    print(f"\nBEST SHARPE: {best['label']} -> {best['sharpe']:.2f} "
          f"(CAGR {best['cagr']*100:.2f}%, DD {best['max_dd']*100:.1f}%)")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(rows, f, indent=2)


if __name__ == "__main__":
    main()
