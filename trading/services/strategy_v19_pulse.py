"""V19 PULSE -- abnormal-participation (attention / visibility) premium.

Primary engine family: **attention / visibility premium**.  The candidate
behaviour is the *amount of participation* an asset attracts relative to its own
recent norm, independent of the direction prices moved.  When dollar volume
suddenly expands far above its trailing median, the name becomes "visible":
it enters screens, brokerage hot-lists and rebalancer flow, and that passive,
direction-agnostic demand is claimed to persist for days-to-weeks.  Classic
high-volume-return-premium / visibility literature (Gervais-Kaniel-Mingelgrin).

Signal, per bar ``i`` (all deterministic)::

    dv[i]   = close[i] * volume[i]                    # dollar-volume proxy
    abn[i]  = log( dv[i] / median(dv[i-W+1 .. i]) )   # W = abn_window (63)
    score   = OLS residual of abn on
              {ret20, ret63, ret120, vol63}           # full banned set

Residualising on trailing returns and total volatility is *mandatory*: it makes
the ranking direction-agnostic and strips momentum / low-vol.  The
``raw_noresid`` arm reports what the residual coefficient costs, and
``sign_flip`` (long the least-visible names) is the placebo.  If either the raw
or the flipped arm matches, the "attention" story is falsified.

This is deliberately *not* a price/return, bar-shape, skew, VAP, session-variance
or fund-flow-share signal (the prior V19 sleeves).  Closest banned families:
(1) cross-sectional momentum and (2) short-term reversal -- it is genuinely
different because the ranking variable is *participation relative to its own
baseline*, orthogonalised on the return path, and the hold is a multi-week
session-spanning position rather than a one-day fade.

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
class PulseConfig:
    abn_window: int = 63
    ret_window: int = 20
    vol_window: int = 63
    top_n: int = 5
    max_weight: float = 0.25
    max_gross: float = 1.0
    cost_mult: float = 2.0
    use_residual: bool = True
    invvol: bool = True
    sign_flip: bool = False       # placebo: long the LEAST visible names
    min_names: int = 8
    rebalance: str = "weekly"     # "weekly" | "monthly"
    night_carry_bps: float = 0.0  # optional per-night holding charge on gross


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _median(v: Sequence[float]) -> float:
    xs = sorted(x for x in v if math.isfinite(x))
    n = len(xs)
    if n == 0:
        return float("nan")
    return xs[n // 2] if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2])


@dataclass
class Asset:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    abn: List[float]
    ret20: List[float]
    ret63: List[float]
    ret120: List[float]
    vol_ann: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: PulseConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    abn = [float("nan")] * n
    aw = int(cfg.abn_window)
    for i in range(aw, n):
        med = _median([c[k] * v[k] for k in range(i - aw + 1, i + 1)])
        dv = c[i] * v[i]
        if med > 0 and dv > 0:
            abn[i] = math.log(dv / med)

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

    return Asset(ticker, d, o, h, lo, c, v, abn, ret20, ret63, ret120, vol_ann)


def _per_side(cfg: PulseConfig, overnight: bool) -> float:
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
    """rows = (target, f1..fp). OLS residual of target."""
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
             d: date, cfg: PulseConfig) -> Dict[str, float]:
    rows: List[Tuple[str, int, float, float, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        vals = (a.abn[i], a.ret20[i], a.ret63[i], a.ret120[i], a.vol_ann[i])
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

    # base: long the HIGHEST residual abnormal participation (attention);
    # sign_flip longs the least visible.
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
    peak_day = equity[0][0]
    mdd = 0.0
    for dd, eq in equity:
        if eq >= peak:
            peak = eq
            peak_day = dd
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
    yearly: Dict[int, float] = {}
    for y in sorted({d.year for d, _ in equity}):
        pts = [(d, eq) for d, eq in equity if d.year == y]
        if len(pts) >= 2 and pts[0][1] > 0:
            yearly[y] = pts[-1][1] / pts[0][1] - 1.0
    return {"cagr": cagr, "max_drawdown": mdd, "worst_day": worst_day,
            "worst_month": worst_month, "sharpe": sharpe,
            "calmar": cagr / abs(mdd) if mdd < 0 else 0.0,
            "recovery_days": recovery_days, "n_days": len(equity),
            "yearly": yearly}


def run_pulse(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
              capital: float = 250_000.0,
              cfg: PulseConfig | None = None) -> Dict[str, object]:
    cfg = cfg or PulseConfig()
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

    def target_shares(d: date, price_field: str) -> Dict[str, float]:
        eq0 = cash + mark(d, use_open=(price_field == "open"))
        out = {}
        for t, wt in target.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = assets[t].open[i] if price_field == "open" else assets[t].close[i]
            if px > 0:
                out[t] = wt * eq0 / px
        return out

    def is_rebalance(d: date) -> bool:
        if cfg.rebalance == "monthly":
            return d.month != (d + __import__("datetime").timedelta(days=1)).month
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
                trade_to(target_shares(d, "open"), d, overnight=(arm != "next_open"))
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
            desired = {}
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

        if is_rebalance(d) and n + 1 < len(all_dates):
            target = _targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["PulseConfig", "Asset", "build_asset", "run_pulse", "_corr"]
