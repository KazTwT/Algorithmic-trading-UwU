"""Stage A, part 2: turn the decile spreads into an actual net CAGR.

Part 1 measured mean overnight returns by decile. That is not the same thing as
a strategy return, because the baseline overnight drift (4.44 bps/session) is
already available to anyone who simply holds at the close and sells at the open.
The question that matters is: does the *selection* add enough on top of the
baseline to clear round-trip costs?

So here we build the trade the spec actually describes - buy the top-N names in
the closing auction, sell them in the next opening auction - and charge it real
costs. Long-only, equal weight, one session holding period.

Costs: the spec's square-root model, evaluated at a $4,000 position in a
$50M-ADV stock, gives 5.18 bps round trip on NYSE and 14.31 bps on Nasdaq.
We run both, plus a flat 8 bps as a middle case.

Outputs results/stage_a_net.json
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "stage_a"
OUT = ROOT / "results" / "stage_a_net.json"

TAX = 0.37
N_POS = 25


def load_panel() -> pd.DataFrame:
    rows = []
    for path in sorted(CACHE.glob("*.csv")):
        t = path.stem
        df = pd.read_csv(path, index_col=0, parse_dates=True)
        if len(df) < 200:
            continue
        d = df.copy()
        d["ticker"] = t
        d["on_next"] = d["open"].shift(-1) / d["close"] - 1.0
        d["r_intra"] = d["close"] / d["open"] - 1.0
        rng = (d["high"] - d["low"]).replace(0, np.nan)
        d["clv"] = (d["close"] - d["low"]) / rng
        d["dvol"] = d["close"] * d["volume"]
        d["dvol_med"] = d["dvol"].rolling(20).median()
        d["vr"] = d["dvol"] / d["dvol_med"]
        d["price"] = d["close"]
        rows.append(d.reset_index())
    return pd.concat(rows, ignore_index=True)


def run(panel: pd.DataFrame, signal: str, cost_bps: float, label: str) -> dict:
    d = panel.dropna(subset=[signal, "on_next"]).copy()
    d = d[d["price"].between(10, 200)]
    d = d[d["dvol_med"] >= 25e6]
    if d.empty:
        return {"label": label, "error": "empty"}

    # top-N by signal each session, equal weight, held one overnight
    d = d.sort_values(["date", signal], ascending=[True, False])
    d["rank"] = d.groupby("date").cumcount()
    sel = d[d["rank"] < N_POS]

    daily = sel.groupby("date")["on_next"].mean()
    daily = daily.sort_index()
    if len(daily) < 250:
        return {"label": label, "error": "too few days"}

    gross = daily.mean()
    net = gross - cost_bps / 1e4
    after_tax = net * (1 - TAX)

    ann = 252
    cagr = (1 + after_tax) ** ann - 1
    vol = daily.std(ddof=1) * np.sqrt(ann)
    sharpe = (net * ann) / vol if vol > 0 else np.nan

    eq = (1 + after_tax) ** np.arange(1, len(daily) + 1)
    peak = np.maximum.accumulate(eq)
    dd = float((eq / peak - 1).min())

    return {
        "label": label,
        "signal": signal,
        "cost_bps": cost_bps,
        "days": int(len(daily)),
        "gross_bps_per_session": round(float(gross) * 1e4, 2),
        "net_bps_per_session": round(float(net) * 1e4, 2),
        "after_tax_cagr_pct": round(float(cagr) * 100, 2),
        "ann_vol_pct": round(float(vol) * 100, 2),
        "sharpe": round(float(sharpe), 3),
        "max_drawdown_pct": round(dd * 100, 2),
    }


def main() -> None:
    panel = load_panel()
    print(f"panel {panel.shape}, {panel['ticker'].nunique()} names")

    # reference: hold everything, no selection, no cost
    d = panel.dropna(subset=["on_next"])
    d = d[d["price"].between(10, 200)]
    d = d[d["dvol_med"] >= 25e6]
    base = d.groupby("date")["on_next"].mean()
    print(f"universe baseline: {base.mean()*1e4:.2f} bps/session, "
          f"{len(base)} days")

    out = {"baseline_bps": round(float(base.mean()) * 1e4, 2), "runs": []}
    for sig in ("r_intra", "clv", "vr"):
        for cost, cname in ((5.18, "NYSE"), (8.0, "flat"), (14.31, "Nasdaq")):
            r = run(panel, sig, cost, f"{sig} @ {cname} {cost}bps")
            out["runs"].append(r)
            if "error" in r:
                print(f"{r['label']}: {r['error']}")
            else:
                print(
                    f"{r['label']:<28} gross {r['gross_bps_per_session']:>6.2f}bps "
                    f"net {r['net_bps_per_session']:>6.2f}bps "
                    f"CAGR {r['after_tax_cagr_pct']:>7.2f}% "
                    f"Sharpe {r['sharpe']:>6.3f} DD {r['max_drawdown_pct']:>7.2f}%"
                )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    print(f"\nwrote {OUT}")


if __name__ == "__main__":
    main()
