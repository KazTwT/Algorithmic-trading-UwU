#!/usr/bin/env python3
"""Deterministic runner for V19 event/flow lane: Reclaim.

Reproduce the build gate:
    python tools/v19_reclaim.py --out council/concentrated_result.json

Reproduce a code-path selftest (SYNTHETIC data, not evidence):
    python tools/v19_reclaim.py --selftest

Real run only if point-in-time as-filed data exists:
    python tools/v19_reclaim.py \
        --fsds /tmp/v19_fsds/fsds_repurchases.csv \
        --membership /tmp/v19_fsds/membership.csv \
        --out council/concentrated_result.json

No data is downloaded. If the PIT files are absent the runner writes a
DATA_BLOCKED artifact and exits 0; it never fabricates a survivor-proxy
backtest.
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trading.services.historical_simulator import V11Bar
from trading.services.strategy_v19_gat import load_panel
from trading.services.strategy_v19_reclaim import (
    Filing,
    Params,
    always_long_control,
    simulate,
)

FSDS_COLUMNS = [
    "ticker",
    "cik",
    "accession",
    "accepted_utc",
    "period_end",
    "form",
    "repurchase_usd",
    "shares_repurchased",
    "shares_outstanding",
]
MEMBERSHIP_COLUMNS = ["ticker", "start", "end"]


def _blocked(out: Path, data_dir: Path, fsds: Path, membership: Path) -> dict:
    return {
        "lineage": "Reclaim",
        "status": "DATA_BLOCKED",
        "stage": "A",
        "promotable": False,
        "survivorship_biased": True,
        "data_dir": str(data_dir),
        "required_files": {
            "fsds": {
                "path": str(fsds),
                "exists": fsds.is_file(),
                "columns": FSDS_COLUMNS,
                "rules": [
                    "accepted_utc is the SEC acceptance timestamp; only rows with"
                    " accepted_utc <= decision_time may be read",
                    "period_end is the reported fiscal period",
                    "no restated companyfacts; use as-filed FSDS only",
                    "shares_outstanding from the same accession"
                    " (dei:EntityCommonStockSharesOutstanding)",
                ],
            },
            "membership": {
                "path": str(membership),
                "exists": membership.is_file(),
                "columns": MEMBERSHIP_COLUMNS,
                "rules": ["dated start/end; no forward-filled membership"],
            },
        },
        "why_blocked": (
            "The tree contains no point-in-time as-filed SEC FSDS panel and no"
            " dated membership file. Running on the 69-name current-survivor"
            " snapshot would be a forward-filled, survivor-selected proxy and is"
            " inadmissible evidence."
        ),
        "frozen_run": {
            "dev": ["2011-01-01", "2024-12-31"],
            "holdout": ["2025-01-01", "2026-12-31"],
            "fill": "signal at close t, fill at next open t+1 (1-session delay)",
            "cost_bps_one_way": 10.0,
            "overnight_extra_bps": 15.0,
            "cost_stress": 2.0,
            "gross_cap": 0.90,
        },
        "keep_if_all": {
            "after_tax_net_oos_cagr": ">= 0.406923 at <= 0.30 max drawdown (C/D >= 1.389)",
            "worst_day": ">= -0.06",
            "worst_month": ">= -0.12",
            "flow_alpha_net": ">= +0.05 t >= 2 vs both always-long and static yield-sort",
            "ablation": "each component adds return or drawdown protection after costs",
            "cost_stress": "must survive 2x; a 2x-cost fail is final",
        },
        "falsifier": (
            "If the PIT panel is unbuildable from free sources, Reclaim dies"
            " with no backtest. If runnable and net after-tax OOS CAGR < 0.406923,"
            " or C/D < 1.389, or flow alpha over buyback-only/always-long < 5pp at"
            " t < 2, or 2x-cost fails, kill."
        ),
        "score_reference": {
            "command": "python tools/v19_score.py --cagr <measured> --max-dd <measured>"
            " --turnover <annual> --json",
            "last_measured": {
                "cagr": -0.0904,
                "max_dd": 0.497,
                "after_tax_path_a": 0.0,
                "after_tax_path_b": 50299.09,
                "required_cagr": 0.4167,
                "note": "GAT, retired; shown only as the honest score baseline",
            },
        },
        "no_23_5_history": (
            "No continuous 23/5 history exists; the session-spanning arm charges"
            " the overnight extra spread per close->open held and remains a"
            " structural hypothesis."
        ),
    }


def _parse_fsds(path: Path) -> list[Filing]:
    out: list[Filing] = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            accepted = date.fromisoformat(row["accepted_utc"][:10])
            out.append(
                Filing(
                    ticker=row["ticker"].strip().upper(),
                    accepted=accepted,
                    period_end=date.fromisoformat(row["period_end"][:10]),
                    repurchase_usd=float(row["repurchase_usd"] or 0.0),
                    shares_repurchased=float(row["shares_repurchased"] or 0.0),
                    shares_outstanding=float(row["shares_outstanding"] or 0.0),
                    accession=row.get("accession", ""),
                )
            )
    out.sort(key=lambda x: (x.accepted, x.ticker))
    return out


def _parse_membership(path: Path):
    out = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            start = date.fromisoformat(row["start"]) if row["start"] else None
            end = date.fromisoformat(row["end"]) if row.get("end") else None
            out.setdefault(row["ticker"].strip().upper(), []).append((start, end))
    return out


def _summ(r) -> dict:
    return {
        "cagr": r.cagr,
        "max_drawdown": r.max_drawdown,
        "worst_day": r.worst_day,
        "worst_month": r.worst_month,
        "trades": r.trades,
        "avg_hold_days": r.avg_hold_days,
        "overnight_pnl": r.overnight_pnl,
        "intraday_pnl": r.intraday_pnl,
        "final_equity": r.final_equity,
    }


def _synthetic_selftest() -> dict:
    """Exercise the state machine. SYNTHETIC -- never evidence."""
    rng = random.Random(17)
    tickers = ["AAA", "BBB", "CCC", "DDD", "EEE"]
    start = date(2015, 1, 2)
    days = []
    d = start
    while len(days) < 420:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)

    panel = {}
    prices = {}
    for k, t in enumerate(tickers):
        px = 50.0 + 10 * k
        bars = []
        for day in days:
            o = px * (1 + rng.uniform(-0.005, 0.005))
            c = o * (1 + rng.uniform(-0.01, 0.012))
            bars.append(
                V11Bar(day, o, max(o, c) * 1.01, min(o, c) * 0.99, c,
                       int(rng.uniform(5e6, 2e7)))
            )
            px = c
        panel[t] = bars
        prices[t] = bars

    filings = []
    for t in tickers:
        for m in range(4):
            accepted = days[80 + m * 70]
            filings.append(
                Filing(
                    ticker=t,
                    accepted=accepted,
                    period_end=accepted - timedelta(days=10),
                    repurchase_usd=rng.uniform(2e7, 2e8),
                    shares_repurchased=rng.uniform(1e5, 2e6),
                    shares_outstanding=1e9,
                )
            )
    filings.sort(key=lambda x: x.accepted)
    membership = {t: [(None, None)] for t in tickers}

    p = Params(max_hold_days=60)
    strat = simulate(panel, filings, membership, p, start=days[0], end=days[-1])
    ctrl = always_long_control(panel, membership, p, start=days[0], end=days[-1])
    p2 = Params(max_hold_days=60, cost_bps=20.0, overnight_bps=30.0)
    stress = simulate(panel, filings, membership, p2, start=days[0], end=days[-1])
    return {
        "lineage": "Reclaim",
        "status": "SYNTHETIC_SELFTEST",
        "evidence": False,
        "promotable": False,
        "note": "Synthetic data exercises entry/exit/sizing/risk code paths only.",
        "strategy": _summ(strat),
        "always_long_control": _summ(ctrl),
        "cost_stress_2x": _summ(stress),
        "deterministic": _summ(strat) == _summ(
            simulate(panel, filings, membership, p, start=days[0], end=days[-1])
        ),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/tmp/v19_stocks")
    ap.add_argument("--fsds", default="/tmp/v19_fsds/fsds_repurchases.csv")
    ap.add_argument("--membership", default="/tmp/v19_fsds/membership.csv")
    ap.add_argument("--out", default="council/concentrated_result.json")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    if args.selftest:
        result = _synthetic_selftest()
        out.write_text(json.dumps(result, indent=2))
        print(json.dumps(result, indent=2))
        return 0

    data_dir = Path(args.data_dir)
    fsds = Path(args.fsds)
    membership_path = Path(args.membership)

    if not (fsds.is_file() and membership_path.is_file()):
        result = _blocked(out, data_dir, fsds, membership_path)
        out.write_text(json.dumps(result, indent=2))
        print(
            json.dumps(
                {
                    "status": result["status"],
                    "lineage": result["lineage"],
                    "fsds_exists": fsds.is_file(),
                    "membership_exists": membership_path.is_file(),
                    "out": str(out),
                },
                indent=2,
            )
        )
        return 0

    if not data_dir.is_dir():
        raise SystemExit(f"no stock snapshot at {data_dir}")

    panel = load_panel(data_dir)
    filings = _parse_fsds(fsds)
    membership = _parse_membership(membership_path)
    params = Params()

    dev_start, dev_end = date(2011, 1, 1), date(2024, 12, 31)
    ho_start, ho_end = date(2025, 1, 1), date(2026, 12, 31)
    dev = simulate(panel, filings, membership, params, start=dev_start, end=dev_end)
    ho = simulate(panel, filings, membership, params, start=ho_start, end=ho_end)
    ctrl = always_long_control(panel, membership, params, start=ho_start, end=ho_end)
    p2 = Params(cost_bps=20.0, overnight_bps=30.0)
    ho_2x = simulate(panel, filings, membership, p2, start=ho_start, end=ho_end)
    # 23/5 arm: same rules, no overnight extra spread (intraday-only compare)
    ho_intraday = simulate(
        panel, filings, membership, params, start=ho_start, end=ho_end,
        charge_overnight=False,
    )
    result = {
        "lineage": "Reclaim",
        "status": "RUN",
        "stage": "A",
        "promotable": False,
        "survivorship_biased": True,
        "window": {"dev": [str(dev_start), str(dev_end)],
                   "holdout": [str(ho_start), str(ho_end)]},
        "costs": {"one_way_bps": params.cost_bps,
                  "overnight_extra_bps": params.overnight_bps,
                  "stress": 2.0},
        "dev": _summ(dev),
        "holdout": _summ(ho),
        "holdout_always_long": _summ(ctrl),
        "holdout_cost_stress_2x": _summ(ho_2x),
        "holdout_no_overnight_charge": _summ(ho_intraday),
        "note": "Measured only on claimed PIT files; verify provenance before use.",
    }
    out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
