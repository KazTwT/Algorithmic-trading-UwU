"""Leverage and margin simulation for the validated INSIDER champion.

Answers the only question that matters for a 30% target: how much exposure is
required, and would the account have survived 2011-2024 without a margin call?

Mechanics:
  * Reg T style: max 2x, maintenance 25% of assets, financing on the borrowed
    part at FIN_RATE per year (default 6%).
  * Monthly compounding on assets; if equity falls below maintenance * assets,
    the account is force-liquidated and the run ends at 0.
  * Reports CAGR, max drawdown of equity, worst equity/assets ratio and whether
    a call occurred, for a grid of exposures.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cluster_backtest import load_fundamentals, load_insiders, load_prices  # noqa: E402
from insider_lab import after_tax, run_variant  # noqa: E402

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = (
    "data/sec_insiders/insider_purchases_clean.csv.gz",
    "data/sec_insiders/insider_purchases.csv.gz",
)

DEV = ("2011-06-30", "2021-12-31")
HOLDOUT = ("2022-01-01", "2024-12-31")
FULL = ("2011-06-30", "2024-12-31")


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def simulate_leverage(months, curve, exposure, fin_rate, maintenance, cash_yield, turnover_annual=1.0):
    """Return CAGR, max DD, min equity ratio, dates and whether a margin call happened."""
    equity = 1.0
    peak = 1.0
    dd = 0.0
    min_ratio = 1.0
    min_ratio_idx = 0
    called = False
    call_idx = None
    monthly_fin = fin_rate / 12.0
    monthly_cash = cash_yield / 12.0

    for i in range(1, len(curve)):
        r = curve[i] / curve[i - 1] - 1.0
        assets = equity * exposure
        borrowed = assets - equity
        pnl = assets * r
        interest = borrowed * monthly_fin
        idle_cash = max(0.0, 1.0 - exposure)
        carry = equity * idle_cash * monthly_cash
        equity = equity + pnl - interest + carry
        assets = equity + borrowed

        if assets > 0:
            ratio = equity / assets
            if ratio < min_ratio:
                min_ratio = ratio
                min_ratio_idx = i
            if ratio < maintenance:
                called = True
                call_idx = i
                equity = 0.0
                break
        if equity <= 0:
            called = True
            call_idx = i
            equity = 0.0
            break
        peak = max(peak, equity)
        dd = min(dd, equity / peak - 1.0)

    if months is not None and len(months) >= 2:
        years = max((months[-1] - months[0]).days / 365.25, 1.0 / 12.0)
    else:
        years = max((len(curve) - 1) / 12.0, 1.0 / 12.0)
    if equity <= 0:
        cagr = -1.0
    else:
        cagr = equity ** (1.0 / years) - 1.0

    def _fmt_dt(idx):
        if months is None or idx is None or idx >= len(months):
            return None
        ts = months[idx]
        return ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)

    score_payload = {}
    if not called:
        score_payload = after_tax(
            {
                "cagr": float(cagr),
                "max_drawdown": float(dd),
                "turnover_annual": float(turnover_annual),
            }
        )
    return {
        "exposure": exposure,
        "cagr": float(cagr),
        "max_drawdown": float(dd),
        "min_equity_ratio": float(min_ratio),
        "min_equity_date": _fmt_dt(min_ratio_idx),
        "margin_call": called,
        "margin_call_date": _fmt_dt(call_idx),
        "terminal": float(equity),
        "after_tax": score_payload,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--champion", default="results/insider_champion.json")
    parser.add_argument("--fin-rate", type=float, default=0.06)
    parser.add_argument("--maintenance", type=float, default=0.25)
    parser.add_argument("--cash-yield", type=float, default=0.03)
    parser.add_argument("--out", default="results/insider_leverage.json")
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

    champion = json.loads(Path(args.champion).read_text(encoding="utf-8"))
    variant = {
        key: champion.get(key)
        for key in (
            "buyers",
            "window_days",
            "top_n",
            "hold_months",
            "min_mcap",
            "max_mcap",
            "roic_min",
            "stop_loss",
            "cash",
            "max_per_sector",
            "max_positions",
        )
    }

    windows = {"dev": DEV, "holdout": HOLDOUT, "full": FULL}
    grid = [1.0, 1.25, 1.3, 1.35, 1.4, 1.5, 1.75, 2.0]
    windows_out: dict[str, dict] = {}
    result: dict[str, object] = {"windows": windows_out}

    for name, (start, end) in windows.items():
        metrics, curve_series = run_variant(
            variant, prices, fundamentals, insiders,
            pd.Timestamp(start), pd.Timestamp(end), 0.003,
            return_curve=True,
        )
        months = list(curve_series.index)
        curve = list(curve_series)
        windows_out[name] = {
            "base": {
                "cagr": metrics["cagr"],
                "max_drawdown": metrics["max_drawdown"],
                "turnover_annual": metrics["turnover_annual"],
                "avg_names": metrics["avg_names"],
                "after_tax": after_tax(metrics),
            },
            "grid": [
                simulate_leverage(
                    months, curve, exposure,
                    args.fin_rate, args.maintenance, args.cash_yield,
                    turnover_annual=metrics["turnover_annual"],
                )
                for exposure in grid
            ],
        }
        print(f"[lev] {name}: base {metrics['cagr']:.2%} / {metrics['max_drawdown']:.2%}")
        for row in windows_out[name]["grid"]:
            print(
                f"  {row['exposure']:.2f}x  cagr {row['cagr']*100:6.2f}%  "
                f"dd {row['max_drawdown']*100:6.1f}%  min equity {row['min_equity_ratio']*100:5.1f}% "
                f"({row['min_equity_date']})  call {row['margin_call']}"
            )

    result.update(
        {
            "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "insiders_source": str(insider_path),
            "insiders_rows": int(len(insiders)),
            "params": {
                "fin_rate": args.fin_rate,
                "maintenance": args.maintenance,
                "cash_yield": args.cash_yield,
                "champion": champion.get("name"),
            },
            "variant": variant,
        }
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
