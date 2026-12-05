#!/usr/bin/env python3
"""Real-data walk-forward runner for Strategy V11 with stock + ETF universes.

The runner never trades and never touches credentials.  It only loads the
pinned Yahoo snapshots that live in the repository, builds the point-in-time
feed and prints the in-sample / out-of-sample gate.

Universes
---------
``etf``    the original 17 US ETF snapshot in ``data/yahoo`` (reproducible
           V11 baseline).
``stock``  the large-cap stock snapshot in ``data/yahoo_stocks`` plus SPY from
           the ETF snapshot, used only as the market-regime series.
``all``    both snapshots together: 17 ETFs + every stock CSV.
``2010``   the point-in-time 2010 S&P 500 sample in ``data/yahoo_2010`` plus
           SPY from the ETF snapshot.  Delisted names without Yahoo history
           drop out, so residual survivorship bias remains.

The ``stock`` / ``all`` stock list is today's large-cap set, so those runs
carry full survivorship bias.  The numbers are research diagnostics, not an
investable index.

``--data-dir`` points the stock side at any other directory of Yahoo CSVs,
which must include a ``sectors.json`` map.

Usage
-----
    python tools/v11_backtest_runner.py --universe all
    python tools/v11_backtest_runner.py --universe etf --output /tmp/etf.json
    python tools/v11_backtest_runner.py --universe 2010
    python tools/v11_backtest_runner.py --universe stock --data-dir data/yahoo_2010
    python tools/v11_backtest_runner.py --universe all --config-json '{"target_positions": 12}'

The default split is 2019-01-01.  The gate mirrors the V11 promotion rule:
out-of-sample CAGR >= 29.48 %, Sharpe >= 0.86, max drawdown <= 30 %, and
in-sample CAGR >= 7.90 % (the ETF baseline).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import (  # noqa: E402
    SyntheticSnapshot,
    V11_REAL_SECTORS,
    V11SimConfig,
    feed_from_snapshot,
    load_yahoo_snapshot,
    run_walk_forward,
)

DEFAULT_START = date(2010, 1, 4)
DEFAULT_SPLIT = date(2019, 1, 1)
DEFAULT_END = date(2026, 12, 2)
DEFAULT_CAPITAL = Decimal("250000")

# The V10.1 reference is the locked figure from docs/strategy_v11_backtest.md,
# produced from the same cost model and date window.  The local worktree does
# not commit the TQQQ/QLD/BIL comparison cache, so the gate uses those pinned
# numbers instead of re-downloading data.
V10_1_REFERENCE = {
    "in_sample": {"cagr_pct": 27.28, "sharpe": 0.84, "max_drawdown_pct": 47.74},
    "out_of_sample": {"cagr_pct": 29.48, "sharpe": 0.82, "max_drawdown_pct": 39.56},
}
GATE = {
    "in_sample_cagr_pct": 7.90,
    "out_of_sample_cagr_pct": 29.48,
    "out_of_sample_sharpe": 0.86,
    "out_of_sample_max_drawdown_pct": 30.0,
}


def _stock_sectors(stock_dir: Path) -> Dict[str, str]:
    path = stock_dir / "sectors.json"
    if not path.exists():
        raise SystemExit(f"missing {path}")
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, Mapping):
        raise SystemExit(f"{path} must contain a ticker -> sector object")
    return {str(ticker): str(sector) for ticker, sector in payload.items()}


def _merge(*snapshots: SyntheticSnapshot) -> SyntheticSnapshot:
    bars: Dict[str, Any] = {}
    sectors: Dict[str, str] = {}
    membership: Dict[str, Any] = {}
    quality: Dict[str, Mapping[str, Any]] = {}
    for snapshot in snapshots:
        bars.update(snapshot.bars)
        sectors.update(snapshot.sectors)
        membership.update(snapshot.membership)
        quality.update(snapshot.quality)
    if not bars:
        raise SystemExit("empty universe after merge")
    return SyntheticSnapshot(
        bars=bars,
        sectors=sectors,
        membership=membership,
        quality=quality,
        start=min(series[0].date for series in bars.values() if series),
        end=max(series[-1].date for series in bars.values() if series),
        seed=0,
    )


def load_universe(name: str, *, etf_dir: Path, stock_dir: Path) -> SyntheticSnapshot:
    name = name.lower()
    if name not in {"etf", "stock", "all", "2010"}:
        raise SystemExit("--universe must be etf|stock|all|2010")
    etf = load_yahoo_snapshot(etf_dir)
    if name == "etf":
        return etf

    stock = load_yahoo_snapshot(stock_dir)
    # The loader defaults every non-ETF name to "ETF"; overwrite the stock
    # sectors with sectors.json so the 25 % sector cap is meaningful.
    sectors = _stock_sectors(stock_dir)
    sectors = {
        ticker: sectors.get(ticker, stock.sectors.get(ticker, "Unknown"))
        for ticker in stock.bars
    }
    stock = SyntheticSnapshot(
        bars=stock.bars,
        sectors=sectors,
        membership=stock.membership,
        quality=stock.quality,
        start=stock.start,
        end=stock.end,
        seed=0,
    )
    if name in {"stock", "2010"}:
        # SPY is the regime series only; exclude_tickers keeps it out of the
        # candidate ranking.  Without it the feed has no market clock.
        regime = {key: etf.bars[key] for key in ("SPY",) if key in etf.bars}
        if not regime:
            raise SystemExit("SPY regime series missing from data/yahoo")
        regime_sectors = {key: V11_REAL_SECTORS.get(key, "ETF") for key in regime}
        regime_membership = {key: etf.membership[key] for key in regime}
        return _merge(
            SyntheticSnapshot(
                bars=regime,
                sectors=regime_sectors,
                membership=regime_membership,
                quality={},
                start=etf.start,
                end=etf.end,
                seed=0,
            ),
            stock,
        )
    return _merge(etf, stock)


def evaluate(result: Any) -> Dict[str, Any]:
    ins = result.in_sample.metrics
    oos = result.out_of_sample.metrics
    checks = {
        "in_sample_cagr": float(ins["cagr_pct"]) >= GATE["in_sample_cagr_pct"],
        "out_of_sample_cagr": float(oos["cagr_pct"]) >= GATE["out_of_sample_cagr_pct"],
        "out_of_sample_sharpe": float(oos["sharpe"]) >= GATE["out_of_sample_sharpe"],
        "out_of_sample_max_drawdown": float(oos["max_drawdown_pct"])
        <= GATE["out_of_sample_max_drawdown_pct"],
    }
    return {
        "in_sample": dict(ins),
        "out_of_sample": dict(oos),
        "v10_1_reference": V10_1_REFERENCE,
        "gate": GATE,
        "checks": checks,
        "eligible": all(checks.values()),
    }


def _stability(curve: Any, initial: float) -> Dict[str, Any]:
    rows = list(curve or ())
    if not rows:
        return {}
    final = float(rows[-1]["equity"])
    total_pnl = final - initial
    first_half_end = None
    for row in rows:
        if row["date"].year <= 2022:
            first_half_end = float(row["equity"])
        else:
            break
    if first_half_end is None:
        first_half_end = initial
    half1 = first_half_end - initial
    half2 = final - first_half_end
    per_year: Dict[str, float] = {}
    previous = initial
    for row in rows:
        year = str(row["date"].year)
        equity = float(row["equity"])
        per_year[year] = per_year.get(year, 0.0) + (equity - previous)
        previous = equity
    shares = {
        year: (pnl / total_pnl * 100.0 if total_pnl else 0.0)
        for year, pnl in per_year.items()
    }
    half1_share = half1 / total_pnl * 100.0 if total_pnl else 0.0
    half2_share = half2 / total_pnl * 100.0 if total_pnl else 0.0
    max_year_share = max(shares.values()) if shares else 0.0
    return {
        "total_pnl": round(total_pnl, 2),
        "half_2019_2022_pnl": round(half1, 2),
        "half_2023_2026_pnl": round(half2, 2),
        "half_2019_2022_share_pct": round(half1_share, 2),
        "half_2023_2026_share_pct": round(half2_share, 2),
        "half_2023_2026_share_within_70": half2_share <= 70.0 + 1e-9,
        "both_halves_positive": half1 > 0 and half2 > 0,
        "per_year_pnl": {year: round(pnl, 2) for year, pnl in per_year.items()},
        "per_year_share_pct": {year: round(value, 2) for year, value in shares.items()},
        "max_year_share_pct": round(max_year_share, 2),
        "max_year_share_within_50": max_year_share <= 50.0 + 1e-9,
    }



def _session_attribution(result: Any, feed: Any) -> Dict[str, Any]:
    """Split the OOS P&L into overnight (prev close->open) and intraday (open->close).

    This is a post-processing diagnostic over the simulator's own trade and
    equity records; it never changes a fill or invents a bar.  Costs are
    charged to the intraday leg so ``overnight + intraday_net`` reconciles to
    the recorded equity change.
    """
    trades_by_date: Dict[Any, list] = {}
    for trade in result.trades:
        trades_by_date.setdefault(trade["date"], []).append(trade)
    positions: Dict[str, int] = {}
    prior_close: Dict[str, float] = {}
    by_year: Dict[str, Dict[str, Any]] = {}
    totals = {"overnight_pnl": 0.0, "intraday_pnl": 0.0, "costs": 0.0, "net_pnl": 0.0}
    previous_equity = float(result.initial_capital)
    max_error = 0.0
    for row in result.equity_curve:
        session = row["date"]
        year = str(session.year)
        bucket = by_year.setdefault(
            year,
            {
                "overnight_pnl": 0.0,
                "intraday_pnl": 0.0,
                "costs": 0.0,
                "net_pnl": 0.0,
                "sessions": 0,
                "max_abs_reconcile_error": 0.0,
            },
        )
        overnight = 0.0
        for ticker, quantity in positions.items():
            if quantity == 0:
                continue
            bar = feed.bar(ticker, session)
            prior = prior_close.get(ticker)
            if bar is None or prior is None or bar.open <= 0:
                continue
            overnight += float(quantity) * (float(bar.open) - prior)
        costs = 0.0
        for trade in trades_by_date.get(session, ()):
            ticker = str(trade["ticker"])
            quantity = int(trade["quantity"])
            sign = 1 if str(trade["side"]) == "BUY" else -1
            positions[ticker] = positions.get(ticker, 0) + sign * quantity
            costs += float(trade.get("fees", 0.0)) + float(trade.get("slippage", 0.0))
        intraday = 0.0
        for ticker, quantity in positions.items():
            if quantity == 0:
                continue
            bar = feed.bar(ticker, session)
            if bar is None or bar.open <= 0 or bar.close <= 0:
                continue
            intraday += float(quantity) * (float(bar.close) - float(bar.open))
        for ticker in list(positions):
            bar = feed.bar(ticker, session)
            if bar is not None and bar.close > 0:
                prior_close[ticker] = float(bar.close)
        net = overnight + intraday - costs
        equity = float(row["equity"])
        error = abs((equity - previous_equity) - net)
        max_error = max(max_error, error)
        previous_equity = equity
        bucket["overnight_pnl"] += overnight
        bucket["intraday_pnl"] += intraday
        bucket["costs"] += costs
        bucket["net_pnl"] += net
        bucket["sessions"] += 1
        bucket["max_abs_reconcile_error"] = max(
            float(bucket["max_abs_reconcile_error"]), error
        )
        totals["overnight_pnl"] += overnight
        totals["intraday_pnl"] += intraday
        totals["costs"] += costs
        totals["net_pnl"] += net
    gross = totals["overnight_pnl"] + totals["intraday_pnl"]
    return {
        "method": "prev_close_to_open = overnight; open_to_close = intraday; costs on intraday",
        "totals": {
            **{key: round(value, 2) for key, value in totals.items()},
            "gross_pnl": round(gross, 2),
            "overnight_share_of_gross_pct": round(
                totals["overnight_pnl"] / gross * 100.0, 2
            )
            if gross
            else 0.0,
            "max_abs_reconcile_error": round(max_error, 4),
        },
        "by_year": {
            year: {
                key: (round(value, 2) if isinstance(value, float) else value)
                for key, value in bucket.items()
            }
            for year, bucket in sorted(by_year.items())
        },
    }


def run(
    *,
    universe: str,
    start: date = DEFAULT_START,
    split: date = DEFAULT_SPLIT,
    end: date = DEFAULT_END,
    config_overrides: Optional[Mapping[str, Any]] = None,
    session_attribution: bool = False,
    etf_dir: Path = ROOT / "data" / "yahoo",
    stock_dir: Path = ROOT / "data" / "yahoo_stocks",
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    universe = universe.lower()
    if data_dir is not None:
        stock_dir = Path(data_dir)
    elif universe == "2010":
        stock_dir = ROOT / "data" / "yahoo_2010"
    point_in_time_universe = universe == "2010" or stock_dir.name == "yahoo_2010"
    snapshot = load_universe(universe, etf_dir=etf_dir, stock_dir=stock_dir)
    extra = str((config_overrides or {}).get("defensive_ticker") or "").strip()
    if extra and extra not in snapshot.bars:
        etf = load_yahoo_snapshot(etf_dir)
        if extra in etf.bars:
            snapshot = _merge(
                snapshot,
                SyntheticSnapshot(
                    bars={extra: etf.bars[extra]},
                    sectors={extra: V11_REAL_SECTORS.get(extra, "ETF")},
                    membership={extra: etf.membership[extra]},
                    quality={},
                    start=etf.start,
                    end=etf.end,
                    seed=0,
                ),
            )
    feed = feed_from_snapshot(snapshot)
    strategy_config = dict(feed.config)
    if config_overrides:
        strategy_config.update(dict(config_overrides))
    result = run_walk_forward(
        feed,
        split,
        V11SimConfig(
            initial_capital=DEFAULT_CAPITAL,
            start=start,
            end=end,
            strategy_config=strategy_config,
        ),
        start=start,
        end=end,
    )
    payload = evaluate(result)
    payload.update(
        {
            "universe": universe,
            "data_dir": str(stock_dir),
            "point_in_time_universe": point_in_time_universe,
            "custom_snapshot": data_dir is not None,
            "survivorship_bias": universe != "etf",
            "start": start.isoformat(),
            "split": split.isoformat(),
            "end": end.isoformat(),
            "tickers": sorted(snapshot.bars),
            "strategy_config": {
                key: value
                for key, value in strategy_config.items()
                if key
                in {
                    "min_positions",
                    "target_positions",
                    "max_positions",
                    "max_position_weight",
                    "max_sector_weight",
                    "max_gross",
                    "margin_limit",
                    "assumed_correlation",
                    "kelly_fraction",
                    "kelly_cap",
                    "min_position_vol",
                    "min_weight",
                    "min_price",
                    "min_dollar_volume",
                    "min_history",
                    "cash_only",
                    "vol_target",
                    "vol_cap",
                    "momentum_windows",
                    "momentum_weights",
                    "momentum_scale",
                    "momentum_clip",
                    "momentum_acceleration_weight",
                    "factor_weights",
                    "rebalance_sessions",
                    "selection_rebalance_sessions",
                    "weighting",
                    "rank_metric",
                    "rank_decay",
                    "trend_gate",
                    "trend_gate_return",
                    "trend_gate_returns",
                    "overnight_drift_gate",
                    "overnight_drift_window",
                    "defensive_ticker",
                    "max_names_per_sector",
                    "selection_rank_buffer",
                    "tactical_enabled",
                    "tactical_weight",
                    "tactical_rule",
                    "tactical_positions",
                    "tactical_rebalance_sessions",
                    "tactical_hold_sessions",
                    "tactical_stop_pct",
                    "tactical_max_names_per_sector",
                    "derisk_drawdown",
                    "halt_drawdown",
                    "recovery_drawdown",
                    "breaker_derisk_gross",
                    "breaker_review_sessions",
                    "regime_steps",
                    "regime_extreme_vol",
                    "regime_extreme_distance",
                    "atr_window",
                    "atr_stop_multiple",
                    "trailing_stop_pct",
                    "max_entry_loss_pct",
                    "pyramid_thresholds",
                    "pyramid_add_fraction",
                    "exclude_tickers",
                }
            },
            "diagnostics": result.out_of_sample.diagnostics,
            "yearly": {
                "in_sample": result.in_sample.yearly,
                "out_of_sample": result.out_of_sample.yearly,
            },
            "costs": {
                "in_sample": result.in_sample.costs,
                "out_of_sample": result.out_of_sample.costs,
            },
            "regimes": {
                "in_sample": result.in_sample.regime_attribution,
                "out_of_sample": result.out_of_sample.regime_attribution,
            },
            "stability": _stability(
                result.out_of_sample.equity_curve,
                float(result.out_of_sample.initial_capital),
            ),
        }
    )
    if session_attribution:
        payload["session_attribution"] = _session_attribution(
            result.out_of_sample, feed
        )
    return payload


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--universe",
        default="all",
        choices=("etf", "stock", "all", "2010"),
        help="etf = pinned ETF snapshot; stock = today's large caps; "
        "all = ETFs + stocks; 2010 = point-in-time 2010 S&P 500 sample",
    )
    parser.add_argument(
        "--data-dir",
        default="",
        help="override the stock snapshot directory (e.g. data/yahoo_2010)",
    )
    parser.add_argument("--start", default=DEFAULT_START.isoformat())
    parser.add_argument("--split", default=DEFAULT_SPLIT.isoformat())
    parser.add_argument("--end", default=DEFAULT_END.isoformat())
    parser.add_argument(
        "--config-json",
        default="{}",
        help="JSON object merged over the V11 strategy config",
    )
    parser.add_argument("--output", default="", help="write the full JSON payload here")
    parser.add_argument(
        "--session-attribution",
        action="store_true",
        help="split the OOS P&L into overnight and intraday components",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)
    overrides = json.loads(args.config_json or "{}")
    if not isinstance(overrides, Mapping):
        raise SystemExit("--config-json must be a JSON object")
    payload = run(
        universe=args.universe,
        start=date.fromisoformat(args.start),
        split=date.fromisoformat(args.split),
        end=date.fromisoformat(args.end),
        config_overrides=overrides,
        session_attribution=args.session_attribution,
        data_dir=Path(args.data_dir) if args.data_dir else None,
    )
    if args.output:
        Path(args.output).write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(
        f"{payload['universe']:5s} "
        f"IS CAGR {payload['in_sample']['cagr_pct']:6.2f}% "
        f"Sharpe {payload['in_sample']['sharpe']:.2f} | "
        f"OOS CAGR {payload['out_of_sample']['cagr_pct']:6.2f}% "
        f"Sharpe {payload['out_of_sample']['sharpe']:.2f} "
        f"MaxDD {payload['out_of_sample']['max_drawdown_pct']:5.2f}% | "
        f"{'ELIGIBLE' if payload['eligible'] else 'rejected'}"
    )
    if payload.get("point_in_time_universe"):
        print(
            f"Caveat: point-in-time 2010 snapshot ({payload['data_dir']}); delisted "
            "names without Yahoo history drop out, so residual survivorship bias "
            "remains. These numbers are not an investable index."
        )
    elif payload.get("custom_snapshot"):
        print(
            f"Caveat: custom stock snapshot ({payload['data_dir']}); it may carry "
            "survivorship bias and is not an investable index without checking "
            "its point-in-time membership."
        )
    elif payload.get("survivorship_bias"):
        print(
            "Caveat: stock list is today's large-cap set; these numbers carry "
            "survivorship bias and are not an investable index."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
