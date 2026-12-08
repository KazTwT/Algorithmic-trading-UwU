"""V19 NOCTURNE -- overnight-vs-intraday variance-timing (where risk is realised).

Primary engine family: **timing-of-risk realised overnight vs intraday**, i.e.
*where in the 23/5 session an asset's variance is generated*, not its level,
direction or total variance.  For each bar we split the day into two legs::

    on_ret = open_t / close_{t-1} - 1      # close -> open (thin, news hours)
    id_ret = close_t / open_t   - 1        # open  -> close (liquid hours)

and over a trailing window compute ``on_var``, ``id_var`` and
``on_share = on_var / (on_var + id_var)``.  Names whose risk is realised while
the market is *closed* carry unhedgeable gap/news risk; names whose risk is
realised *intraday* trade their information in liquid hours.  The score is the
cross-sectional OLS residual of ``on_share`` on the full banned set
``{ret20, ret63, ret120, intraday-ret20, vol63}`` so it is orthogonal to total
volatility, momentum and reversal by construction.

This is deliberately *not* a return, volume, bar-shape, skew or VAP signal and
not a volatility *level* bet.  Closest banned families: low-vol/vol-contraction
sector spreads and VIX/volatility timing; distinct because it is a pure
*decomposition of variance across the session boundary*, residualised on the
level, run cross-sectionally.

Execution is session aware (23/5 mandate): arms ``next_open`` (session-spanning,
base spread only), ``close_hold`` (close->close), ``overnight`` (close->open,
flat intraday, base+15bp both fills) and ``intraday`` (open->close, flat
overnight).  Signals at the close of bar *i* execute on bar *i+1* (one-session
delay).  Daily OHLC has no continuous 23/5 tape; these are structural hypotheses.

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
class NocturneConfig:
    share_window: int = 63
    ret_window: int = 20
    vol_window: int = 63
    top_n: int = 5
    max_weight: float = 0.25
    max_gross: float = 1.0
    cost_mult: float = 2.0
    use_residual: bool = True
    invvol: bool = True
    sign_flip: bool = False
    min_names: int = 8
    on_var_level: bool = False   # ablation: rank on overnight-variance level, not share
    night_carry_bps: float = 0.0  # optional per-night holding charge on gross (stress)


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
    on_share: List[float]
    on_var: List[float]
    ret20: List[float]
    ret63: List[float]
    ret120: List[float]
    intra_ret20: List[float]
    vol_ann: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: NocturneConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    on_ret = [float("nan")] * n
    id_ret = [float("nan")] * n
    for i in range(n):
        if i >= 1 and c[i - 1] > 0 and o[i] > 0:
            on_ret[i] = o[i] / c[i - 1] - 1.0
        if o[i] > 0 and c[i] > 0:
            id_ret[i] = c[i] / o[i] - 1.0

    def _var(vals: Sequence[float]) -> float:
        xs = [x for x in vals if math.isfinite(x)]
        if len(xs) < 10:
            return float("nan")
        return _std(xs) ** 2

    sw = int(cfg.share_window)
    on_var = [float("nan")] * n
    id_var = [float("nan")] * n
    on_share = [float("nan")] * n
    for i in range(sw, n):
        ov = _var(on_ret[i - sw + 1:i + 1])
        iv = _var(id_ret[i - sw + 1:i + 1])
        if math.isfinite(ov) and math.isfinite(iv) and (ov + iv) > 0:
            on_var[i] = ov
            on_share[i] = ov / (ov + iv)

    def _ret(window: int) -> List[float]:
        out = [float("nan")] * n
        for i in range(window, n):
            if c[i - window] > 0:
                out[i] = c[i] / c[i - window] - 1.0
        return out

    ret20 = _ret(cfg.ret_window)
    ret63 = _ret(63)
    ret120 = _ret(120)

    intra_ret20 = [float("nan")] * n
    for i in range(20, n):
        win = [id_ret[k] for k in range(i - 19, i + 1) if math.isfinite(id_ret[k])]
        if len(win) >= 18:
            intra_ret20[i] = sum(win)

    vol_ann = [float("nan")] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        if len(rets) >= vw - 2:
            vol_ann[i] = _std(rets) * math.sqrt(252.0)

    return Asset(ticker, d, o, h, lo, c, v, on_share, on_var, ret20, ret63,
                 ret120, intra_ret20, vol_ann)


def _per_side(cfg: NocturneConfig, overnight: bool) -> float:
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
    """rows = (w, ret20, ret63, ret120, intra20, vol). OLS residual of w."""
    if len(rows) < 8:
        return [r[0] for r in rows]
    k = len(rows[0])  # 1 target + p features
    p = k - 1
    # normal equations for X'X and X'y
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


def _weekly_targets(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
                    d: date, cfg: NocturneConfig) -> Dict[str, float]:
    rows: List[Tuple[str, int, float, float, float, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        w = a.on_var[i] if cfg.on_var_level else a.on_share[i]
        r20, r63, r120 = a.ret20[i], a.ret63[i], a.ret120[i]
        itr = a.intra_ret20[i]
        vol = a.vol_ann[i]
        vals = (w, r20, r63, r120, itr, vol)
        if not all(math.isfinite(x) for x in vals):
            continue
        rows.append((t, i, w, r20, r63, r120, itr, vol))
    if len(rows) < cfg.min_names:
        return {}
    if cfg.use_residual:
        resid = _residualise([(x[2], x[3], x[4], x[5], x[6], x[7]) for x in rows])
        scored = [(t, i, s) for (t, i, _, _, _, _, _, _), s in zip(rows, resid)]
    else:
        scored = [(t, i, x[2]) for x in rows]

    # base: long the LOWEST residual overnight-variance share (risk realised
    # intraday / in liquid hours); sign_flip longs the highest.
    sign = 1.0 if cfg.sign_flip else -1.0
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
    peak_day = equity[0][0]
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


def _ew_vol(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]], d: date):
    vols = [a.vol_ann[idx[t][d]] for t, a in assets.items()
            if d in idx[t] and math.isfinite(a.vol_ann[idx[t][d]])
            and a.vol_ann[idx[t][d]] > 0]
    return _mean(vols) if vols else 0.0


def run_nocturne(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
                 capital: float = 250_000.0,
                 cfg: NocturneConfig | None = None) -> Dict[str, object]:
    cfg = cfg or NocturneConfig()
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
            # a held name with no bar today is closed at its last mark, not
            # silently dropped (fixes the missing-bar cash-credit leak).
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

    for n, d in enumerate(all_dates):
        # overnight leg of positions held from prior close
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (assets[t].open[i] - assets[t].close[i - 1])

        # optional per-night carrying charge on gross held across the close
        # (stress variant; maps to a +10-25bp/side overnight-spread regime).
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
            # flat overnight, hold target every session open->close
            if target:
                trade_to(target_shares(d, "open"), d, overnight=False)
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None:
                    intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])
            # flatten at close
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
            # sell at open everything carried overnight
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].open[i]
                    turnover += abs(sh) * assets[t].open[i]
            cash -= turnover * _per_side(cfg, False)
            shares = {}
            # buy at close for the next overnight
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

        if d.weekday() == 4 and n + 1 < len(all_dates):
            target = _weekly_targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["NocturneConfig", "Asset", "build_asset", "run_nocturne", "_corr"]
