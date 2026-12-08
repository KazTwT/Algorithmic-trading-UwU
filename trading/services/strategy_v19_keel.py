"""V19 KEEL -- realized-skewness (tail-asymmetry) sector book.

Primary engine family: **third-moment / tail-asymmetry premium**, i.e. the
cross-sectional dispersion of the *shape* of the return distribution rather
than its level, direction or variance.  The candidate behavior is the
lottery-demand / crash-insurance premium: names whose recent daily returns are
strongly *positively* skewed (fat right tail, lottery-like) are over-bought and
underperform; names with flat-to-negative skew (boring / crash-insured) earn a
small premium.  Long-only expression: hold the least positively skewed equity
sleeves.

It is deliberately *not* a trailing-return, variance-level, carry or calendar
signal.  To prove it is not low-vol or cross-sectional momentum in disguise the
score is cross-sectionally residualised each rebalance on ``ret20`` and
``vol63``; the ``raw_noresid`` ablation reports the difference, and the
``high_skew`` control flips the sign.

23/5 mandate: three arms -- ``next_open`` (session-spanning), ``overnight``
(close->open only, flat intraday), ``intraday`` (open->close only, flat
overnight).  Weekly Friday signal -> next-open fill (one-session delay).  Every
overnight-carried leg pays +15 bps/side on top of the base spread.  There is no
continuous 23/5 history in daily OHLC; these are structural hypotheses.

Pure module: no broker / V10.1 / execution imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


HALF_SPREAD_BPS_DEFAULT = 1.5
IMPACT_BPS = 1.0
OVERNIGHT_EXTRA_BPS = 15.0


@dataclass
class KeelConfig:
    skew_window: int = 63
    ret_window: int = 20
    vol_window: int = 63
    top_n: int = 5
    max_weight: float = 0.25
    max_gross: float = 1.0
    cost_mult: float = 2.0
    use_residual: bool = True
    invvol: bool = True
    high_skew: bool = False
    min_names: int = 6


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _skew(v: Sequence[float]) -> float:
    n = len(v)
    if n < 3:
        return 0.0
    m = _mean(v)
    m2 = sum((x - m) ** 2 for x in v) / n
    if m2 <= 0:
        return 0.0
    m3 = sum((x - m) ** 3 for x in v) / n
    return m3 / (m2 ** 1.5)


@dataclass
class Asset:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    skew: List[float]
    ret: List[float]
    vol_ann: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: KeelConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    logret = [float("nan")] * n
    for i in range(1, n):
        if c[i - 1] > 0 and c[i] > 0:
            logret[i] = math.log(c[i] / c[i - 1])

    sw = int(cfg.skew_window)
    skew = [float("nan")] * n
    for i in range(sw, n):
        window = [logret[k] for k in range(i - sw + 1, i + 1)
                  if math.isfinite(logret[k])]
        if len(window) >= sw - 2:
            skew[i] = _skew(window)

    ret = [float("nan")] * n
    rw = int(cfg.ret_window)
    for i in range(rw, n):
        if c[i - rw] > 0:
            ret[i] = c[i] / c[i - rw] - 1.0

    vol_ann = [0.0] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        vol_ann[i] = _std(rets) * math.sqrt(252.0)

    return Asset(ticker, d, o, h, lo, c, v, skew, ret, vol_ann)


def _per_side(cfg: KeelConfig, overnight: bool) -> float:
    base = (2.0 * HALF_SPREAD_BPS_DEFAULT + IMPACT_BPS) / 10_000.0
    extra = OVERNIGHT_EXTRA_BPS / 10_000.0 if overnight else 0.0
    return base * cfg.cost_mult + extra


def _solve3(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    m = [row[:] + [b[k]] for k, row in enumerate(a)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        pv = m[col][col]
        for j in range(col, 4):
            m[col][j] /= pv
        for r in range(3):
            if r == col:
                continue
            f = m[r][col]
            for j in range(col, 4):
                m[r][j] -= f * m[col][j]
    return [m[0][3], m[1][3], m[2][3]]


def _residualise(rows: List[Tuple[float, float, float]]) -> List[float]:
    """rows = (skew, ret, vol). Return OLS residual of skew on (1, ret, vol)."""
    if len(rows) < 6:
        return [r[0] for r in rows]
    n = float(len(rows))
    s1 = sum(r[1] for r in rows)
    s2 = sum(r[2] for r in rows)
    s11 = sum(r[1] * r[1] for r in rows)
    s22 = sum(r[2] * r[2] for r in rows)
    s12 = sum(r[1] * r[2] for r in rows)
    sy = sum(r[0] for r in rows)
    s1y = sum(r[1] * r[0] for r in rows)
    s2y = sum(r[2] * r[0] for r in rows)
    a = [[n, s1, s2], [s1, s11, s12], [s2, s12, s22]]
    beta = _solve3(a, [sy, s1y, s2y])
    if beta is None:
        return [r[0] for r in rows]
    b0, b1, b2 = beta
    return [r[0] - (b0 + b1 * r[1] + b2 * r[2]) for r in rows]


def _corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    if len(xs) < 3:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx <= 0 or sy <= 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def _weekly_targets(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
                    d: date, cfg: KeelConfig):
    rows: List[Tuple[str, int, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        sk = a.skew[i]
        r = a.ret[i]
        vol = a.vol_ann[i]
        if not (math.isfinite(sk) and math.isfinite(r) and math.isfinite(vol)):
            continue
        rows.append((t, i, sk, r, vol))
    if len(rows) < cfg.min_names:
        return {}
    if cfg.use_residual:
        resid = _residualise([(x[2], x[3], x[4]) for x in rows])
        scored = [(t, i, s) for (t, i, _, _, _), s in zip(rows, resid)]
    else:
        scored = [(t, i, x[2]) for x in rows]

    sign = 1.0 if cfg.high_skew else -1.0
    scored = [(t, i, sign * s) for (t, i, s) in scored]
    scored.sort(key=lambda x: x[2], reverse=True)
    chosen = scored[: int(cfg.top_n)]
    if not chosen:
        return {}
    raw: Dict[str, float] = {}
    for t, i, _ in chosen:
        if cfg.invvol:
            vol = assets[t].vol_ann[i]
            w = 1.0 / vol if vol > 0 else 0.0
        else:
            w = 1.0
        raw[t] = w
    tot = sum(raw.values()) or 1.0
    targets: Dict[str, float] = {}
    for t, w in raw.items():
        targets[t] = min(cfg.max_weight, (w / tot) * cfg.max_gross)
    gross = sum(targets.values())
    if gross > cfg.max_gross:
        targets = {t: w * cfg.max_gross / gross for t, w in targets.items()}
    return targets


def _metrics(equity: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month": 0.0, "sharpe": 0.0, "calmar": 0.0,
                "recovery_days": 0}
    days = (equity[-1][0] - equity[0][0]).days
    years = max(days / 365.25, 1e-9)
    start, end = equity[0][1], equity[-1][1]
    cagr = (end / start) ** (1.0 / years) - 1.0 if start > 0 and end > 0 else -1.0
    peak = start
    trough_day = equity[0][0]
    mdd = 0.0
    for dd, eq in equity:
        if eq >= peak:
            peak = eq
        dr = eq / peak - 1.0 if peak > 0 else 0.0
        if dr < mdd:
            mdd = dr
            trough_day = dd
    recovered = None
    for dd, eq in equity:
        if dd > trough_day and eq >= peak:
            recovered = dd
            break
    recovery_days = (recovered - trough_day).days if recovered else (equity[-1][0] - trough_day).days
    daily = [equity[i][1] / equity[i - 1][1] - 1.0
             for i in range(1, len(equity)) if equity[i - 1][1] > 0]
    worst_day = min(daily) if daily else 0.0
    sd = _std(daily)
    sharpe = (_mean(daily) / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    months: Dict[Tuple[int, int], float] = {}
    for d, eq in equity:
        months[(d.year, d.month)] = eq
    prev = start
    mrets = []
    for k in sorted(months):
        if prev > 0:
            mrets.append(months[k] / prev - 1.0)
        prev = months[k]
    worst_month = min(mrets) if mrets else 0.0
    return {"cagr": cagr, "max_drawdown": mdd, "worst_day": worst_day,
            "worst_month": worst_month, "sharpe": sharpe,
            "calmar": cagr / abs(mdd) if mdd < 0 else 0.0,
            "recovery_days": recovery_days, "n_days": len(equity)}


def run_keel(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
             capital: float = 250_000.0,
             cfg: KeelConfig | None = None) -> Dict[str, object]:
    cfg = cfg or KeelConfig()
    if arm not in ("next_open", "overnight", "intraday"):
        raise ValueError(f"unknown arm {arm}")
    tickers = sorted(assets)
    idx = {t: {d: i for i, d in enumerate(assets[t].dates)} for t in tickers}
    all_dates = sorted({d for a in assets.values() for d in a.dates
                        if start <= d <= end})
    if not all_dates:
        raise ValueError("no bars in window")

    cash = float(capital)
    shares: Dict[str, float] = {}
    target: Dict[str, float] = {}
    pending = False
    equity: List[Tuple[date, float]] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    n_rebal = 0
    last_px: Dict[str, float] = {}

    for t in tickers:
        i = idx[t].get(all_dates[0])
        if i is not None and assets[t].close[i] > 0:
            last_px[t] = assets[t].close[i]

    def mark(d: date, use_open: bool = False) -> float:
        tot = 0.0
        for t, sh in shares.items():
            i = idx[t].get(d)
            if i is not None:
                px = assets[t].open[i] if use_open else assets[t].close[i]
                last_px[t] = px
            else:
                px = last_px.get(t, 0.0)
            tot += sh * px
        return tot

    for n, d in enumerate(all_dates):
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (assets[t].open[i] - assets[t].close[i - 1])

        if arm in ("next_open", "intraday"):
            if pending:
                eq0 = cash + mark(d, use_open=True)
                desired = {}
                for t, wt in target.items():
                    i = idx[t].get(d)
                    if i is not None and assets[t].open[i] > 0:
                        desired[t] = wt * eq0 / assets[t].open[i]
                turnover = 0.0
                for t in set(shares) | set(desired):
                    old = shares.get(t, 0.0)
                    new = desired.get(t, 0.0)
                    i = idx[t].get(d)
                    if i is None:
                        continue
                    delta = new - old
                    px = assets[t].open[i]
                    cash -= delta * px
                    turnover += abs(delta) * px
                cost = turnover * _per_side(cfg, arm == "next_open")
                cash -= cost
                cost_total += cost
                if turnover > 1e-9:
                    n_rebal += 1
                shares = {t: sh for t, sh in desired.items() if sh > 0}
                pending = False

            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None and assets[t].open[i] > 0:
                    intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])

            if arm == "intraday":
                turnover = 0.0
                for t, sh in shares.items():
                    i = idx[t].get(d)
                    if i is not None:
                        cash += sh * assets[t].close[i]
                        turnover += abs(sh) * assets[t].close[i]
                cash -= turnover * _per_side(cfg, False)
                shares = {}
        else:  # overnight
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].open[i]
                    turnover += abs(sh) * assets[t].open[i]
            cash -= turnover * _per_side(cfg, False)
            shares = {}
            eq0 = cash
            desired = {}
            for t, wt in target.items():
                i = idx[t].get(d)
                if i is not None and assets[t].close[i] > 0:
                    desired[t] = wt * eq0 / assets[t].close[i]
            turnover = 0.0
            for t, sh in desired.items():
                i = idx[t].get(d)
                cash -= sh * assets[t].close[i]
                turnover += abs(sh) * assets[t].close[i]
            cash -= turnover * _per_side(cfg, True)
            if turnover > 1e-9:
                n_rebal += 1
            shares = {t: sh for t, sh in desired.items() if sh > 0}

        eq = cash + mark(d)
        equity.append((d, eq))

        if d.weekday() == 4 and n + 1 < len(all_dates):
            target = _weekly_targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["KeelConfig", "Asset", "build_asset", "run_keel", "_corr", "_skew"]
