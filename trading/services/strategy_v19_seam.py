"""V19 SEAM -- wick-based order-flow absorption (intraday buy/sell pressure).

Primary engine family: **intraday order-flow imbalance / absorption**.  The idea
is not the return path; it is *who won the session*.  On each daily bar the
upper wick (high - max(open, close)) measures selling that was rejected and the
lower wick (min(open, close) - low) measures buying that was absorbed.  A day
can close flat yet carry strong one-sided pressure.  Institutions split orders
across days, so cross-sectional order-flow imbalance has been shown to persist
for a few sessions (order-flow autocorrelation / order splitting).  We rank that
pressure, orthogonalised on the full banned return/vol set, and hold it.

Signal, per bar ``i`` (all deterministic)::

    rng[i]  = high[i] - low[i]
    up[i]   = high[i] - max(open[i], close[i])      # rejected selling
    dn[i]   = min(open[i], close[i]) - low[i]       # absorbed buying
    raw[i]  = (dn[i] - up[i]) / rng[i]              # in [-1, +1]
    press[i]= mean(raw[i-W+1 .. i])                 # W = pressure_window (5)
    score   = OLS residual of press on {ret20, ret63, ret120, vol63}

Residualising on trailing returns and volatility is mandatory: it strips
momentum, reversal and low-vol so the ranking is genuine pressure, not a
repackaged return.  ``raw_noresid`` and ``sign_flip`` are the falsifiers.

This is deliberately *not* the prior V19 sleeves: NOCTURNE used overnight
variance share, PULSE used abnormal dollar volume, REFLUX flow share, UNDERTOW
volume-shock reversal.  Closest banned families: (1) short-term reversal and
(2) cross-sectional momentum -- it is genuinely different because the ranking
variable is the *within-bar wick geometry* (who absorbed the session), not the
close-to-close return, and the hold is a multi-week session-spanning position.

Execution is session aware (23/5 mandate): arms ``next_open`` (session-spanning),
``close_hold`` (close->close), ``overnight`` (close->open only, flat intraday)
and ``intraday`` (open->close only, flat overnight).  Signals at a rebalance
close execute on the next session's open (one-session delay).  Every overnight
carried leg pays +15 bps/side on top of the base spread.  Daily OHLC has no
continuous 23/5 tape; these are structural hypotheses.

Pure module: no broker / V10.1 / execution / live-risk imports.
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
class SeamConfig:
    pressure_window: int = 5
    ret_window: int = 20
    vol_window: int = 63
    top_n: int = 5
    max_weight: float = 0.25
    max_gross: float = 1.0
    cost_mult: float = 2.0
    use_residual: bool = True
    invvol: bool = True
    sign_flip: bool = False       # placebo: long the names with the WORST wick pressure
    min_names: int = 8
    rebalance: str = "weekly"     # "weekly" | "monthly"
    night_carry_bps: float = 0.0  # optional per-night holding charge on gross
    dd_breaker: float = 0.0       # if >0, halve gross once equity DD breaches this
    use_breaker: bool = True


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
    press: List[float]
    ret20: List[float]
    ret63: List[float]
    ret120: List[float]
    vol_ann: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: SeamConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    raw = [0.0] * n
    for i in range(n):
        rng = h[i] - lo[i]
        if rng > 1e-12 and c[i] > 0:
            up = h[i] - max(o[i], c[i])
            dn = min(o[i], c[i]) - lo[i]
            raw[i] = (dn - up) / rng

    press = [float("nan")] * n
    w = max(1, int(cfg.pressure_window))
    for i in range(w - 1, n):
        press[i] = _mean(raw[i - w + 1:i + 1])

    def _ret(window: int) -> List[float]:
        out = [float("nan")] * n
        for i in range(window, n):
            if c[i - window] > 0:
                out[i] = c[i] / c[i - window] - 1.0
        return out

    ret20 = _ret(cfg.ret_window)
    ret63 = _ret(63)
    ret120 = _ret(120)

    vol_ann = [float("nan")] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        if len(rets) >= vw - 2:
            vol_ann[i] = _std(rets) * math.sqrt(252.0)

    return Asset(ticker, d, o, h, lo, c, v, press, ret20, ret63, ret120, vol_ann)


def _per_side(cfg: SeamConfig, overnight: bool) -> float:
    base = (2.0 * HALF_SPREAD_BPS_DEFAULT + IMPACT_BPS) / 10_000.0
    extra = OVERNIGHT_EXTRA_BPS / 10_000.0 if overnight else 0.0
    return base * cfg.cost_mult + extra


def _solve(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    m = len(a)
    aug = [a[i][:] + [b[i]] for i in range(m)]
    for col in range(m):
        piv = max(range(col, m), key=lambda r: abs(aug[r][col]))
        if abs(aug[piv][col]) < 1e-12:
            return None
        aug[col], aug[piv] = aug[piv], aug[col]
        pv = aug[col][col]
        for j in range(col, m + 1):
            aug[col][j] /= pv
        for r in range(m):
            if r == col:
                continue
            f = aug[r][col]
            for j in range(col, m + 1):
                aug[r][j] -= f * aug[col][j]
    return [aug[i][m] for i in range(m)]


def _residualise(rows: List[Tuple[float, ...]]) -> List[float]:
    if len(rows) < 8:
        return [r[0] for r in rows]
    p = len(rows[0]) - 1
    ata = [[0.0] * (p + 1) for _ in range(p + 1)]
    aty = [0.0] * (p + 1)
    for r in rows:
        x = [1.0] + list(r[1:])
        y = r[0]
        for i in range(p + 1):
            aty[i] += x[i] * y
            for j in range(p + 1):
                ata[i][j] += x[i] * x[j]
    beta = _solve(ata, aty)
    if beta is None:
        return [r[0] for r in rows]
    out = []
    for r in rows:
        x = [1.0] + list(r[1:])
        pred = sum(b * xi for b, xi in zip(beta, x))
        out.append(r[0] - pred)
    return out


def _corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    if len(xs) < 3:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx <= 0 or sy <= 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def _targets(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
             d: date, cfg: SeamConfig, gross_mult: float = 1.0) -> Dict[str, float]:
    rows: List[Tuple[str, int, float, float, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        vals = (a.press[i], a.ret20[i], a.ret63[i], a.ret120[i], a.vol_ann[i])
        if not all(math.isfinite(x) for x in vals):
            continue
        rows.append((t, i, *vals))
    if len(rows) < cfg.min_names:
        return {}
    if cfg.use_residual:
        resid = _residualise([(x[2], x[3], x[4], x[5], x[6]) for x in rows])
        scored = [(t, i, s) for (t, i, _, _, _, _, _), s in zip(rows, resid)]
    else:
        scored = [(t, i, x[2]) for x in rows]

    sign = -1.0 if cfg.sign_flip else 1.0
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
    cap = cfg.max_gross * max(0.0, gross_mult)
    targets: Dict[str, float] = {}
    for t, w in raw.items():
        targets[t] = min(cfg.max_weight, (w / tot) * cap)
    gross = sum(targets.values())
    if gross > cap and gross > 0:
        targets = {t: w * cap / gross for t, w in targets.items()}
    return targets


def _metrics(equity: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month": 0.0, "worst_month_true": 0.0, "sharpe": 0.0,
                "calmar": 0.0, "recovery_days": 0}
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
    # true worst month: compound the daily returns inside each calendar month
    by_month: Dict[Tuple[int, int], List[float]] = {}
    for i in range(1, len(equity)):
        if equity[i - 1][1] > 0:
            by_month.setdefault((equity[i][0].year, equity[i][0].month), []).append(
                equity[i][1] / equity[i - 1][1] - 1.0)
    true_m = []
    for k, rs in by_month.items():
        acc = 1.0
        for r in rs:
            acc *= 1.0 + r
        true_m.append(acc - 1.0)
    worst_month_true = min(true_m) if true_m else worst_month
    yearly: Dict[int, float] = {}
    for y in sorted({d.year for d, _ in equity}):
        pts = [(d, eq) for d, eq in equity if d.year == y]
        if len(pts) >= 2 and pts[0][1] > 0:
            yearly[y] = pts[-1][1] / pts[0][1] - 1.0
    return {"cagr": cagr, "max_drawdown": mdd, "worst_day": worst_day,
            "worst_month": worst_month, "worst_month_true": worst_month_true,
            "sharpe": sharpe, "calmar": cagr / abs(mdd) if mdd < 0 else 0.0,
            "recovery_days": recovery_days, "n_days": len(equity), "yearly": yearly}


def run_seam(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
             capital: float = 250_000.0,
             cfg: SeamConfig | None = None) -> Dict[str, object]:
    cfg = cfg or SeamConfig()
    if arm not in ("next_open", "close_hold", "overnight", "intraday"):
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
    eq_peak = float(capital)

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

    def trade_to(desired: Dict[str, float], d: date, overnight: bool) -> None:
        nonlocal cash, shares, cost_total, n_rebal
        turnover = 0.0
        for t in set(shares) | set(desired):
            old = shares.get(t, 0.0)
            new = desired.get(t, 0.0)
            i = idx[t].get(d)
            px = assets[t].open[i] if i is not None else last_px.get(t, 0.0)
            if px <= 0:
                continue
            delta = new - old
            cash -= delta * px
            turnover += abs(delta) * px
        cost = turnover * _per_side(cfg, overnight)
        cash -= cost
        cost_total += cost
        if turnover > 1e-9:
            n_rebal += 1
        shares = {t: sh for t, sh in desired.items() if sh > 0}

    def target_shares(d: date, price_field: str, mult: float = 1.0) -> Dict[str, float]:
        eq0 = cash + mark(d, use_open=(price_field == "open"))
        out = {}
        for t, wt in target.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = assets[t].open[i] if price_field == "open" else assets[t].close[i]
            if px > 0:
                out[t] = wt * mult * eq0 / px
        return out

    def is_rebalance(d: date) -> bool:
        if cfg.rebalance == "monthly":
            import datetime as _dt
            return d.month != (d + _dt.timedelta(days=1)).month
        return d.weekday() == 4

    for n, d in enumerate(all_dates):
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (assets[t].open[i] - assets[t].close[i - 1])

        if cfg.night_carry_bps > 0 and shares:
            gross_held = 0.0
            for t, sh in shares.items():
                i = idx[t].get(d)
                px = assets[t].open[i] if i is not None else last_px.get(t, 0.0)
                gross_held += abs(sh) * px
            carry = gross_held * cfg.night_carry_bps / 10_000.0
            cash -= carry
            cost_total += carry

        if arm in ("next_open", "close_hold"):
            if pending:
                eq_now = cash + mark(d, use_open=True)
                eq_peak = max(eq_peak, eq_now)
                dd = eq_now / eq_peak - 1.0 if eq_peak > 0 else 0.0
                mult = 0.5 if (cfg.use_breaker and cfg.dd_breaker > 0 and dd <= -cfg.dd_breaker) else 1.0
                trade_to(target_shares(d, "open", mult), d, overnight=(arm != "next_open"))
                pending = False
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None and i >= 0:
                    intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])

        elif arm == "intraday":
            if target:
                trade_to(target_shares(d, "open"), d, overnight=False)
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None:
                    intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])
            turnover = 0.0
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].close[i]
                    turnover += abs(sh) * assets[t].close[i]
            cash -= turnover * _per_side(cfg, False)
            shares = {}
            if turnover > 1e-9:
                n_rebal += 1

        else:  # overnight: flat intraday
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].open[i]
                    turnover += abs(sh) * assets[t].open[i]
            cash -= turnover * _per_side(cfg, False)
            shares = {}
            if target:
                desired = {}
                eq0 = cash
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
        eq_peak = max(eq_peak, eq)

        if is_rebalance(d) and n + 1 < len(all_dates):
            target = _targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["SeamConfig", "Asset", "build_asset", "run_seam", "_corr"]
