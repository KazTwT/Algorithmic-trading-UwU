"""V19 WICK -- intraday rejection geometry (shadow absorption) sector book.

Primary engine family: **bar-shape supply/demand absorption**, i.e. the
*persistence of intraday rejection at the extremes of the daily bar*.  For each
day we measure ``lower = (min(open,close)-low)/range`` (buyers stepping in at
the low) and ``upper = (high-max(open,close))/range`` (sellers rejecting the
high).  The per-name signal is the trailing mean of ``lower-upper``: names whose
bars repeatedly reject the *high* and get absorbed at the *low* are being
accumulated by patient liquidity providers; names that repeatedly reject the
*low* are being distributed.

This is deliberately *not* a return signal.  To prove it is not banned
cross-sectional momentum or short-term reversal in disguise, the score is
cross-sectionally residualised every rebalance on the full banned set
``{ret20, ret63, ret120, intraday-ret20, vol63}``.  The ``raw_noresid`` ablation
reports the difference and the ``sign_flip`` control inverts the ranking.

Execution is session aware (23/5 mandate): arms ``next_open`` (session-spanning),
``close_hold`` (close->close), ``overnight`` (close->open only, flat intraday)
and ``intraday`` (open->close every session, flat overnight).  Signals at the
close of bar *i* execute on bar *i+1* (one-session delay).  Every overnight
carried leg pays +15 bps/side on top of the base spread.  Daily OHLC has no
continuous 23/5 history; these are structural hypotheses.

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
class WickConfig:
    wick_window: int = 20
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
    vol_brake: float = 0.0  # >0: scale gross down when EW 20d vol exceeds this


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
    wick: List[float]
    ret20: List[float]
    ret63: List[float]
    ret120: List[float]
    intra_ret20: List[float]
    vol_ann: List[float]


def build_asset(ticker: str, bars: Sequence[object], cfg: WickConfig) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]

    absorb = [float("nan")] * n
    for i in range(n):
        rng = h[i] - lo[i]
        if rng <= 0 or not all(math.isfinite(x) for x in (o[i], h[i], lo[i], c[i])):
            continue
        hi_body = max(o[i], c[i])
        lo_body = min(o[i], c[i])
        upper = (h[i] - hi_body) / rng
        lower = (lo_body - lo[i]) / rng
        absorb[i] = lower - upper

    ww = int(cfg.wick_window)
    wick = [float("nan")] * n
    for i in range(ww - 1, n):
        win = [absorb[k] for k in range(i - ww + 1, i + 1)
               if math.isfinite(absorb[k])]
        if len(win) >= ww - 2:
            wick[i] = _mean(win)

    def _ret(window: int) -> List[float]:
        out = [float("nan")] * n
        for i in range(window, n):
            if c[i - window] > 0:
                out[i] = c[i] / c[i - window] - 1.0
        return out

    ret20 = _ret(cfg.ret_window)
    ret63 = _ret(63)
    ret120 = _ret(120)

    intra = [float("nan")] * n
    for i in range(n):
        if o[i] > 0 and c[i] > 0:
            intra[i] = c[i] / o[i] - 1.0
    intra_ret20 = [float("nan")] * n
    for i in range(20, n):
        win = [intra[k] for k in range(i - 19, i + 1) if math.isfinite(intra[k])]
        if len(win) >= 18:
            intra_ret20[i] = sum(win)

    vol_ann = [0.0] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        vol_ann[i] = _std(rets) * math.sqrt(252.0)

    return Asset(ticker, d, o, h, lo, c, v, wick, ret20, ret63, ret120,
                 intra_ret20, vol_ann)


def _per_side(cfg: WickConfig, overnight: bool) -> float:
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
                    d: date, cfg: WickConfig) -> Dict[str, float]:
    rows: List[Tuple[str, int, float, float, float, float, float, float]] = []
    for t, a in assets.items():
        i = idx[t].get(d)
        if i is None:
            continue
        w = a.wick[i]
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
            if d in idx[t] and a.vol_ann[idx[t][d]] > 0]
    return _mean(vols) if vols else 0.0


def run_wick(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
             capital: float = 250_000.0,
             cfg: WickConfig | None = None) -> Dict[str, object]:
    cfg = cfg or WickConfig()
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
            if i is None:
                continue
            delta = new - old
            px = assets[t].open[i]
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
            tgt = _weekly_targets(assets, idx, d, cfg)
            if cfg.vol_brake > 0 and tgt:
                v = _ew_vol(assets, idx, d)
                if v > cfg.vol_brake:
                    tgt = {t: w * (cfg.vol_brake / v) for t, w in tgt.items()}
            target = tgt
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["WickConfig", "Asset", "build_asset", "run_wick", "_corr"]
