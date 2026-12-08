"""V19 UNDERTOW — volume-confirmed forced-selling liquidity-cascade recovery.

Primary engine family: **liquidity provision after a volume-confirmed forced
liquidation**.  The trade buys from sellers who are price-insensitive because a
risk constraint (margin, vol targeting, redemptions) forced them to sell into a
high-volume down day, and holds until the pre-event price is reclaimed.

This is deliberately *not* a generic short-term reversal:

* the trigger is the **joint (return, volume) shock signature**, not the sign of
  yesterday's return; a quiet one-day dip never fires;
* the position is an **event-driven, multi-day recovery hold** toward the
  pre-event close, not a systematic next-day fade;
* the ablation ``use_vol_gate=0`` removes the volume confirmation on the exact
  same universe/dates/costs and must degrade the result, otherwise the engine is
  just reversal and must be killed.

Execution is session-aware (23/5 mandate).  Every arm is run as ``next_open``
(session-spanning), ``close_hold`` (session-spanning from the close),
``overnight`` (close -> next open only) or ``intraday`` (open -> close only).
Signals are always evaluated at the close of bar *i* and executed on bar *i+1*
(a full one-session signal delay).  P&L is decomposed into overnight and
intraday legs; overnight legs carry an explicit +15 bps extra spread.

Pure module: operates on ``V11Bar`` lists loaded elsewhere, imports no live
broker / V10.1 / execution code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


DEFAULT_CONFIG: Dict[str, float] = {
    "ret_z": -1.5,
    "vol_z": 1.5,
    "vol_window": 20,
    "atr_window": 14,
    "hold_max": 10,
    "stop_atr": 2.5,
    "risk_frac": 0.01,
    "max_weight": 0.20,
    "max_positions": 5,
    "max_gross": 1.0,
    "invvol_target": 0.20,
    "invvol_lo": 0.5,
    "invvol_hi": 1.5,
    "use_vol_gate": 1.0,
    "use_stop": 1.0,
    "use_recovery": 1.0,
    "use_invvol": 1.0,
}

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0
OVERNIGHT_EXTRA_BPS = 15.0


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _pstd(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = _mean(values)
    return math.sqrt(sum((v - mu) ** 2 for v in values) / (len(values) - 1))


@dataclass(frozen=True)
class Series:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    ret: List[float]
    ret_z: List[float]
    vol_z: List[float]
    atr_pct: List[float]
    vol_ann: List[float]

    def index_of(self) -> Dict[date, int]:
        return {d: i for i, d in enumerate(self.dates)}


def build_series(ticker: str, bars: Sequence["object"], cfg: Dict[str, float]) -> Series:
    n = len(bars)
    dates = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    ret = [0.0] * n
    ret_z = [0.0] * n
    vol_z = [0.0] * n
    atr_pct = [0.0] * n
    vol_ann = [0.0] * n

    w = int(cfg["vol_window"])
    aw = int(cfg["atr_window"])
    logv = [math.log(max(1.0, x)) for x in v]

    for i in range(1, n):
        ret[i] = c[i] / c[i - 1] - 1.0 if c[i - 1] else 0.0

    for i in range(n):
        if i >= w + 1:
            prior = ret[i - w:i]
            sd = _pstd(prior)
            ret_z[i] = (ret[i] - _mean(prior)) / sd if sd > 0 else 0.0
            prior_v = logv[i - w:i]
            sdv = _pstd(prior_v)
            vol_z[i] = (logv[i] - _mean(prior_v)) / sdv if sdv > 0 else 0.0
        if i >= aw + 1:
            trs = []
            for k in range(i - aw + 1, i + 1):
                trs.append(max(h[k] - lo[k], abs(h[k] - c[k - 1]), abs(lo[k] - c[k - 1])))
            if c[i] > 0:
                atr_pct[i] = _mean(trs) / c[i]
        if i >= 61:
            vol_ann[i] = _pstd(ret[i - 60:i]) * math.sqrt(252.0)

    return Series(ticker, dates, o, h, lo, c, v, ret, ret_z, vol_z, atr_pct, vol_ann)


@dataclass
class Position:
    ticker: str
    entry_date: date
    entry_idx: int
    entry_price: float
    shares: float
    ref_close: float
    stop_price: float
    entry_notional: float
    entry_cost: float


@dataclass
class Trade:
    ticker: str
    entry_date: date
    exit_date: date
    entry_price: float
    exit_price: float
    ret: float
    held_bars: int
    reason: str
    pnl: float


def _half_spread(ticker: str) -> float:
    return HALF_SPREAD_BPS.get(ticker, DEFAULT_HALF_SPREAD_BPS)


def _rt_cost_frac(ticker: str, overnight_legs: int) -> float:
    per_side = (2.0 * _half_spread(ticker) + IMPACT_BPS) / 10_000.0
    return per_side * 2.0 + overnight_legs * OVERNIGHT_EXTRA_BPS / 10_000.0


def _events(series: Series, cfg: Dict[str, float]) -> List[int]:
    out = []
    for i in range(len(series.dates)):
        if series.ret_z[i] > cfg["ret_z"] or series.ret[i] >= 0:
            continue
        if cfg["use_vol_gate"] and series.vol_z[i] < cfg["vol_z"]:
            continue
        out.append(i)
    return out


def _enter(positions, ticker, s, sig_idx, exec_idx, price, equity, d, cfg):
    atr_pct = s.atr_pct[sig_idx] if s.atr_pct[sig_idx] > 0 else 0.04
    stop_dist = min(0.12, max(0.04, cfg["stop_atr"] * atr_pct))
    vol_ann = s.vol_ann[sig_idx] if s.vol_ann[sig_idx] > 0 else 0.20
    invvol = min(cfg["invvol_hi"], max(cfg["invvol_lo"], cfg["invvol_target"] / vol_ann))
    if not cfg["use_invvol"]:
        invvol = 1.0
    weight = min(cfg["max_weight"], cfg["risk_frac"] / stop_dist) * invvol
    weight = min(cfg["max_weight"], weight)

    gross = sum(p.entry_notional for p in positions.values()) / equity if equity > 0 else 1.0
    weight = min(weight, cfg["max_gross"] - gross)
    if weight <= 0 or price <= 0:
        return None
    notional = weight * equity
    shares = notional / price
    cost = notional * _rt_cost_frac(ticker, 1) * 0.5
    ref_close = s.close[sig_idx - 1] if sig_idx >= 1 else s.close[sig_idx]
    positions[ticker] = Position(
        ticker, d, exec_idx, price, shares, ref_close,
        price * (1.0 - stop_dist), notional, cost,
    )
    return notional + cost


def run_arm(
    series_by_ticker: Dict[str, Series],
    *,
    arm: str,
    start: date,
    end: date,
    capital: float,
    cfg: Optional[Dict[str, float]] = None,
) -> Dict[str, object]:
    """Event-driven portfolio backtest for one execution arm."""

    cfg = dict(DEFAULT_CONFIG, **(cfg or {}))
    tickers = sorted(series_by_ticker)
    idx_map = {t: series_by_ticker[t].index_of() for t in tickers}
    all_dates = sorted({d for s in series_by_ticker.values() for d in s.dates if start <= d <= end})
    if not all_dates:
        raise ValueError("no bars in window")

    cash = float(capital)
    positions: Dict[str, Position] = {}
    entry_queue: List[Tuple[str, int, int]] = []   # (ticker, exec_idx, sig_idx)
    exit_queue: List[Tuple[str, date, str]] = []   # (ticker, exec_date, reason)
    equity_curve: List[Tuple[date, float]] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    trades: List[Trade] = []
    cost_total = 0.0
    event_map = {t: set(_events(s, cfg)) for t, s in series_by_ticker.items()}

    def close_trade(t, p, price, d, reason, overnight_legs):
        nonlocal cash, cost_total
        cost = p.entry_notional * _rt_cost_frac(t, overnight_legs) * 0.5
        proceeds = p.shares * price
        cash += proceeds - cost
        cost_total += cost
        pnl = proceeds - p.entry_notional - cost - p.entry_cost
        trades.append(Trade(t, p.entry_date, d, p.entry_price, price,
                            price / p.entry_price - 1.0, 0, reason, pnl))
        del positions[t]

    for n_day, d in enumerate(all_dates):
        # A) overnight leg for any position that existed at the prior close
        for t, p in list(positions.items()):
            i = idx_map[t].get(d)
            if i is None or p.entry_idx >= i:
                continue
            s = series_by_ticker[t]
            overnight_pnl += p.shares * (s.open[i] - s.close[i - 1])

        # B) exits filling at the open
        keep = []
        for (t, edate, reason) in exit_queue:
            if edate != d:
                keep.append((t, edate, reason))
                continue
            i = idx_map[t].get(d)
            if i is None or t not in positions:
                continue
            close_trade(t, positions[t], series_by_ticker[t].open[i], d, reason, 1)
        exit_queue = keep

        # C) entries filling at the open (next_open / intraday)
        if arm in ("next_open", "intraday"):
            keep = []
            for (t, exec_idx, sig_idx) in entry_queue:
                if exec_idx != idx_map[t].get(d):
                    keep.append((t, exec_idx, sig_idx))
                    continue
                if t in positions or len(positions) >= int(cfg["max_positions"]):
                    continue
                s = series_by_ticker[t]
                paid = _enter(positions, t, s, sig_idx, exec_idx, s.open[exec_idx], cash + _mv(positions, series_by_ticker, idx_map, d), d, cfg)
                if paid:
                    cash -= paid
            entry_queue = keep

        # D) intraday arm exits at the close of the entry session
        if arm == "intraday":
            for t, p in list(positions.items()):
                i = idx_map[t].get(d)
                if i is None or p.entry_idx != i:
                    continue
                s = series_by_ticker[t]
                intraday_pnl += p.shares * (s.close[i] - p.entry_price)
                close_trade(t, p, s.close[i], d, "intraday", 0)

        # E) entries filling at the close (close_hold / overnight)
        if arm in ("close_hold", "overnight"):
            keep = []
            for (t, exec_idx, sig_idx) in entry_queue:
                if exec_idx != idx_map[t].get(d):
                    keep.append((t, exec_idx, sig_idx))
                    continue
                if t in positions or len(positions) >= int(cfg["max_positions"]):
                    continue
                s = series_by_ticker[t]
                paid = _enter(positions, t, s, sig_idx, exec_idx, s.close[exec_idx], cash + _mv(positions, series_by_ticker, idx_map, d), d, cfg)
                if paid:
                    cash -= paid
                    if arm == "overnight" and exec_idx + 1 < len(s.dates):
                        exit_queue.append((t, s.dates[exec_idx + 1], "overnight"))
            entry_queue = keep

        # F) new signals at the close -> execute on the next bar
        for t in tickers:
            if t in positions:
                continue
            i = idx_map[t].get(d)
            if i is None or i not in event_map[t] or i + 1 >= len(series_by_ticker[t].dates):
                continue
            if len(positions) + len([q for q in entry_queue if q[0] not in positions]) >= int(cfg["max_positions"]):
                continue
            entry_queue.append((t, i + 1, i))

        # G) session-arm exits evaluated at the close
        if arm in ("next_open", "close_hold"):
            for t, p in list(positions.items()):
                i = idx_map[t].get(d)
                if i is None or p.entry_idx >= i:
                    continue
                s = series_by_ticker[t]
                held = i - p.entry_idx
                reason = None
                if cfg["use_recovery"] and s.close[i] >= p.ref_close:
                    reason = "recovered"
                elif held >= int(cfg["hold_max"]):
                    reason = "time"
                elif cfg["use_stop"] and s.close[i] <= p.stop_price:
                    reason = "stop"
                if reason is None:
                    continue
                if arm == "close_hold":
                    intraday_pnl += p.shares * (s.close[i] - s.open[i])
                    close_trade(t, p, s.close[i], d, reason, 1)
                else:
                    if n_day + 1 < len(all_dates):
                        exit_queue.append((t, all_dates[n_day + 1], reason))
                    else:
                        intraday_pnl += p.shares * (s.close[i] - s.open[i])
                        close_trade(t, p, s.close[i], d, reason, 1)

        # H) intraday attribution for positions held through the close
        if arm in ("next_open", "close_hold"):
            for t, p in list(positions.items()):
                i = idx_map[t].get(d)
                if i is None or p.entry_idx > i:
                    continue
                s = series_by_ticker[t]
                if arm == "next_open" and p.entry_idx == i:
                    intraday_pnl += p.shares * (s.close[i] - p.entry_price)
                elif p.entry_idx < i:
                    intraday_pnl += p.shares * (s.close[i] - s.open[i])

        equity_curve.append((d, cash + _mv(positions, series_by_ticker, idx_map, d)))

    result = _metrics(equity_curve, capital)
    result.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
                  trades=len(trades), cost_total=cost_total, trade_log=trades,
                  equity_curve=equity_curve)
    return result


def _mv(positions, series_by_ticker, idx_map, d):
    total = 0.0
    for t, p in positions.items():
        i = idx_map[t].get(d)
        if i is not None:
            total += p.shares * series_by_ticker[t].close[i]
    return total


def _metrics(equity_curve: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity_curve) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month": 0.0, "sharpe": 0.0, "calmar": 0.0,
                "recovery_months": None}
    days = (equity_curve[-1][0] - equity_curve[0][0]).days
    years = max(days / 365.25, 1e-9)
    start = equity_curve[0][1]
    end = equity_curve[-1][1]
    cagr = (end / start) ** (1.0 / years) - 1.0 if start > 0 and end > 0 else -1.0

    peak = start
    max_dd = 0.0
    trough_date = equity_curve[0][0]
    recovery = None
    for d, eq in equity_curve:
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0 if peak > 0 else 0.0
        if dd < max_dd:
            max_dd = dd
            trough_date = d
        if max_dd < 0 and recovery is None and d > trough_date and eq >= peak:
            recovery = (d - trough_date).days / 30.44

    daily = [equity_curve[i][1] / equity_curve[i - 1][1] - 1.0
             for i in range(1, len(equity_curve)) if equity_curve[i - 1][1] > 0]
    worst_day = min(daily) if daily else 0.0
    sd = _pstd(daily)
    sharpe = (_mean(daily) / sd) * math.sqrt(252.0) if sd > 0 else 0.0

    months: Dict[Tuple[int, int], float] = {}
    for d, eq in equity_curve:
        months[(d.year, d.month)] = eq
    month_rets = []
    prev = start
    for k in sorted(months):
        cur = months[k]
        if prev > 0:
            month_rets.append(cur / prev - 1.0)
        prev = cur
    worst_month = min(month_rets) if month_rets else 0.0
    calmar = cagr / abs(max_dd) if max_dd < 0 else 0.0

    return {"cagr": cagr, "max_drawdown": max_dd, "worst_day": worst_day,
            "worst_month": worst_month, "sharpe": sharpe, "calmar": calmar,
            "recovery_months": recovery, "n_days": len(equity_curve)}


__all__ = ["DEFAULT_CONFIG", "Series", "build_series", "run_arm"]
