"""Replay Strategy V8 over a window of the research panel (the dev simulator).

The ``/simulator/`` page replayed only V10.1 while the live book is V8.  This
module is the V8 side of that page: it loads the research CSV panel once
(cached), slices it to the requested window and runs the same
``strategy_v8.replay`` the live engine and ``backtest_v8`` use, so the number
the simulator prints is the number the book would have earned over that window.

Two traps this module exists to avoid:

* ``v8_extended.load_research`` returns the panel *without* the survivorship
  mask (``backtest_v8`` loads it separately).  Without the mask the same
  window replays as the 59% / -34% no-membership variant instead of the
  published 53.80% / -25.85% book, so the mask is part of the cached payload.
* the caps are derived from the book's own return series over the sample, so
  the panel has to be cut at the window's end *before* the replay -- slicing
  the equity afterwards would apply caps estimated on a longer sample.

What that second point costs, measured on the staged panel (2026-12-18):

* the full window 2017-01-03..2025-12-30 reproduces the headline exactly
  (53.80% / 1.486 / -25.85% / 32.52%, 452 rebalances, avg gross 1.485);
* a *sub*-window is a fresh book, not a slice of the published curve: the
  beta path is cold for its first 85 sessions (cap 1.0) and then estimated
  from the window's own returns.  2020 alone prints 27.85% CAGR / -50.76%
  maxDD where the published path did 91.76% / -21.58%; 2022-2024 prints
  3.62% / -26.84% against 45.95% / -24.47%.  The simulator note says so.
* replaying the *extended* panel (through 2026-12-18) from 2017-01-03 gives
  48.32% / 1.399 / -25.85% / 31.77% -- the caps move with the sample, so the
  headline is only the headline when the panel is cut at 2025-12-30.

A server that never had the research CSVs staged (Render) still gets V8: the
simulator falls back to the stored price table, built by ``V8Engine.load_panel``
-- the same panel the live daemon trades -- so the replay is the live book's own
history rather than a second implementation of it.  That panel starts where the
stored universe starts (2024-01-02 at the time of writing), so its first usable
start is ``WARMUP_SESSIONS`` sessions later; the page says which panel it read.
"""

from __future__ import annotations

import glob
import os
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd

from trading.management.commands.backtest_v8 import load_membership
from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    V8Config,
    V8Panel,
    replay,
    size_targets,
    stats,
    trade_notional,
)
from trading.services.strategy_v9 import (
    DEFAULT_V9_CONFIG,
    V9Config,
    replay_v9,
)
from trading.services.v8_extended import load_research, research_root

#: Sessions of history the replay needs before its first decision.  The
#: regime vote's longest SMA window (300) is longer than ``warmup`` (260), so
#: a shorter prefix leaves the vote NaN and the book trades at zero gross.
WARMUP_SESSIONS = max(DEFAULT_V8_CONFIG.warmup, max(DEFAULT_V8_CONFIG.windows))

#: The published headline window: the research panel cut at ``PUBLISHED_END``
#: and replayed from ``PUBLISHED_START`` (53.80% CAGR / 1.486 Sharpe /
#: -25.85% maxDD, 452 rebalances, avg gross 1.485).  The four beta caps are
#: estimated on this sample, so a slice of this replay is the published
#: curve's own numbers -- unlike ``run_window``, which re-estimates the caps
#: on the window and is therefore a different book.
PUBLISHED_START = date(2017, 1, 3)
PUBLISHED_END = date(2025, 12, 30)

#: The four V8 stress scenarios, detected on the published path: the longest
#: underwater stretch, the longest run of gross below 1.0x, the deepest
#: peak-to-trough drawdown and the largest-turnover rebalance.  Each is a
#: window on the published curve, so a scenario run replays the published
#: book and slices its equity curve (``run_published_slice``).
SCENARIOS: Tuple[Dict[str, Any], ...] = (
    {
        "key": "flat",
        "label": "Flat regime",
        "start": date(2021, 9, 8),
        "days": 540,
        "description": (
            "The longest underwater stretch of the published book: 373 sessions "
            "from the 2021 high back to the same level."
        ),
        "look_for": (
            "Return +0.03%, Sharpe 0.15, max drawdown -25.85%, 75 rebalances at "
            "avg gross 1.03x -- the regime gate keeps the book near 1x and it "
            "never gets back above its old high."
        ),
    },
    {
        "key": "defensive",
        "label": "Long defensive stretch",
        "start": date(2021, 1, 7),
        "days": 174,
        "description": (
            "The longest run of gross below 1.0x: 25 rebalances with the book "
            "mostly in cash."
        ),
        "look_for": (
            "Return +0.83%, Sharpe 0.21, max drawdown -6.8%, 25 rebalances at "
            "avg gross 0.46x (peak 0.92x) -- the book is mostly cash and barely "
            "moves."
        ),
    },
    {
        "key": "drawdown",
        "label": "Drawdown",
        "start": date(2021, 9, 8),
        "days": 26,
        "description": (
            "The deepest peak-to-trough drawdown of the published book: 19 "
            "sessions, -25.85%."
        ),
        "look_for": (
            "Return -25.85% in 19 sessions, 4 rebalances at avg gross 1.73x -- "
            "the caps cut leverage as the book falls."
        ),
    },
    {
        "key": "rebalance",
        "label": "Rebalance day",
        "start": date(2023, 12, 15),
        "days": 14,
        "description": (
            "The largest-turnover rebalance: 2023-12-15, turnover 4.78x, "
            "gross 3.36x."
        ),
        "look_for": (
            "2 rebalances in 10 sessions: the 2023-12-15 book (ALL, QCOM, BA, "
            "NKE, gross 3.36x) and the 2023-12-22 book at the 3.50x cap."
        ),
    },
)

#: ``root -> (stamp, panel, references)``; the panel is ~10 s to read.
_CACHE: Dict[str, Tuple[Tuple[float, ...], V8Panel, Dict[str, pd.Series]]] = {}
_BOUNDS: Dict[str, Tuple[Tuple[float, ...], Dict[str, date]]] = {}

#: Panel sources, in preference order.  ``csv`` is the research panel the
#: published headline was measured on; ``db`` is the live book's own panel.
SOURCE_CSV = "csv"
SOURCE_DB = "db"

#: ``at -> (panel, references)`` for the stored price panel.  The load is a few
#: seconds and the rows only move when a new bar lands, so a short TTL keeps the
#: simulator page from paying it on every request.  The stamp (newest date and
#: newest row id) makes a new bar visible immediately instead of after the TTL.
_DB_CACHE: Dict[str, Any] = {
    "at": 0.0,
    "stamp": None,
    "panel": None,
    "references": None,
}
_DB_TTL = 300.0

#: ``(panel key) -> (replay, close, references)`` for the published book.  The
#: full 2017-2025 replay is ~5 s, so a scenario slice reads it from here.
_PUBLISHED: Dict[str, Any] = {
    "key": None,
    "replay": None,
    "close": None,
    "references": None,
}


def invalidate_db_panel_cache() -> None:
    """Drop the in-process stored-panel cache (a new bar just landed)."""

    _DB_CACHE.update(at=0.0, stamp=None, panel=None, references=None)


def _db_stamp() -> Tuple[Any, Any]:
    """Cheap fingerprint of the stored price table: newest date and newest id."""

    from django.db.models import Max
    from trading.models import PriceData

    agg = PriceData.objects.aggregate(last=Max("date"), newest=Max("id"))
    return (agg["last"], agg["newest"])


def _stamp(root: str) -> Tuple[float, ...]:
    """Cheap fingerprint of the panel files so a re-staged CSV is picked up."""

    parts: List[float] = []
    for rel in ("stage_a", "tsmom", os.path.join("refs", "membership.csv")):
        try:
            parts.append(os.path.getmtime(os.path.join(root, rel)))
        except OSError:
            parts.append(0.0)
    return tuple(parts)


def _csv_staged(root: str) -> bool:
    """True when the research CSV panel is staged under ``root``."""

    return bool(glob.glob(os.path.join(root, "stage_a", "*.csv"))) and os.path.exists(
        os.path.join(root, "refs", "membership.csv")
    )


def _db_ready() -> bool:
    """True when the stored price table can build a V8 panel.

    The live book reads its panel from ``PriceData`` (``V8Engine.load_panel``),
    so a server that never had the research CSVs staged can still replay V8
    from the same rows the daemon trades.
    """

    from trading.models import IndexMembership, PriceData

    return PriceData.objects.exists() and IndexMembership.objects.exists()


def panel_source(root: Optional[str] = None) -> Optional[str]:
    """Which panel the simulator would replay: ``"csv"``, ``"db"`` or ``None``.

    The research CSV panel wins when it is staged because it is the panel the
    published 53.80% headline was measured on; the stored price table is the
    fallback for a server where the CSVs were never copied.
    """

    root = root or research_root()
    if _csv_staged(root):
        return SOURCE_CSV
    if _db_ready():
        return SOURCE_DB
    return None


def panel_available(root: Optional[str] = None) -> bool:
    """True when the simulator can replay V8 on this machine."""

    return panel_source(root) is not None


def scenario(key: str) -> Optional[Dict[str, Any]]:
    """The scenario with ``key`` (with its resolved end date), or ``None``."""

    for item in SCENARIOS:
        if item["key"] == key:
            row = dict(item)
            row["end"] = item["start"] + timedelta(days=item["days"])
            return row
    return None


def scenario_list() -> List[Dict[str, Any]]:
    """Every scenario with its resolved end date, for the page and the API."""

    out: List[Dict[str, Any]] = []
    for item in SCENARIOS:
        row = dict(item)
        row["end"] = item["start"] + timedelta(days=item["days"])
        out.append(row)
    return out


def scenarios_available() -> bool:
    """True when the published curve can be replayed on this server.

    The scenarios are windows on the published 2017-2025 book, which was
    measured on the research CSV panel; a server that only has the stored
    price table (Render) cannot rebuild it.
    """

    return panel_source() == SOURCE_CSV


def _db_panel() -> Tuple[V8Panel, Dict[str, pd.Series]]:
    """The live book's panel: ``PriceData`` + ``IndexMembership``.

    Built by ``V8Engine.load_panel`` -- the same loader the daemon trades -- so
    the replay is the book the live engine would have run, not a second
    implementation of it.  Cached in-process for ``_DB_TTL`` seconds.
    """

    now = time.monotonic()
    stamp = _db_stamp()
    cached = _DB_CACHE["panel"]
    if (
        cached is not None
        and _DB_CACHE["stamp"] == stamp
        and now - _DB_CACHE["at"] < _DB_TTL
    ):
        return cached, _DB_CACHE["references"]
    from trading.services.engine_v8 import V8Engine

    engine = V8Engine()
    panel = engine.load_panel()
    if panel.close.empty:
        raise ValueError("the stored price table has no usable V8 panel")
    references = engine.load_references(panel.dates)
    _DB_CACHE.update(at=now, stamp=stamp, panel=panel, references=references)
    return panel, references


def _db_bounds() -> Dict[str, date]:
    """Bounds of the stored price panel (the live book's own panel)."""

    panel, _ = _db_panel()
    dates = panel.dates
    if len(dates) <= WARMUP_SESSIONS:
        raise ValueError(
            f"the stored price panel has {len(dates)} sessions; "
            f"V8 needs more than {WARMUP_SESSIONS}"
        )
    return {"min": dates[WARMUP_SESSIONS - 1].date(), "max": dates[-1].date()}


def load_sim_panel(
    root: Optional[str] = None,
) -> Tuple[V8Panel, Dict[str, pd.Series]]:
    """The panel the simulator replays: the research CSVs when staged, else the
    stored price table."""

    root = root or research_root()
    if not _csv_staged(root):
        return _db_panel()
    stamp = _stamp(root)
    cached = _CACHE.get(root)
    if cached is not None and cached[0] == stamp:
        return cached[1], cached[2]
    panel, references = load_research(root)
    member = load_membership("", panel.dates, panel.close.columns, panel_root=root)
    if member is None:
        raise ValueError(f"no membership mask at {root}/refs/membership.csv")
    panel.member = member
    _CACHE[root] = (stamp, panel, references)
    return panel, references


def bounds(root: Optional[str] = None) -> Dict[str, date]:
    """First start date the replay can trade from, and the last panel session.

    The first start is ``WARMUP_SESSIONS - 1`` sessions into the panel: the
    replay skips every session before ``warmup``, so an earlier start would
    silently produce a flat curve.  Read from the CSV date columns only (one
    column per file) and cached, because the full panel is ~10 s to load.

    The index is the *union* of every file's dates, not the first file's: the
    staged files do not all start on the same session (``A.csv`` starts
    2016-01-04 while ``AAL.csv`` starts 2015-01-02), so reading one file put
    the earliest start a year late and rejected the 2017-01-03 window that
    reproduces the published headline.
    """

    root = root or research_root()
    if not _csv_staged(root):
        return _db_bounds()
    stamp = _stamp(root)
    cached = _BOUNDS.get(root)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    files = sorted(glob.glob(os.path.join(root, "stage_a", "*.csv")))
    if not files:
        raise ValueError(f"no price panel at {os.path.join(root, 'stage_a')}")
    index: Optional[pd.DatetimeIndex] = None
    for path in files:
        column = pd.read_csv(path, usecols=["date"])["date"]
        if column.empty:
            continue
        stamps = pd.DatetimeIndex(
            pd.to_datetime(column, utc=True).dt.tz_localize(None).dt.normalize()
        ).dropna()
        if stamps.empty:
            continue
        index = stamps if index is None else index.union(stamps)
    if index is None or not len(index):
        raise ValueError("the price panel has no dated rows")
    index = index.sort_values().unique()
    earliest = index[min(WARMUP_SESSIONS - 1, len(index) - 1)].date()
    out = {"min": earliest, "max": index[-1].date()}
    _BOUNDS[root] = (stamp, out)
    return out


def _slice(
    panel: V8Panel,
    references: Mapping[str, pd.Series],
    start: pd.Timestamp,
    end: pd.Timestamp,
) -> Tuple[V8Panel, Dict[str, pd.Series]]:
    """Cut the panel to ``end`` and keep ``WARMUP_SESSIONS`` before ``start``.

    The rolling windows (SMA200, the 60-session t-stat, the 85-session beta)
    only look back, so a warmup-length prefix reproduces the full-panel
    signals exactly while keeping the replay loop short.
    """

    dates = panel.dates
    i0 = int(dates.searchsorted(start))
    lo = max(0, i0 - WARMUP_SESSIONS)
    hi = int(dates.searchsorted(end, side="right"))
    keep = dates[lo:hi]
    sub = V8Panel(
        close=panel.close.loc[keep],
        high=panel.high.loc[keep],
        low=panel.low.loc[keep],
        volume=panel.volume.loc[keep],
        member=panel.member.loc[keep] if panel.member is not None else None,
    )
    refs = {ticker: series.loc[keep] for ticker, series in references.items()}
    return sub, refs


def _rebalance_rows(
    plans: Mapping[pd.Timestamp, Dict[str, float]],
    close: pd.DataFrame,
    first: pd.Timestamp,
    last: pd.Timestamp,
) -> List[Dict[str, Any]]:
    """One row per (rebalance, ticker): the target book the replay traded."""

    rows: List[Dict[str, Any]] = []
    for day in sorted(plans):
        if day < first or day > last:
            continue
        weights = plans[day]
        gross = float(sum(weights.values()))
        for ticker, weight in sorted(weights.items(), key=lambda kv: -kv[1]):
            price = close.at[day, ticker] if ticker in close.columns else np.nan
            rows.append(
                {
                    "date": day.date().isoformat(),
                    "ticker": ticker,
                    "weight_pct": round(float(weight) * 100.0, 2),
                    "price": round(float(price), 2) if np.isfinite(price) else None,
                    "gross_pct": round(gross * 100.0, 2),
                }
            )
    return rows


def _window_payload(
    result: Any,
    window: pd.Series,
    close: pd.DataFrame,
    references: Mapping[str, pd.Series],
    initial_capital: float,
    strategy: str,
    name: str,
    info: Dict[str, Any],
) -> Dict[str, Any]:
    """The simulator result payload shared by the V8 and V9 replays."""

    returns = window.pct_change(fill_method=None).iloc[1:]
    metrics = stats(returns)

    initial = float(initial_capital)
    base = float(window.iloc[0])
    growth = float(window.iloc[-1]) / base
    final = initial * growth
    total_return_pct = (growth - 1.0) * 100.0

    spy = references["SPY"].loc[window.index[0] : window.index[-1]]
    benchmark_pct = (float(spy.iloc[-1]) / float(spy.iloc[0]) - 1.0) * 100.0

    curve = [
        {"date": stamp.date().isoformat(), "equity": round(initial * float(value) / base, 2)}
        for stamp, value in window.items()
    ]

    plans = {
        day: weights
        for day, weights in result.plans.items()
        if window.index[0] <= day <= window.index[-1]
    }
    trade_log = _rebalance_rows(plans, close, window.index[0], window.index[-1])

    # "Win rate" for a book with no closed trades: the share of rebalance
    # periods (decision date to the next decision date, the last one to the
    # window's end) that made money.
    marks = sorted(plans) + [window.index[-1]]
    periods = [
        float(window.loc[b] / window.loc[a] - 1.0)
        for a, b in zip(marks, marks[1:])
        if a in window.index and b in window.index and window.loc[a] > 0
    ]
    wins = sum(1 for value in periods if value > 0)
    losses = len(periods) - wins

    return {
        "strategy": strategy,
        "name": name,
        "initial_capital": round(initial, 2),
        "final_equity": round(final, 2),
        "total_return_pct": round(total_return_pct, 2),
        "total_return_usd": round(final - initial, 2),
        "benchmark_return_pct": round(benchmark_pct, 2),
        "alpha_pct": round(total_return_pct - benchmark_pct, 2),
        "win_rate_pct": round(100.0 * wins / len(periods), 2) if periods else 0.0,
        "total_trades": len(plans),
        "winning_trades": wins,
        "losing_trades": losses,
        "max_drawdown_pct": round(float(metrics["maxdd"]) * 100.0, 2),
        "cagr_pct": round(float(metrics["cagr"]) * 100.0, 2),
        "sharpe": round(float(metrics["sharpe"]), 3),
        "sortino_ratio": None,
        "vol_pct": round(float(metrics["vol"]) * 100.0, 2),
        "duration_days": int(len(window)),
        "start_date": window.index[0].date().isoformat(),
        "end_date": window.index[-1].date().isoformat(),
        "equity_curve": curve,
        "trade_log": trade_log,
        "info": info,
    }


def _published_replay(
    panel: V8Panel, references: Mapping[str, pd.Series]
) -> Tuple[Any, pd.DataFrame, Dict[str, pd.Series]]:
    """Replay the published 2017-2025 book once and cache it.

    The published headline is the panel cut at ``PUBLISHED_END`` and replayed
    from ``PUBLISHED_START``; the caps are estimated on that sample.  A
    scenario slice reads this replay instead of running a fresh book, so its
    numbers are the published curve's own.
    """

    key = (id(panel), panel.dates[0], panel.dates[-1], len(panel.dates))
    if _PUBLISHED["key"] == key and _PUBLISHED["replay"] is not None:
        return _PUBLISHED["replay"], _PUBLISHED["close"], _PUBLISHED["references"]
    sub, refs = _slice(
        panel, references, pd.Timestamp(PUBLISHED_START), pd.Timestamp(PUBLISHED_END)
    )
    result = replay(
        sub,
        refs,
        DEFAULT_V8_CONFIG,
        start=str(PUBLISHED_START),
        strict=True,
        apply_caps=True,
    )
    _PUBLISHED.update(key=key, replay=result, close=sub.close, references=refs)
    return result, sub.close, refs


def _slice_info(
    result: Any,
    close: pd.DataFrame,
    start_ts: pd.Timestamp,
    end_ts: pd.Timestamp,
    sessions: int,
) -> Dict[str, Any]:
    """The ``info`` block for a slice of the published replay.

    ``result.info`` is a whole-path scalar, so the slice recomputes it from
    the plans inside the window: rebalances, average gross, peak fill
    leverage and the per-rebalance turnover.  Turnover and fill leverage are
    the engine's own measures (``trade_notional / pv`` and
    ``sum(target) / pv`` at the execution session), rebuilt from the plans,
    the close table and the equity curve: positions drift with the close from
    one execution session to the next and the target is the plan weight sized
    net of cost.  Slicing the whole published window reproduces the engine's
    own info exactly (452 rebalances, avg gross 1.485, turnover 0.652, peak
    fill leverage 3.637).
    """

    dates = result.equity.index
    index = {day: i for i, day in enumerate(dates)}
    equity = result.equity
    gross: List[float] = []
    turns: List[float] = []
    fills: List[float] = []
    positions: Dict[str, float] = {}
    prev_day: Optional[pd.Timestamp] = None

    def mark(day_from: pd.Timestamp, day_to: pd.Timestamp) -> None:
        for ticker in list(positions):
            p0 = close.at[day_from, ticker]
            p1 = close.at[day_to, ticker]
            if np.isfinite(p0) and np.isfinite(p1) and p0 > 0:
                positions[ticker] = positions[ticker] * p1 / p0

    for decision in sorted(result.plans):
        i = index[decision] + 1
        if i >= len(dates):
            break
        day = dates[i]
        if prev_day is not None:
            mark(prev_day, decision)
        weights = result.plans[decision]
        planned = size_targets(
            positions,
            float(equity.iloc[index[decision]]),
            weights,
            DEFAULT_V8_CONFIG.cost_bps,
            DEFAULT_V8_CONFIG.gross_ceiling,
        )
        if prev_day is not None:
            mark(decision, day)
        target = {
            ticker: dollars * (close.at[day, ticker] / close.at[decision, ticker])
            for ticker, dollars in planned.items()
        }
        if start_ts <= decision <= end_ts:
            gross.append(float(sum(weights.values())))
            turns.append(trade_notional(positions, target) / float(equity.iloc[i]))
            fills.append(float(sum(target.values())) / float(equity.iloc[i]))
        positions = target
        prev_day = day
    return {
        "rebalances": len(gross),
        "avg_gross": round(float(np.mean(gross)), 3) if gross else 0.0,
        "turnover_per_rebal": round(float(np.mean(turns)), 3) if turns else 0.0,
        "peak_lev": round(float(np.max(fills)), 3) if fills else 0.0,
        "universe": int(result.info["universe"]),
        "sessions": int(sessions),
        "published": True,
    }


def run_published_slice(
    start: date,
    end: date,
    initial_capital: float = 250_000.0,
    panel: Optional[V8Panel] = None,
    references: Optional[Mapping[str, pd.Series]] = None,
    scenario_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Slice the published 2017-2025 equity curve to ``start..end``.

    Unlike ``run_window`` this is not a fresh book: the replay is the published
    one (caps estimated on the 2017-2025 sample) and the window is cut out of
    its equity curve, so the numbers are the published curve's own.  The
    scenario presets use this path; a window outside the published range is a
    ``ValueError``.
    """

    if panel is None or references is None:
        panel, references = load_sim_panel()
    result, close, refs = _published_replay(panel, references)
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    # The published curve starts at PUBLISHED_START (the replay's warmup prefix
    # before it is a flat 1.0 line) and ends at PUBLISHED_END, so a window is
    # clipped to that range the way the simulator clips a window past the last
    # session.
    lo = max(start_ts, pd.Timestamp(PUBLISHED_START))
    hi = min(end_ts, pd.Timestamp(PUBLISHED_END))
    window = result.equity.loc[lo:hi]
    if len(window) < 2:
        raise ValueError(
            f"no published sessions between {start:%Y-%m-%d} and {end:%Y-%m-%d} "
            f"(the published curve covers {PUBLISHED_START:%Y-%m-%d} to "
            f"{PUBLISHED_END:%Y-%m-%d})"
        )
    info = _slice_info(result, close, lo, hi, len(window))
    preset = scenario(scenario_key) if scenario_key else None
    label = f" {preset['label'].lower()}" if preset else ""
    payload = _window_payload(
        result,
        window,
        close,
        refs,
        initial_capital,
        "v8",
        f"V8{label} ({window.index[0].date():%Y-%m-%d} +{len(window)}s)",
        info,
    )
    payload["mode"] = "published"
    payload["scenario"] = scenario_key
    return payload


def run_window(
    start: date,
    end: date,
    initial_capital: float = 250_000.0,
    panel: Optional[V8Panel] = None,
    references: Optional[Mapping[str, pd.Series]] = None,
    config: V8Config = DEFAULT_V8_CONFIG,
) -> Dict[str, Any]:
    """Replay V8 over ``start..end`` and return the simulator result payload."""

    if panel is None or references is None:
        panel, references = load_sim_panel()
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    sub, refs = _slice(panel, references, start_ts, end_ts)
    if len(sub.dates) < 2:
        raise ValueError(f"no panel sessions between {start:%Y-%m-%d} and {end:%Y-%m-%d}")
    result = replay(sub, refs, config, start=str(start), strict=True, apply_caps=True)
    window = result.equity.loc[start_ts:end_ts]
    if len(window) < 2:
        raise ValueError(f"no trading sessions between {start:%Y-%m-%d} and {end:%Y-%m-%d}")
    info = {
        "rebalances": int(result.info["rebalances"]),
        "avg_gross": round(float(result.info["avg_gross"]), 3),
        "turnover_per_rebal": round(float(result.info["turnover_per_rebal"]), 3),
        "peak_lev": round(float(result.info["peak_lev"]), 3),
        "over_cap_fills": int(result.info["over_cap_fills"]),
        "universe": int(result.info["universe"]),
        "sessions": int(result.info["sessions"]),
    }
    return _window_payload(
        result,
        window,
        sub.close,
        references,
        initial_capital,
        "v8",
        f"V8 ({start:%Y-%m-%d} +{len(window)}s)",
        info,
    )


def run_window_v9(
    start: date,
    end: date,
    initial_capital: float = 250_000.0,
    panel: Optional[V8Panel] = None,
    references: Optional[Mapping[str, pd.Series]] = None,
    config: V9Config = DEFAULT_V9_CONFIG,
) -> Dict[str, Any]:
    """Replay V9 over ``start..end`` and return the simulator result payload.

    V9 is V8's selection with the drawdown-gated correlation up-scale
    (``strategy_v9.replay_v9``), so the window is cut and warmed up exactly as
    the V8 replay is and only the gross differs.
    """

    if panel is None or references is None:
        panel, references = load_sim_panel()
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    sub, refs = _slice(panel, references, start_ts, end_ts)
    if len(sub.dates) < 2:
        raise ValueError(f"no panel sessions between {start:%Y-%m-%d} and {end:%Y-%m-%d}")
    result = replay_v9(sub, refs, config, start=str(start), strict=True)
    window = result.equity.loc[start_ts:end_ts]
    if len(window) < 2:
        raise ValueError(f"no trading sessions between {start:%Y-%m-%d} and {end:%Y-%m-%d}")
    mult = result.multiplier.loc[window.index[0] : window.index[-1]]
    info = {
        "rebalances": int(result.info["rebalances"]),
        "avg_gross": round(float(result.info["avg_gross"]), 3),
        "turnover_per_rebal": round(float(result.info["turnover_per_rebal"]), 3),
        "peak_lev": round(float(result.info["peak_lev"]), 3),
        "over_cap_fills": int(result.info["over_cap_fills"]),
        "gated_rebalances": int(result.info["gated_rebalances"]),
        "avg_multiplier": round(float(mult.mean()), 3) if len(mult) else 1.0,
        "universe": int(result.info["universe"]),
        "sessions": int(result.info["sessions"]),
    }
    return _window_payload(
        result,
        window,
        sub.close,
        references,
        initial_capital,
        "v9",
        f"V9 ({start:%Y-%m-%d} +{len(window)}s)",
        info,
    )


__all__ = [
    "PUBLISHED_END",
    "PUBLISHED_START",
    "SCENARIOS",
    "SOURCE_CSV",
    "SOURCE_DB",
    "WARMUP_SESSIONS",
    "bounds",
    "invalidate_db_panel_cache",
    "load_sim_panel",
    "panel_available",
    "panel_source",
    "run_published_slice",
    "run_window",
    "run_window_v9",
    "scenario",
    "scenario_list",
    "scenarios_available",
]
