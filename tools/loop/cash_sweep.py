"""Item 2 -- idle-cash T-bill sweep on the four-cap V8 headline book.

The headline replay assumes 0% on cash.  The live book holds idle cash
uninvested.  This script prices the sweep: idle (positive) cash earns the
actual 3-month Treasury bill path from ``data/sec_tenders/treasury_rates.csv``
(y3m / 252, forward-filled onto the panel sessions), net of a fund fee, while
the margin loan stays on the headline's flat 2.5% ``fin_spread``.

Variants (all on the same four-cap headline, same cap paths):
  sweep            rf on positive cash only, fin_spread 2.5% (headline loan)
  sweep_fee        same, minus a 10bp/yr fund fee (BIL 0.14%, SGOV 0.09%)
  realistic        rf on the whole cash balance (borrow at bill) + 1.5% spread
  sweep_realistic  rf on positive cash only + 1.5% spread
  realistic_3      rf on the whole cash balance + 3.0% spread

Writes results/cash_sweep.json.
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
from sharpe_lab import C, G  # noqa: E402

OUT = os.path.join(HB.RESULTS, "cash_sweep.json")
FEE_ANNUAL = 0.0010  # 10bp/yr fund fee (BIL 0.14%, SGOV 0.09%)
WINDOWS = [("2021-09-08", "2023-03-02"), ("2025-02-13", "2025-07-18")]


def window_ann(r, a, b):
    x = r.loc[a:b].dropna()
    return round(HB.ann(x), 2) if len(x) else None


def main():
    t0 = time.time()
    base = HB.cached()
    rf = HB.bill_rates(C.index)
    rf_fee = (rf - FEE_ANNUAL / 252.0).clip(lower=0.0)
    print(f"cached headline n={len(base)} {base.index[0].date()}..{base.index[-1].date()}",
          flush=True)
    print(f"bill path: mean {rf.mean() * 252 * 100:.2f}%/yr  "
          f"max {rf.max() * 252 * 100:.2f}%  "
          f"2017-2021 mean {rf.loc['2017':'2021'].mean() * 252 * 100:.2f}%  "
          f"2023-2025 mean {rf.loc['2023':'2025'].mean() * 252 * 100:.2f}%",
          flush=True)

    runs = {}
    runs["sweep"] = HB.headline(rf=rf, rf_positive_only=True)
    print(f"sweep built ({time.time() - t0:.0f}s)", flush=True)
    runs["sweep_fee"] = HB.headline(rf=rf_fee, rf_positive_only=True)
    print(f"sweep_fee built ({time.time() - t0:.0f}s)", flush=True)
    runs["realistic"] = HB.headline(rf=rf, rf_positive_only=False, fin_spread=0.015)
    print(f"realistic built ({time.time() - t0:.0f}s)", flush=True)
    runs["sweep_realistic"] = HB.headline(
        rf=rf, rf_positive_only=True, fin_spread=0.015
    )
    print(f"sweep_realistic built ({time.time() - t0:.0f}s)", flush=True)
    runs["realistic_3"] = HB.headline(rf=rf, rf_positive_only=False, fin_spread=0.030)
    print(f"realistic_3 built ({time.time() - t0:.0f}s)", flush=True)

    out = {
        "base": HB.summary(base),
        "base_flat": HB.flat_metrics(base, HB.spy_returns(base.index)),
        "bill_path": {
            "mean_pct": round(float(rf.mean() * 252 * 100), 2),
            "max_pct": round(float(rf.max() * 252 * 100), 2),
            "mean_2017_2021_pct": round(
                float(rf.loc["2017":"2021"].mean() * 252 * 100), 2
            ),
            "mean_2023_2025_pct": round(
                float(rf.loc["2023":"2025"].mean() * 252 * 100), 2
            ),
        },
        "fee_annual_pct": FEE_ANNUAL * 100,
        "runs": {},
    }

    for name, (r, eq, info) in runs.items():
        r = r.reindex(base.index)
        s = HB.summary(r)
        fm = HB.flat_metrics(r, HB.spy_returns(r.index))
        lev = pd.Series(info["lev"], index=C.index).reindex(base.index)
        cash_w = (1.0 - lev).clip(lower=0.0)
        g = G.reindex(base.index)
        defensive = g < 0.999
        # realised cash yield: cash weight x daily bill accrual
        yield_pp = float((cash_w * rf.reindex(base.index)).sum() * 100.0)
        row = dict(
            **s,
            d_cagr=round(s["cagr"] - out["base"]["cagr"], 2),
            d_sharpe=round(s["sharpe"] - out["base"]["sharpe"], 4),
            d_maxdd=round(s["maxdd"] - out["base"]["maxdd"], 2),
            cash_weight_mean=round(float(cash_w.mean()), 3),
            cash_yield_pp=round(yield_pp, 2),
            defensive_ann=window_ann(r, "2017-01-04", "2025-12-30"),
            windows={f"{a}..{b}": window_ann(r, a, b) for a, b in WINDOWS},
            defensive_share=round(float(defensive.mean()) * 100.0, 1),
            boot_vs_base=HB.paired_boot(r, base),
            flat=fm,
        )
        out["runs"][name] = row
        print(
            f"{name:16s} cagr {s['cagr']:6.2f} ({row['d_cagr']:+.2f})  "
            f"sharpe {s['sharpe']:.4f} ({row['d_sharpe']:+.4f})  "
            f"dd {s['maxdd']:6.2f} ({row['d_maxdd']:+.2f})  "
            f"cash {row['cash_weight_mean']:.2f}  yield {row['cash_yield_pp']:.2f}pp  "
            f"p5 {row['boot_vs_base']['p5']:+.4f}",
            flush=True,
        )

    # defensive-regime split: mean daily return when the vote is below full
    g = G.reindex(base.index)
    defensive = g < 0.999
    out["defensive_split"] = {}
    for name, r in [("base", base)] + [
        (k, v[0].reindex(base.index)) for k, v in runs.items()
    ]:
        out["defensive_split"][name] = dict(
            defensive_ann=round(HB.ann(r[defensive]), 2),
            offensive_ann=round(HB.ann(r[~defensive]), 2),
        )

    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(f"wrote {OUT} ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
