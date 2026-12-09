"""V19 ABSORPTION -- systemic-correlation fragility (absorption-ratio) book.

Primary engine family: **dependence-structure / eigenvalue-concentration risk
timing**.  The state variable is not a return, not a volatility *level*, and not
a variance *share*: it is the share of total cross-sectional variance explained
by the first principal component of the 9 sector-ETF correlation matrix -- the
"absorption ratio" of Kritzman-Li-Page-Rigobon (2011).  A high absorption ratio
means the sector set has collapsed onto one systemic factor: diversification is
breaking down and the market is fragile.  A falling / low absorption ratio means
several independent risk factors are active and risk-taking is diversified.

The observed behaviour: correlation is a leading fragility indicator.  Sectors
can migrate from a multi-factor (low-AR) state to a single-factor (high-AR)
state *before* realised volatility or drawdowns spike, because the covariance
structure converges first.  An AR spike is therefore a de-risking signal that is
earlier than an ATR / vol-level stop and is orthogonal to price direction.

Why it should persist after costs: the signal trades the *dependence structure*,
which is not directly tradable and is not a public momentum/vol factor; the
turnover is weekly and low, so the ~10-20 bp round-trip is amortised, and the
programmatic edge (fewer, earlier de-risks) is a risk-management service rather
than an information race.

Deliberately *not* a banned primary engine:
* not price trend / time-series momentum -- no price direction is ever read;
* not VIX / volatility-level timing -- AR can spike while realised vol is flat
  (a quiet but correlated grind) and can fall while vol is high;
* not risk parity -- risk parity *weights* names by inverse vol; here the
  inverse-vol term is only a sizing overlay (and is ablated against equal
  weight), while the return engine is the AR gate;
* not low-vol / vol-contraction spreads -- it is not a cross-sectional
  low-volatility sort and not a contraction breakout.

Closest banned families: (1) VIX / volatility-risk-premium timing and
(2) risk parity.  Genuinely different because the ranking/state variable is the
*eigenvalue concentration of the return covariance matrix* (how many independent
factors are alive), not the level of realised/implied volatility and not an
inverse-vol weight vector.

State machine (deterministic, signal at close of bar ``i``, one-session delay)::

    R[t]      = close[t] / close[t-1] - 1            (9 sectors)
    Cm[t]     = corrcoef(R[t-W+1 .. t])              (W = corr_window)
    AR[t]     = lambda_max(Cm[t]) / sum(lambda(Cm[t]))   in [1/9, 1]
    z[t]      = (AR[t] - median(AR[t-B .. t-1])) / std(AR[t-B .. t-1])
    gross[t]  = clip(1.0 - z_slope * z[t], min_gross, max_gross)
    w[j]      = gross[t] * (1/vol63[j]) / sum_k(1/vol63[k])   (inverse-vol)
    signal    Friday close -> execute next session open (one-session delay)

If ``use_signal`` is False the book runs at constant ``gross = 1.0`` (the
always-on control).  If ``sign_flip`` is True the gate is inverted (fade AR) --
a falsifier that must not match.

Ablations: ``use_signal`` (adds return / DD protection?), ``inv_vol`` vs equal
weight, and ``sign_flip`` (placebo).  A component that adds nothing is dropped.

Session arms (23/5 mandate): ``session`` (session-spanning, both legs),
``intraday`` (open->close only, flat overnight) and ``overnight`` (close->open
only, flat intraday).  Every overnight-carried leg pays an explicit
``overnight_extra_bps``; there is no continuous 23/5 tape in daily OHLC, so the
overnight arms are structural hypotheses.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple

import numpy as np

# 9 SPDR sectors with a full 2010-01-04 -> 2026-12-02 common grid.
SECTORS: Tuple[str, ...] = (
    "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
)

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class AbsorptionConfig:
    corr_window: int = 63
    ar_baseline: int = 104
    z_slope: float = 0.5
    max_gross: float = 1.5
    min_gross: float = 0.0
    vol_window: int = 63
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    financing_bps: float = 750.0
    use_signal: bool = True
    sign_flip: bool = False
    inv_vol: bool = True
    rebalance_wd: int = 4  # Monday=0 ... Friday=4
    min_bar: int = 200


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if n == 0:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else 0.5 * (s[m - 1] + s[m])


def _pstdev(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    mu = sum(v) / len(v)
    return math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1))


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
    present = [t for t in tickers if t in bars_by_ticker]
    missing = [t for t in tickers if t not in bars_by_ticker]
    if missing:
        raise SystemExit(f"DATA BLOCKER: missing tickers {missing}")
    common = sorted(set.intersection(*[
        set(b.date for b in bars_by_ticker[t]) for t in tickers
    ]))
    common = [d for d in common if start <= d <= end]
    n, m = len(common), len(present)
    C = np.zeros((n, m))
    O = np.zeros((n, m))
    V = np.zeros((n, m))
    for j, t in enumerate(present):
        pos = {b.date: i for i, b in enumerate(bars_by_ticker[t])}
        for i, d in enumerate(common):
            b = bars_by_ticker[t][pos[d]]
            C[i, j] = float(b.close)
            O[i, j] = float(b.open)
            V[i, j] = float(b.volume)
    return present, common, C, O, V


def _absorption_ratio(R: np.ndarray, window: int) -> np.ndarray:
    n = R.shape[0]
    ar = np.full(n, np.nan)
    for t in range(window, n):
        rw = R[t - window + 1:t + 1]
        if np.any(~np.isfinite(rw)):
            continue
        if np.any(np.std(rw, axis=0) <= 0):
            continue
        cm = np.corrcoef(rw, rowvar=False)
        ev = np.linalg.eigvalsh(cm)
        s = ev.sum()
        if s > 0:
            ar[t] = ev[-1] / s
    return ar


def run_absorption(bars_by_ticker: Dict[str, Sequence[object]],
                   cfg: AbsorptionConfig,
                   arm: str = "session",
                   start: date = date(2010, 1, 4),
                   end: date = date(2026, 12, 2),
                   capital: float = 250_000.0) -> dict:
    if arm not in ("session", "intraday", "overnight"):
        raise SystemExit(f"unknown arm {arm!r}")
    present, common, C, O, V = _prepare(bars_by_ticker, SECTORS, start, end)
    n, m = C.shape
    if n < cfg.min_bar:
        raise SystemExit(f"DATA BLOCKER: only {n} common bars (< {cfg.min_bar})")

    R = np.zeros_like(C)
    R[1:] = C[1:] / C[:-1] - 1.0

    ar = _absorption_ratio(R, cfg.corr_window)

    # 63-day annualised-ish vol per sector for inverse-vol sizing.
    vol = np.full_like(C, np.nan)
    for t in range(cfg.vol_window, n):
        vol[t] = np.std(R[t - cfg.vol_window + 1:t + 1], axis=0)

    spread = np.array([
        (HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS) + IMPACT_BPS) / 1e4
        for t in present
    ])

    equity: List[float] = [capital]
    eq_dates: List[date] = [common[0]]
    rets: List[float] = []
    on_pnl = id_pnl = cost_total = fin_total = 0.0
    yearly: Dict[int, float] = {}
    n_rebal = 0
    ar_z_log: List[float] = []
    gross_log: List[float] = []

    held = np.zeros(m)        # weights carried from the prior close
    weekly_target = np.zeros(m)
    pending = None

    start_t = max(cfg.min_bar, cfg.corr_window + cfg.ar_baseline + 2)

    for t in range(start_t, n):
        d = common[t]
        # 1) Build a rebalance target at the close of bar t (executes next open).
        if cfg.rebalance_wd is not None and d.weekday() == cfg.rebalance_wd:
            if np.isfinite(ar[t]):
                base = ar[max(0, t - cfg.ar_baseline):t]
                base = base[np.isfinite(base)]
                if len(base) >= 52:
                    med = float(np.median(base))
                    sd = float(np.std(base, ddof=1))
                    z = (ar[t] - med) / sd if sd > 1e-9 else 0.0
                    if cfg.use_signal:
                        raw = 1.0 + (cfg.z_slope * z if cfg.sign_flip
                                     else -cfg.z_slope * z)
                    else:
                        raw = 1.0
                    gross = min(cfg.max_gross, max(cfg.min_gross, raw))
                    if cfg.inv_vol and np.all(vol[t] > 0):
                        iv = 1.0 / vol[t]
                        w = iv / iv.sum()
                    else:
                        w = np.full(m, 1.0 / m)
                    weekly_target = w * gross
                    pending = weekly_target.copy()
                    ar_z_log.append(z)
                    gross_log.append(gross)
            # commit pending to execute at next session open
        # 2) Execute pending target at today's open.
        rebal = pending is not None
        if rebal:
            weekly_target = pending
            pending = None
            n_rebal += 1

        prev_close = C[t - 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            on_leg = np.where(prev_close > 0, O[t] / prev_close - 1.0, 0.0)
            id_leg = np.where(O[t] > 0, C[t] / O[t] - 1.0, 0.0)

        if arm == "session":
            ow = held.copy()
            iw = weekly_target.copy() if rebal else held.copy()
            turn_open = float(np.abs(iw - held).sum())
            turn_close = 0.0
            new_held = iw.copy()
        elif arm == "intraday":
            ow = np.zeros(m)
            iw = weekly_target.copy()
            turn_open = float(np.abs(iw).sum())
            turn_close = float(np.abs(iw).sum())
            new_held = np.zeros(m)
        else:  # overnight
            ow = weekly_target.copy()
            iw = np.zeros(m)
            turn_open = float(np.abs(held).sum())
            turn_close = float(np.abs(weekly_target).sum())
            new_held = weekly_target.copy()

        if np.any(~np.isfinite(ow)) or np.any(~np.isfinite(iw)):
            ow = np.nan_to_num(ow)
            iw = np.nan_to_num(iw)

        gross_on = float(np.abs(ow).sum())
        port_on = float(np.dot(ow, on_leg))
        port_id = float(np.dot(iw, id_leg))
        # per-name |delta weight| * spread, charged at each transition.
        dw_open = np.abs(iw - held) if arm == "session" else (
            np.abs(iw) if arm == "intraday" else np.abs(held))
        dw_close = np.zeros(m) if arm == "session" else (
            np.abs(iw) if arm == "intraday" else np.abs(weekly_target))
        cost = cfg.cost_mult * float(np.dot(dw_open + dw_close, spread))
        carry = 0.0
        if arm != "intraday":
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
        held = new_held

    days = (common[-1] - common[start_t]).days if n > start_t else 0
    dd, rec = _max_dd(equity)
    sd = _pstdev(rets) if len(rets) > 1 else 0.0
    mu = sum(rets) / len(rets) if rets else 0.0
    return {
        "arm": arm,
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
        "mean_ar_z": float(np.mean(ar_z_log)) if ar_z_log else 0.0,
        "mean_gross": float(np.mean(gross_log)) if gross_log else 0.0,
        "yearly": {y: round(v, 4) for y, v in sorted(yearly.items())},
        "final_equity": equity[-1],
        "days": days,
        "equity_curve": equity,
        "dates": [x.isoformat() for x in eq_dates],
    }
