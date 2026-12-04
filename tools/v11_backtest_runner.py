#!/usr/bin/env python3
"""Deterministic real-data walk-forward runner for V11 versus V10.1.

Reads the committed Yahoo snapshots, runs the in-sample (2010-2018) and
out-of-sample (2019-2026) windows for both engines at the same capital, and
prints a single metrics table.  It never touches the network, the database, a
broker, or the live V10.1 strategy module.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import (
    V11_REAL_TICKERS,
    V11SimConfig,
    feed_from_snapshot,
    head_to_head,
    load_yahoo_bars,
    load_yahoo_snapshot,
    run_walk_forward,
)
from trading.services.strategy_v11 import DEFAULT_V11_CONFIG, resolve_config
from trading.services.v10_simulator import V10Feed, V10SimConfig, V10Simulator

DEFAULT_START = date(2010, 1, 4)
DEFAULT_SPLIT = date(2019, 1, 1)
DEFAULT_END = date(2026, 12, 2)
DEFAULT_CAPITAL = Decimal("250000")
V10_TICKERS: Tuple[str, ...] = ("QQQ", "SPY", "TQQQ", "QLD", "BIL")

# Published real-data baselines, used only when the V10.1 comparison cache is
# absent.  With data/yahoo_v10/ present the runner computes these itself.
V10_REFERENCE: Dict[str, Dict[str, float]] = {
    "in_sample": {"cagr_pct": 27.28, "sharpe": 0.84, "max_drawdown_pct": 47.74},
    "out_of_sample": {"cagr_pct": 29.48, "sharpe": 0.82, "max_drawdown_pct": 39.56},
}


def _v11_profile(name: str) -> Dict[str, Any]:
    from trading.services import strategy_v11 as sv

    if name == "baseline":
        return resolve_config(DEFAULT_V11_CONFIG)
    constant = getattr(sv, f"V11_{name.upper()}_CONFIG", None)
    if constant is None:
        raise SystemExit(f"unknown V11 profile {name!r}")
    return resolve_config(constant)


def _row(window: str, engine: str, metrics: Mapping[str, Any], trades: Optional[int]) -> str:
    return (
        f"{window:<14} {engine:<7} {float(metrics['cagr_pct']):>9.2f}% "
        f"{float(metrics['sharpe']):>7.2f} {float(metrics['max_drawdown_pct']):>8.2f}% "
        f"{('' if trades is None else str(trades)):>7} "
        f"{float(metrics['final_equity']):>14,.0f}"
    )


def _v10_bars(data_dir: Path, v10_dir: Path) -> Optional[Dict[str, Any]]:
    bars = load_yahoo_bars(data_dir, ("QQQ", "SPY"))
    if v10_dir.is_dir():
        bars.update(load_yahoo_bars(v10_dir, ("TQQQ", "QLD", "BIL")))
    if not all(ticker in bars for ticker in V10_TICKERS):
        return None
    return bars


def _run_v10(
    bars: Mapping[str, Any],
    start: date,
    split: date,
    end: date,
    capital: Decimal,
) -> Tuple[Any, Any]:
    feed = V10Feed(bars)
    in_sample = V10Simulator(
        feed,
        V10SimConfig(
            initial_capital=capital,
            start=start,
            end=split - timedelta(days=1),
        ),
    ).run()
    out_of_sample = V10Simulator(
        feed,
        V10SimConfig(initial_capital=capital, start=split, end=end),
    ).run()
    return in_sample, out_of_sample


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data/yahoo")
    parser.add_argument("--v10-data-dir", default="data/yahoo_v10")
    parser.add_argument("--profile", default="baseline", help="baseline or a V11_<NAME>_CONFIG profile")
    parser.add_argument("--start", default=DEFAULT_START.isoformat())
    parser.add_argument("--split", default=DEFAULT_SPLIT.isoformat())
    parser.add_argument("--end", default=DEFAULT_END.isoformat())
    parser.add_argument("--capital", default=str(DEFAULT_CAPITAL))
    args = parser.parse_args(argv)

    start = date.fromisoformat(args.start)
    split = date.fromisoformat(args.split)
    end = date.fromisoformat(args.end)
    capital = Decimal(args.capital)

    data_dir = Path(args.data_dir)
    snapshot = load_yahoo_snapshot(str(data_dir), tickers=V11_REAL_TICKERS)
    config = _v11_profile(args.profile)
    feed = feed_from_snapshot(snapshot, config)
    v11 = run_walk_forward(
        feed,
        split,
        V11SimConfig(
            initial_capital=capital,
            start=start,
            end=end,
            strategy_config=config,
        ),
        start=start,
        end=end,
    )

    v10_bars = _v10_bars(data_dir, Path(args.v10_data_dir))
    v10_is = v10_oos = None
    v10_source = "reference"
    if v10_bars is not None:
        v10_is, v10_oos = _run_v10(v10_bars, start, split, end, capital)
        v10_source = "computed"

    print(
        f"V11 profile: {args.profile} | window {start} .. {end} | split {split} | "
        f"capital ${capital:,.0f}"
    )
    print(
        f"{'Window':<14} {'Engine':<7} {'CAGR':>10} {'Sharpe':>7} "
        f"{'MaxDD':>9} {'Trades':>7} {'Final equity':>14}"
    )
    print("-" * 76)
    print(_row("In-sample", "V11", v11.in_sample.metrics, len(v11.in_sample.trades)))
    if v10_is is not None:
        print(_row("In-sample", "V10.1", v10_is.metrics, len(v10_is.trades)))
    else:
        print(_row("In-sample", "V10.1*", V10_REFERENCE["in_sample"], None))
    print(_row("Out-of-sample", "V11", v11.out_of_sample.metrics, len(v11.out_of_sample.trades)))
    if v10_oos is not None:
        print(_row("Out-of-sample", "V10.1", v10_oos.metrics, len(v10_oos.trades)))
    else:
        print(_row("Out-of-sample", "V10.1*", V10_REFERENCE["out_of_sample"], None))

    if v10_oos is not None:
        gate = head_to_head(v11.out_of_sample, v10_oos, max_drawdown_limit=0.30)
        print(
            f"\nGate vs V10.1 ({v10_source}): eligible={gate.eligible} "
            f"CAGR={gate.v11_cagr:.2f} vs {gate.v10_cagr:.2f} | "
            f"Sharpe={gate.v11_sharpe:.2f} vs {gate.v10_sharpe:.2f} | "
            f"MaxDD={gate.v11_max_drawdown:.2f}% (limit {gate.drawdown_limit:.0f}%)"
        )
        if gate.reasons:
            print("Reasons: " + ", ".join(gate.reasons))
    else:
        ref = V10_REFERENCE["out_of_sample"]
        v11_oos = v11.out_of_sample.metrics
        ok_cagr = float(v11_oos["cagr_pct"]) > ref["cagr_pct"]
        ok_sharpe = float(v11_oos["sharpe"]) >= 0.86
        ok_dd = float(v11_oos["max_drawdown_pct"]) <= 30.0
        print(
            f"\nGate vs V10.1 ({v10_source}, cache missing): "
            f"CAGR>{ref['cagr_pct']:.2f}%={ok_cagr} "
            f"Sharpe>=0.86={ok_sharpe} MaxDD<=30%={ok_dd}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
