"""Diagnose the event-study vs portfolio gap, referee ablations, and survivorship.

Covers every suspect and referee-verdict diagnostic step in one deterministic pass:
  1) Reconcile original 139 event-study cohorts (2011-06..2022-12) across raw
     vs cleaned SEC Form 4 panels and naive vs tail-verified Yahoo CSV loaders.
  2) Identify swapped Yahoo CSVs and extreme 12m benchmark return contributors.
  3) Correct insider_lab's same-bar lookahead return attribution bug (causal=True
     vs causal=False).
  4) Reproduce INSIDER-3 under identical legacy inputs before introducing filters.
  5) Isolate single exclusions (price swap fix, zip re-ingest, PIPE footnotes
     only, Direct-ownership D only, single-owner only, Acquired A only, all
     filters, causal timing, plus separate pre-tax vs after-tax reporting).
  6) Test 30-50 concurrent position diversification alongside an explicit SEC vs
     /tmp/v19_sp1500 survivorship audit (delisted/failed coverage check).
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from insider_mechanism1 import (  # noqa: E402
    FOOTNOTE_EXCLUSION_PATTERNS,
    _footnote_mask,
    _select_adjclose_and_volume,
    load_extended_insiders,
    load_fundamentals,
    load_legacy_insiders,
    run_cluster_event_study,
)

PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")
FUNDAMENTAL_CANDIDATES = ("data/sec_fundamentals/annual.csv",)
INSIDER_CANDIDATES = (
    "data/sec_insiders/insider_purchases_clean.csv.gz",
    "data/sec_insiders/insider_purchases.csv.gz",
)
RAW_INSIDER_CANDIDATES = ("data/sec_insiders/insider_purchases.csv.gz",)
ZIPS_CANDIDATES = ("data/sec_insiders/_zips",)
QUARTERS_CANDIDATES = ("data/sec_insiders/quarters",)

DEV_WINDOW = ("2011-06-30", "2021-12-31")
HOLDOUT_WINDOW = ("2022-01-01", "2024-12-31")
FOLDS = (
    ("2011-06-30", "2014-12-31"),
    ("2013-01-01", "2016-12-31"),
    ("2015-01-01", "2018-12-31"),
    ("2017-01-01", "2020-12-31"),
    ("2019-01-01", "2021-12-31"),
)

DEFAULT_VARIANTS: list[dict[str, Any]] = [
    {
        "name": "DIV-30-FUND",
        "buyers": 2,
        "window_days": 60,
        "top_n": 30,
        "max_positions": 30,
        "hold_months": 12,
        "use_fundamentals": True,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "DIV-40-FUND",
        "buyers": 2,
        "window_days": 60,
        "top_n": 40,
        "max_positions": 40,
        "hold_months": 12,
        "use_fundamentals": True,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "DIV-50-FUND",
        "buyers": 2,
        "window_days": 60,
        "top_n": 50,
        "max_positions": 50,
        "hold_months": 12,
        "use_fundamentals": True,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "DIV-30-BROAD",
        "buyers": 2,
        "window_days": 60,
        "top_n": 30,
        "max_positions": 30,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
    {
        "name": "DIV-40-BROAD",
        "buyers": 2,
        "window_days": 60,
        "top_n": 40,
        "max_positions": 40,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
    {
        "name": "DIV-50-BROAD",
        "buyers": 2,
        "window_days": 60,
        "top_n": 50,
        "max_positions": 50,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
    {
        "name": "DIV-40-BROAD-VALMCAP",
        "buyers": 2,
        "window_days": 60,
        "top_n": 40,
        "max_positions": 40,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "DIV-40-BROAD-6M",
        "buyers": 2,
        "window_days": 60,
        "top_n": 40,
        "max_positions": 40,
        "hold_months": 6,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
    {
        "name": "UNCAPPED-BROAD-12M",
        "buyers": 2,
        "window_days": 60,
        "top_n": None,
        "max_positions": None,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
]

ABLATION_SPECS: list[dict[str, Any]] = [
    {
        "name": "INSIDER-3-CHAMP",
        "buyers": 2,
        "window_days": 60,
        "top_n": 4,
        "max_positions": 3,
        "hold_months": 3,
        "use_fundamentals": True,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "INSIDER-3-LAB",
        "buyers": 2,
        "window_days": 90,
        "top_n": 10,
        "max_positions": None,
        "hold_months": 3,
        "use_fundamentals": True,
        "rank_by": "value_over_mcap",
        "min_price": 2.0,
    },
    {
        "name": "DIV-40-BROAD",
        "buyers": 2,
        "window_days": 60,
        "top_n": 40,
        "max_positions": 40,
        "hold_months": 12,
        "use_fundamentals": False,
        "rank_by": "buyers_then_value",
        "min_price": 2.0,
    },
]


def _pick(candidates: tuple[str, ...], explicit: str | None = None) -> Path | None:
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def load_monthly_prices(
    directory: Path,
    *,
    mode: str = "tail_verified",
    min_monthly_bars: int = 24,
) -> dict[str, pd.Series]:
    """Load month-end price series with configurable column-swap handling.

    Modes:
      - tail_verified: uses _select_adjclose_and_volume (default, bug-free)
      - legacy_10x: ee10d25 cluster_backtest heuristic (c6.median() > c4.median() * 10)
      - naive_col6: blindly reads cols[6] without swap detection (reproduces 93b5412 bug)
    """
    out, _ = _scan_price_directory(
        directory,
        mode=mode,
        min_monthly_bars=min_monthly_bars,
    )
    return out


def _scan_price_directory(
    directory: Path,
    *,
    mode: str = "tail_verified",
    min_monthly_bars: int = 24,
) -> tuple[dict[str, pd.Series], dict[str, Any]]:
    """Load monthly prices and collect exact Yahoo CSV column/date coverage stats."""
    out: dict[str, pd.Series] = {}
    total_csv = 0
    swapped_against_naive = []
    legacy_10x_mismatches = []
    end_dates: dict[str, pd.Timestamp] = {}
    start_dates: dict[str, pd.Timestamp] = {}

    for path in sorted(directory.glob("*.csv")):
        total_csv += 1
        ticker = path.stem.upper()
        try:
            frame = pd.read_csv(path, header=0)
        except (OSError, pd.errors.ParserError):
            continue
        if frame.shape[1] < 6 or len(frame) < 2:
            continue
        cols = list(frame.columns)
        primary = pd.to_numeric(frame[cols[4]], errors="coerce")
        if len(cols) >= 7:
            col_lower = {c.lower(): c for c in cols}
            c5 = pd.to_numeric(frame[cols[5]], errors="coerce")
            c6 = pd.to_numeric(frame[cols[6]], errors="coerce")
            adj_tv, _ = _select_adjclose_and_volume(primary, c5, c6, cols)
            med4 = primary.median()
            med6 = c6.median()
            adj_10x = (
                primary
                if pd.notna(med6) and pd.notna(med4) and med6 > med4 * 10.0
                else c6
            )
            naive_col = col_lower.get("adjclose", cols[6])
            naive_adj = pd.to_numeric(frame[naive_col], errors="coerce")

            tv_tail = adj_tv.dropna().tail(5).median()
            naive_med = naive_adj.median()
            if (
                pd.notna(tv_tail)
                and pd.notna(naive_med)
                and abs(float(naive_med) - float(tv_tail)) > max(abs(float(tv_tail)) * 2.0, 1.0)
            ):
                swapped_against_naive.append(ticker)
            c10x_tail = adj_10x.dropna().tail(5).median()
            if (
                pd.notna(tv_tail)
                and pd.notna(c10x_tail)
                and tv_tail > 0
                and abs(float(c10x_tail) - float(tv_tail)) / float(tv_tail) > 0.25
            ):
                legacy_10x_mismatches.append(ticker)

            if mode == "tail_verified":
                adj = adj_tv
            elif mode == "legacy_10x":
                adj = adj_10x
            elif mode == "naive_col6":
                adj = naive_adj
            else:
                raise ValueError(f"Unsupported price mode: {mode}")
        else:
            adj = primary

        dates = pd.to_datetime(frame[cols[0]], errors="coerce")
        series = pd.Series(adj.values, index=dates).dropna()
        series = series[~series.index.isna()]
        series = series[series > 0]
        series = series[~series.index.duplicated(keep="last")].sort_index()
        if series.empty:
            continue
        monthly = series.resample("ME").last().dropna()
        if len(monthly) >= min_monthly_bars:
            out[ticker] = monthly
            start_dates[ticker] = monthly.index[0]
            end_dates[ticker] = monthly.index[-1]

    meta = {
        "total_csv_files": total_csv,
        "loaded_tickers_ge_24m": len(out),
        "swapped_against_naive_col6_count": len(swapped_against_naive),
        "swapped_against_naive_col6_sample": swapped_against_naive[:20],
        "legacy_10x_mismatch_count": len(legacy_10x_mismatches),
        "legacy_10x_mismatch_tickers": legacy_10x_mismatches[:20],
        "start_dates": start_dates,
        "end_dates": end_dates,
    }
    return out, meta


def _latest_fundamentals(fundamentals: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    eligible = fundamentals[fundamentals["filed"] <= as_of]
    if eligible.empty:
        return eligible
    return eligible.sort_values(["ticker", "filed"]).groupby("ticker").tail(1).set_index("ticker")


def select_candidates(
    as_of: pd.Timestamp,
    insiders: pd.DataFrame,
    fundamentals: pd.DataFrame,
    prices: dict[str, pd.Series],
    spec: dict[str, Any],
) -> list[tuple[str, float]]:
    """Select ranked (ticker, score) cluster candidates using only data <= as_of."""
    start = as_of - pd.Timedelta(days=int(spec.get("window_days", 60)))
    recent = insiders[(insiders["filing_date"] > start) & (insiders["filing_date"] <= as_of)]
    if recent.empty:
        return []
    clusters = (
        recent.groupby("ticker")
        .agg(distinct_buyers=("owner_cik", "nunique"), insider_value=("value", "sum"))
        .reset_index()
    )
    clusters = clusters[clusters["distinct_buyers"] >= int(spec.get("buyers", 2))]
    if clusters.empty:
        return []

    use_fund = bool(spec.get("use_fundamentals", True))
    rank_by = str(spec.get("rank_by", "value_over_mcap"))
    need_fund = use_fund or rank_by == "value_over_mcap"
    fund = (
        _latest_fundamentals(fundamentals, as_of)
        if (need_fund and not fundamentals.empty)
        else pd.DataFrame()
    )
    if use_fund and fund.empty:
        return []

    min_price = float(spec.get("min_price", 2.0))
    roic_min = spec.get("roic_min")
    rows: list[dict[str, Any]] = []
    for _, cl in clusters.iterrows():
        ticker = str(cl["ticker"])
        series = prices.get(ticker)
        if series is None or as_of not in series.index:
            continue
        price = float(series.loc[as_of])
        if price < min_price or not math.isfinite(price):
            continue

        mcap: float | None = None
        sector = "UNKNOWN"
        if not fund.empty and ticker in fund.index:
            frow = fund.loc[ticker]
            shares = frow.get("shares")
            sector = str(frow.get("sector") or "UNKNOWN")
            if shares is not None and math.isfinite(float(shares)) and float(shares) > 0:
                mcap = float(shares) * price
            if use_fund:
                cfo = frow.get("cfo")
                net_debt = frow.get("net_debt")
                ebitda = frow.get("ebitda")
                nopat = frow.get("nopat")
                ic = frow.get("invested_capital")
                if not all(
                    v is not None and math.isfinite(float(v))
                    for v in (shares, cfo, net_debt, ebitda)
                ):
                    continue
                if float(shares) <= 0 or float(cfo) <= 0 or float(ebitda) <= 0:
                    continue
                if float(net_debt) / float(ebitda) >= 4.0:
                    continue
                if mcap is None or mcap < float(spec.get("min_mcap") or 0.0):
                    continue
                max_mcap = spec.get("max_mcap")
                if max_mcap and mcap > float(max_mcap):
                    continue
                if roic_min is not None:
                    roic = (
                        float(nopat) / float(ic)
                        if ic is not None and float(ic) > 0 and nopat is not None
                        else None
                    )
                    if roic is None or not math.isfinite(roic) or roic < float(roic_min):
                        continue
        elif use_fund:
            continue

        buyers = int(cl["distinct_buyers"])
        val = float(cl["insider_value"])
        if rank_by == "value_over_mcap":
            if mcap is None or mcap <= 0:
                continue
            score = val / mcap
        else:
            score = float(buyers) * 1e12 + val
        rows.append({"ticker": ticker, "score": score, "sector": sector})

    if not rows:
        return []
    frame = pd.DataFrame(rows).sort_values(["score", "ticker"], ascending=[False, True])
    top_n = spec.get("top_n")
    max_per_sector = spec.get("max_per_sector")
    if max_per_sector:
        chosen: list[tuple[str, float]] = []
        counts: dict[str, int] = {}
        for _, r in frame.iterrows():
            sec = str(r["sector"])
            if counts.get(sec, 0) >= int(max_per_sector):
                continue
            chosen.append((str(r["ticker"]), float(r["score"])))
            counts[sec] = counts.get(sec, 0) + 1
            if top_n is not None and len(chosen) >= int(top_n):
                break
        return chosen
    if top_n is not None:
        frame = frame.head(int(top_n))
    return list(zip(frame["ticker"], frame["score"]))


def run_portfolio(
    spec: dict[str, Any],
    prices: dict[str, pd.Series],
    fundamentals: pd.DataFrame,
    insiders: pd.DataFrame,
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    cost: float = 0.003,
    causal: bool = True,
) -> dict[str, Any]:
    """Run monthly cluster portfolio.

    When causal=True (no look-ahead): positions formed at `previous` (using
    data <= previous) earn the forward return `[previous, current]`.
    When causal=False (reproduces legacy insider_lab bug): positions formed at
    `current` earn the contemporaneous `[previous, current]` return.
    """
    months = list(pd.date_range(start, end, freq="ME"))
    if len(months) < 2:
        return {
            "cagr": 0.0,
            "gross_cagr": 0.0,
            "cost_drag_cagr": 0.0,
            "max_drawdown": 0.0,
            "worst_month": 0.0,
            "turnover_annual": 0.0,
            "avg_names": 0.0,
            "min_names": 0,
            "max_names": 0,
            "years": 0.0,
            "terminal": 1.0,
        }

    hold_months = int(spec.get("hold_months", 12))
    slot_cap = spec.get("max_positions")
    stop_loss = spec.get("stop_loss")
    invest = 1.0 - float(spec.get("cash") or 0.0)

    equity = [1.0]
    gross_equity = [1.0]
    turnovers: list[float] = []
    names: list[int] = []

    def _rebalance(
        as_of: pd.Timestamp,
        current_positions: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, dict[str, Any]], float]:
        scored = select_candidates(as_of, insiders, fundamentals, prices, spec)
        target = {t for t, _ in scored}
        score_map = dict(scored)

        nxt: dict[str, dict[str, Any]] = {}
        for ticker, state in current_positions.items():
            series = prices.get(ticker)
            px_now = float(series.loc[as_of]) if series is not None and as_of in series.index else None
            if (
                stop_loss is not None
                and px_now is not None
                and px_now <= state["entry"] * (1.0 - float(stop_loss))
            ):
                continue
            if ticker in target:
                nxt[ticker] = {
                    "entry": px_now or state["entry"],
                    "held": 0,
                    "score": score_map.get(ticker, state.get("score", 0.0)),
                }
            elif state["held"] + 1 < hold_months:
                nxt[ticker] = {
                    "entry": state["entry"],
                    "held": state["held"] + 1,
                    "score": state.get("score", 0.0),
                }
        for ticker in target:
            series = prices.get(ticker)
            px_now = float(series.loc[as_of]) if series is not None and as_of in series.index else None
            if px_now and ticker not in nxt:
                nxt[ticker] = {
                    "entry": px_now,
                    "held": 0,
                    "score": score_map.get(ticker, 0.0),
                }
        if slot_cap and len(nxt) > int(slot_cap):
            ranked = sorted(
                nxt.items(),
                key=lambda item: (item[1].get("score", 0.0), item[0]),
                reverse=True,
            )[: int(slot_cap)]
            nxt = dict(ranked)

        old = set(current_positions)
        new = set(nxt)
        to = len(new ^ old) / max(len(new | old), 1) if (new or old) else 0.0
        return nxt, to

    positions: dict[str, dict[str, Any]] = {}
    pending_entry_cost = 0.0
    if causal:
        positions, entry_to = _rebalance(months[0], {})
        pending_entry_cost = cost * entry_to
        turnovers.append(entry_to)

    for idx in range(1, len(months)):
        previous, current = months[idx - 1], months[idx]

        if not causal:
            positions, to = _rebalance(current, positions)
            step_cost = cost * to
            turnovers.append(to)
        else:
            step_cost = pending_entry_cost

        held = sorted(positions)
        if not held:
            equity.append(equity[-1] if not causal else equity[-1] * (1.0 - step_cost))
            gross_equity.append(gross_equity[-1])
            names.append(0)
        else:
            weight = invest / len(held)
            monthly = 0.0
            for ticker in held:
                series = prices.get(ticker)
                if series is None:
                    continue
                try:
                    a = float(series.asof(previous))
                    b = float(series.asof(current))
                except (KeyError, TypeError):
                    continue
                if a > 0 and b > 0:
                    monthly += weight * (b / a - 1.0)
            gross_val = gross_equity[-1] * (1.0 + monthly)
            net_val = equity[-1] * (1.0 + monthly) * (1.0 - step_cost)
            gross_equity.append(gross_val)
            equity.append(net_val)
            names.append(len(held))

        if causal and idx < len(months) - 1:
            positions, next_to = _rebalance(current, positions)
            pending_entry_cost = cost * next_to
            turnovers.append(next_to)

    curve = pd.Series(equity, index=months)
    gross_curve = pd.Series(gross_equity, index=months)
    years = max((months[-1] - months[0]).days / 365.25, 1.0 / 12.0)
    cagr = float(curve.iloc[-1] ** (1.0 / years) - 1.0) if curve.iloc[-1] > 0 else -1.0
    gross_cagr = (
        float(gross_curve.iloc[-1] ** (1.0 / years) - 1.0) if gross_curve.iloc[-1] > 0 else -1.0
    )
    dd = float((curve / curve.cummax() - 1.0).min())
    mrets = curve.pct_change().dropna()
    return {
        "cagr": cagr,
        "gross_cagr": gross_cagr,
        "cost_drag_cagr": gross_cagr - cagr,
        "max_drawdown": dd,
        "worst_month": float(mrets.min()) if not mrets.empty else 0.0,
        "turnover_annual": float(sum(turnovers) / years),
        "avg_names": float(sum(names) / max(len(names), 1)),
        "min_names": int(min(names)) if names else 0,
        "max_names": int(max(names)) if names else 0,
        "years": float(years),
        "terminal": float(curve.iloc[-1]),
    }


def run_after_tax_score(metrics: dict[str, Any]) -> dict[str, Any] | None:
    """Measure post-tax outcomes separately using tools/v19_score.py when available."""
    script = Path("tools/v19_score.py")
    if not script.is_file():
        return None
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--cagr",
            str(metrics["cagr"]),
            "--max-dd",
            str(abs(metrics["max_drawdown"])),
            "--turnover",
            str(max(metrics["turnover_annual"], 0.01)),
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        return None
    try:
        parsed = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    path_a = parsed.get("path_a_withdrawals", {})
    path_b = parsed.get("path_b_compound", {})
    gate = parsed.get("gate", {})
    term_b = path_b.get("terminal_after_tax")
    # Derive 20y implied compounding CAGR cleanly without conflating pretax vs after-tax
    cagr_b = (float(term_b) / 100_000.0) ** (1.0 / 20.0) - 1.0 if term_b and term_b > 0 else -1.0
    return {
        "path_a_ruin": path_a.get("ruin"),
        "path_a_terminal_after_tax": path_a.get("terminal_after_tax"),
        "path_b_terminal_after_tax": term_b,
        "path_b_implied_20y_after_tax_cagr": cagr_b,
        "gate_pass": gate.get("pass"),
    }


def run_equal_weight_universe(
    prices: dict[str, pd.Series],
    start: pd.Timestamp,
    end: pd.Timestamp,
    *,
    min_price: float = 2.0,
) -> dict[str, Any]:
    """Causal equal-weight monthly rebalanced universe benchmark over [start, end]."""
    months = list(pd.date_range(start, end, freq="ME"))
    if len(months) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "avg_names": 0.0, "terminal": 1.0}
    equity = [1.0]
    counts: list[int] = []
    for idx in range(1, len(months)):
        prev_m, curr_m = months[idx - 1], months[idx]
        rets: list[float] = []
        for series in prices.values():
            if prev_m not in series.index or curr_m not in series.index:
                continue
            a = float(series.loc[prev_m])
            b = float(series.loc[curr_m])
            if a >= min_price and b > 0:
                rets.append(b / a - 1.0)
        counts.append(len(rets))
        monthly = sum(rets) / len(rets) if rets else 0.0
        equity.append(equity[-1] * (1.0 + monthly))
    curve = pd.Series(equity, index=months)
    years = max((months[-1] - months[0]).days / 365.25, 1.0 / 12.0)
    return {
        "cagr": float(curve.iloc[-1] ** (1.0 / years) - 1.0),
        "max_drawdown": float((curve / curve.cummax() - 1.0).min()),
        "avg_names": float(sum(counts) / max(len(counts), 1)),
        "terminal": float(curve.iloc[-1]),
    }


def event_study_regime_audit(
    insiders: pd.DataFrame,
    prices: dict[str, pd.Series],
    *,
    buyers: int = 2,
    window_days: int = 60,
    horizon_months: int = 12,
    min_market_tickers: int = 50,
    min_event_tickers: int = 1,
) -> dict[str, Any]:
    """Measure 12m cluster excess split across DEV vs HOLDOUT plus missing-ticker attrition."""
    windows = {
        "matched_139_cohorts_2011_2022": ("2011-06-30", "2022-12-31"),
        "dev_formed_2011_2020": ("2011-06-30", "2020-12-31"),
        "dev_formed_2011_2021": ("2011-06-30", "2021-12-31"),
        "holdout_formed_2022_2023": ("2022-01-01", "2023-12-31"),
        "full_formed_2011_2023": ("2011-06-30", "2023-12-31"),
    }
    out: dict[str, Any] = {}
    for label, (s_str, e_str) in windows.items():
        end_ts = pd.Timestamp(e_str) + pd.DateOffset(months=horizon_months)
        months = list(pd.date_range(pd.Timestamp(s_str), end_ts, freq="ME"))
        last_form = pd.Timestamp(e_str)
        cohort_excess: list[float] = []
        raw_rets: list[float] = []
        bench_rets: list[float] = []
        total_clusters = 0
        priced_clusters = 0
        missing_price_clusters = 0

        for idx, month in enumerate(months):
            if month > last_form:
                break
            if idx + horizon_months >= len(months):
                continue
            future = months[idx + horizon_months]
            w_start = month - pd.Timedelta(days=window_days)
            recent = insiders[(insiders["filing_date"] > w_start) & (insiders["filing_date"] <= month)]
            if recent.empty:
                continue
            clusters = recent.groupby("ticker").agg(buyers=("owner_cik", "nunique")).reset_index()
            clusters = clusters[clusters["buyers"] >= buyers]
            if clusters.empty:
                continue

            mkt: list[float] = []
            for series in prices.values():
                if month in series.index and future in series.index:
                    a, b = float(series.loc[month]), float(series.loc[future])
                    if a > 0 and b > 0:
                        mkt.append(b / a - 1.0)
            if len(mkt) < min_market_tickers:
                continue
            bench = sum(mkt) / len(mkt)

            ev_rets: list[float] = []
            for ticker in clusters["ticker"]:
                total_clusters += 1
                series = prices.get(ticker)
                if series is None or month not in series.index or future not in series.index:
                    missing_price_clusters += 1
                    continue
                a, b = float(series.loc[month]), float(series.loc[future])
                if a > 0 and b > 0:
                    ev_rets.append(b / a - 1.0)
                    priced_clusters += 1
            if len(ev_rets) < min_event_tickers:
                continue
            raw_rets.extend(ev_rets)
            bench_rets.extend([bench] * len(ev_rets))
            cohort_excess.append(sum(ev_rets) / len(ev_rets) - bench)

        n = len(cohort_excess)
        mean_c = sum(cohort_excess) / n if n else None
        if n >= 3 and mean_c is not None:
            var = sum((x - mean_c) ** 2 for x in cohort_excess) / (n - 1)
            sem = math.sqrt(var / n)
            t_stat = mean_c / sem if sem > 0 else None
        else:
            t_stat = None
        out[label] = {
            "cohorts": n,
            "total_cluster_month_signals": total_clusters,
            "priced_events": priced_clusters,
            "missing_price_or_bar_events": missing_price_clusters,
            "missing_share": missing_price_clusters / total_clusters if total_clusters else None,
            "mean_event_12m_pct": (sum(raw_rets) / len(raw_rets) * 100.0) if raw_rets else None,
            "mean_universe_12m_pct": (
                (sum(bench_rets) / len(bench_rets) * 100.0) if bench_rets else None
            ),
            "cohort_mean_excess_pct": mean_c * 100.0 if mean_c is not None else None,
            "t_stat": t_stat,
        }
    return out


def _top_12m_benchmark_outliers(prices: dict[str, pd.Series], top_k: int = 12) -> list[dict[str, Any]]:
    """Find extreme single-ticker 12m returns across all monthly bars."""
    months = sorted({dt for s in prices.values() for dt in s.index})
    if len(months) < 13:
        return []
    records: list[dict[str, Any]] = []
    for idx in range(len(months) - 12):
        m, fut = months[idx], months[idx + 12]
        for ticker, s in prices.items():
            if m in s.index and fut in s.index:
                a, b = float(s.loc[m]), float(s.loc[fut])
                if a > 0 and b > 0:
                    ret = b / a - 1.0
                    if ret > 3.0:  # > +300% 12m return flag
                        records.append(
                            {
                                "ticker": ticker,
                                "start_month": m.strftime("%Y-%m-%d"),
                                "end_month": fut.strftime("%Y-%m-%d"),
                                "start_px": a,
                                "end_px": b,
                                "return_12m_pct": ret * 100.0,
                            }
                        )
    if not records:
        for idx in range(len(months) - 12):
            m, fut = months[idx], months[idx + 12]
            for ticker, s in prices.items():
                if m in s.index and fut in s.index:
                    a, b = float(s.loc[m]), float(s.loc[fut])
                    if a > 0 and b > 0:
                        records.append(
                            {
                                "ticker": ticker,
                                "start_month": m.strftime("%Y-%m-%d"),
                                "end_month": fut.strftime("%Y-%m-%d"),
                                "start_px": a,
                                "end_px": b,
                                "return_12m_pct": (b / a - 1.0) * 100.0,
                            }
                        )
    records.sort(key=lambda r: r["return_12m_pct"], reverse=True)
    return records[:top_k]


def _sec_cluster_coverage(
    insiders: pd.DataFrame,
    prices: dict[str, pd.Series],
    start: str,
    end: str,
    *,
    buyers: int = 2,
    window_days: int = 60,
) -> dict[str, Any]:
    """Audit how many SEC cluster ticker-months lack a price file or month bar."""
    months = list(pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="ME"))
    total = 0
    priced = 0
    missing_file = 0
    missing_bar = 0
    missing_counts: dict[str, int] = {}

    for m in months:
        w_start = m - pd.Timedelta(days=window_days)
        recent = insiders[(insiders["filing_date"] > w_start) & (insiders["filing_date"] <= m)]
        if recent.empty:
            continue
        clusters = recent.groupby("ticker").agg(buyers=("owner_cik", "nunique")).reset_index()
        clusters = clusters[clusters["buyers"] >= buyers]
        for ticker in clusters["ticker"]:
            t = str(ticker)
            total += 1
            s = prices.get(t)
            if s is None:
                missing_file += 1
                missing_counts[t] = missing_counts.get(t, 0) + 1
            elif m not in s.index or float(s.loc[m]) <= 0:
                missing_bar += 1
                missing_counts[t] = missing_counts.get(t, 0) + 1
            else:
                priced += 1

    top_missing = sorted(missing_counts.items(), key=lambda x: (-x[1], x[0]))[:20]
    return {
        "total_cluster_ticker_months": total,
        "priced_cluster_ticker_months": priced,
        "missing_no_price_file": missing_file,
        "missing_no_bar_at_month": missing_bar,
        "missing_share": (missing_file + missing_bar) / total if total else 0.0,
        "distinct_missing_tickers": len(missing_counts),
        "top_missing_tickers": [{"ticker": t, "cluster_months": c} for t, c in top_missing],
    }


def build_survivorship_and_benchmark_audit(
    price_dir: Path,
    clean_prices: dict[str, pd.Series],
    price_meta: dict[str, Any],
    naive_prices: dict[str, pd.Series],
    legacy10x_prices: dict[str, pd.Series],
    raw_insiders: pd.DataFrame | None,
    clean_insiders: pd.DataFrame,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Produce (survivorship_audit, benchmark_reconciliation) for Referee points (1,2,6)."""
    end_dates: dict[str, pd.Timestamp] = price_meta["end_dates"]
    start_dates: dict[str, pd.Timestamp] = price_meta["start_dates"]

    before_2022 = sum(1 for dt in end_dates.values() if dt < pd.Timestamp("2022-01-01"))
    before_2024_06 = sum(1 for dt in end_dates.values() if dt < pd.Timestamp("2024-06-01"))
    before_2024_11 = sum(1 for dt in end_dates.values() if dt < pd.Timestamp("2024-11-01"))
    after_2012_start = sum(1 for dt in start_dates.values() if dt > pd.Timestamp("2012-01-01"))
    min_last = min(end_dates.values()).strftime("%Y-%m-%d") if end_dates else None
    max_last = max(end_dates.values()).strftime("%Y-%m-%d") if end_dates else None

    includes_delisted = before_2024_06 > 0
    survivorship_audit = {
        "price_universe_source": str(price_dir),
        "total_csv_files": price_meta["total_csv_files"],
        "loaded_tickers_ge_24m": price_meta["loaded_tickers_ge_24m"],
        "tickers_ending_before_2022_01": before_2022,
        "tickers_ending_before_2024_06": before_2024_06,
        "tickers_ending_before_2024_11": before_2024_11,
        "tickers_starting_after_2012_01": after_2012_start,
        "min_last_month_bar": min_last,
        "max_last_month_bar": max_last,
        "includes_delisted_and_failed_names": includes_delisted,
        "survivorship_biased": True,
        "investable_validation_verdict": (
            "DIAGNOSTIC_ONLY_SURVIVOR_BIASED: Current S&P 1500 snapshot lacks historical "
            "delisted/failed names and cannot establish investable holdout performance."
            if not includes_delisted
            else "PARTIAL_ENDINGS_PRESENT_STILL_SURVIVOR_BIASED_SNAPSHOT"
        ),
        "clean_sec_cluster_coverage_dev_2011_2021": _sec_cluster_coverage(
            clean_insiders, clean_prices, DEV_WINDOW[0], DEV_WINDOW[1]
        ),
        "clean_sec_cluster_coverage_holdout_2022_2024": _sec_cluster_coverage(
            clean_insiders, clean_prices, HOLDOUT_WINDOW[0], HOLDOUT_WINDOW[1]
        ),
    }

    baseline_ins = raw_insiders if raw_insiders is not None else clean_insiders
    min_mkt = 50 if len(clean_prices) >= 50 else 5
    min_ev = 3 if len(clean_prices) >= 20 else 1

    def _reconcile(ins: pd.DataFrame, px: dict[str, pd.Series]) -> dict[str, Any]:
        return run_cluster_event_study(
            ins,
            px,
            start="2011-06-30",
            end="2022-12-31",
            buyers=2,
            window_days=60,
            horizon_months=12,
            min_market_tickers=min_mkt,
            min_event_tickers=min_ev,
        )

    bench_reconcile = {
        "reconciled_139_cohorts_2011_2022": {
            "raw_plus_naive_col6_bug": _reconcile(baseline_ins, naive_prices),
            "raw_plus_legacy_10x": _reconcile(baseline_ins, legacy10x_prices),
            "raw_plus_tail_verified": _reconcile(baseline_ins, clean_prices),
            "clean_plus_tail_verified": _reconcile(clean_insiders, clean_prices),
        },
        "yahoo_csv_swap_audit": {
            "swapped_against_naive_col6_count": price_meta["swapped_against_naive_col6_count"],
            "swapped_against_naive_col6_sample": price_meta["swapped_against_naive_col6_sample"],
            "legacy_10x_mismatch_count": price_meta["legacy_10x_mismatch_count"],
            "legacy_10x_mismatch_tickers": price_meta["legacy_10x_mismatch_tickers"],
        },
        "top_12m_outliers_naive_col6_bug": _top_12m_benchmark_outliers(naive_prices, top_k=12),
        "top_12m_outliers_tail_verified": _top_12m_benchmark_outliers(clean_prices, top_k=12),
    }
    return survivorship_audit, bench_reconcile


def build_ablation_panels(
    raw_insiders: pd.DataFrame | None,
    clean_insiders: pd.DataFrame,
    zips_dir: Path | None,
    quarters_dir: Path | None,
) -> dict[str, tuple[str, pd.DataFrame]]:
    """Construct single-filter isolation panels on SEC Form 3/4/5 data when available."""
    panels: dict[str, tuple[str, pd.DataFrame]] = {}
    if raw_insiders is not None:
        panels["legacy_input_a"] = ("legacy insider_purchases.csv.gz", raw_insiders)

    ext_df: pd.DataFrame | None = None
    if zips_dir is not None or quarters_dir is not None:
        ext_df, _ = load_extended_insiders(
            zips_dir or Path("nonexistent_zips"),
            quarters_dir or Path("nonexistent_quarters"),
        )
    if ext_df is not None and not ext_df.empty:
        ext = ext_df.copy()
        ext["filing_date"] = pd.to_datetime(ext["filing_date"], errors="coerce")
        ext["trans_date"] = pd.to_datetime(ext["trans_date"], errors="coerce")
        ext["shares"] = pd.to_numeric(ext["shares"], errors="coerce")
        ext["price"] = pd.to_numeric(ext["price"], errors="coerce")
        ext["value"] = ext["shares"] * ext["price"]
        ext["ticker"] = ext["ticker"].fillna("").astype(str).str.upper()
        ext["owner_cik"] = ext["owner_cik"].fillna("").astype(str).str.strip().str.lstrip("0")
        ext["TRANS_CODE"] = ext["TRANS_CODE"].fillna("").astype(str).str.strip().str.upper()
        ext["TRANS_ACQUIRED_DISP_CD"] = (
            ext["TRANS_ACQUIRED_DISP_CD"].fillna("").astype(str).str.strip().str.upper()
        )
        ext["DIRECT_INDIRECT_OWNERSHIP"] = (
            ext["DIRECT_INDIRECT_OWNERSHIP"].fillna("").astype(str).str.strip().str.upper()
        )
        ext["accession_owner_count"] = (
            pd.to_numeric(ext["accession_owner_count"], errors="coerce").fillna(0).astype(int)
        )
        base_p = ext[
            ext["TRANS_CODE"].eq("P")
            & (ext["shares"] > 0)
            & (ext["price"] > 0)
            & ext["value"].between(10_000.0, 1_000_000_000.0)
            & ext["filing_date"].notna()
            & ext["ticker"].ne("")
        ].copy()
        fn_mask, _ = _footnote_mask(base_p["FOOTNOTE_TEXT"], FOOTNOTE_EXCLUSION_PATTERNS)

        panels["raw_p_reingest"] = ("raw SEC TRANS_CODE==P ($10k-$1B)", base_p)
        panels["pipe_footnotes_only"] = ("raw_p minus ONLY 7 PIPE footnotes", base_p[~fn_mask])
        panels["direct_ownership_only"] = (
            "raw_p minus ONLY non-Direct (I)",
            base_p[base_p["DIRECT_INDIRECT_OWNERSHIP"].eq("D")],
        )
        panels["single_owner_only"] = (
            "raw_p minus ONLY joint/multi-owner",
            base_p[base_p["accession_owner_count"].eq(1)],
        )
        panels["acquired_disp_only"] = (
            "raw_p minus ONLY non-Acquired (D)",
            base_p[base_p["TRANS_ACQUIRED_DISP_CD"].eq("A")],
        )
    panels["clean_panel"] = ("all filters combined", clean_insiders)
    return panels


def run_ablation_matrix(
    raw_insiders: pd.DataFrame | None,
    clean_insiders: pd.DataFrame,
    clean_prices: dict[str, pd.Series],
    legacy10x_prices: dict[str, pd.Series],
    fundamentals: pd.DataFrame,
    *,
    zips_dir: Path | None,
    quarters_dir: Path | None,
    cost: float,
) -> list[dict[str, Any]]:
    """Run ordered isolation stages (Referee points 3, 4, 5) for INSIDER-3 & DIV-40-BROAD."""
    panels = build_ablation_panels(raw_insiders, clean_insiders, zips_dir, quarters_dir)
    dev_s, dev_e = pd.Timestamp(DEV_WINDOW[0]), pd.Timestamp(DEV_WINDOW[1])
    hold_s, hold_e = pd.Timestamp(HOLDOUT_WINDOW[0]), pd.Timestamp(HOLDOUT_WINDOW[1])

    stages: list[tuple[str, str, str, dict[str, pd.Series], bool]] = []
    if "legacy_input_a" in panels:
        stages.append(
            ("0_repro_ee10d25", "legacy_input_a + legacy_10x prices + same-bar bug", "legacy_input_a", legacy10x_prices, False)
        )
        stages.append(
            ("1_swap_fix_only", "legacy_input_a + tail_verified prices + same-bar bug", "legacy_input_a", clean_prices, False)
        )
    for key, stage_name in (
        ("raw_p_reingest", "2_raw_p_zip_reingest"),
        ("pipe_footnotes_only", "3_pipe_footnotes_only"),
        ("direct_ownership_only", "4_direct_ownership_only"),
        ("single_owner_only", "5_single_owner_only"),
        ("acquired_disp_only", "6_acquired_disp_only"),
        ("clean_panel", "7_clean_panel_samebar"),
    ):
        if key in panels:
            stages.append((stage_name, f"{panels[key][0]} + tail_verified + same-bar", key, clean_prices, False))
    stages.append(("8_clean_panel_causal", "all filters + tail_verified + causal timing", "clean_panel", clean_prices, True))

    rows: list[dict[str, Any]] = []
    for stage_id, desc, panel_key, px, causal_flag in stages:
        ins_df = panels[panel_key][1]
        by_spec: dict[str, Any] = {}
        for spec in ABLATION_SPECS:
            dev_m = run_portfolio(spec, px, fundamentals, ins_df, dev_s, dev_e, cost=cost, causal=causal_flag)
            hold_m = run_portfolio(spec, px, fundamentals, ins_df, hold_s, hold_e, cost=cost, causal=causal_flag)
            folds = [
                run_portfolio(spec, px, fundamentals, ins_df, pd.Timestamp(fs), pd.Timestamp(fe), cost=cost, causal=causal_flag)["cagr"]
                for fs, fe in FOLDS
            ]
            by_spec[spec["name"]] = {
                "dev_cagr": dev_m["cagr"],
                "dev_dd": dev_m["max_drawdown"],
                "mean_fold_cagr": sum(folds) / len(folds),
                "holdout_cagr": hold_m["cagr"],
                "holdout_dd": hold_m["max_drawdown"],
                "holdout_avg_names": hold_m["avg_names"],
                "after_tax_holdout": run_after_tax_score(hold_m),
            }
        rows.append(
            {
                "stage": stage_id,
                "description": desc,
                "insiders_rows": int(len(ins_df)),
                "causal": causal_flag,
                "specs": by_spec,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--fundamentals", default=None)
    parser.add_argument("--insiders", default=None)
    parser.add_argument("--raw-insiders", default=None)
    parser.add_argument("--zips", default=None)
    parser.add_argument("--quarters", default=None)
    parser.add_argument("--champion", default="results/insider_champion.json")
    parser.add_argument("--cost", type=float, default=0.003)
    parser.add_argument("--out", default="results/insider_diversified.json")
    args = parser.parse_args(argv)

    price_dir = _pick(PRICE_CANDIDATES, args.prices)
    fund_path = _pick(FUNDAMENTAL_CANDIDATES, args.fundamentals)
    insider_path = _pick(INSIDER_CANDIDATES, args.insiders)
    missing = [
        name
        for name, val in (
            ("prices", price_dir),
            ("fundamentals", fund_path),
            ("insiders", insider_path),
        )
        if val is None
    ]
    if missing:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": missing}, indent=2))
        return 2

    assert price_dir is not None and fund_path is not None and insider_path is not None
    prices, price_meta = _scan_price_directory(price_dir, mode="tail_verified", min_monthly_bars=24)
    legacy10x_prices = load_monthly_prices(price_dir, mode="legacy_10x", min_monthly_bars=24)
    naive_prices = load_monthly_prices(price_dir, mode="naive_col6", min_monthly_bars=24)
    fundamentals = load_fundamentals(fund_path)
    clean_insiders = load_legacy_insiders(insider_path)

    raw_path = _pick(RAW_INSIDER_CANDIDATES, args.raw_insiders)
    raw_insiders = load_legacy_insiders(raw_path) if raw_path is not None else None
    zips_dir = _pick(ZIPS_CANDIDATES, args.zips)
    quarters_dir = _pick(QUARTERS_CANDIDATES, args.quarters)

    dev_s, dev_e = pd.Timestamp(DEV_WINDOW[0]), pd.Timestamp(DEV_WINDOW[1])
    hold_s, hold_e = pd.Timestamp(HOLDOUT_WINDOW[0]), pd.Timestamp(HOLDOUT_WINDOW[1])

    champ_path = Path(args.champion)
    champ_spec: dict[str, Any] = (
        json.loads(champ_path.read_text(encoding="utf-8"))
        if champ_path.is_file()
        else {
            "name": "INSIDER-4",
            "buyers": 2,
            "window_days": 60,
            "top_n": 4,
            "hold_months": 12,
            "max_positions": 3,
        }
    )

    bench_dev = run_equal_weight_universe(prices, dev_s, dev_e)
    bench_hold = run_equal_weight_universe(prices, hold_s, hold_e)

    attribution_rows: list[dict[str, Any]] = []
    for label, causal_flag in (
        (f"{champ_spec.get('name', 'CHAMPION')}-SAME-BAR-BUG", False),
        (f"{champ_spec.get('name', 'CHAMPION')}-CAUSAL", True),
    ):
        spec = {**champ_spec, "use_fundamentals": True, "rank_by": "value_over_mcap"}
        dev_m = run_portfolio(spec, prices, fundamentals, clean_insiders, dev_s, dev_e, cost=args.cost, causal=causal_flag)
        hold_m = run_portfolio(spec, prices, fundamentals, clean_insiders, hold_s, hold_e, cost=args.cost, causal=causal_flag)
        attribution_rows.append(
            {
                "variant": label,
                "causal": causal_flag,
                "max_positions": spec.get("max_positions"),
                "hold_months": spec.get("hold_months"),
                "use_fundamentals": True,
                "rank_by": "value_over_mcap",
                "dev": dev_m,
                "holdout": hold_m,
                "after_tax_dev": run_after_tax_score(dev_m),
                "after_tax_holdout": run_after_tax_score(hold_m),
                "dev_excess_vs_ew_cagr": dev_m["cagr"] - bench_dev["cagr"],
                "holdout_excess_vs_ew_cagr": hold_m["cagr"] - bench_hold["cagr"],
            }
        )

    for spec in DEFAULT_VARIANTS:
        dev_m = run_portfolio(spec, prices, fundamentals, clean_insiders, dev_s, dev_e, cost=args.cost, causal=True)
        hold_m = run_portfolio(spec, prices, fundamentals, clean_insiders, hold_s, hold_e, cost=args.cost, causal=True)
        fold_cagrs = [
            run_portfolio(
                spec,
                prices,
                fundamentals,
                clean_insiders,
                pd.Timestamp(fs),
                pd.Timestamp(fe),
                cost=args.cost,
                causal=True,
            )["cagr"]
            for fs, fe in FOLDS
        ]
        attribution_rows.append(
            {
                "variant": spec["name"],
                "causal": True,
                "max_positions": spec.get("max_positions"),
                "hold_months": spec.get("hold_months"),
                "use_fundamentals": spec.get("use_fundamentals"),
                "rank_by": spec.get("rank_by"),
                "dev": dev_m,
                "holdout": hold_m,
                "after_tax_dev": run_after_tax_score(dev_m),
                "after_tax_holdout": run_after_tax_score(hold_m),
                "fold_cagrs": fold_cagrs,
                "mean_fold_cagr": sum(fold_cagrs) / len(fold_cagrs),
                "dev_excess_vs_ew_cagr": dev_m["cagr"] - bench_dev["cagr"],
                "holdout_excess_vs_ew_cagr": hold_m["cagr"] - bench_hold["cagr"],
            }
        )

    survivorship_audit, bench_reconcile = build_survivorship_and_benchmark_audit(
        price_dir,
        prices,
        price_meta,
        naive_prices,
        legacy10x_prices,
        raw_insiders,
        clean_insiders,
    )
    ablation_matrix = run_ablation_matrix(
        raw_insiders,
        clean_insiders,
        prices,
        legacy10x_prices,
        fundamentals,
        zips_dir=zips_dir,
        quarters_dir=quarters_dir,
        cost=args.cost,
    )
    regime_study = event_study_regime_audit(clean_insiders, prices)
    full_excess = (regime_study["full_formed_2011_2023"]["cohort_mean_excess_pct"] or 0.0) / 100.0
    implied_pretax_cagr_at_10pct_mkt = 0.10 + full_excess - 0.003

    payload = {
        "status": "RAN",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "insiders_source": str(insider_path),
        "insiders_rows": int(len(clean_insiders)),
        "raw_insiders_source": str(raw_path) if raw_path else None,
        "survivorship_audit": survivorship_audit,
        "benchmark_reconciliation": bench_reconcile,
        "ablation_matrix": ablation_matrix,
        "benchmark_equal_weight": {
            "dev": bench_dev,
            "holdout": bench_hold,
        },
        "event_study_by_regime": regime_study,
        "variants": attribution_rows,
        "edge_capacity_check": {
            "measured_12m_cluster_excess": full_excess,
            "implied_1x_pretax_cagr_over_10pct_equity_base": implied_pretax_cagr_at_10pct_mkt,
            "can_5_7pct_excess_reach_30_40_cagr_at_1x": False,
            "reason": (
                "An unlevered +5.7%/yr excess adds to an ~8-12%/yr equity base, "
                "producing ~14-18%/yr pre-tax before costs/taxes; diversification "
                "harvests the mean and reduces variance, it cannot multiply CAGR to 30-40%."
            ),
        },
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    for row in attribution_rows:
        print(
            f"{row['variant']:22s} dev={row['dev']['cagr']*100:6.2f}%/{row['dev']['max_drawdown']*100:6.2f}% "
            f"(excess {row['dev_excess_vs_ew_cagr']*100:+6.2f}%)  "
            f"hold={row['holdout']['cagr']*100:6.2f}%/{row['holdout']['max_drawdown']*100:6.2f}% "
            f"(excess {row['holdout_excess_vs_ew_cagr']*100:+6.2f}%)  "
            f"avgN={row['holdout']['avg_names']:.1f}",
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
