#!/usr/bin/env python3
"""Run the one a-priori V18 composite configuration and print an honest report."""

from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.v18_composite_engine import V18Config, load_feed, run_window  # noqa: E402

START = date(2011, 1, 3)
SPLIT = date(2019, 1, 1)
END = date(2026, 12, 2)


def summary(result):
    m = result.metrics
    return {
        "start": result.start.isoformat(),
        "end": result.end.isoformat(),
        "sessions": result.sessions,
        "cagr_pct": m["cagr_pct"],
        "sharpe": m["sharpe"],
        "sortino": m["sortino"],
        "max_drawdown_pct": m["max_drawdown_pct"],
        "volatility_pct": m["volatility_pct"],
        "total_return_pct": m["total_return_pct"],
        "turnover_annualized": m["turnover_annualized"],
        "max_gross_leverage": m["max_gross_leverage"],
        "avg_gross_leverage": m["avg_gross_leverage"],
        "avg_names": m["avg_names"],
        "trades": m["trades"],
        "win_rate_pct": m["win_rate_pct"],
        "profit_factor": m["profit_factor"],
        "costs": result.costs,
        "yearly": result.yearly,
        "diagnostics": result.diagnostics,
    }


def main():
    feed = load_feed()
    cfg = V18Config()
    full = run_window(feed, START, END, cfg)
    ins = run_window(feed, START, date(2018, 12, 31), cfg)
    oos = run_window(feed, SPLIT, END, cfg)
    folds = [
        ("fold1_2011_2014", date(2011, 1, 3), date(2014, 12, 31)),
        ("fold2_2015_2018", date(2015, 1, 1), date(2018, 12, 31)),
        ("fold3_2019_2022", date(2019, 1, 1), date(2022, 12, 31)),
        ("fold4_2023_2026", date(2023, 1, 1), END),
    ]
    fold_results = {}
    for name, start, end in folds:
        fold_results[name] = summary(run_window(feed, start, end, cfg))

    # Monte Carlo: 21-session block bootstrap of the OOS daily returns.
    values = [float(row["equity"]) for row in oos.equity_curve]
    daily = [values[i] / values[i - 1] - 1.0 for i in range(1, len(values))]
    rng = np.random.default_rng(18)
    block = 21
    paths = 1000
    cagrs = []
    dds = []
    finals = []
    n = len(daily)
    for _ in range(paths):
        sampled = []
        while len(sampled) < n:
            start = int(rng.integers(0, max(1, n - block + 1)))
            sampled.extend(daily[start : start + block])
        sampled = sampled[:n]
        equity = 250000.0
        peak = equity
        max_dd = 0.0
        for ret in sampled:
            equity *= 1.0 + ret
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak)
        years = max(len(sampled), 1) / 252.0
        cagr = (equity / 250000.0) ** (1.0 / years) - 1.0 if equity > 0 else -1.0
        cagrs.append(cagr * 100.0)
        dds.append(max_dd * 100.0)
        finals.append(equity)
    cagrs = np.asarray(cagrs)
    dds = np.asarray(dds)
    mc = {
        "paths": paths,
        "block_sessions": block,
        "seed": 18,
        "cagr_pct": {
            "p05": round(float(np.percentile(cagrs, 5)), 2),
            "p25": round(float(np.percentile(cagrs, 25)), 2),
            "median": round(float(np.percentile(cagrs, 50)), 2),
            "p75": round(float(np.percentile(cagrs, 75)), 2),
            "p95": round(float(np.percentile(cagrs, 95)), 2),
        },
        "max_drawdown_pct": {
            "p05": round(float(np.percentile(dds, 5)), 2),
            "median": round(float(np.percentile(dds, 50)), 2),
            "p95": round(float(np.percentile(dds, 95)), 2),
        },
        "prob_cagr_ge_40": round(float((cagrs >= 40.0).mean()), 4),
        "prob_dd_le_25": round(float((dds <= 25.0).mean()), 4),
        "median_final_equity": round(float(np.percentile(finals, 50)), 2),
    }

    payload = {
        "config": {
            "start": START.isoformat(),
            "split": SPLIT.isoformat(),
            "end": END.isoformat(),
            "universe": "17 real ETFs in data/yahoo; data/yahoo_div absent",
            "initial_capital": 250000,
            "top_n": cfg.top_n,
            "score": {"ret126": cfg.score_w126, "ret63": cfg.score_w63, "trend": cfg.score_wtrend},
            "name_floor": cfg.name_floor,
            "name_cap": cfg.name_cap,
            "sector_cap": cfg.sector_cap,
            "vol_target": cfg.vol_target,
            "gross_cap": cfg.gross_cap,
            "ladder_gross": list(cfg.ladder_gross),
            "pyramid_add_fraction": cfg.pyramid_add_fraction,
            "breakeven_gain": cfg.breakeven_gain,
            "chandelier_atr_multiple": cfg.chandelier_atr_multiple,
            "hard_stop_pct": cfg.hard_stop_pct,
        },
        "full": summary(full),
        "in_sample": summary(ins),
        "out_of_sample": summary(oos),
        "folds": fold_results,
        "monte_carlo": mc,
        "comparison": {
            "v10_1": {"cagr_pct": 29.48, "max_drawdown_pct": 39.56},
            "blend": {"cagr_pct": 24.26, "max_drawdown_pct": 24.95},
            "trend": {"cagr_pct": 16.8, "max_drawdown_pct": 23.0},
        },
    }
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
