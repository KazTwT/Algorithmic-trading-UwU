"""V19 CODA -- constituent-basis ETF dislocation (primary-market arbitrage pressure).

The signal is the gap between a sector ETF's close-to-close return and the
equal-weight close-to-close return of its disclosed large-cap constituents.
When the ETF has moved away from the constituent-implied return while the
cross-section of constituent returns is wide, the ETF close is treated as a
temporary primary-market dislocation.  The book buys the dislocated sector ETF
at the next open and settles at the close (intraday) or the following open
(session-spanning).  This is a liquidity-provision / ETF-arbitrage mechanism,
not a trailing-return trend or a per-name reversal.

Closest banned families: short-term reversal and cross-sectional momentum.
The difference is the state variable: a *basis* between the ETF and its
constituent basket, gated by constituent-return dispersion, not the ETF's own
past return and not a rank of trailing returns.

Pure module: no broker / live execution imports.  All stock data is the
committed survivor snapshot and is therefore survivorship-biased.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


SECTOR_STOCKS: Dict[str, Tuple[str, ...]] = {
    "XLK": ("AAPL", "MSFT", "NVDA", "AVGO", "AMD", "CRM", "ADBE", "ORCL", "CSCO", "QCOM", "TXN", "MU", "AMAT", "LRCX", "NOW", "INTU", "IBM", "ACN"),
    "XLF": ("JPM", "BAC", "GS", "MS", "V", "MA", "AXP", "BLK", "PYPL"),
    "XLV": ("JNJ", "UNH", "LLY", "PFE", "MRK", "ABBV", "TMO"),
    "XLE": ("XOM", "CVX", "COP"),
    "XLI": ("CAT", "DE", "HON", "GE", "BA", "UPS", "UBER"),
    "XLP": ("WMT", "COST", "PG", "KO", "PEP", "MDLZ"),
    "XLU": ("NEE", "DUK", "SO"),
    "XLY": ("AMZN", "TSLA", "HD", "MCD", "NKE", "SBUX"),
}

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class CodaConfig:
    z_enter: float = 1.0
    basis_window: int = 63
    dispersion_window: int = 63
    dispersion_mult: float = 1.0
    max_positions: int = 5
    max_gross: float = 1.0
    stop_atr: float = 2.5
    stop_floor: float = 0.02
    stop_cap: float = 0.08
    use_dispersion_gate: bool = True
    use_basis: bool = True
    use_stop: bool = True
    sign_flip: bool = False
    overnight_extra_bps: float = 15.0


@dataclass
class BarSet:
    dates: List[date]
    open: Dict[str, List[float]]
    high: Dict[str, List[float]]
    low: Dict[str, List[float]]
    close: Dict[str, List[float]]
    volume: Dict[str, List[float]]
    _idx: Dict[date, int] = field(default_factory=dict)


@dataclass
class Pos:
    ticker: str
    entry_date: date
    entry_idx: int
    entry_price: float
    shares: float
    stop_price: float
    notional: float
    entry_cost: float


@dataclass
class Trade:
    ticker: str
    entry_date: date
    exit_date: date
    entry_price: float
    exit_price: float
    ret: float
    reason: str
    pnl: float


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _pstd(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    mu = _mean(v)
    return math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1))


def _half_spread(t: str) -> float:
    return HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS)


def _side_cost(t: str, overnight: bool, cfg: CodaConfig) -> float:
    per_side = (2.0 * _half_spread(t) + IMPACT_BPS) / 10_000.0
    return per_side + (cfg.overnight_extra_bps / 10_000.0 if overnight else 0.0)


def _atr(high: List[float], low: List[float], close: List[float], i: int, n: int = 14) -> float:
    if i < n or close[i] <= 0:
        return 0.03 * close[i]
    trs = []
    for k in range(i - n + 1, i + 1):
        trs.append(max(high[k] - low[k], abs(high[k] - close[k - 1]), abs(low[k] - close[k - 1])))
    return _mean(trs) / close[i]


def _basis_signals(etf: BarSet, stocks: Dict[str, BarSet], sector_map: Dict[str, Tuple[str, ...]],
                   cfg: CodaConfig) -> Dict[str, Dict[int, float]]:
    """Return per-ticker {bar_index: basis_z} at each ETF close."""
    n = len(etf.dates)
    out: Dict[str, Dict[int, float]] = {t: {} for t in sector_map}
    for t in sector_map:
        if t not in etf.close:
            continue
        c = etf.close[t]
        basis = [0.0] * n
        disp = [0.0] * n
        for i in range(1, n):
            re = c[i] / c[i - 1] - 1.0 if c[i - 1] else 0.0
            rs = []
            for sym in sector_map[t]:
                sb = stocks.get(sym)
                if not sb:
                    continue
                # stock may have a shorter history; align by date lookup in runner
                idx = sb._idx.get(etf.dates[i])
                if idx is None or idx < 1:
                    continue
                sc = sb.close[sym]
                if sc[idx - 1]:
                    rs.append(sc[idx] / sc[idx - 1] - 1.0)
            if len(rs) >= 3:
                basis[i] = (re - _mean(rs)) if cfg.use_basis else re
                disp[i] = _pstd(rs)
        for i in range(cfg.basis_window + 1, n):
            prior = basis[i - cfg.basis_window:i]
            sd = _pstd(prior)
            z = (basis[i] - _mean(prior)) / sd if sd > 0 else 0.0
            gate = True
            if cfg.use_dispersion_gate:
                dw = cfg.dispersion_window
                if i >= dw + 1:
                    gate = disp[i] >= cfg.dispersion_mult * _median(disp[i - dw:i])
            if gate:
                out[t][i] = z
    return out


def _median(v: Sequence[float]) -> float:
    if not v:
        return 0.0
    s = sorted(v)
    return s[len(s) // 2]


def _targets(signals: Dict[str, Dict[int, float]], i: int, cfg: CodaConfig) -> Dict[str, float]:
    vals = []
    for t, m in signals.items():
        if i not in m:
            continue
        z = m[i]
        if cfg.sign_flip:
            if z >= cfg.z_enter:
                vals.append((t, z))
        else:
            if z <= -cfg.z_enter:
                vals.append((t, z))
    if not vals:
        return {}
    vals.sort(key=lambda x: x[1])
    k = min(cfg.max_positions, len(vals))
    w = cfg.max_gross / k
    return {t: w for t, _ in vals[:k]}


def run_coda(etf: BarSet, stocks: Dict[str, BarSet], sector_map: Dict[str, Tuple[str, ...]],
              arm: str, cfg: CodaConfig, capital: float,
              start: Optional[date] = None, end: Optional[date] = None) -> Dict[str, object]:
    n = len(etf.dates)
    signals = _basis_signals(etf, stocks, sector_map, cfg)
    start_i = 0
    if start is not None:
        while start_i < n and etf.dates[start_i] < start:
            start_i += 1
    end_i = n - 1
    if end is not None:
        while end_i > 0 and etf.dates[end_i] > end:
            end_i -= 1

    cash = capital
    positions: Dict[str, Pos] = {}
    pending: Dict[str, float] = {}
    pending_close: Dict[str, float] = {}
    equity_curve: List[Tuple[date, float]] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    trades: List[Trade] = []

    def mv(d: date) -> float:
        total = 0.0
        for t, p in positions.items():
            i = etf._idx.get(d)
            if i is not None:
                total += p.shares * etf.close[t][i]
        return total

    def close_pos(t: str, p: Pos, price: float, d: date, reason: str, overnight: bool) -> None:
        nonlocal cash, cost_total, overnight_pnl, intraday_pnl
        cost = p.notional * _side_cost(t, overnight, cfg)
        proceeds = p.shares * price
        cash += proceeds - cost
        cost_total += cost
        pnl = proceeds - p.notional - p.entry_cost - cost
        trades.append(Trade(t, p.entry_date, d, p.entry_price, price,
                            price / p.entry_price - 1.0, reason, pnl))
        del positions[t]

    for i in range(max(start_i, 1), end_i + 1):
        d = etf.dates[i]

        # 1) open fills: intraday/session entries from yesterday's close signal,
        #    and session exits from the prior open.
        if arm in ("intraday", "session"):
            for t, w in list(pending.items()):
                if t in positions or not w:
                    continue
                px = etf.open[t][i]
                if px <= 0:
                    continue
                equity = cash + mv(d)
                notional = min(w * equity, cash)
                if notional <= 1.0:
                    continue
                atr = _atr(etf.high[t], etf.low[t], etf.close[t], i - 1)
                stop_pct = min(cfg.stop_cap, max(cfg.stop_floor, cfg.stop_atr * atr))
                cost = notional * _side_cost(t, False, cfg)
                shares = notional / px
                cash -= notional + cost
                cost_total += cost
                positions[t] = Pos(t, d, i, px, shares, px * (1.0 - stop_pct), notional, cost)
            pending = {}

        # 2) session exits at the open: positions entered at a prior open are
        #    sold at today's open before new entries.
        if arm == "session":
            for t, p in list(positions.items()):
                if p.entry_idx < i:
                    px = etf.open[t][i]
                    overnight_pnl += p.shares * (px - etf.close[t][i - 1])
                    close_pos(t, p, px, d, "session", True)

        # 3) overnight arm: enter at today's close from yesterday's close signal,
        #    exit at tomorrow's open.
        if arm == "overnight":
            for t, w in list(pending_close.items()):
                if t in positions or not w:
                    continue
                px = etf.close[t][i]
                if px <= 0:
                    continue
                equity = cash + mv(d)
                notional = min(w * equity, cash)
                if notional <= 1.0:
                    continue
                cost = notional * _side_cost(t, False, cfg)
                shares = notional / px
                cash -= notional + cost
                cost_total += cost
                positions[t] = Pos(t, d, i, px, shares, 0.0, notional, cost)
            pending_close = {}
            for t, p in list(positions.items()):
                if p.entry_idx < i:
                    px = etf.open[t][i]
                    overnight_pnl += p.shares * (px - etf.close[t][i - 1])
                    close_pos(t, p, px, d, "overnight", True)

        # 4) intraday/session stop and intraday settlement at the close.
        if arm in ("intraday", "session"):
            for t, p in list(positions.items()):
                if p.entry_idx > i:
                    continue
                lo = etf.low[t][i]
                cl = etf.close[t][i]
                if cfg.use_stop and p.stop_price > 0 and lo <= p.stop_price:
                    px = p.stop_price
                    if p.entry_idx == i:
                        intraday_pnl += p.shares * (px - p.entry_price)
                    close_pos(t, p, px, d, "stop", False)
                elif arm == "intraday":
                    if p.entry_idx == i:
                        intraday_pnl += p.shares * (cl - p.entry_price)
                    close_pos(t, p, cl, d, "intraday", False)
                elif arm == "session" and p.entry_idx == i:
                    intraday_pnl += p.shares * (cl - p.entry_price)
                elif arm == "session" and cfg.use_stop and cl <= p.stop_price:
                    close_pos(t, p, cl, d, "session_stop", False)

        # 5) new close signals for the next session.
        for t in sector_map:
            if arm == "overnight":
                w = _targets(signals, i, cfg)
                if t in w:
                    pending_close[t] = w[t]
            elif arm in ("intraday", "session"):
                w = _targets(signals, i, cfg)
                if t in w:
                    pending[t] = w[t]

        equity_curve.append((d, cash + mv(d)))

    return _metrics(equity_curve, capital, overnight_pnl, intraday_pnl, cost_total, len(trades), trades)


def _metrics(curve, capital, ovn, intr, cost_total, ntrades, trades) -> Dict[str, object]:
    if len(curve) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0, "worst_month": 0.0,
                "sharpe": 0.0, "calmar": 0.0, "recovery_months": 0.0, "trades": 0,
                "overnight_pnl": 0.0, "intraday_pnl": 0.0, "cost_total": 0.0,
                "equity_curve": [], "trade_log": []}
    years = max((curve[-1][0] - curve[0][0]).days / 365.25, 1e-9)
    cagr = (curve[-1][1] / capital) ** (1.0 / years) - 1.0
    daily = [curve[i][1] / curve[i - 1][1] - 1.0 for i in range(1, len(curve)) if curve[i - 1][1] > 0]
    sd = _pstd(daily)
    sharpe = (_mean(daily) / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    peak = capital
    maxdd = 0.0
    trough_i = 0
    peak_i = 0
    for i, (_, eq) in enumerate(curve):
        if eq > peak:
            peak = eq
            peak_i = i
        dd = eq / peak - 1.0
        if dd < maxdd:
            maxdd = dd
            trough_i = i
    recovery = 0.0
    for j in range(trough_i, len(curve)):
        if curve[j][1] >= curve[peak_i][1]:
            recovery = (curve[j][0] - curve[trough_i][0]).days / 30.44
            break
    else:
        recovery = (curve[-1][0] - curve[trough_i][0]).days / 30.44
    months: Dict[Tuple[int, int], float] = {}
    for d, eq in curve:
        months[(d.year, d.month)] = eq
    mrets = []
    prev = capital
    for k in sorted(months):
        mrets.append(months[k] / prev - 1.0)
        prev = months[k]
    return {
        "cagr": cagr,
        "max_drawdown": maxdd,
        "worst_day": min(daily) if daily else 0.0,
        "worst_month": min(mrets) if mrets else 0.0,
        "sharpe": sharpe,
        "calmar": cagr / abs(maxdd) if maxdd < 0 else 0.0,
        "recovery_months": recovery,
        "trades": ntrades,
        "overnight_pnl": ovn,
        "intraday_pnl": intr,
        "cost_total": cost_total,
        "equity_curve": [(str(d), e) for d, e in curve],
        "trade_log": trades,
    }
