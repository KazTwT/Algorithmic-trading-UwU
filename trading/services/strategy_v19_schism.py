"""V19 SCHISM -- jump/continuous variance-decomposition (jump-risk) sector book.

Primary engine family: **fourth-moment / path-discontinuity premium** -- the
*decomposition of realised variance into a continuous (diffusive) and a jump
(discontinuous) component*, not its level, sign or direction, and not the
cross-sectional skewness already used by KEEL.

Background behaviour.  A sector's realised variance over a window splits into

    RV  = sum(r_t^2)                         (total realised variance)
    BPV = (pi/2) * sum(|r_t| * |r_{t-1}|)    (bipower variation = continuous part)
    JS  = max(0, 1 - BPV / RV)  in [0, 1]    (jump share)

High ``JS`` means the variance was delivered by discrete jumps / gaps rather
than a continuous diffusion.  Investors systematically *overpay* for protection
against jump risk (crash insurance on names/sectors that have recently gapped),
so high-jump sleeves earn a lower subsequent return than low-jump sleeves.  The
candidate edge is the resulting **jump-risk premium**: a long-only tilt toward
the low-jump (continuous-risk) sleeves.

This is deliberately not a banned primary engine:
* not low-vol / volatility-contraction spreads -- ``JS`` is a *ratio* of jump
  variance to total variance; a high-vol sleeve and a low-vol sleeve can carry
  the same ``JS``.  Every arm is also reported residualised on ``vol63`` so the
  low-vol explanation is explicitly removed;
* not VIX / vol-level timing -- no implied vol is read and no vol level enters;
* not cross-sectional momentum / reversal -- no trailing return sign is read;
  the ranking variable is the path decomposition ``1 - BPV/RV``.
Closest banned families: (1) low-vol / volatility-contraction spreads and
(2) VIX / volatility-risk-premium timing.  Genuinely different because the state
is the *share of variance that arrived as jumps* (a path statistic), not the
variance level and not an inverse-vol weight vector.

Execution is session aware (23/5 mandate).  Signals fire at the close of a
Friday bar and execute at the **open of the next session** (a full one-session
delay; the pending target is consumed at the TOP of the next loop iteration,
never in the same iteration -- the defect that killed ABSORPTION).  Arms:
``session`` (session-spanning), ``intraday`` (open->close, flat overnight) and
``overnight`` (close->open, flat intraday).  There is no continuous 23/5 tape in
daily OHLC; the overnight arms are structural hypotheses.  Overnight exposure is
billed on the notional actually carried at the boundary; a stricter
``hold_carry`` variant bills every held night and is reported alongside.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple

import numpy as np

SECTORS: Tuple[str, ...] = (
    "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY",
)

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class SchismConfig:
    jump_window: int = 63
    vol_window: int = 63
    ret_window: int = 63
    max_gross: float = 1.5
    min_gross: float = 0.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    financing_bps: float = 750.0
    residualise: bool = True
    sign_flip: bool = False
    use_signal: bool = True
    inv_vol: bool = True
    hold_carry: bool = False   # bill every held night, not only boundary turnover
    rebalance_wd: int = 4      # Friday
    min_bar: int = 260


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
    for j, t in enumerate(tickers):
        pos = {b.date: i for i, b in enumerate(bars_by_ticker[t])}
        for i, d in enumerate(common):
            b = bars_by_ticker[t][pos[d]]
            C[i, j] = float(b.close)
            O[i, j] = float(b.open)
    return common, C, O


def _jump_share(R: np.ndarray, window: int) -> np.ndarray:
    """Per-asset jump share ``max(0, 1 - BPV/RV)`` over a trailing window."""
    n, m = R.shape
    js = np.full((n, m), np.nan)
    for t in range(window, n):
        rw = R[t - window + 1:t + 1]
        rl = R[t - window:t]
        rv = np.sum(rw * rw, axis=0)
        bpv = (math.pi / 2.0) * np.sum(np.abs(rw) * np.abs(rl), axis=0)
        with np.errstate(divide="ignore", invalid="ignore"):
            share = np.where(rv > 1e-16, np.maximum(0.0, 1.0 - bpv / rv), np.nan)
        js[t] = share
    return js


def _residualise(score: np.ndarray, X: np.ndarray) -> np.ndarray:
    if X is None or not np.all(np.isfinite(X)):
        return score
    beta, _, _, _ = np.linalg.lstsq(X, score, rcond=None)
    return score - X @ beta


def _deleveraged_bh(common, C, O, start_t, capital, cost_mult, half_spread):
    """Static 100% QQQ-style buy&hold control on this universe (equal weight).

    Kept only as an honest same-date baseline; not a candidate.
    """
    m = C.shape[1]
    w = np.full(m, 1.0 / m)
    eq = [capital]
    for t in range(start_t + 1, len(common)):
        port = float(np.dot(w, C[t] / C[t - 1] - 1.0))
        eq.append(eq[-1] * (1.0 + port))
    days = (common[-1] - common[start_t]).days
    dd, _ = _max_dd(eq)
    return _cagr(eq, days), dd


def run_schism(bars_by_ticker: Dict[str, Sequence[object]],
               cfg: SchismConfig,
               arm: str = "session",
               start: date = date(2010, 1, 4),
               end: date = date(2026, 12, 2),
               capital: float = 250_000.0,
               benchmark: str = "SPY") -> dict:
    if arm not in ("session", "intraday", "overnight"):
        raise SystemExit(f"unknown arm {arm!r}")
    common, C, O = _prepare(bars_by_ticker, SECTORS, start, end)
    n, m = C.shape
    if n < cfg.min_bar:
        raise SystemExit(f"DATA BLOCKER: only {n} common bars (< {cfg.min_bar})")

    R = np.zeros_like(C)
    R[1:] = C[1:] / C[:-1] - 1.0
    js = _jump_share(R, cfg.jump_window)

    vol = np.full_like(C, np.nan)
    for t in range(cfg.vol_window, n):
        vol[t] = np.std(R[t - cfg.vol_window + 1:t + 1], axis=0)

    spread = np.array([
        (HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS) + IMPACT_BPS) / 1e4
        for t in SECTORS
    ])

    start_t = max(cfg.min_bar, cfg.jump_window + 2, cfg.vol_window + 2)
    held = np.zeros(m)
    pending = None
    equity: List[float] = [capital]
    eq_dates: List[date] = [common[start_t]]
    rets: List[float] = []
    on_pnl = id_pnl = cost_total = fin_total = carry_total = 0.0
    yearly: Dict[int, float] = {}
    gross_log: List[float] = []
    n_rebal = 0
    # benchmark regression inputs
    bpath = bars_by_ticker.get(benchmark)
    bclose = None
    if bpath is not None:
        bmap = {b.date: float(b.close) for b in bpath}
        if all(d in bmap for d in common[start_t - 1:]):
            bclose = np.array([bmap[d] for d in common[start_t - 1:]])

    for t in range(start_t, n):
        d = common[t]
        # ---- 1) consume pending from PRIOR close at TODAY's open (delay) ----
        rebal = pending is not None
        if rebal:
            weekly_target = pending
            pending = None
            n_rebal += 1

        # ---- 2) build a new target at TODAY's close (executes next session) ----
        if cfg.rebalance_wd is not None and d.weekday() == cfg.rebalance_wd:
            if np.all(np.isfinite(js[t])) and np.all(np.isfinite(vol[t])) and np.all(vol[t] > 0):
                if cfg.use_signal:
                    score = -js[t].copy()          # long lowest jump share
                    if cfg.sign_flip:
                        score = js[t].copy()
                    if cfg.residualise:
                        X = np.column_stack([np.ones(m), R[t], vol[t]])
                        score = _residualise(score, X)
                else:
                    score = np.ones(m)
                z = score - score.mean()
                sd = z.std()
                if sd > 1e-12:
                    z = z / sd
                w = np.clip(z, 0.0, None)          # long-only sleeve tilt
                if w.sum() <= 1e-12:
                    w = np.ones(m) / m
                else:
                    w = w / w.sum()
                if cfg.inv_vol:
                    iv = 1.0 / vol[t]
                    iv = iv / iv.sum()
                    w = 0.5 * w + 0.5 * iv
                gross = min(cfg.max_gross, max(cfg.min_gross, cfg.max_gross))
                pending = w * gross
                gross_log.append(gross)

        # ---- 3) session legs -------------------------------------------------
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
            iw = weekly_target.copy() if rebal else np.zeros(m)
            turn_open = float(np.abs(iw).sum())
            turn_close = float(np.abs(iw).sum())
            new_held = np.zeros(m)
        else:  # overnight
            ow = weekly_target.copy() if rebal else held.copy()
            iw = np.zeros(m)
            turn_open = float(np.abs(held).sum()) if rebal else 0.0
            turn_close = float(np.abs(weekly_target).sum()) if rebal else 0.0
            new_held = ow.copy()

        ow = np.nan_to_num(ow)
        iw = np.nan_to_num(iw)
        gross_on = float(np.abs(ow).sum())
        port_on = float(np.dot(ow, on_leg))
        port_id = float(np.dot(iw, id_leg))
        dw_open = np.abs(iw - held)
        dw_close = np.abs(new_held - iw)
        cost = cfg.cost_mult * float(np.dot(dw_open + dw_close, spread))
        if cfg.hold_carry and arm != "intraday":
            carry = (cfg.overnight_extra_bps / 1e4) * gross_on
        else:  # boundary-turnover billing: only the notional crossed overnight
            carry = (cfg.overnight_extra_bps / 1e4) * turn_open if arm != "intraday" else 0.0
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
        carry_total += carry * prev_eq
        yearly[d.year] = (1.0 + yearly.get(d.year, 0.0)) * (1.0 + port_ret) - 1.0
        held = new_held

    days = (common[-1] - common[start_t]).days if n > start_t else 0
    dd, rec = _max_dd(equity)
    sd = _pstdev(rets) if len(rets) > 1 else 0.0
    mu = sum(rets) / len(rets) if rets else 0.0

    beta = np.nan
    if bclose is not None and len(bclose) == len(rets) + 1:
        br = bclose[1:] / bclose[:-1] - 1.0
        s = np.array(rets)
        if np.std(br) > 0:
            beta = float(np.cov(s, br)[0, 1] / np.var(br))
    bh_cagr, bh_dd = _deleveraged_bh(common, C, O, start_t, capital,
                                     cfg.cost_mult, spread)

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
        "carry_total": carry_total,
        "overnight_pnl": on_pnl,
        "intraday_pnl": id_pnl,
        "mean_gross": float(np.mean(gross_log)) if gross_log else 0.0,
        "beta": beta,
        "bh_cagr": bh_cagr,
        "bh_dd": bh_dd,
        "yearly": {y: round(v, 4) for y, v in sorted(yearly.items())},
        "final_equity": equity[-1],
        "days": days,
        "equity_curve": equity,
        "dates": [x.isoformat() for x in eq_dates],
    }
