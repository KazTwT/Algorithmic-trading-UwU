#!/usr/bin/env python3
"""Deterministic runner for V19 event lane: Gap-Absorption Drift (GAT).

Reproduce with:
    python tools/v19_gat.py --data-dir /tmp/v19_stocks --out council/event_result.json

Data: 69 current large-cap Yahoo daily CSVs, 2010-01-04 .. 2026-12-08.
Survivorship-biased snapshot: every number is exploratory and non-promotable
until a point-in-time membership file exists.

Fill rule: signal at close t, fill at next open t+1 (one-session delay).
Costs: 10 bps one-way base + 15 bps extra spread on the overnight leg.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trading.services.historical_simulator import load_yahoo_csv
from trading.services.strategy_v19_gat import (
    Params,
    build_features,
    equal_weight_control,
    load_panel,
    simulate_single_session,
    simulate_spanning,
    slice_panel,
)


def _yearly_returns(panel, features, params, mode, year):
    start = date(year, 1, 1)
    end = date(year, 12, 31)
    sub = slice_panel(panel, start, end)
    if not sub or sum(len(v) for v in sub.values()) < 1000:
        return None
    sub_features = build_features(sub, params)
    span = simulate_spanning(sub, sub_features, params, mode)
    bh = equal_weight_control(sub, start, end)
    return {
        "year": year,
        "strategy_cagr": span["cagr"],
        "strategy_max_dd": span["max_drawdown"],
        "buy_and_hold_cagr": bh["cagr"],
        "buy_and_hold_max_dd": bh["max_drawdown"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="/tmp/v19_stocks")
    parser.add_argument("--out", default="council/event_result.json")
    parser.add_argument("--oos-start", default="2021-01-01")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    if not data_dir.is_dir():
        fallback = Path("data/yahoo_stocks")
        if fallback.is_dir():
            data_dir = fallback
        else:
            raise SystemExit(
                f"no stock snapshot at {data_dir} and no {fallback}; "
                "run after the CI data-prep step or point --data-dir at the 69 CSVs"
            )

    params = Params()
    panel = load_panel(data_dir)
    if len(panel) < 30:
        raise SystemExit(f"only {len(panel)} usable tickers in {data_dir}")

    features = build_features(panel, params)
    full_start = min(b[0].date for b in panel.values())
    full_end = max(b[-1].date for b in panel.values())

    results = {
        "lineage": "GAT",
        "data_dir": str(data_dir),
        "window_full": [full_start.isoformat(), full_end.isoformat()],
        "universe_size": len(panel),
        "survivorship_biased": True,
        "promotable": False,
        "fill_rule": "signal at close t, fill at open t+1",
        "costs": {
            "one_way_bps": params.cost_bps,
            "overnight_extra_bps": params.overnight_bps,
            "round_trip_bps_spanning": 2 * params.cost_bps + params.overnight_bps,
        },
        "full": {},
        "oos": {},
        "ablations": {},
        "arms_23_5": {},
        "controls": {},
        "stress_paths": {},
    }

    full = simulate_spanning(panel, features, params, "full")
    results["full"]["spanning_full"] = full

    for mode in ("gap_only", "absorption_only"):
        results["ablations"][mode] = simulate_spanning(panel, features, params, mode)

    results["arms_23_5"]["overnight_only"] = simulate_single_session(
        panel, features, params, "full", "overnight"
    )
    results["arms_23_5"]["intraday_only_flatten_at_close"] = simulate_single_session(
        panel, features, params, "full", "intraday"
    )

    results["controls"]["equal_weight_buy_and_hold"] = equal_weight_control(panel)
    for name, path in (("spy", Path("/tmp/v19_extra/SPY.csv")),):
        if path.is_file():
            bars = load_yahoo_csv(path)
            sub = {"SPY": [b for b in bars if full_start <= b.date <= full_end]}
            results["controls"][f"{name}_buy_and_hold"] = equal_weight_control(sub)

    oos_start = date.fromisoformat(args.oos_start)
    oos_panel = slice_panel(panel, oos_start, full_end)
    if len(oos_panel) >= 30:
        oos_features = build_features(oos_panel, params)
        results["oos"]["spanning_full"] = simulate_spanning(
            oos_panel, oos_features, params, "full"
        )
        for mode in ("gap_only", "absorption_only"):
            results["oos"][mode] = simulate_spanning(oos_panel, oos_features, params, mode)
        results["oos"]["overnight_only"] = simulate_single_session(
            oos_panel, oos_features, params, "full", "overnight"
        )
        results["oos"]["equal_weight_buy_and_hold"] = equal_weight_control(
            oos_panel, oos_start, full_end
        )

    for year in (2020, 2022):
        row = _yearly_returns(panel, features, params, "full", year)
        if row:
            results["stress_paths"][str(year)] = row

    # explicit gap to the 35% floor, using full-window net OOS as the headline
    cagr = results["oos"].get("spanning_full", results["full"]["spanning_full"])["cagr"]
    results["gap_to_35pct"] = 0.35 - cagr

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
