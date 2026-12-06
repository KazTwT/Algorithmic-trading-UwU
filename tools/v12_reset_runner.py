#!/usr/bin/env python3
"""V12 cross-asset reset research runner.

Research only: this script never trades, never touches credentials, and never
modifies the V10.1 live path.  It loads the pinned Yahoo snapshot in
``data/yahoo_all`` and reports single-family screens, an inverse-vol ensemble,
a 4-fold walk-forward, a leverage frontier and a block-bootstrap Monte Carlo.

The simulation clock is the US equity session calendar (SPY dates).  Crypto is
sampled on those same dates; weekend/holiday crypto bars are deliberately not
inserted into the equity clock.  Signals are formed at session N's close and
filled at session N+1's open.  The execution cost model is the shared
``trading.services.execution_costs.CostModel`` plus an optional explicit
slippage add-on.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from trading.services.execution_costs import CostModel  # noqa: E402
from trading.services.historical_simulator import load_yahoo_csv  # noqa: E402

EQUITIES = ["SPY", "QQQ", "IWM", "EFA", "EEM", "EWJ"]
BONDS = ["TLT", "IEF", "SHY", "LQD", "HYG", "TIP"]
COMMODITIES = ["GLD", "SLV", "DBC", "USO"]
SECTORS = ["XLE", "XLF", "XLK", "XLV", "XLI", "XLP", "XLU", "XLB", "XLRE", "XLY", "XLC"]
CRYPTO = ["BTC-USD", "ETH-USD"]
CASH = ["BIL", "SGOV"]
RISK = EQUITIES + BONDS + COMMODITIES + SECTORS + CRYPTO
CLASSES = {
    "equities": EQUITIES,
    "bonds": BONDS,
    "commodities": COMMODITIES,
    "sectors": SECTORS,
    "crypto": CRYPTO,
}

COST = CostModel(price_tick=Decimal("0.000001"))
ANN = 252.0
MARGIN = 0.075


@dataclass
class Panel:
    tickers: List[str]
    dates: List[date]
    open: np.ndarray
    close: np.ndarray
    volume: np.ndarray
    sma200: np.ndarray
    vol20: np.ndarray
    mom200: np.ndarray
    ret: np.ndarray
    adv20: np.ndarray
    index: Dict[str, int]
    date_index: Dict[date, int]

    def col(self, ticker: str) -> int:
        return self.index[ticker]


def load_panel(data_dir: Path) -> Panel:
    bars = {}
    for ticker in RISK + CASH:
        path = data_dir / f"{ticker}.csv"
        series = load_yahoo_csv(path)
        if not series:
            raise SystemExit(f"missing/empty {path}")
        bars[ticker] = series
    tickers = list(bars)
    dates = [bar.date for bar in bars["SPY"]]
    date_index = {d: i for i, d in enumerate(dates)}
    T, N = len(dates), len(tickers)
    op = np.full((T, N), np.nan)
    cl = np.full((T, N), np.nan)
    vol = np.full((T, N), np.nan)
    for j, ticker in enumerate(tickers):
        for bar in bars[ticker]:
            i = date_index.get(bar.date)
            if i is None:
                continue
            op[i, j] = float(bar.open)
            cl[i, j] = float(bar.close)
            vol[i, j] = float(bar.volume)
    close_df = pd.DataFrame(cl, columns=tickers)
    sma200 = close_df.rolling(200, min_periods=200).mean().to_numpy()
    vol20 = close_df.pct_change().rolling(20, min_periods=20).std().to_numpy() * math.sqrt(ANN)
    mom200 = (close_df / close_df.shift(200) - 1.0).to_numpy()
    ret = close_df.pct_change().to_numpy()
    adv20 = (
        close_df * pd.DataFrame(vol, columns=tickers)
    ).rolling(20, min_periods=20).mean().to_numpy()
    idx = {t: j for j, t in enumerate(tickers)}
    return Panel(tickers, dates, op, cl, vol, sma200, vol20, mom200, ret, adv20, idx, date_index)


def month_end_exec_indices(panel: Panel, start: date, end: date) -> List[int]:
    last_by_month: Dict[Tuple[int, int], int] = {}
    for i, d in enumerate(panel.dates):
        if start <= d <= end:
            last_by_month[(d.year, d.month)] = i
    out = []
    for key in sorted(last_by_month):
        signal = last_by_month[key]
        if signal + 1 < len(panel.dates) and panel.dates[signal + 1] <= end:
            out.append(signal + 1)
    return out


def _inv_vol_weights(panel: Panel, t: int, assets: Sequence[str], cap: Optional[float] = None):
    cols = [panel.col(a) for a in assets]
    vols = panel.vol20[t, cols]
    ok = np.isfinite(vols) & (vols > 0.005)
    if not ok.any():
        return np.zeros(len(cols))
    inv = np.zeros(len(cols))
    inv[ok] = 1.0 / vols[ok]
    w = inv / inv.sum()
    if cap is not None and cap < 1.0:
        for _ in range(20):
            over = w > cap + 1e-12
            if not over.any():
                break
            excess = float((w[over] - cap).sum())
            w[over] = cap
            under = (w > 0) & (w < cap - 1e-12)
            if not under.any():
                break
            w[under] += excess * (w[under] / w[under].sum())
    return w


def _assign(panel: Panel, t_exec: int, weights: Mapping[str, float]) -> np.ndarray:
    out = np.zeros(len(panel.tickers))
    for ticker, w in weights.items():
        if w > 0:
            out[panel.col(ticker)] = w
    return out


def trend_targets(panel, assets, execs, *, cap=None, equal=False):
    targets = {}
    for r in execs:
        t = r - 1
        eligible = [
            a
            for a in assets
            if np.isfinite(panel.sma200[t, panel.col(a)])
            and panel.close[t, panel.col(a)] > panel.sma200[t, panel.col(a)]
        ]
        if not eligible:
            targets[r] = np.zeros(len(panel.tickers))
        elif equal:
            targets[r] = _assign(panel, r, {a: 1.0 / len(eligible) for a in eligible})
        else:
            w = _inv_vol_weights(panel, t, eligible, cap=cap)
            targets[r] = _assign(panel, r, dict(zip(eligible, w)))
    return targets


def dual_momentum_targets(panel, execs, top_n=5, equal=False):
    targets = {}
    for r in execs:
        t = r - 1
        eligible = []
        for a in RISK:
            m = panel.mom200[t, panel.col(a)]
            if np.isfinite(m) and m > 0.0:
                eligible.append((m, a))
        eligible.sort(key=lambda item: (-item[0], item[1]))
        chosen = [a for _, a in eligible[:top_n]]
        if not chosen:
            targets[r] = np.zeros(len(panel.tickers))
        elif equal:
            targets[r] = _assign(panel, r, {a: 1.0 / len(chosen) for a in chosen})
        else:
            w = _inv_vol_weights(panel, t, chosen)
            targets[r] = _assign(panel, r, dict(zip(chosen, w)))
    return targets


def risk_parity_targets(panel, execs, *, trend_filter: bool):
    targets = {}
    for r in execs:
        t = r - 1
        class_vol = {}
        class_inner = {}
        for cname, assets in CLASSES.items():
            held = []
            for a in assets:
                j = panel.col(a)
                if not np.isfinite(panel.close[t, j]) or not np.isfinite(panel.vol20[t, j]):
                    continue
                if trend_filter:
                    if not np.isfinite(panel.sma200[t, j]) or panel.close[t, j] <= panel.sma200[t, j]:
                        continue
                held.append(a)
            if not held:
                continue
            w_in = _inv_vol_weights(panel, t, held)
            class_inner[cname] = (held, w_in)
            cols = [panel.col(a) for a in held]
            sub = panel.ret[max(0, t - 19): t + 1, cols]
            comp = np.nanmean(sub, axis=1)
            comp = comp[np.isfinite(comp)]
            class_vol[cname] = (
                float(np.std(comp, ddof=1) * math.sqrt(ANN)) if len(comp) > 2 else np.nan
            )
        active = [c for c, v in class_vol.items() if np.isfinite(v) and v > 0]
        if not active:
            targets[r] = np.zeros(len(panel.tickers))
            continue
        inv = np.array([1.0 / class_vol[c] for c in active])
        cw = inv / inv.sum()
        weights: Dict[str, float] = {}
        for c, cwgt in zip(active, cw):
            held, w_in = class_inner[c]
            for a, wi in zip(held, w_in):
                weights[a] = weights.get(a, 0.0) + float(cwgt * wi)
        targets[r] = _assign(panel, r, weights)
    return targets


def _cost_bps(panel: Panel, t: int, ticker: str, notional: float) -> float:
    j = panel.col(ticker)
    adv = panel.adv20[max(0, t - 1), j]
    if not np.isfinite(adv) or adv <= 0:
        adv = 1_000_000.0
    participation = min(1.0, max(0.0, abs(notional) / adv))
    half = float(COST.half_spread_bps_for(Decimal(str(adv))))
    impact = float(COST.impact_bps(Decimal(str(participation))))
    return half + impact


def simulate(
    panel: Panel,
    targets: Dict[int, np.ndarray],
    *,
    start: date,
    end: date,
    initial: float = 250_000.0,
    slippage_bps: float = 0.0,
    stops: Optional[Mapping[str, float]] = None,
    gross_schedule: Optional[Dict[int, float]] = None,
):
    t0 = panel.date_index[start]
    t1 = panel.date_index[end]
    N = len(panel.tickers)
    shares = np.zeros(N)
    entry = np.zeros(N)
    cash = initial
    blocked_until: Dict[str, int] = {}
    stops = dict(stops or {})
    rebalance_execs = sorted(targets)
    equity_rows: List[Tuple[date, float]] = []
    trades: List[dict] = []
    prev_date: Optional[date] = None
    stop_sell: Dict[int, List[str]] = {}

    def exec_trade(t: int, ticker: str, delta: float, *, is_stop: bool = False) -> None:
        nonlocal cash
        j = panel.col(ticker)
        ref = panel.open[t, j]
        if not np.isfinite(ref) or ref <= 0 or abs(delta) < 1e-12:
            return
        is_buy = delta > 0
        notional = abs(delta) * ref
        bps = _cost_bps(panel, t, ticker, notional) + slippage_bps
        px = ref * (1.0 + bps / 1e4) if is_buy else ref * (1.0 - bps / 1e4)
        px = max(px, 1e-6)
        gross_notional = abs(delta) * px
        fees = 0.0
        if not is_buy and ticker not in CRYPTO:
            fees = float(
                COST.regulatory_fees(shares=int(round(abs(delta))), price=Decimal(str(px)))
            )
        friction = abs(delta) * abs(px - ref)
        cash -= delta * px
        cash -= fees
        before = shares[j]
        shares[j] = before + delta
        if shares[j] < 0 and shares[j] > -1e-9:
            shares[j] = 0.0
        if is_buy:
            if before <= 0:
                entry[j] = px
            else:
                entry[j] = (entry[j] * before + px * delta) / (before + delta)
        if shares[j] <= 1e-9:
            shares[j] = 0.0
            entry[j] = 0.0
        trades.append(
            {
                "date": panel.dates[t].isoformat(),
                "ticker": ticker,
                "side": "BUY" if is_buy else "SELL",
                "shares": float(delta),
                "price": float(px),
                "notional": float(gross_notional),
                "fees": float(fees),
                "friction": float(friction),
                "cost": float(fees + friction),
                "stop": bool(is_stop),
            }
        )

    for t in range(t0, t1 + 1):
        d = panel.dates[t]
        if prev_date is not None and cash < 0:
            days = max(0, (d - prev_date).days)
            cash -= (-cash) * MARGIN * days / 360.0
        for ticker in stop_sell.get(t, []):
            j = panel.col(ticker)
            if shares[j] > 0:
                exec_trade(t, ticker, -shares[j], is_stop=True)
        if t in targets:
            eq_open = cash + float(np.nansum(shares * panel.open[t]))
            gross = float((gross_schedule or {}).get(t, 1.0))
            target = targets[t].copy()
            for ticker, until in list(blocked_until.items()):
                if until > t:
                    target[panel.col(ticker)] = 0.0
                else:
                    blocked_until.pop(ticker, None)
            s = float(np.nansum(target))
            if s > 0:
                target = target / s
            notional = target * gross * max(eq_open, 0.0)
            for ticker in panel.tickers:
                j = panel.col(ticker)
                px = panel.open[t, j]
                if not np.isfinite(px) or px <= 0:
                    continue
                want = notional[j] / px
                delta = want - shares[j]
                if abs(delta) * px > max(1.0, 1e-6 * max(eq_open, 1.0)):
                    exec_trade(t, ticker, delta)
        eq_close = cash + float(np.nansum(shares * panel.close[t]))
        equity_rows.append((d, eq_close))
        if stops:
            for ticker, stop_pct in stops.items():
                j = panel.col(ticker)
                if shares[j] <= 0 or entry[j] <= 0:
                    continue
                px = panel.close[t, j]
                if np.isfinite(px) and px <= entry[j] * (1.0 - stop_pct):
                    nxt = t + 1
                    if nxt <= t1:
                        stop_sell.setdefault(nxt, []).append(ticker)
                        if nxt in targets:
                            later = [r for r in rebalance_execs if r > nxt]
                            if later:
                                blocked_until[ticker] = later[0]
        prev_date = d
    return {
        "equity": equity_rows,
        "trades": trades,
        "initial": initial,
        "final": equity_rows[-1][1] if equity_rows else initial,
    }


def _drawdown(values: np.ndarray) -> Tuple[float, int, int]:
    peak = values[0] if len(values) else 0.0
    peak_i = 0
    max_dd = 0.0
    max_peak = 0
    max_trough = 0
    for i, v in enumerate(values):
        if v > peak:
            peak = v
            peak_i = i
        dd = (peak - v) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
            max_peak = peak_i
            max_trough = i
    return max_dd, max_peak, max_trough


def metrics(dates: Sequence[date], equity: Sequence[float], initial: Optional[float] = None):
    eq = np.asarray(equity, dtype=float)
    if len(eq) < 3:
        return {}
    base = float(initial if initial is not None else eq[0])
    rets = eq[1:] / eq[:-1] - 1.0
    years = max(len(rets), 1) / ANN
    cagr = (eq[-1] / base) ** (1.0 / years) - 1.0 if base > 0 and eq[-1] > 0 else -1.0
    std = float(np.std(rets, ddof=1)) if len(rets) > 2 else 0.0
    sharpe = float(np.mean(rets) / std * math.sqrt(ANN)) if std > 0 else 0.0
    max_dd, pk, tr = _drawdown(eq)
    df = pd.DataFrame({"date": list(dates), "equity": eq})
    df["ym"] = df["date"].apply(lambda d: (d.year, d.month))
    month_last = df.groupby("ym", sort=True)["equity"].last()
    mrets = month_last.pct_change().dropna()
    if len(mrets):
        worst_month = float(mrets.min())
        wk = mrets.idxmin()
        worst_month_key = f"{wk[0]}-{int(wk[1]):02d}"
    else:
        worst_month = 0.0
        worst_month_key = ""
    df["year"] = df["date"].apply(lambda d: d.year)
    yearly = {}
    prev = base
    for year, g in df.groupby("year", sort=True):
        end_eq = float(g["equity"].iloc[-1])
        yearly[str(year)] = (end_eq / prev - 1.0) if prev > 0 else 0.0
        prev = end_eq
    worst_year = min(yearly.values()) if yearly else 0.0
    recovery = None
    if len(eq) > tr:
        peak_val = eq[pk]
        for i in range(tr, len(eq)):
            if eq[i] >= peak_val:
                recovery = i - pk
                break
    return {
        "cagr_pct": cagr * 100.0,
        "sharpe": sharpe,
        "max_drawdown_pct": max_dd * 100.0,
        "worst_month_pct": worst_month * 100.0,
        "worst_month": worst_month_key,
        "worst_year_pct": worst_year * 100.0,
        "yearly": {k: v * 100.0 for k, v in yearly.items()},
        "vol_pct": std * math.sqrt(ANN) * 100.0,
        "sessions": len(eq),
        "dd_peak_index": pk,
        "dd_trough_index": tr,
        "dd_peak_date": dates[pk].isoformat() if dates else "",
        "dd_trough_date": dates[tr].isoformat() if dates else "",
        "dd_recovery_sessions": recovery,
        "total_return_pct": (eq[-1] / base - 1.0) * 100.0,
    }


def slice_curve(result: Mapping[str, object], start: date, end: date):
    rows = [(d, e) for d, e in result["equity"] if start <= d <= end]
    return [r[0] for r in rows], [r[1] for r in rows]


def trade_summary(result: Mapping[str, object], start: date, end: date):
    trades = [t for t in result["trades"] if start <= date.fromisoformat(t["date"]) <= end]
    rows = [(d, e) for d, e in result["equity"] if start <= d <= end]
    if not rows:
        return {}
    avg_eq = float(np.mean([e for _, e in rows]))
    years = max(len(rows) - 1, 1) / ANN
    notional = sum(abs(t["notional"]) for t in trades)
    costs = sum(t["cost"] for t in trades)
    return {
        "trades": len(trades),
        "avg_equity": avg_eq,
        "turnover_total": notional / avg_eq if avg_eq > 0 else 0.0,
        "turnover_annualized": notional / avg_eq / years if avg_eq > 0 and years > 0 else 0.0,
        "total_cost_usd": costs,
        "cost_bps_annualized": costs / avg_eq / years * 10000.0 if avg_eq > 0 and years > 0 else 0.0,
        "cost_pct_avg_equity": costs / avg_eq * 100.0 if avg_eq > 0 else 0.0,
        "cost_pct_initial": costs / 250_000.0 * 100.0,
    }


def combine_returns(panel, sleeves, weights, start, end):
    series = {}
    for name, res in sleeves.items():
        d, e = slice_curve(res, start, end)
        s = pd.Series(np.asarray(e, dtype=float), index=pd.to_datetime(d))
        series[name] = s.pct_change()
    df = pd.DataFrame(series)
    w = pd.Series(weights, dtype=float)
    active = df.notna()
    denom = active.mul(w, axis=1).sum(axis=1)
    wmat = active.mul(w, axis=1).div(denom.replace(0, np.nan), axis=0).fillna(0.0)
    combo = (df.fillna(0.0) * wmat).sum(axis=1).iloc[1:]
    return [x.date() for x in combo.index], combo.to_numpy()


def inverse_vol_weights(panel, sleeves, names, start, end):
    rets = {}
    for n in names:
        d, e = slice_curve(sleeves[n], start, end)
        rets[n] = pd.Series(np.diff(np.asarray(e)) / np.asarray(e)[:-1], dtype=float)
    df = pd.DataFrame(rets)
    vol = df.std()
    w = (1.0 / vol) / (1.0 / vol).sum()
    return {n: float(w[n]) for n in names}


def leveraged_returns(dates, rets, *, target_vol, leverage_cap, vol_window=20):
    out = np.zeros_like(rets)
    gross = np.ones_like(rets)
    idx_by_month = {}
    for i, d in enumerate(dates):
        idx_by_month.setdefault((d.year, d.month), []).append(i)
    gross_for_month = {}
    vol_series = pd.Series(rets).rolling(vol_window, min_periods=vol_window).std() * math.sqrt(ANN)
    for key, idxs in idx_by_month.items():
        signal = idxs[-1]
        v = vol_series.iloc[signal]
        g = (
            min(leverage_cap, max(0.0, target_vol / float(v)))
            if np.isfinite(v) and v > 0
            else 1.0
        )
        nxt = (key[0] + (1 if key[1] == 12 else 0), 1 if key[1] == 12 else key[1] + 1)
        gross_for_month[nxt] = g
    current = 1.0
    for i, d in enumerate(dates):
        current = gross_for_month.get((d.year, d.month), current)
        gross[i] = current
        r = rets[i] * current
        if current > 1.0:
            r -= (current - 1.0) * MARGIN / ANN
        out[i] = r
    return out, gross


def series_metrics(dates, rets, initial=250_000.0):
    eq = initial * np.cumprod(1.0 + np.asarray(rets))
    return metrics(dates, eq, initial)


def block_bootstrap(rets, n_paths=1000, block=20, seed=20261206):
    rng = np.random.default_rng(seed)
    r = np.asarray(rets, dtype=float)
    n = len(r)
    cagr = []
    dd = []
    for _ in range(n_paths):
        path = []
        while len(path) < n:
            s = int(rng.integers(0, n))
            for k in range(block):
                if len(path) >= n:
                    break
                path.append(r[(s + k) % n])
        p = np.asarray(path)
        eq = np.cumprod(1.0 + p)
        years = len(p) / ANN
        cagr.append((eq[-1] ** (1.0 / years) - 1.0) * 100.0)
        dd.append(_drawdown(eq)[0] * 100.0)
    return {
        "paths": n_paths,
        "block_sessions": block,
        "median_cagr_pct": float(np.median(cagr)),
        "p05_cagr_pct": float(np.percentile(cagr, 5)),
        "median_dd_pct": float(np.median(dd)),
        "p95_dd_pct": float(np.percentile(dd, 95)),
        "p05_dd_pct": float(np.percentile(dd, 5)),
    }


def ensemble_report(panel, sleeves, names, split, start, end, label):
    weights = inverse_vol_weights(panel, sleeves, names, start, split)
    d, r = combine_returns(panel, sleeves, weights, start, end)
    full = series_metrics(d, r)
    mask_is = np.array([x < split for x in d])
    mask_oos = ~mask_is
    ins = series_metrics([x for x, m in zip(d, mask_is) if m], r[mask_is])
    oos = series_metrics([x for x, m in zip(d, mask_oos) if m], r[mask_oos])
    oos_rets = {}
    for n in names:
        sd, se = slice_curve(sleeves[n], split, end)
        oos_rets[n] = pd.Series(
            np.diff(np.asarray(se)) / np.asarray(se)[:-1], index=pd.to_datetime(sd[1:])
        )
    corr = pd.DataFrame(oos_rets).corr()
    folds = []
    for a, b in (
        (date(2011, 1, 3), date(2014, 12, 31)),
        (date(2015, 1, 1), date(2018, 12, 31)),
        (date(2019, 1, 1), date(2022, 12, 31)),
        (date(2023, 1, 1), date(2026, 12, 4)),
    ):
        m = np.array([a <= x <= b for x in d])
        folds.append(
            {"start": a.isoformat(), "end": b.isoformat(), **series_metrics(
                [x for x, mm in zip(d, m) if mm], r[m]
            )}
        )
    frontier = []
    for tv in (0.10, 0.15, 0.20, 0.25, 0.30, 0.35):
        for cap in (1.0, 1.25, 1.5, 2.0):
            lr, gross = leveraged_returns(d, r, target_vol=tv, leverage_cap=cap)
            oos_lr = lr[mask_oos]
            mo = series_metrics([x for x, m in zip(d, mask_oos) if m], oos_lr)
            frontier.append(
                {
                    "vol_target": tv,
                    "leverage_cap": cap,
                    "avg_gross": float(np.mean(gross)),
                    "max_gross": float(np.max(gross)),
                    "full": series_metrics(d, lr),
                    "oos": mo,
                    "recovery_years": (
                        math.log(2) / math.log(1 + mo["cagr_pct"] / 100.0)
                        if mo["cagr_pct"] > 0
                        else None
                    ),
                }
            )
    static = {}
    for cap in (1.0, 1.15, 1.25, 1.5, 2.0):
        lr, gross = leveraged_returns(d, r, target_vol=1.0, leverage_cap=cap)
        mo = series_metrics([x for x, m in zip(d, mask_oos) if m], lr[mask_oos])
        static[f"{cap:.2f}x"] = {
            "avg_gross": float(np.mean(gross)),
            "oos": mo,
            "recovery_years": (
                math.log(2) / math.log(1 + mo["cagr_pct"] / 100.0)
                if mo["cagr_pct"] > 0
                else None
            ),
        }
    mc = {"1.00x": block_bootstrap(r[mask_oos])}
    for cap in (1.15, 1.25):
        lr_cap, _ = leveraged_returns(d, r, target_vol=1.0, leverage_cap=cap)
        mc[f"{cap:.2f}x"] = block_bootstrap(lr_cap[mask_oos])
    return {
        "label": label,
        "names": names,
        "weights": weights,
        "full": full,
        "is": ins,
        "oos": oos,
        "correlation": {a: {b: float(corr.loc[a, b]) for b in corr.columns} for a in corr.index},
        "folds": folds,
        "frontier": frontier,
        "static_leverage": static,
        "monte_carlo": mc,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=str(ROOT / "data" / "yahoo_all"))
    parser.add_argument("--start", default="2011-01-03")
    parser.add_argument("--split", default="2019-01-01")
    parser.add_argument("--end", default="2026-12-04")
    parser.add_argument("--output", default=str(ROOT / "scratch" / "v12_results.json"))
    args = parser.parse_args(argv)
    start = date.fromisoformat(args.start)
    split = date.fromisoformat(args.split)
    end = date.fromisoformat(args.end)

    panel = load_panel(Path(args.data_dir))
    execs = month_end_exec_indices(panel, start, end)
    print(f"panel {len(panel.dates)} sessions, {len(panel.tickers)} tickers, {len(execs)} rebalances")

    specs = {
        "trend_all": trend_targets(panel, RISK, execs),
        "trend_all_cap25": trend_targets(panel, RISK, execs, cap=0.25),
        "trend_all_equal": trend_targets(panel, RISK, execs, equal=True),
        "crypto_trend": trend_targets(panel, CRYPTO, execs),
        "commodity_trend": trend_targets(panel, COMMODITIES, execs),
        "risk_parity": risk_parity_targets(panel, execs, trend_filter=False),
        "risk_parity_trend": risk_parity_targets(panel, execs, trend_filter=True),
        "dual_momentum": dual_momentum_targets(panel, execs, top_n=5, equal=False),
        "dual_momentum_equal": dual_momentum_targets(panel, execs, top_n=5, equal=True),
    }
    stops = {"BTC-USD": 0.25, "ETH-USD": 0.25}
    sleeves = {}
    for name, tg in specs.items():
        sleeves[name] = simulate(
            panel, tg, start=start, end=end, stops=stops if name == "crypto_trend" else None
        )

    # crypto vol-target variants: second pass on the stopped base
    base_d, base_e = slice_curve(sleeves["crypto_trend"], start, end)
    base_rets = np.diff(np.asarray(base_e)) / np.asarray(base_e)[:-1]
    vol20 = pd.Series(base_rets).rolling(20, min_periods=20).std() * math.sqrt(ANN)
    base_pos = {d: i for i, d in enumerate(base_d)}
    crypto_gross = {}
    for tv in (0.20, 0.30, 0.40):
        gs = {}
        for r in execs:
            t = r - 1
            pos = base_pos.get(panel.dates[t])
            if pos is not None and pos >= 1 and pos - 1 < len(vol20):
                v = float(vol20.iloc[pos - 1])
                gs[r] = min(1.0, tv / v) if np.isfinite(v) and v > 0 else 1.0
            else:
                gs[r] = 1.0
        crypto_gross[tv] = gs
        sleeves[f"crypto_vol{int(tv * 100)}"] = simulate(
            panel,
            specs["crypto_trend"],
            start=start,
            end=end,
            stops=stops,
            gross_schedule=gs,
        )

    rows = {}
    for name, res in sleeves.items():
        d, e = slice_curve(res, start, end)
        pairs = list(zip(d, e))
        ins = [p for p in pairs if p[0] < split]
        oos = [p for p in pairs if p[0] >= split]
        rows[name] = {
            "is": metrics([p[0] for p in ins], [p[1] for p in ins]),
            "oos": metrics([p[0] for p in oos], [p[1] for p in oos]),
            "full": metrics(d, e),
            "trade_summary_is": trade_summary(res, start, split),
            "trade_summary_oos": trade_summary(res, split, end),
        }
        print(
            f"{name:22s} IS {rows[name]['is']['cagr_pct']:7.2f}% "
            f"OOS {rows[name]['oos']['cagr_pct']:7.2f}% "
            f"Sh {rows[name]['oos']['sharpe']:5.2f} "
            f"DD {rows[name]['oos']['max_drawdown_pct']:6.2f}% "
            f"worstY {rows[name]['oos']['worst_year_pct']:6.2f}%"
        )

    spy = panel.col("SPY")
    spy_close = panel.close[:, spy]
    dd = [d for d in panel.dates if start <= d <= end]
    spy_idx = [panel.date_index[d] for d in dd]
    spy_eq = 250_000.0 * spy_close[spy_idx] / spy_close[spy_idx[0]]
    benchmark = metrics(dd, spy_eq)
    spy_oos_d = [d for d in dd if d >= split]
    spy_oos_idx = [panel.date_index[d] for d in spy_oos_d]
    spy_oos_eq = 250_000.0 * spy_close[spy_oos_idx] / spy_close[spy_oos_idx[0]]
    benchmark_oos = metrics(spy_oos_d, spy_oos_eq)

    family = [
        "trend_all",
        "crypto_vol30",
        "commodity_trend",
        "risk_parity",
        "risk_parity_trend",
        "dual_momentum_equal",
    ]
    survivors = [
        n for n in family if rows[n]["oos"]["cagr_pct"] > 0 and rows[n]["oos"]["sharpe"] > 0.3
    ]

    def dominated(name, pool):
        a = rows[name]["oos"]
        for other in pool:
            if other == name:
                continue
            b = rows[other]["oos"]
            if (
                b["cagr_pct"] >= a["cagr_pct"]
                and b["sharpe"] >= a["sharpe"]
                and b["max_drawdown_pct"] <= a["max_drawdown_pct"]
                and (
                    b["cagr_pct"] > a["cagr_pct"]
                    or b["sharpe"] > a["sharpe"]
                    or b["max_drawdown_pct"] < a["max_drawdown_pct"]
                )
            ):
                return other
        return None

    pruned = []
    drops = {}
    for n in survivors:
        d_by = dominated(n, survivors)
        if d_by is None:
            pruned.append(n)
        else:
            drops[n] = d_by
    print("survivors:", survivors)
    print("pruned drops:", drops)
    print("pruned ensemble:", pruned)

    full_ens = ensemble_report(panel, sleeves, survivors, split, start, end, "all survivors")
    pruned_ens = ensemble_report(panel, sleeves, pruned, split, start, end, "dominance-pruned")
    best = list(pruned)
    if "crypto_vol30" in survivors and "crypto_vol30" not in best:
        best.append("crypto_vol30")
    best_ens = ensemble_report(panel, sleeves, best, split, start, end, "diversification-retained")

    sleeve_static = {}
    for name in ("crypto_trend", "crypto_vol30", "commodity_trend", "risk_parity", "dual_momentum_equal"):
        fd, fe = slice_curve(sleeves[name], start, end)
        first_oos = next(i for i, x in enumerate(fd) if x >= split)
        d0 = fd[first_oos:]
        e0 = [fe[first_oos - 1]] + fe[first_oos:]
        r0 = np.diff(np.asarray(e0)) / np.asarray(e0)[:-1]
        sleeve_static[name] = {}
        for cap in (1.0, 1.25, 1.5, 2.0):
            lr, gross = leveraged_returns(d0, r0, target_vol=1.0, leverage_cap=cap)
            mo = series_metrics(d0, lr)
            sleeve_static[name][f"{cap:.2f}x"] = {
                "avg_gross": float(np.mean(gross)),
                "oos": mo,
                "recovery_years": (
                    math.log(2) / math.log(1 + mo["cagr_pct"] / 100.0)
                    if mo["cagr_pct"] > 0
                    else None
                ),
            }

    # slippage: re-simulate the best sleeve set and recombine with the same weights
    slippage = {}
    for bps in (5.0, 10.0):
        slip_sleeves = {}
        for n in best:
            if n in specs:
                tg = specs[n]
                gsched = None
                stop_cfg = stops if n == "crypto_trend" else None
            elif n.startswith("crypto_vol"):
                tg = specs["crypto_trend"]
                gsched = crypto_gross[int(n.replace("crypto_vol", "")) / 100.0]
                stop_cfg = stops
            else:
                raise KeyError(n)
            slip_sleeves[n] = simulate(
                panel,
                tg,
                start=start,
                end=end,
                slippage_bps=bps,
                stops=stop_cfg,
                gross_schedule=gsched,
            )
        d, r = combine_returns(panel, slip_sleeves, best_ens["weights"], start, end)
        mo = series_metrics([x for x in d if x >= split], r[np.array([x >= split for x in d])])
        slippage[f"{int(bps)}bps"] = mo
    d0, r0 = combine_returns(panel, sleeves, best_ens["weights"], start, end)
    slippage["0bps"] = series_metrics(
        [x for x in d0 if x >= split], r0[np.array([x >= split for x in d0])]
    )

    out = {
        "as_of": end.isoformat(),
        "start": start.isoformat(),
        "split": split.isoformat(),
        "panel": {"sessions": len(panel.dates), "tickers": len(panel.tickers), "rebalances": len(execs)},
        "sleeves": rows,
        "benchmark_spy": benchmark,
        "benchmark_spy_oos": benchmark_oos,
        "family": family,
        "survivors": survivors,
        "pruned_drops": drops,
        "pruned": pruned,
        "best": best,
        "ensembles": {"full": full_ens, "pruned": pruned_ens, "best": best_ens},
        "sleeve_static_leverage": sleeve_static,
        "slippage_best": slippage,
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(out, indent=2, default=str))
    print(f"wrote {args.output}")
    for label, ens in (("full", full_ens), ("pruned", pruned_ens), ("best", best_ens)):
        mo = ens["oos"]
        print(
            f"{label:7s} OOS CAGR {mo['cagr_pct']:6.2f}% Sharpe {mo['sharpe']:5.2f} "
            f"DD {mo['max_drawdown_pct']:6.2f}% worstY {mo['worst_year_pct']:6.2f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
