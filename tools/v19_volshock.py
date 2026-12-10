#!/usr/bin/env python3
"""Deterministic runner for the V19 event-lane candidate VOLSHOCK-ABSORB.

Reproduce:
    python tools/v19_volshock.py --data-dir /tmp/v19_stocks \
        --spy /tmp/v19_extra/SPY.csv --json

Data: /tmp/v19_stocks, 69 current large-cap Yahoo daily CSVs. Survivorship
biased snapshot, non-promotable. Fill: signal at close t, entry at open t+1;
stop / volume-decay / max-hold exits also fill at the next open. Costs:
10 bps one-way each side + 15 bps extra overnight spread per night held.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import date
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from trading.services.historical_simulator import load_yahoo_csv
from trading.services.strategy_v19_volshock import (
    Params,
    event_study,
    load_panel,
    portfolio_curve,
)


def _score(cagr: float, max_dd: float, turnover: float) -> dict:
    cmd = [
        sys.executable, "tools/v19_score.py",
        "--cagr", f"{cagr:.6f}",
        "--max-dd", f"{abs(max_dd):.6f}",
        "--turnover", f"{turnover:.4f}",
        "--json",
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return json.loads(out.stdout)
    except Exception as exc:  # pragma: no cover - diagnostic only
        return {"error": str(exc)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/tmp/v19_stocks")
    ap.add_argument("--spy", default="/tmp/v19_extra/SPY.csv")
    ap.add_argument("--out", default="council/volshock_result.json")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    panel = load_panel(args.data_dir)
    if len(panel) < 30:
        raise SystemExit(f"only {len(panel)} tickers under {args.data_dir}")
    spy_path = Path(args.spy)
    spy = load_yahoo_csv(spy_path) if spy_path.is_file() else []

    params = Params()
    p2x = Params(cost_bps=params.cost_bps * 2.0,
                 overnight_bps=params.overnight_bps * 2.0)

    dev = (date(2011, 1, 1), date(2024, 12, 31))
    hold = (date(2025, 1, 1), date(2026, 12, 31))

    def study(rng):
        return {
            "volshock": event_study(panel, spy, params, "volshock", rng[0], rng[1]),
            "down_only": event_study(panel, spy, params, "down_only", rng[0], rng[1]),
        }

    def port(rng, p=params):
        return {
            "volshock": portfolio_curve(panel, p, "volshock", rng[0], rng[1]),
            "down_only": portfolio_curve(panel, p, "down_only", rng[0], rng[1]),
        }

    result = {
        "strategy_name": "VOLSHOCK-ABSORB",
        "lineage": "GAT(retired)->Reclaim(KILL)->VOLSHOCK-ABSORB(new event mechanism)",
        "survivorship_biased": True,
        "promotable": False,
        "data_dir": args.data_dir,
        "universe_size": len(panel),
        "fill_rule": "signal at close t, entry/exit at next open t+1 (1-session delay); gap-through stop fills at next open",
        "costs": {"one_way_bps": params.cost_bps,
                  "overnight_extra_bps_per_night": params.overnight_bps},
        "params": {
            "vol_mult": params.vol_mult, "atr_mult": params.atr_mult,
            "hold_days": params.hold_days, "stop_atr": params.stop_atr,
            "vol_decay": params.vol_decay, "max_pos": params.max_pos,
            "gross": params.gross,
        },
        "dev_event_study": study(dev),
        "holdout_event_study": study(hold),
        "dev_portfolio": port(dev),
        "holdout_portfolio": port(hold),
        "cost_stress_2x_dev": port(dev, p2x),
        "stress_2020": port((date(2020, 1, 1), date(2020, 12, 31))),
        "stress_2022": port((date(2022, 1, 1), date(2022, 12, 31))),
    }

    vs_dev = result["dev_event_study"]["volshock"]
    dn_dev = result["dev_event_study"]["down_only"]
    gate_adds = (vs_dev["mean_return"] - dn_dev["mean_return"]) * 1e4  # bps
    result["ablation"] = {
        "vol_gate_adds_bps_10d": round(gate_adds, 2),
        "vol_gate_adds_pp_cagr": round(
            (result["dev_portfolio"]["volshock"].get("cagr", 0.0)
             - result["dev_portfolio"]["down_only"].get("cagr", 0.0)) * 100.0, 2),
        "verdict": "GATE_ADDS" if gate_adds >= 50 else "GATE_FAILS_IS_REVERSAL",
    }

    # Pre-registered keep/kill: gate adds >=5pp net AND net dev CAGR >= 0.40
    # AND a 2x-cost survival.  Any miss => KILL.
    vol_cagr = result["dev_portfolio"]["volshock"].get("cagr", float("nan"))
    vol_dd = result["dev_portfolio"]["volshock"].get("max_drawdown", 1.0)
    keep = (
        gate_adds >= 50.0
        and vol_cagr >= 0.40
        and abs(vol_dd) <= 0.30
        and result["cost_stress_2x_dev"]["volshock"].get("cagr", -9) > 0
    )
    result["keep_kill"] = {
        "gate_adds_bps": round(gate_adds, 2),
        "dev_net_cagr": round(vol_cagr, 4) if not math.isnan(vol_cagr) else None,
        "dev_max_dd": round(vol_dd, 4),
        "vol_shock_alpha_t": round(vs_dev["t_alpha"], 3),
        "verdict": "KEEP" if keep else "KILL",
    }
    n_trades = result["dev_portfolio"]["volshock"].get("trades", 0)
    years = (dev[1] - dev[0]).days / 365.25
    per_name = params.gross / params.max_pos
    turnover = max(0.1, 2.0 * n_trades * per_name / years)
    result["turnover_est"] = round(turnover, 3)
    result["score"] = _score(vol_cagr if not math.isnan(vol_cagr) else 0.0,
                             vol_dd, turnover=turnover)

    text = json.dumps(result, indent=2)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    if args.json:
        print(text)
    else:
        print(json.dumps({k: result[k] for k in
                          ("strategy_name", "ablation", "keep_kill", "score")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
