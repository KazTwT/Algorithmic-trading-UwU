"""V19 CAA -- close-auction accumulation (intrabar close-location) book.

Primary engine family: **closing-auction order-flow accumulation**, measured by
the *intrabar location of the close within the day's range* (close-location
value, CLV), accumulated over a rolling window.  The signal is not a trailing
return, not a volatility level, and not a fund-flow share.  A name can have a
flat 20-day return and still show persistent CLV>0 (every close near the day's
high); cross-sectional momentum is blind to that, which is what makes the
signal a different data-generating process.

Mechanism
---------
For each bar ``t``::

    rng = high - low
    clv = (close - low) / rng - 0.5          # in [-0.5, +0.5], 0 if rng == 0
    clp = mean(clv over the last ``clv_window`` bars)

``clp > 0`` means the close has repeatedly settled in the upper half of the
session range: end-of-day (auction / MOC) demand is absorbing supply.  The
claim is that this auction pressure is structural (passive inflows, dividend
reinvestment, rebalancing) and persists for weeks because it is flow-driven and
not priced by fast arbitrage.

To prove the engine is *not* banned momentum/low-vol in disguise, the score is
cross-sectionally residualised each rebalance on trailing 20-bar return and
63-bar volatility.  A raw ``clap`` that only works because it tracks the return
is killed by the residual arm; the ``raw`` ablation reports the difference.

Closest banned families: (1) cross-sectional momentum and (2) short-term
reversal.  Genuinely different because the ranking variable is the *shape* of
the daily bar (where in the range the close sits), not its direction or
magnitude; a flat name with closes pinned near the high still ranks top, and
the hold is multi-week session-spanning rather than a one-day fade.

Execution (23/5 mandate): three arms -- ``next_open`` (session-spanning),
``overnight`` (close->open only, flat intraday), ``intraday`` (open->close only,
flat overnight).  Weekly Friday signal -> next-open fill (one-session delay).
Every open-side fill pays the base spread x cost multiplier; the session-spanning
and overnight arms pay an extra +15 bps per side because the position is carried
across the close.  These are structural hypotheses on daily OHLC -- there is no
continuous 23/5 history in this snapshot.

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
LONG_VOL_WINDOW = 120


@dataclass
class CaaConfig:
    clv_window: int = 20
    ret_window: int = 20
    vol_window: int = 63
    top_n: int = 5
    max_weight: float = 0.25
    max_gross: float = 1.0
    cost_mult: float = 2.0
    use_residual: bool = True
    use_volgate: bool = True
    relvol_window: int = 20
    invvol: bool = True
    dd_stop: float = 0.25
    use_dd_stop: bool = False
    breadth_floor: int = 0


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


@dataclass
class Asset:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    clp: List[float]
    ret: List[float]
    vol_ann: List[float]
    relvol: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: CaaConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    clv = [0.0] * n
    for i in range(n):
        rng = h[i] - lo[i]
        clv[i] = ((c[i] - lo[i]) / rng - 0.5) if rng > 0 else 0.0

    clp = [float("nan")] * n
    w = int(cfg.clv_window)
    for i in range(w - 1, n):
        clp[i] = _mean(clv[i - w + 1:i + 1])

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

    relvol = [float("nan")] * n
    rvw = int(cfg.relvol_window)
    for i in range(LONG_VOL_WINDOW, n):
        short = _mean(v[i - rvw + 1:i + 1])
        longv = _mean(v[i - LONG_VOL_WINDOW + 1:i + 1])
        relvol[i] = short / longv if longv > 0 else float("nan")

    return Asset(ticker, d, o, h, lo, c, v, clp, ret, vol_ann, relvol)


def _per_side(cfg: CaaConfig, overnight: bool) -> float:
    base = (2.0 * HALF_SPREAD_BPS_DEFAULT + IMPACT_BPS) / 10_000.0
    extra = OVERNIGHT_EXTRA_BPS / 10_000.0 if overnight else 0.0
    return base * cfg.cost_mult + extra


def _solve3(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    # Gaussian elimination for a 3x3 system; returns None if singular.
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
    """rows = (clp, ret, vol). Return OLS residual of clp on (1, ret, vol)."""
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
                    d: date, cfg: CaaConfig):
    rows: List[Tuple[str, int, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        clp = a.clp[i]
        r = a.ret[i]
        vol = a.vol_ann[i]
        rv = a.relvol[i]
        if not (math.isfinite(clp) and math.isfinite(r) and math.isfinite(vol)):
            continue
        if cfg.use_volgate and not (math.isfinite(rv) and rv > 1.0):
            continue
        rows.append((t, i, clp, r, vol))
    if not rows:
        return {}
    if cfg.use_residual:
        resid = _residualise([(x[2], x[3], x[4]) for x in rows])
        scored = [(t, i, s) for (t, i, _, _, _), s in zip(rows, resid)]
    else:
        scored = [(t, i, x[2]) for x in rows]

    if cfg.breadth_floor > 0:
        n_pos = sum(1 for _, _, s in scored if s > 0)
        if n_pos < cfg.breadth_floor:
            return {}

    scored = [x for x in scored if x[2] > 0]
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
    peak_day = equity[0][0]
    mdd = 0.0
    trough_day = equity[0][0]
    for d, eq in equity:
        if eq >= peak:
            peak = eq
            peak_day = d
        dd = eq / peak - 1.0 if peak > 0 else 0.0
        if dd < mdd:
            mdd = dd
            trough_day = d
    recovered = None
    for d, eq in equity:
        if d > trough_day and eq >= peak:
            recovered = d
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


def run_caa(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
            capital: float = 250_000.0,
            cfg: CaaConfig | None = None) -> Dict[str, object]:
    cfg = cfg or CaaConfig()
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
    peak_eq = float(capital)

    def mark(d: date, use_open: bool = False) -> float:
        tot = 0.0
        for t, sh in shares.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = assets[t].open[i] if use_open else assets[t].close[i]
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
                overnight = arm == "next_open"
                cost = turnover * _per_side(cfg, overnight)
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
                cost = turnover * _per_side(cfg, False)
                cash -= cost
                cost_total += cost
                shares = {}
        else:  # overnight arm
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].open[i]
                    turnover += abs(sh) * assets[t].open[i]
            cost = turnover * _per_side(cfg, False)
            cash -= cost
            cost_total += cost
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
            cost = turnover * _per_side(cfg, True)
            cash -= cost
            cost_total += cost
            if turnover > 1e-9:
                n_rebal += 1
            shares = {t: sh for t, sh in desired.items() if sh > 0}

        eq = cash + mark(d)
        peak_eq = max(peak_eq, eq)
        equity.append((d, eq))

        if d.weekday() == 4 and n + 1 < len(all_dates):
            if cfg.use_dd_stop and eq / peak_eq - 1.0 <= -cfg.dd_stop:
                target = {}
            else:
                target = _weekly_targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["CaaConfig", "Asset", "build_asset", "run_caa", "_corr"]
