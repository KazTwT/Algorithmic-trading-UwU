"""V19 RELAY -- peer-relative overnight news underreaction (idiosyncratic gap drift).

Primary engine family: **information-arrival underreaction at the session
boundary**, measured by a stock's *peer-adjusted* overnight gap.  The state
variable is not the price trend, not a cross-sectional return rank, and not a
reversal of the raw gap: it is the component of today's open-to-prior-close move
that is *idiosyncratic to the stock relative to the rest of the cross-section*.

The observed behaviour: news lands overnight (after the close, before the open)
and is priced into the opening auction.  Large, liquid names absorb market-wide
information fast, so the raw gap is dominated by the market factor.  The
*residual* gap -- the stock's gap minus the cross-sectional median gap -- is the
idiosyncratic information shock.  If investors under-react to that shock
(post-earnings-announcement-drift style), the stock should continue to drift in
the direction of its residual gap over the following sessions.

This is deliberately **not**:
* cross-sectional momentum -- the ranking variable is today's peer-adjusted gap,
  not a trailing return; the momentum control is a separate, pre-registered arm;
* short-term reversal -- the gap-fade arm (rank by -residual gap) is the
  falsifier and inverts the book;
* time-series trend -- no multi-day price direction is read to form the signal.

Closest banned families: (1) short-term reversal (the gap-fade mirror) and
(2) cross-sectional momentum (PEAD-adjacent).  Genuinely different because the
signal is an *event shock* isolated from the market factor and orthogonalised
against trailing return; the ablation must show the peer-relative gap leg adds
return beyond both the trailing-return (momentum) control and the gap-fade
(reversal) control, after 2x costs.

State machine (deterministic, signal at close of bar ``t``, one-session delay)::

    gap[t,i]  = open[t,i] / close[t-1,i] - 1
    peer[t,i] = gap[t,i] - median_j(gap[t,j])
    mom[t,i]  = close[t,i] / close[t-K,i] - 1                 (control)
    score[t,i]= peer[t,i]  (signal='gap' | peer[t,i] => long top)
    long set  = top ceil(top_frac * N) names by score
    w[i]      = gross * (1/vol20[i]) / sum_{long}(1/vol20)     (inverse-vol)
    target    = w (all else zero)
    rebalance every ``hold_days`` sessions, execute next open (1-session delay)

P&L is split into overnight (close->open) and intraday (open->close) legs.  Every
overnight-carried leg pays ``overnight_extra_bps``; there is no continuous 23/5
tape in daily OHLC, so the overnight arm is a structural hypothesis.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple

import numpy as np


@dataclass(frozen=True)
class RelayConfig:
    vol_window: int = 20
    mom_window: int = 20
    hold_days: int = 5
    top_frac: float = 0.20
    target_name_vol: float = 0.10
    max_gross: float = 1.0
    min_gross: float = 0.0
    base_half_spread_bps: float = 2.5
    impact_bps: float = 2.5
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    financing_bps: float = 750.0
    signal: str = "gap"          # gap | mom | gap_fade | abs_gap
    inv_vol: bool = True
    min_bar: int = 260


def _cagr(equity: List[float], days: float) -> float:
    if len(equity) < 2 or equity[0] <= 0 or equity[-1] <= 0 or days <= 0:
        return 0.0
    return (equity[-1] / equity[0]) ** (365.25 / days) - 1.0


def _max_dd(equity: List[float]) -> Tuple[float, int]:
    peak = equity[0] if equity else 0.0
    peak_i = 0
    worst = 0.0
    trough_i = 0
    worst_peak_i = 0
    for i, e in enumerate(equity):
        if e > peak:
            peak, peak_i = e, i
        dd = e / peak - 1.0 if peak > 0 else 0.0
        if dd < worst:
            worst, trough_i, worst_peak_i = dd, i, peak_i
    recovery = 0
    if worst < 0:
        peak_val = equity[worst_peak_i]
        for i in range(trough_i + 1, len(equity)):
            if equity[i] >= peak_val:
                recovery = i - trough_i
                break
        else:
            recovery = len(equity) - trough_i
    return worst, recovery


def _monthly_worst(dates: List[date], rets: List[float]) -> float:
    acc: Dict[Tuple[int, int], float] = {}
    for d, r in zip(dates, rets):
        key = (d.year, d.month)
        acc[key] = (1.0 + acc.get(key, 0.0)) * (1.0 + r) - 1.0
    return min(acc.values()) if acc else 0.0


def _prepare(bars_by_ticker, tickers, start, end):
    missing = [t for t in tickers if t not in bars_by_ticker]
    if missing:
        raise SystemExit(f"DATA BLOCKER: missing tickers {missing}")
    common = sorted(set.intersection(*[
        set(b.date for b in bars_by_ticker[t]) for t in tickers
    ]))
    common = [d for d in common if start <= d <= end]
    n, m = len(common), len(tickers)
    C = np.zeros((n, m))
    O = np.zeros((n, m))
    V = np.zeros((n, m))
    for j, t in enumerate(tickers):
        pos = {b.date: i for i, b in enumerate(bars_by_ticker[t])}
        for i, d in enumerate(common):
            b = bars_by_ticker[t][pos[d]]
            C[i, j] = float(b.close)
            O[i, j] = float(b.open)
            V[i, j] = float(b.volume)
    return common, C, O, V


def _signal_matrix(C, O, cfg: RelayConfig) -> np.ndarray:
    n, m = C.shape
    gap = np.zeros((n, m))
    gap[1:] = O[1:] / C[:-1] - 1.0
    # peer-relative (idiosyncratic) gap, robust to the market factor
    med = np.median(gap, axis=1, keepdims=True)
    peer = gap - med
    if cfg.signal == "gap":
        return peer
    if cfg.signal == "abs_gap":
        return np.abs(peer)
    if cfg.signal == "gap_fade":
        return -peer
    if cfg.signal == "mom":
        mom = np.zeros((n, m))
        k = cfg.mom_window
        mom[k:] = C[k:] / C[:-k] - 1.0
        return mom
    raise SystemExit(f"unknown signal {cfg.signal!r}")


def run_relay(bars_by_ticker: Dict[str, Sequence[object]],
              tickers: Sequence[str],
              cfg: RelayConfig,
              start: date = date(2010, 1, 4),
              end: date = date(2026, 12, 2),
              capital: float = 250_000.0) -> dict:
    tickers = list(tickers)
    common, C, O, V = _prepare(bars_by_ticker, tickers, start, end)
    n, m = C.shape
    if n < cfg.min_bar:
        raise SystemExit(f"DATA BLOCKER: only {n} common bars (< {cfg.min_bar})")

    R = np.zeros_like(C)
    R[1:] = C[1:] / C[:-1] - 1.0
    vol = np.full_like(C, np.nan)
    for t in range(cfg.vol_window, n):
        vol[t] = np.std(R[t - cfg.vol_window + 1:t + 1], axis=0)

    score = _signal_matrix(C, O, cfg)
    spread = (cfg.base_half_spread_bps + cfg.impact_bps) / 1e4

    equity: List[float] = [capital]
    eq_dates: List[date] = [common[0]]
    rets: List[float] = []
    on_pnl = id_pnl = cost_total = fin_total = 0.0
    yearly: Dict[int, float] = {}
    n_rebal = 0

    held = np.zeros(m)
    pending = None
    start_t = max(cfg.min_bar, cfg.vol_window + 2, cfg.mom_window + 2)

    for t in range(start_t, n):
        d = common[t]
        rebal = pending is not None
        if rebal:
            target = pending
            pending = None
            n_rebal += 1
        else:
            target = held

        prev_close = C[t - 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            on_leg = np.where(prev_close > 0, O[t] / prev_close - 1.0, 0.0)
            id_leg = np.where(O[t] > 0, C[t] / O[t] - 1.0, 0.0)

        ow = held
        iw = target
        port_on = float(np.dot(ow, on_leg))
        port_id = float(np.dot(iw, id_leg))
        turn = float(np.abs(iw - held).sum())
        cost = cfg.cost_mult * turn * spread
        gross_on = float(np.abs(ow).sum())
        carry = (cfg.overnight_extra_bps / 1e4) * gross_on
        fin = (cfg.financing_bps / 1e4 / 252.0) * max(0.0, gross_on - 1.0)
        port_ret = port_on + port_id - cost - carry - fin

        prev_eq = equity[-1]
        equity.append(prev_eq * (1.0 + port_ret))
        eq_dates.append(d)
        rets.append(port_ret)
        on_pnl += port_on * prev_eq
        id_pnl += port_id * prev_eq
        cost_total += cost * prev_eq
        fin_total += fin * prev_eq
        yearly[d.year] = (1.0 + yearly.get(d.year, 0.0)) * (1.0 + port_ret) - 1.0
        held = iw.copy()

        # form a new target at the close of t, execute at next open
        if (t - start_t) % cfg.hold_days == 0 and np.isfinite(vol[t]).all():
            s = score[t]
            if np.isfinite(s).all():
                k = max(1, int(math.ceil(cfg.top_frac * m)))
                idx = np.argsort(s)[-k:]
                if cfg.inv_vol and np.all(vol[t][idx] > 0):
                    iv = 1.0 / vol[t][idx]
                    w = np.zeros(m)
                    w[idx] = iv / iv.sum() * cfg.max_gross
                else:
                    w = np.zeros(m)
                    w[idx] = cfg.max_gross / k
                pending = w

    days = (common[-1] - common[start_t]).days if n > start_t else 0
    dd, rec = _max_dd(equity)
    sd = np.std(rets, ddof=1) if len(rets) > 1 else 0.0
    mu = float(np.mean(rets)) if rets else 0.0
    return {
        "signal": cfg.signal,
        "hold_days": cfg.hold_days,
        "cagr": _cagr(equity, days),
        "max_drawdown": dd,
        "worst_day": min(rets) if rets else 0.0,
        "worst_month_true": _monthly_worst(eq_dates[1:], rets),
        "sharpe": (mu / sd * math.sqrt(252)) if sd > 0 else 0.0,
        "calmar": (_cagr(equity, days) / abs(dd)) if dd < 0 else 0.0,
        "recovery_days": rec,
        "n_rebal": n_rebal,
        "cost_total": cost_total,
        "financing_total": fin_total,
        "overnight_pnl": on_pnl,
        "intraday_pnl": id_pnl,
        "yearly": {y: round(v, 4) for y, v in sorted(yearly.items())},
        "final_equity": equity[-1],
        "days": days,
        "n_names": m,
        "equity_curve": equity,
        "dates": [x.isoformat() for x in eq_dates],
    }
