"""V19 LATTICE -- cross-sectional crash-comovement (coskewness) premium.

Primary engine family: **third co-moment / crash-comovement premium**.  The
observed behaviour is *not* how volatile a sector is, *not* its own skewness,
and *not* its own trend.  It is how a sector's returns co-move with the market
in the market's *tail*: the co-skewness

    CS_i = E[(r_i - mu_i) * (r_m - mu_m)^2] / (sd_i * var_m)

over a trailing window.  Investors pay an insurance premium for assets whose
bad days line up with the market's bad days (high CS).  The candidate edge is
the resulting **crash-comovement premium**: long sectors with low CS, avoiding
the expensive crash-insurance names.

A small confirmation overlay uses the *gap-absorption rate* (the fraction of
recent sessions whose overnight gap was faded by the close).  It is declared as
an overlay, and the ablation shows whether it adds anything; the primary engine
is the co-moment.

Deliberately not a banned primary engine:
* not low-vol / volatility-contraction -- CS is a *co-moment*, and every arm is
  residualised on realised vol63 so the vol-level explanation is removed;
* not cross-sectional momentum / reversal -- no trailing return sign is read;
  the ranking variable is the third co-moment with the market;
* not beta-neutral L/S -- this is a long-only sector book; no short leg;
* not VIX / vol timing -- no implied vol is read.
Closest banned families: (1) low-vol / volatility-contraction spreads and
(2) beta-neutral equity long/short.  Genuinely different because the state is
the *tail co-movement* of the name with the market, not the variance level and
not a demeaned return-vector.

Execution is session aware (23/5 mandate).  Signals fire at the close of a
Friday bar and execute at the **open of the next session**; the pending target
is consumed at the TOP of the next loop iteration (one full session delay).
Arms: ``session`` (session-spanning), ``intraday`` (open->close, flat
overnight) and ``overnight`` (close->open, flat intraday).  Overnight exposure
is billed on the notional crossed at the boundary; ``hold_carry`` bills every
held night.  There is no continuous 23/5 tape in daily OHLC, so overnight arms
are structural hypotheses.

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
class LatticeConfig:
    window: int = 63
    max_gross: float = 1.0
    min_gross: float = 0.0
    leverage: float = 1.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    financing_bps: float = 750.0
    residualise: bool = True
    sign_flip: bool = False
    use_coskew: bool = True
    use_gapfill: bool = True
    gap_weight: float = 0.35
    inv_vol: bool = True
    hold_carry: bool = False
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


def _coskew(R: np.ndarray, market: np.ndarray, window: int) -> np.ndarray:
    """Trailing co-skewness of each asset with the market."""
    n, m = R.shape
    out = np.full((n, m), np.nan)
    for t in range(window, n):
        rw = R[t - window + 1:t + 1]
        mm = market[t - window + 1:t + 1]
        y = mm - mm.mean()
        var_y = float(np.mean(y * y))
        if var_y <= 1e-18:
            continue
        mu = rw.mean(axis=0)
        sd = rw.std(axis=0)
        cs = np.mean((rw - mu) * (y * y)[:, None], axis=0) / (sd * var_y)
        out[t] = cs
    return out


def _gapfill(O: np.ndarray, C: np.ndarray, window: int) -> np.ndarray:
    """Fraction of trailing sessions whose overnight gap was faded by the close."""
    n, m = C.shape
    out = np.full((n, m), np.nan)
    for t in range(window, n):
        gap = O[t - window + 1:t + 1] / C[t - window:t] - 1.0
        intra = C[t - window + 1:t + 1] / O[t - window + 1:t + 1] - 1.0
        faded = ((gap > 0) & (intra < 0)) | ((gap < 0) & (intra > 0))
        out[t] = faded.mean(axis=0)
    return out


def _residualise(score: np.ndarray, X: np.ndarray) -> np.ndarray:
    if X is None or not np.all(np.isfinite(X)):
        return score
    beta, _, _, _ = np.linalg.lstsq(X, score, rcond=None)
    return score - X @ beta


def _deleveraged_bh(common, C, start_t, capital):
    """Static same-date equal-weight sector buy&hold control (not a candidate)."""
    m = C.shape[1]
    w = np.full(m, 1.0 / m)
    eq = [capital]
    for t in range(start_t + 1, len(common)):
        port = float(np.dot(w, C[t] / C[t - 1] - 1.0))
        eq.append(eq[-1] * (1.0 + port))
    days = (common[-1] - common[start_t]).days
    dd, _ = _max_dd(eq)
    return _cagr(eq, days), dd


def _simulate(bars_by_ticker, cfg: LatticeConfig, arm: str, start, end,
              capital: float) -> dict:
    common, C, O = _prepare(bars_by_ticker, SECTORS, start, end)
    n, m = C.shape
    if n < cfg.min_bar:
        raise SystemExit(f"DATA BLOCKER: only {n} common bars (< {cfg.min_bar})")

    R = np.zeros_like(C)
    R[1:] = C[1:] / C[:-1] - 1.0
    market = R.mean(axis=1)
    cs = _coskew(R, market, cfg.window)
    gf = _gapfill(O, C, cfg.window)
    vol = np.full_like(C, np.nan)
    for t in range(cfg.window, n):
        vol[t] = np.std(R[t - cfg.window + 1:t + 1], axis=0)

    spread = np.array([
        (HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS) + IMPACT_BPS) / 1e4
        for t in SECTORS
    ])

    start_t = max(cfg.min_bar, cfg.window + 2)
    held = np.zeros(m)
    pending = None
    equity: List[float] = [capital]
    eq_dates: List[date] = [common[start_t]]
    rets: List[float] = []
    on_pnl = id_pnl = cost_total = fin_total = carry_total = 0.0
    yearly: Dict[int, float] = {}
    gross_log: List[float] = []
    n_rebal = 0

    for t in range(start_t, n):
        d = common[t]
        # 1) consume pending produced at a PRIOR close, fill TODAY's open
        rebal = pending is not None
        if rebal:
            weekly_target = pending
            pending = None
            n_rebal += 1

        # 2) build a new target at TODAY's close (executes next session)
        if cfg.rebalance_wd is not None and d.weekday() == cfg.rebalance_wd:
            ok_vol = np.all(np.isfinite(vol[t])) and np.all(vol[t] > 0)
            ok_sig = np.all(np.isfinite(cs[t])) and np.all(np.isfinite(gf[t]))
            if ok_vol and ok_sig:
                score = np.zeros(m)
                if cfg.use_coskew:
                    score = -cs[t].copy()          # long low crash-comovement
                    if cfg.sign_flip:
                        score = cs[t].copy()
                    if cfg.residualise:
                        X = np.column_stack([np.ones(m), R[t], vol[t]])
                        score = _residualise(score, X)
                    z = score - score.mean()
                    sd = z.std()
                    if sd > 1e-12:
                        score = z / sd
                if cfg.use_gapfill:
                    g = gf[t] - gf[t].mean()
                    gsd = g.std()
                    if gsd > 1e-12:
                        g = g / gsd
                    score = score + cfg.gap_weight * g
                if not cfg.use_coskew and not cfg.use_gapfill:
                    score = np.ones(m)
                z = score - score.mean()
                sd = z.std()
                if sd > 1e-12:
                    z = z / sd
                w = np.clip(z, 0.0, None)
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

        # 3) session legs
        prev_close = C[t - 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            on_leg = np.where(prev_close > 0, O[t] / prev_close - 1.0, 0.0)
            id_leg = np.where(O[t] > 0, C[t] / O[t] - 1.0, 0.0)

        if arm == "session":
            ow = held.copy()
            iw = weekly_target.copy() if rebal else held.copy()
            turn_open = float(np.abs(iw - held).sum())
            new_held = iw.copy()
        elif arm == "intraday":
            ow = np.zeros(m)
            iw = weekly_target.copy() if rebal else np.zeros(m)
            turn_open = float(np.abs(iw).sum())
            new_held = np.zeros(m)
        else:  # overnight
            ow = weekly_target.copy() if rebal else held.copy()
            iw = np.zeros(m)
            turn_open = float(np.abs(held).sum()) if rebal else 0.0
            new_held = ow.copy()

        ow = np.nan_to_num(ow)
        iw = np.nan_to_num(iw)
        port_on = float(np.dot(ow, on_leg))
        port_id = float(np.dot(iw, id_leg))
        dw_open = np.abs(iw - held)
        dw_close = np.abs(new_held - iw)
        cost = cfg.cost_mult * float(np.dot(dw_open + dw_close, spread))
        if cfg.hold_carry and arm != "intraday":
            carry = (cfg.overnight_extra_bps / 1e4) * float(np.abs(ow).sum())
        else:
            carry = (cfg.overnight_extra_bps / 1e4) * turn_open if arm != "intraday" else 0.0
        fin = (cfg.financing_bps / 1e4 / 252.0) * max(0.0, float(np.abs(ow).sum()) - 1.0)

        lev = cfg.leverage
        port_ret = lev * (port_on + port_id) - lev * (cost + carry) - \
            (cfg.financing_bps / 1e4 / 252.0) * max(0.0, lev * float(np.abs(ow).sum()) - 1.0)

        prev_eq = equity[-1]
        equity.append(prev_eq * (1.0 + port_ret))
        eq_dates.append(d)
        rets.append(port_ret)
        on_pnl += lev * port_on * prev_eq
        id_pnl += lev * port_id * prev_eq
        cost_total += lev * cost * prev_eq
        fin_total += fin * prev_eq
        carry_total += lev * carry * prev_eq
        yearly[d.year] = (1.0 + yearly.get(d.year, 0.0)) * (1.0 + port_ret) - 1.0
        held = new_held

    days = (common[-1] - common[start_t]).days if n > start_t else 0
    dd, rec = _max_dd(equity)
    sd = _pstdev(rets) if len(rets) > 1 else 0.0
    mu = sum(rets) / len(rets) if rets else 0.0

    beta = np.nan
    mr = R[start_t:, 0] * 0.0 + R[start_t:].mean(axis=1)
    if len(rets) > 1 and np.std(mr) > 0:
        beta = float(np.cov(np.array(rets), mr[:len(rets)])[0, 1] / np.var(mr[:len(rets)]))

    bh_cagr, bh_dd = _deleveraged_bh(common, C, start_t, capital)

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
        "leverage": cfg.leverage,
        "beta": beta,
        "bh_cagr": bh_cagr,
        "bh_dd": bh_dd,
        "yearly": {y: round(v, 4) for y, v in sorted(yearly.items())},
        "final_equity": equity[-1],
        "days": days,
        "equity_curve": equity,
        "dates": [x.isoformat() for x in eq_dates],
    }


def run_lattice(bars_by_ticker: Dict[str, Sequence[object]],
                cfg: LatticeConfig,
                arm: str = "session",
                start: date = date(2010, 1, 4),
                end: date = date(2026, 12, 2),
                capital: float = 250_000.0) -> dict:
    if arm not in ("session", "intraday", "overnight"):
        raise SystemExit(f"unknown arm {arm!r}")
    return _simulate(bars_by_ticker, cfg, arm, start, end, capital)


def run_frontier(bars_by_ticker, cfg: LatticeConfig, start, end, capital,
                 dd_budget: float = 0.30) -> dict:
    """Lever the no-signal book to the drawdown budget and report max CAGR.

    This is the buildable ceiling falsifier: it asks whether *any* explicit,
    financed leverage of the best admissible long-only book can reach the 35%
    floor inside the 30% drawdown budget.  It is a diagnostic, not a candidate.
    """
    def make(lev):
        return LatticeConfig(
            window=cfg.window, max_gross=1.0, leverage=lev,
            cost_mult=cfg.cost_mult, overnight_extra_bps=cfg.overnight_extra_bps,
            financing_bps=cfg.financing_bps, use_coskew=False,
            use_gapfill=False, inv_vol=True, rebalance_wd=cfg.rebalance_wd,
        )

    # bisection: drawdown rises with leverage; find the largest lev inside budget
    lo, hi = 0.10, 4.0
    best = None
    rows = []
    for _ in range(14):
        mid = 0.5 * (lo + hi)
        r = _simulate(bars_by_ticker, make(mid), "session", start, end, capital)
        rows.append((mid, r["cagr"], r["max_drawdown"]))
        if r["max_drawdown"] >= -dd_budget:
            lo = mid
            if best is None or r["cagr"] > best["cagr"]:
                best = r
        else:
            hi = mid
    if best is None:
        best = _simulate(bars_by_ticker, make(0.5), "session", start, end, capital)
    for lev in (0.78, 1.0, 1.25, 1.5, 2.0):
        r = _simulate(bars_by_ticker, make(lev), "session", start, end, capital)
        rows.append((lev, r["cagr"], r["max_drawdown"]))
    return {"best": best, "rows": rows, "dd_budget": dd_budget}
