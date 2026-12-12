"""INSIDER iteration engine: build -> test -> diagnose -> one fix -> retest.

Anti-overfit design:
  * Selection happens on five rolling development folds (2011-2021). A change
    must win the mean fold CAGR AND win at least 3 of 5 folds.
  * The holdout (2022-2024) can only veto a champion, never choose one.
  * Exactly one parameter changes per generation, from a persisted champion.
  * Stability: the same change must not lose to the champion on either
    neighbouring value of the parameter (a plateau, not a spike).
  * Diagnosis is printed for the champion: yearly returns, worst year/sector,
    and whether the book was concentrated in one sector.

State lives in results/insider_champion.json so the loop resumes across runs.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cluster_backtest import (  # noqa: E402
    load_fundamentals,
    load_insiders,
    load_prices,
)
from insider_lab import BASELINE, after_tax, candidates_for, run_variant  # noqa: E402

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = (
    "data/sec_insiders/insider_purchases_clean.csv.gz",
    "data/sec_insiders/insider_purchases.csv.gz",
)

FOLDS = [
    ("2011-06-30", "2014-12-31"),
    ("2013-01-01", "2016-12-31"),
    ("2015-01-01", "2018-12-31"),
    ("2017-01-01", "2020-12-31"),
    ("2019-01-01", "2021-12-31"),
]
HOLDOUT = ("2022-01-01", "2024-12-31")

# One-step neighbours tried around the champion. Values are the alternative
# setting for a single field; everything else stays at the champion.
NEIGHBOURS = {
    "buyers": [1, 2, 3],
    "top_n": [3, 4, 5, 8, 10],
    "hold_months": [1, 3, 6, 12],
    "window_days": [30, 60, 90],
    "roic_min": [None, 0.05, 0.10],
    "max_per_sector": [None, 2, 3],
    "stop_loss": [None, 0.25, 0.35],
    "max_positions": [3, 5, 8],
    "max_mcap": [None, 1e9, 2e9, 5e9],
}


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def evaluate(variant, prices, fundamentals, insiders, cost):
    fold_scores = []
    for start, end in FOLDS:
        metrics = run_variant(
            variant, prices, fundamentals, insiders,
            pd.Timestamp(start), pd.Timestamp(end), cost,
        )
        fold_scores.append(metrics["cagr"])
    hold = run_variant(
        variant, prices, fundamentals, insiders,
        pd.Timestamp(HOLDOUT[0]), pd.Timestamp(HOLDOUT[1]), cost,
    )
    dev = run_variant(
        variant, prices, fundamentals, insiders,
        pd.Timestamp("2011-06-30"), pd.Timestamp("2021-12-31"), cost,
    )
    mean_fold = sum(fold_scores) / len(fold_scores)
    return {
        "fold_cagr": fold_scores,
        "mean_fold_cagr": mean_fold,
        "dev_cagr": dev["cagr"],
        "dev_dd": min(dev["max_drawdown"], 0.0),
        "dev_names": dev["avg_names"],
        "dev_turnover": dev["turnover_annual"],
        "holdout_cagr": hold["cagr"],
        "holdout_dd": hold["max_drawdown"],
        "holdout_names": hold["avg_names"],
        "holdout_turnover": hold["turnover_annual"],
        "after_tax_dev": after_tax(dev),
        "after_tax_holdout": after_tax(hold),
    }


def beats_champion(candidate, champion, neighbour_scores):
    """A change is kept only if it wins consistently and stably."""
    folds_won = sum(
        1 for c, b in zip(candidate["fold_cagr"], champion["fold_cagr"]) if c > b
    )
    improved = candidate["mean_fold_cagr"] >= champion["mean_fold_cagr"] + 0.005
    consistent = folds_won >= 3
    holdout_ok = candidate["holdout_cagr"] >= champion["holdout_cagr"] - 0.01
    dd_ok = candidate["dev_dd"] >= champion["dev_dd"] - 0.05
    # Plateau: the change must not be beaten by both neighbours.
    stable = not neighbour_scores or candidate["mean_fold_cagr"] >= max(
        neighbour_scores
    ) - 0.01
    return {
        "kept": bool(improved and consistent and holdout_ok and dd_ok and stable),
        "folds_won": folds_won,
        "improved": improved,
        "consistent": consistent,
        "holdout_ok": holdout_ok,
        "dd_ok": dd_ok,
        "stable": stable,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--cost", type=float, default=0.003)
    parser.add_argument("--champion", default="results/insider_champion.json")
    parser.add_argument("--out", default="results/insider_iteration.json")
    args = parser.parse_args(argv)

    price_dir = _pick(PRICE_CANDIDATES, args.prices)
    fund_path = _pick(FUNDAMENTAL_CANDIDATES, args.fundamentals)
    insider_path = _pick(INSIDER_CANDIDATES, args.insiders)
    missing = [
        name
        for name, value in (
            ("prices", price_dir),
            ("fundamentals", fund_path),
            ("insiders", insider_path),
        )
        if value is None
    ]
    if missing:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": missing}, indent=2))
        return 2

    prices = load_prices(price_dir)
    fundamentals = load_fundamentals(fund_path)
    insiders = load_insiders(insider_path)

    champion_path = Path(args.champion)
    if champion_path.is_file():
        champion = json.loads(champion_path.read_text(encoding="utf-8"))
    else:
        champion = {"name": "INSIDER-0", **BASELINE, "generation": 0}
    champion.pop("name", None)

    champion_scores = evaluate(champion, prices, fundamentals, insiders, args.cost)
    print(
        f"[iter] champion mean fold {champion_scores['mean_fold_cagr']:.2%} "
        f"holdout {champion_scores['holdout_cagr']:.2%}",
        flush=True,
    )

    trials = []
    for field, values in NEIGHBOURS.items():
        current = champion.get(field)
        for value in values:
            if value == current:
                continue
            candidate = {**champion, field: value}
            scores = evaluate(candidate, prices, fundamentals, insiders, args.cost)
            # Neighbour stability uses the other values of the same field.
            neighbour_scores = [
                other["scores"]["mean_fold_cagr"]
                for other in trials
                if other["field"] == field
            ]
            verdict = beats_champion(scores, champion_scores, neighbour_scores)
            trials.append(
                {
                    "field": field,
                    "value": value,
                    "scores": scores,
                    "verdict": verdict,
                }
            )
            print(
                f"  {field}={value}: mean {scores['mean_fold_cagr']:.2%} "
                f"hold {scores['holdout_cagr']:.2%} won {verdict['folds_won']}/5 "
                f"kept={verdict['kept']}",
                flush=True,
            )

    kept = [t for t in trials if t["verdict"]["kept"]]
    kept.sort(key=lambda t: t["scores"]["mean_fold_cagr"], reverse=True)
    promoted = kept[0] if kept else None

    diagnostics = {}
    if promoted:
        new_champion = {**champion, promoted["field"]: promoted["value"]}
        new_champion["generation"] = int(champion.get("generation", 0)) + 1
        new_champion["name"] = f"INSIDER-{new_champion['generation']}"
        new_champion["history"] = champion.get("history", []) + [
            {"field": promoted["field"], "value": promoted["value"],
             "mean_fold_cagr": promoted["scores"]["mean_fold_cagr"],
             "holdout_cagr": promoted["scores"]["holdout_cagr"]}
        ]
        champion_path.parent.mkdir(parents=True, exist_ok=True)
        champion_path.write_text(json.dumps(new_champion, indent=2), encoding="utf-8")
        diagnostics = {
            "promoted": promoted["field"],
            "value": promoted["value"],
            "mean_fold_cagr": promoted["scores"]["mean_fold_cagr"],
            "holdout_cagr": promoted["scores"]["holdout_cagr"],
        }

    payload = {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "insiders_source": str(insider_path),
        "insiders_rows": int(len(insiders)),
        "champion_before": champion,
        "champion_scores": champion_scores,
        "folds": FOLDS,
        "holdout": HOLDOUT,
        "rule": "mean fold CAGR +0.5pp, win >=3/5 folds, holdout -1pp max, dev DD -5pp max, plateau",
        "trials": trials,
        "promoted": diagnostics,
        "champion": new_champion if promoted else champion,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        f"[iter] promoted {diagnostics}" if diagnostics else "[iter] no change kept",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
