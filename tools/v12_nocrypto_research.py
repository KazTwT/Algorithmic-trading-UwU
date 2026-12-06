#!/usr/bin/env python3
"""T-V12N cross-asset research runner (no crypto, no leveraged ETFs).

Loads the real adjusted Yahoo snapshot in ``data/yahoo_all``, builds the five
Phase-1 sleeves, the Phase-2 inverse-vol ensemble, the Phase-3 leverage
frontier, a 4-fold walk-forward and a seeded block-bootstrap Monte Carlo.

Research only: this script never trades, never reads credentials and never
touches V10.1 or the execution path.

Execution convention
--------------------
A decision is formed at session N's close and is filled at session N+1's open.
The simulator splits each session into an overnight leg (previous close ->
open, old weights) and an intraday leg (open -> close, target weights).  Cash
sits in BIL and earns BIL's total return.  One-way trading cost is
``spread + slippage`` in basis points, charged on the standard one-way
turnover ``0.5 * sum(|target - drifted|)``.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402

DATA = ROOT / "data" / "yahoo_all"

EQUITIES = ["SPY", "QQQ", "IWM", "EFA", "EEM", "EWJ"]
BONDS = ["TLT", "IEF", "SHY", "LQD", "HYG", "TIP"]
COMMODITIES = ["GLD", "SLV", "DBC", "USO"]
SECTORS = [
    "XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU",
    "XLB", "XLRE", "XLY", "XLC",
]
CASH = ["BIL", "SGOV"]
RISK_ALL = EQUITIES + BONDS + COMMODITIES + SECTORS
CREDIT = ["TLT", "IEF", "LQD", "HYG", "TIP"]
TREND_BOOK = [
    "SPY", "QQQ", "IWM", "EFA", "TLT", "GLD",
    "XLE", "XLF", "XLK", "XLV", "XLI", "XLP",
    "XLU", "XLB", "XLRE", "XLY", "XLC",
]

IS_START = pd.Timestamp("2010-01-04")
IS_END = pd.Timestamp("2018-12-31")
OOS_START = pd.Timestamp("2019-01-01")
OOS_END = pd.Timestamp("2026-12-04")
SPLIT_4 = [
    (pd.Timestamp("2015-01-01"), pd.Timestamp("2017-12-31")),
    (pd.Timestamp("2018-01-01"), pd.Timestamp("2020-12-31")),
    (pd.Timestamp("2021-01-01"), pd.Timestamp("2023-12-31")),
    (pd.Timestamp("2024-01-01"), pd.Timestamp("2026-12-04")),
]
MARGIN_RATE = 0.075
BASE_COST_BPS = 10.0          # 5 bps half-spread + 5 bps slippage
HIGH_COST_BPS = 15.0          # 5 bps half-spread + 10 bps slippage
MC_SEED = 20261206


def load_panel() -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.Series, pd.Series]:
    close: Dict[str, pd.Series] = {}
    open_: Dict[str, pd.Series] = {}
    volume: Dict[str, pd.Series] = {}
    for path in sorted(DATA.glob("*.csv")):
        ticker = path.stem
        if ticker == "sectors":
            continue
        bars = load_yahoo_csv(path)
        if not bars:
            continue
        close[ticker] = pd.Series({pd.Timestamp(b.date): b.close for b in bars}, dtype=float)
        open_[ticker] = pd.Series({pd.Timestamp(b.date): b.open for b in bars}, dtype=float)
        volume[ticker] = pd.Series({pd.Timestamp(b.date): b.volume for b in bars}, dtype=float)
    px_close = pd.DataFrame(close).sort_index()
    px_open = pd.DataFrame(open_).sort_index().reindex(px_close.index)
    vol = pd.DataFrame(volume).sort_index().reindex(px_close.index)
    bil = close["BIL"].sort_index()
    bil_open = open_["BIL"].sort_index().reindex(bil.index)
    return px_close, px_open, vol, bil, bil_open


@dataclass
class Panel:
    close: pd.DataFrame
    open: pd.DataFrame
    volume: pd.DataFrame
    bil_close: pd.Series
    bil_open: pd.Series
    dates: pd.DatetimeIndex = field(default_factory=lambda: pd.DatetimeIndex([]), init=False)
    pos: Dict[pd.Timestamp, int] = field(default_factory=dict)
    rets: pd.DataFrame = field(default_factory=pd.DataFrame)
    vol50: pd.DataFrame = field(default_factory=pd.DataFrame)
    sma200: pd.DataFrame = field(default_factory=pd.DataFrame)
    ret200: pd.DataFrame = field(default_factory=pd.DataFrame)
    ret185: pd.DataFrame = field(default_factory=pd.DataFrame)
    ret50: pd.DataFrame = field(default_factory=pd.DataFrame)
    rebalance: set = field(default_factory=set)

    def __post_init__(self) -> None:
        self.dates = pd.DatetimeIndex(self.close.index)
        self.pos = {pd.Timestamp(d): i for i, d in enumerate(self.dates)}
        self.rets = self.close.pct_change(fill_method=None)
        self.vol50 = self.rets.rolling(50, min_periods=50).std() * math.sqrt(252.0)
        self.sma200 = self.close.rolling(200, min_periods=200).mean()
        self.ret200 = self.close.pct_change(200, fill_method=None)
        self.ret185 = self.close.pct_change(185, fill_method=None)
        self.ret50 = self.close.pct_change(50, fill_method=None)
        # last trading session of every calendar month
        month = self.dates.to_period("M")
        for _, group in pd.Series(self.dates, index=self.dates).groupby(month):
            self.rebalance.add(pd.Timestamp(group.iloc[-1]))


def capped_inv_vol(vols: pd.Series, cap: float) -> pd.Series:
    """Inverse-vol weights summing to 1, with an iterative single-name cap."""
    vols = vols.dropna()
    vols = vols[vols > 0]
    if vols.empty:
        return vols
    inv = 1.0 / vols
    w = inv / inv.sum()
    if cap >= 1.0:
        return w
    for _ in range(50):
        over = w > cap + 1e-12
        if not over.any():
            break
        free = ~over
        excess = (w[over] - cap).sum()
        w[over] = cap
        if not free.any():
            break
        w[free] = w[free] + excess * (w[free] / w[free].sum())
    return w / w.sum()


def simulate(
    panel: Panel,
    target_fn: Callable[[pd.Timestamp], Mapping[str, float]],
    *,
    cost_bps: float = BASE_COST_BPS,
    start: Optional[pd.Timestamp] = None,
    end: Optional[pd.Timestamp] = None,
) -> pd.DataFrame:
    """Run one sleeve and return a daily frame of net return / equity / traded."""
    start = start or panel.dates[0]
    end = end or panel.dates[-1]
    equity = 1.0
    weights: Dict[str, float] = {"CASH": 1.0}
    pending: Optional[Dict[str, float]] = None
    rows: List[Dict[str, object]] = []
    traded_total = 0.0
    for i, dt in enumerate(panel.dates):
        dt = pd.Timestamp(dt)
        if dt < start or dt > end:
            continue
        prev = pd.Timestamp(panel.dates[i - 1]) if i > 0 else None
        tickers = list(panel.close.columns)
        overnight: Dict[str, float] = {}
        intraday: Dict[str, float] = {}
        if prev is None:
            for t in tickers + ["CASH"]:
                overnight[t] = 0.0
                intraday[t] = 0.0
        else:
            for t in tickers:
                p0 = panel.close.at[prev, t]
                o = panel.open.at[dt, t]
                c = panel.close.at[dt, t]
                if pd.notna(p0) and pd.notna(o) and pd.notna(c) and p0 > 0 and o > 0:
                    overnight[t] = float(o / p0 - 1.0)
                    intraday[t] = float(c / o - 1.0)
                else:
                    overnight[t] = 0.0
                    intraday[t] = 0.0
            bp = panel.bil_close.get(prev)
            bo = panel.bil_open.get(dt)
            bc = panel.bil_close.get(dt)
            if pd.notna(bp) and pd.notna(bo) and pd.notna(bc) and bp > 0 and bo > 0:
                overnight["CASH"] = float(bo / bp - 1.0)
                intraday["CASH"] = float(bc / bo - 1.0)
            else:
                overnight["CASH"] = 0.0
                intraday["CASH"] = 0.0

        port_o = sum(weights.get(t, 0.0) * overnight.get(t, 0.0) for t in weights)
        denom_o = 1.0 + port_o
        w_open = {
            t: weights.get(t, 0.0) * (1.0 + overnight.get(t, 0.0)) / denom_o
            for t in set(weights) | set(overnight)
        }
        traded = 0.0
        cost = 0.0
        if pending is not None:
            keys = set(pending) | set(w_open)
            delta = {k: pending.get(k, 0.0) - w_open.get(k, 0.0) for k in keys}
            traded = 0.5 * sum(abs(v) for v in delta.values())
            cost = traded * cost_bps / 1e4
            w_after = {k: pending.get(k, 0.0) for k in keys}
            pending = None
        else:
            w_after = w_open
        port_d = sum(w_after.get(t, 0.0) * intraday.get(t, 0.0) for t in w_after)
        day_ret = (1.0 + port_o) * (1.0 - cost) * (1.0 + port_d) - 1.0
        equity *= 1.0 + day_ret
        denom_d = 1.0 + port_d
        weights = {
            t: w_after.get(t, 0.0) * (1.0 + intraday.get(t, 0.0)) / denom_d
            for t in w_after
        }
        traded_total += traded
        rows.append({"date": dt, "return": day_ret, "equity": equity, "traded": traded})
        if dt in panel.rebalance and dt < end:
            tw = dict(target_fn(dt))
            tw = {k: float(v) for k, v in tw.items() if abs(float(v)) > 1e-12}
            risky = sum(v for k, v in tw.items() if k != "CASH")
            if risky < 1.0 - 1e-12:
                tw["CASH"] = tw.get("CASH", 0.0) + (1.0 - risky)
            pending = tw
    frame = pd.DataFrame(rows).set_index("date")
    frame.attrs["traded_total"] = traded_total
    return frame


# ---------------------------------------------------------------------------
# Target rules
# ---------------------------------------------------------------------------

def target_trend_budget(
    panel: Panel,
    universe: Sequence[str],
    *,
    trend_kind: str = "sma200",
    cap: float = 0.25,
    fully_invest: bool = False,
) -> Callable[[pd.Timestamp], Mapping[str, float]]:
    universe = [t for t in universe if t in panel.close.columns]

    def fn(dt: pd.Timestamp) -> Mapping[str, float]:
        vols = panel.vol50.loc[dt, universe]
        close = panel.close.loc[dt, universe]
        sma = panel.sma200.loc[dt, universe]
        r200 = panel.ret200.loc[dt, universe]
        valid = vols.notna() & close.notna() & (vols > 0) & sma.notna()
        if not valid.any():
            return {}
        budget = capped_inv_vol(vols[valid], cap)
        if trend_kind == "sma200":
            up = close[valid] > sma[valid]
        elif trend_kind == "ret200":
            up = r200[valid] > 0
        elif trend_kind == "sma200_and_ret200":
            up = (close[valid] > sma[valid]) & (r200[valid] > 0)
        else:
            raise ValueError(trend_kind)
        held = budget[up]
        if held.empty:
            return {}
        if fully_invest:
            return (held / held.sum()).to_dict()
        return held.to_dict()

    return fn


def target_risk_parity(
    panel: Panel,
    universe: Sequence[str],
    *,
    cap: float = 0.40,
    trend_kind: Optional[str] = None,
) -> Callable[[pd.Timestamp], Mapping[str, float]]:
    universe = [t for t in universe if t in panel.close.columns]

    def fn(dt: pd.Timestamp) -> Mapping[str, float]:
        vols = panel.vol50.loc[dt, universe]
        close = panel.close.loc[dt, universe]
        valid = vols.notna() & close.notna() & (vols > 0)
        if not valid.any():
            return {}
        w = capped_inv_vol(vols[valid], cap)
        if trend_kind is not None:
            sma = panel.sma200.loc[dt, universe]
            r200 = panel.ret200.loc[dt, universe]
            if trend_kind == "sma200":
                keep = close[valid] > sma[valid]
            else:
                keep = r200[valid] > 0
            w = w[keep]
            if w.empty:
                return {}
            return (w / w.sum()).to_dict()
        return w.to_dict()

    return fn


def target_dual_momentum(
    panel: Panel,
    universe: Sequence[str],
    *,
    top: int = 5,
    rank_kind: str = "ret200",
    absolute_kind: str = "ret200",
    cap: float = 0.35,
) -> Callable[[pd.Timestamp], Mapping[str, float]]:
    universe = [t for t in universe if t in panel.close.columns]

    def fn(dt: pd.Timestamp) -> Mapping[str, float]:
        vols = panel.vol50.loc[dt, universe]
        close = panel.close.loc[dt, universe]
        rank = panel.ret200.loc[dt, universe] if rank_kind == "ret200" else panel.ret50.loc[dt, universe]
        absolute = panel.ret200.loc[dt, universe] if absolute_kind == "ret200" else panel.ret50.loc[dt, universe]
        valid = vols.notna() & close.notna() & (vols > 0) & rank.notna() & absolute.notna()
        if not valid.any():
            return {}
        eligible = rank[valid][absolute[valid] > 0]
        if eligible.empty:
            return {}
        ordered = sorted(eligible.items(), key=lambda kv: (-kv[1], kv[0]))
        names = [name for name, _ in ordered[:top]]
        w = capped_inv_vol(vols[names], cap)
        if w.empty:
            return {}
        return (w / w.sum()).to_dict()

    return fn


def target_equity_trend(
    panel: Panel,
    universe: Sequence[str] = TREND_BOOK,
    *,
    top: int = 8,
    lookback: int = 185,
) -> Callable[[pd.Timestamp], Mapping[str, float]]:
    universe = [t for t in universe if t in panel.close.columns]
    ret = panel.ret185 if lookback == 185 else panel.ret200

    def fn(dt: pd.Timestamp) -> Mapping[str, float]:
        r = ret.loc[dt, universe]
        close = panel.close.loc[dt, universe]
        valid = r.notna() & close.notna() & (r > 0)
        eligible = r[valid]
        if eligible.empty:
            return {}
        ordered = sorted(eligible.items(), key=lambda kv: (-kv[1], kv[0]))
        names = [name for name, _ in ordered[:top]]
        w = 1.0 / len(names)
        return {name: w for name in names}

    return fn


def combine_inv_vol(
    returns: pd.DataFrame,
    *,
    vol_window: int = 50,
    cap: float = 0.60,
    cost_bps: float = 2.0,
) -> pd.DataFrame:
    """Inverse-vol blend of sleeve return streams, rebalanced monthly.

    Sleeve returns are already net of their own trading costs.  The blend adds
    a small cost for moving capital between sleeves.
    """
    idx = returns.index
    month = idx.to_period("M")
    rebal = set()
    for _, group in pd.Series(idx, index=idx).groupby(month):
        rebal.add(pd.Timestamp(group.iloc[-1]))
    vol = returns.rolling(vol_window, min_periods=vol_window).std() * math.sqrt(252.0)
    weights = pd.DataFrame(np.nan, index=idx, columns=returns.columns)
    current = pd.Series(0.0, index=returns.columns)
    current.iloc[:] = 1.0 / len(returns.columns)
    pending: Optional[pd.Series] = None
    for dt in idx:
        if pending is not None:
            delta = float((pending - current).abs().sum()) * 0.5
            current = pending
            pending = None
            cost = delta * cost_bps / 1e4
        else:
            cost = 0.0
        weights.loc[dt] = current
        if dt in rebal and dt != idx[-1]:
            v = vol.loc[dt]
            if v.notna().all() and (v > 0).all():
                w = capped_inv_vol(v, cap)
                pending = w.reindex(returns.columns).fillna(0.0)
    blend = (returns * weights.fillna(0.0)).sum(axis=1)
    # apply the small sleeve-switch cost on rebalance days
    cost_series = pd.Series(0.0, index=idx)
    traded_series = pd.Series(0.0, index=idx)
    prev = None
    for dt in idx:
        w = weights.loc[dt]
        if prev is not None:
            delta = float((w - prev).abs().sum()) * 0.5
            traded_series.loc[dt] = delta
            cost_series.loc[dt] = delta * cost_bps / 1e4
        prev = w
    blend = blend - cost_series
    out = pd.DataFrame({"return": blend, "traded": traded_series})
    out.attrs["traded_total"] = float(traded_series.sum())
    out["equity"] = (1.0 + out["return"]).cumprod()
    return out


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def max_drawdown(equity: pd.Series) -> Tuple[float, Optional[pd.Timestamp]]:
    peak = equity.cummax()
    dd = equity / peak - 1.0
    trough = dd.idxmin() if len(dd) else None
    return float(dd.min() * 100.0), trough


def metrics(frame: pd.DataFrame, *, cash: pd.Series, label: str = "") -> Dict[str, object]:
    r = frame["return"].dropna()
    if r.empty:
        return {"label": label}
    eq = (1.0 + r).cumprod()
    n = len(r)
    years = n / 252.0
    cagr = eq.iloc[-1] ** (1.0 / years) - 1.0 if years > 0 else 0.0
    vol = float(r.std(ddof=1) * math.sqrt(252.0))
    c = cash.reindex(r.index).fillna(0.0)
    excess = r - c
    sd = float(excess.std(ddof=1))
    sharpe = float(excess.mean() / sd * math.sqrt(252.0)) if sd > 0 else 0.0
    downside = excess[excess < 0]
    dsd = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = float(excess.mean() / dsd * math.sqrt(252.0)) if dsd > 0 else 0.0
    mdd, trough = max_drawdown(eq)
    monthly = (1.0 + r).resample("ME").prod() - 1.0
    worst_month = float(monthly.min() * 100.0) if len(monthly) else 0.0
    worst_month_date = monthly.idxmin() if len(monthly) else None
    yearly = (1.0 + r).resample("YE").prod() - 1.0
    if "traded" in frame.columns:
        traded_total = float(frame["traded"].sum())
    else:
        traded_total = float(frame.attrs.get("traded_total", 0.0))
    turnover = traded_total / years if years > 0 else 0.0
    calmar = (cagr * 100.0 / abs(mdd)) if mdd else 0.0
    return {
        "label": label,
        "sessions": n,
        "years": round(years, 3),
        "cagr_pct": round(cagr * 100.0, 3),
        "vol_pct": round(vol * 100.0, 3),
        "sharpe": round(sharpe, 3),
        "sortino": round(sortino, 3),
        "max_drawdown_pct": round(mdd, 3),
        "max_drawdown_trough": str(trough.date()) if trough is not None else None,
        "worst_month_pct": round(worst_month, 3),
        "worst_month_date": str(worst_month_date.date()) if worst_month_date is not None else None,
        "calmar": round(calmar, 3),
        "turnover_per_year": round(turnover, 3),
        "final_equity": round(float(eq.iloc[-1]), 6),
        "yearly": {str(k.year): round(float(v) * 100.0, 3) for k, v in yearly.items()},
        "monthly": {str(k.date()): round(float(v) * 100.0, 3) for k, v in monthly.items()},
    }


def window(frame: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    out = frame[(frame.index >= start) & (frame.index <= end)].copy()
    return out


def slice_cash(cash: pd.Series, idx: pd.Index) -> pd.Series:
    return cash.reindex(idx).fillna(0.0)


def align_sleeves(frames: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    series = {k: v["return"] for k, v in frames.items()}
    return pd.DataFrame(series).dropna(how="all").fillna(0.0)


def correlation_matrix(returns: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    corr = returns.corr()
    return {
        str(row): {str(col): round(float(corr.loc[row, col]), 3) for col in corr.columns}
        for row in corr.index
    }


def block_bootstrap(
    returns: pd.Series,
    *,
    paths: int = 1000,
    block: int = 20,
    seed: int = MC_SEED,
) -> Dict[str, object]:
    r = returns.dropna().to_numpy(dtype=float)
    n = len(r)
    if n < block or paths <= 0:
        return {}
    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / block))
    max_start = n - block
    cagrs = np.empty(paths)
    dd_mag = np.empty(paths)  # positive drawdown magnitude
    for p in range(paths):
        starts = rng.integers(0, max_start + 1, size=n_blocks)
        sample = np.concatenate([r[s:s + block] for s in starts])[:n]
        eq = np.cumprod(1.0 + sample)
        years = n / 252.0
        cagrs[p] = eq[-1] ** (1.0 / years) - 1.0
        peak = np.maximum.accumulate(eq)
        dd_mag[p] = -float(np.min(eq / peak - 1.0))
    return {
        "paths": paths,
        "block": block,
        "seed": seed,
        "cagr_pct": {
            "p05": round(float(np.percentile(cagrs, 5)) * 100.0, 3),
            "median": round(float(np.percentile(cagrs, 50)) * 100.0, 3),
            "p95": round(float(np.percentile(cagrs, 95)) * 100.0, 3),
        },
        # DD percentiles are on drawdown magnitude, so "p95" is the severe
        # tail (95% of paths have a drawdown no worse than this magnitude).
        "max_drawdown_pct": {
            "median": round(float(np.percentile(dd_mag, 50)) * 100.0, 3),
            "p95": round(float(np.percentile(dd_mag, 95)) * 100.0, 3),
            "worst": round(float(dd_mag.max()) * 100.0, 3),
        },
        "positive_cagr_probability_pct": round(float((cagrs > 0).mean()) * 100.0, 3),
    }


def leverage(
    frame: pd.DataFrame,
    cash: pd.Series,
    *,
    gross: float,
    margin_rate: float = MARGIN_RATE,
) -> pd.DataFrame:
    r = frame["return"].copy()
    c = cash.reindex(r.index).fillna(0.0)
    lev = gross * r - (gross - 1.0) * c - (gross - 1.0) * (margin_rate / 252.0)
    out = pd.DataFrame({"return": lev})
    out.attrs["traded_total"] = frame.attrs.get("traded_total", 0.0) * gross
    if "traded" in frame.columns:
        out["traded"] = frame["traded"] * gross
    out["equity"] = (1.0 + out["return"]).cumprod()
    return out


def fold_select(
    sleeve_returns: pd.DataFrame,
    cash: pd.Series,
    train: Tuple[pd.Timestamp, pd.Timestamp],
    test: Tuple[pd.Timestamp, pd.Timestamp],
) -> Tuple[pd.DataFrame, List[str], Dict[str, float]]:
    tr = sleeve_returns[(sleeve_returns.index >= train[0]) & (sleeve_returns.index <= train[1])]
    scores: Dict[str, float] = {}
    for col in sleeve_returns.columns:
        rr = tr[col].dropna()
        if rr.empty:
            scores[col] = -999.0
            continue
        ex = rr - cash.reindex(rr.index).fillna(0.0)
        sd = float(ex.std(ddof=1))
        scores[col] = float(ex.mean() / sd * math.sqrt(252.0)) if sd > 0 else 0.0
    chosen = [c for c in sleeve_returns.columns if scores.get(c, -999.0) > 0.3]
    te = sleeve_returns[(sleeve_returns.index >= test[0]) & (sleeve_returns.index <= test[1])]
    if not chosen:
        blend = pd.DataFrame({"return": cash.reindex(te.index).fillna(0.0)})
    else:
        blend = combine_inv_vol(te[chosen], cap=0.60, cost_bps=2.0)
    return blend, chosen, scores


def main() -> None:
    px_close, px_open, volume, bil_close, bil_open = load_panel()
    panel = Panel(px_close, px_open, volume, bil_close, bil_open)
    cash = panel.close["BIL"].pct_change(fill_method=None).fillna(0.0)
    cash.index = panel.dates

    rules: Dict[str, Callable[[pd.Timestamp], Mapping[str, float]]] = {}
    # Phase 1.1 - cross-asset time-series trend
    rules["A_trend_all_sma200"] = target_trend_budget(panel, RISK_ALL, trend_kind="sma200", cap=0.25)
    rules["A_trend_all_ret200"] = target_trend_budget(panel, RISK_ALL, trend_kind="ret200", cap=0.25)
    rules["A_trend_all_sma_full"] = target_trend_budget(panel, RISK_ALL, trend_kind="sma200", cap=0.25, fully_invest=True)
    # Phase 1.2 - commodities / real assets
    rules["B_commod_sma200"] = target_trend_budget(panel, COMMODITIES, trend_kind="sma200", cap=0.50)
    rules["B_commod_ret200"] = target_trend_budget(panel, COMMODITIES, trend_kind="ret200", cap=0.50)
    rules["B_commod_sma_full"] = target_trend_budget(panel, COMMODITIES, trend_kind="sma200", cap=0.50, fully_invest=True)
    # Phase 1.3 - credit and duration risk parity
    rules["C_credit_rp"] = target_risk_parity(panel, CREDIT, cap=0.40)
    rules["C_credit_rp_sma"] = target_risk_parity(panel, CREDIT, cap=0.40, trend_kind="sma200")
    # Phase 1.4 - cross-asset dual momentum
    rules["D_dual_top5"] = target_dual_momentum(panel, RISK_ALL, top=5, cap=0.35)
    rules["D_dual_top5_50"] = target_dual_momentum(panel, RISK_ALL, top=5, rank_kind="ret50", absolute_kind="ret200", cap=0.35)
    # Phase 1.5 - existing equity trend book
    rules["E_equity_trend_185_8"] = target_equity_trend(panel, TREND_BOOK, top=8, lookback=185)

    frames = {name: simulate(panel, fn, cost_bps=BASE_COST_BPS) for name, fn in rules.items()}

    # Primary sleeves for the report
    primary = ["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5", "E_equity_trend_185_8"]
    prim_ret = align_sleeves({k: frames[k] for k in primary})
    comm = align_sleeves({k: frames[k] for k in ["B_commod_sma200", "C_credit_rp"]})

    def report(frame: pd.DataFrame, label: str, start: pd.Timestamp, end: pd.Timestamp) -> Dict[str, object]:
        f = window(frame, start, end)
        return metrics(f, cash=cash, label=label)

    out: Dict[str, object] = {
        "data": {
            "tickers": sorted(panel.close.columns),
            "sessions": int(len(panel.dates)),
            "start": str(panel.dates[0].date()),
            "end": str(panel.dates[-1].date()),
            "cash_proxy": "BIL",
            "cost_bps": BASE_COST_BPS,
            "high_cost_bps": HIGH_COST_BPS,
        },
        "phase1": {},
        "phase2": {},
        "phase5": {},
        "walk_forward": [],
        "years": {},
        "monte_carlo": {},
        "leverage": {},
        "correlations": {},
    }

    spy_oos = panel.rets["SPY"].loc[OOS_START:OOS_END]
    for name in rules:
        fr = window(frames[name], OOS_START, OOS_END)["return"]
        joined = pd.concat([fr.rename("sleeve"), spy_oos.rename("spy")], axis=1).dropna()
        spy_corr = float(joined.corr().iloc[0, 1]) if len(joined) > 2 else float("nan")
        out["phase1"][name] = {
            "IS": report(frames[name], f"{name} IS", IS_START, IS_END),
            "OOS": report(frames[name], f"{name} OOS", OOS_START, OOS_END),
            "FULL": report(frames[name], f"{name} FULL", panel.dates[0], panel.dates[-1]),
            "spy_correlation_OOS": round(spy_corr, 3),
        }

    # Phase 2 - survivors by OOS Sharpe > 0.3 and positive OOS CAGR
    oos = prim_ret[(prim_ret.index >= OOS_START) & (prim_ret.index <= OOS_END)]
    survivors: List[str] = []
    for col in ["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5"]:
        m = metrics(pd.DataFrame({"return": oos[col]}).assign(), cash=cash, label=col)
        if m.get("cagr_pct", -999) > 0 and m.get("sharpe", -999) > 0.3:
            survivors.append(col)
    ens = combine_inv_vol(prim_ret[survivors], cap=0.60, cost_bps=2.0) if survivors else pd.DataFrame({"return": cash})
    out["phase2"] = {
        "survivors": survivors,
        "OOS": report(ens, "ensemble OOS", OOS_START, OOS_END),
        "IS": report(ens, "ensemble IS", IS_START, IS_END),
        "FULL": report(ens, "ensemble FULL", panel.dates[0], panel.dates[-1]),
        "correlations_OOS": correlation_matrix(
            prim_ret[(prim_ret.index >= OOS_START) & (prim_ret.index <= OOS_END)][
                ["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5", "E_equity_trend_185_8"]
            ]
        ),
        "correlations_full": correlation_matrix(
            prim_ret[["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5", "E_equity_trend_185_8"]]
        ),
    }

    # Phase 5 - best non-equity sleeve blended with the equity trend book
    best_non_equity = None
    best_score = -999.0
    for name in ["B_commod_sma200", "C_credit_rp"]:
        m = metrics(window(frames[name], OOS_START, OOS_END), cash=cash)
        score = float(m.get("sharpe", -999))
        if score > best_score:
            best_score = score
            best_non_equity = name
    blend = combine_inv_vol(prim_ret[["E_equity_trend_185_8", best_non_equity]], cap=0.75, cost_bps=2.0)
    out["phase5"] = {
        "best_non_equity": best_non_equity,
        "best_non_equity_oos_sharpe": round(best_score, 3),
        "blend": {
            "OOS": report(blend, "blend OOS", OOS_START, OOS_END),
            "IS": report(blend, "blend IS", IS_START, IS_END),
            "FULL": report(blend, "blend FULL", panel.dates[0], panel.dates[-1]),
        },
        "correlation_equity_vs_non_equity_OOS": round(
            float(
                prim_ret.loc[(prim_ret.index >= OOS_START) & (prim_ret.index <= OOS_END),
                             ["E_equity_trend_185_8", best_non_equity]].corr().iloc[0, 1]
            ),
            3,
        ),
    }

    # Four-fold walk-forward.  Every candidate is evaluated on the same folds.
    # ``ensemble_train`` and ``blend_train`` choose sleeves using only the
    # expanding training window; the fixed rows are reported for comparison.
    fold_sleeves = prim_ret[["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5"]]
    train_start = pd.Timestamp("2010-01-04")
    wf_candidates: Dict[str, List[Dict[str, object]]] = {
        "equity_trend": [],
        "blend_fixed_B": [],
        "blend_train": [],
        "ensemble_train": [],
        "ensemble_oos_survivors": [],
    }
    for k, (t0, t1) in enumerate(SPLIT_4, start=1):
        train = (train_start, t0 - pd.Timedelta(days=1))
        test = (t0, t1)
        ens_fold, chosen, scores = fold_select(fold_sleeves, cash, train, test)
        ne_scores = {name: scores.get(name, -999.0) for name in ["B_commod_sma200", "C_credit_rp"]}
        ne_choice = max(ne_scores, key=lambda n: ne_scores[n])
        blend_fold = combine_inv_vol(
            prim_ret.loc[(prim_ret.index >= t0) & (prim_ret.index <= t1),
                         ["E_equity_trend_185_8", ne_choice]],
            cap=0.75, cost_bps=2.0,
        )
        survivors_fixed = [n for n in ["A_trend_all_sma200", "B_commod_sma200", "D_dual_top5"]]
        ens_fixed = combine_inv_vol(
            prim_ret.loc[(prim_ret.index >= t0) & (prim_ret.index <= t1), survivors_fixed],
            cap=0.60, cost_bps=2.0,
        )
        fixed_blend = combine_inv_vol(
            prim_ret.loc[(prim_ret.index >= t0) & (prim_ret.index <= t1),
                         ["E_equity_trend_185_8", "B_commod_sma200"]],
            cap=0.75, cost_bps=2.0,
        )
        eq = window(frames["E_equity_trend_185_8"], t0, t1)
        base = {
            "fold": k,
            "train": [str(train[0].date()), str(train[1].date())],
            "test": [str(t0.date()), str(t1.date())],
            "train_sharpe": {key: round(val, 3) for key, val in scores.items()},
        }
        wf_candidates["equity_trend"].append({**base, "chosen": ["E_equity_trend_185_8"], "test": metrics(eq, cash=cash)})
        wf_candidates["blend_fixed_B"].append({**base, "chosen": ["E_equity_trend_185_8", "B_commod_sma200"], "test": metrics(fixed_blend, cash=cash)})
        wf_candidates["blend_train"].append({**base, "chosen": ["E_equity_trend_185_8", ne_choice], "test": metrics(blend_fold, cash=cash)})
        wf_candidates["ensemble_train"].append({**base, "chosen": chosen, "test": metrics(ens_fold, cash=cash)})
        wf_candidates["ensemble_oos_survivors"].append({**base, "chosen": survivors_fixed, "test": metrics(ens_fixed, cash=cash)})
    out["walk_forward"] = wf_candidates
    out["walk_forward_summary"] = {}
    for name, rows in wf_candidates.items():
        cagrs = [float(r["test"]["cagr_pct"]) for r in rows]
        sharpes = [float(r["test"]["sharpe"]) for r in rows]
        dds = [float(r["test"]["max_drawdown_pct"]) for r in rows]
        out["walk_forward_summary"][name] = {
            "median_cagr_pct": round(float(np.median(cagrs)), 3),
            "median_sharpe": round(float(np.median(sharpes)), 3),
            "worst_fold_cagr_pct": round(min(cagrs), 3),
            "worst_fold_drawdown_pct": round(min(dds), 3),
            "positive_folds": int(sum(1 for x in cagrs if x > 0)),
        }

    # Full OOS ensemble is the Phase-2 combination; also report the phase-5 blend
    candidates = {"ensemble": ens, "blend": blend}
    best_name = max(candidates, key=lambda n: float(metrics(window(candidates[n], OOS_START, OOS_END), cash=cash).get("sharpe", -999)))
    final = candidates[best_name]
    out["final_choice"] = best_name
    out["final_OOS"] = report(final, "final OOS", OOS_START, OOS_END)
    out["final_FULL"] = report(final, "final FULL", panel.dates[0], panel.dates[-1])

    # Year table
    full = metrics(window(final, panel.dates[0], panel.dates[-1]), cash=cash)
    out["years"] = full.get("yearly", {})

    # Monte Carlo on the OOS daily returns
    oos_frame = window(final, OOS_START, OOS_END)
    out["monte_carlo"] = block_bootstrap(oos_frame["return"], paths=1000, block=20, seed=MC_SEED)
    out["monte_carlo_references"] = {
        "equity_trend_1.0x": block_bootstrap(
            window(frames["E_equity_trend_185_8"], OOS_START, OOS_END)["return"],
            paths=1000, block=20, seed=MC_SEED,
        ),
        "blend_1.25x": block_bootstrap(
            leverage(oos_frame, cash, gross=1.25)["return"], paths=1000, block=20, seed=MC_SEED,
        ),
        "equity_trend_1.25x": block_bootstrap(
            leverage(window(frames["E_equity_trend_185_8"], OOS_START, OOS_END), cash, gross=1.25)["return"],
            paths=1000, block=20, seed=MC_SEED,
        ),
    }

    # Phase 3 - leverage / vol-target frontier on the final combination
    base_oos = window(final, OOS_START, OOS_END)
    base_vol = float(base_oos["return"].std(ddof=1) * math.sqrt(252.0) * 100.0)
    ladder = [round(1.0 + 0.05 * i, 2) for i in range(6)] + [1.50]
    rows = []
    for gross in ladder:
        lev = leverage(base_oos, cash, gross=gross)
        m = metrics(lev, cash=cash, label=f"{gross:.2f}x")
        promotable = gross <= 1.25 + 1e-9
        m["gross"] = gross
        m["promotable"] = promotable
        m["note"] = "PROMOTABLE" if promotable else "NOT PROMOTABLE - diagnostic only"
        rows.append(m)
    out["leverage"] = {
        "base_oos_vol_pct": round(base_vol, 3),
        "margin_rate_pct": MARGIN_RATE * 100.0,
        "ladder": rows,
        "vol_targets": [],
    }
    # Vol-target rows: requested target -> gross clipped to policy ceiling
    for target in [10, 15, 20, 25, 30, 35]:
        raw_gross = target / base_vol if base_vol > 0 else 1.0
        gross = min(max(raw_gross, 1.0), 1.25)
        m = metrics(leverage(base_oos, cash, gross=gross), cash=cash, label=f"{target}% target")
        m.update({
            "target_vol_pct": target,
            "requested_gross": round(raw_gross, 3),
            "gross": round(gross, 3),
            "promotable": True,
        })
        out["leverage"]["vol_targets"].append(m)
    # Single 1.5x diagnostic already in ladder; add a 35% target diagnostic at 1.5x
    diag = metrics(leverage(base_oos, cash, gross=1.5), cash=cash, label="35% target / 1.5x")
    diag.update({"target_vol_pct": 35, "requested_gross": round(35 / base_vol, 3), "gross": 1.5,
                 "promotable": False, "note": "NOT PROMOTABLE - diagnostic only"})
    out["leverage"]["vol_targets"].append(diag)

    # Reference frontier on the existing equity trend book (Phase-5 comparison)
    eq_oos = window(frames["E_equity_trend_185_8"], OOS_START, OOS_END)
    eq_vol = float(eq_oos["return"].std(ddof=1) * math.sqrt(252.0) * 100.0)
    out["leverage_equity_reference"] = {
        "base_oos_vol_pct": round(eq_vol, 3),
        "rows": [],
    }
    for gross in [1.0, 1.10, 1.25, 1.50]:
        m = metrics(leverage(eq_oos, cash, gross=gross), cash=cash, label=f"E {gross:.2f}x")
        m.update({"gross": gross, "promotable": gross <= 1.25 + 1e-9,
                  "note": "PROMOTABLE" if gross <= 1.25 + 1e-9 else "NOT PROMOTABLE - diagnostic only"})
        out["leverage_equity_reference"]["rows"].append(m)
    # Extra combination candidates for the verdict comparison
    extra_defs = {
        "E_plus_C": ["E_equity_trend_185_8", "C_credit_rp"],
        "E_plus_BC": ["E_equity_trend_185_8", "B_commod_sma200", "C_credit_rp"],
        "E_plus_BD": ["E_equity_trend_185_8", "B_commod_sma200", "D_dual_top5"],
        "all_five": ["A_trend_all_sma200", "B_commod_sma200", "C_credit_rp", "D_dual_top5", "E_equity_trend_185_8"],
    }
    out["extra_candidates"] = {}
    for name, cols in extra_defs.items():
        cand = combine_inv_vol(prim_ret[cols], cap=0.75, cost_bps=2.0)
        out["extra_candidates"][name] = {
            "cols": cols,
            "OOS": report(cand, f"{name} OOS", OOS_START, OOS_END),
            "FULL": report(cand, f"{name} FULL", panel.dates[0], panel.dates[-1]),
        }

    # Cost sensitivity for the final combination
    # Re-run the primary rules at high cost, then rebuild the same combination.
    if best_name == "ensemble":
        frames_hi = {n: simulate(panel, rules[n], cost_bps=HIGH_COST_BPS) for n in survivors}
        ret_hi = align_sleeves(frames_hi)
        final_hi = combine_inv_vol(ret_hi[survivors], cap=0.60, cost_bps=2.0)
    else:
        frames_hi = {n: simulate(panel, rules[n], cost_bps=HIGH_COST_BPS) for n in ["E_equity_trend_185_8", best_non_equity]}
        ret_hi = align_sleeves(frames_hi)
        final_hi = combine_inv_vol(ret_hi[["E_equity_trend_185_8", best_non_equity]], cap=0.75, cost_bps=2.0)
    out["cost_sensitivity"] = {
        "base_10bps": out["final_OOS"],
        "high_15bps": report(window(final_hi, OOS_START, OOS_END), "final OOS high cost", OOS_START, OOS_END),
    }

    # SPY reference
    spy_ret = panel.rets["SPY"]
    spy_frame = pd.DataFrame({"return": spy_ret}).loc[OOS_START:OOS_END]
    spy_frame.attrs["traded_total"] = 0.0
    out["spy_reference_OOS"] = metrics(spy_frame, cash=cash, label="SPY buy-and-hold OOS")
    out["spy_reference_full"] = metrics(pd.DataFrame({"return": spy_ret}).loc[panel.dates[0]:panel.dates[-1]], cash=cash, label="SPY full")

    out["cash_reference_OOS"] = metrics(pd.DataFrame({"return": cash}).loc[OOS_START:OOS_END], cash=cash, label="BIL OOS")

    # Save
    out_path = ROOT / "scratch" / "v12_nocrypto_results.json"
    out_path.parent.mkdir(exist_ok=True)
    with out_path.open("w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=2, default=str)
    print(json.dumps({
        "results": str(out_path),
        "final_choice": out["final_choice"],
        "survivors": survivors,
        "best_non_equity": best_non_equity,
        "final_OOS": {k: out["final_OOS"].get(k) for k in ("cagr_pct", "sharpe", "max_drawdown_pct", "vol_pct", "worst_month_pct", "turnover_per_year")},
        "walk_forward_summary": out["walk_forward_summary"],
        "fold_tests": [
            {"fold": f["fold"], "chosen": f["chosen"], **{k: f["test"].get(k) for k in ("cagr_pct", "sharpe", "max_drawdown_pct")}}
            for f in out["walk_forward"]["ensemble_train"]
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
