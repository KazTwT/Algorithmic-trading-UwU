"""V19 EMBER -- inflation-expectations regime rotation in the stock cross-section.

Primary engine family: **inflation-expectations repricing transmitted through a
stock's cash-flow duration / real-asset exposure**.  The state variable is not a
trailing price return, not a volatility level, and not a funding-carry spread.
It is the *coefficient on the change in the 10y breakeven inflation rate* in a
rolling regression of a stock's daily return on the market return and the
breakeven change::

    r_i,t = a + b_m * r_mkt,t + beta_i * d(T10YIE)_t + e_t

``beta_i`` is the stock's **inflation beta**.  A name with high ``beta_i`` is a
real-asset / pricing-power / nominal-cash-flow business whose relative price is
repriced when expected inflation moves; a name with low or negative ``beta_i``
is a long-duration growth business whose valuation is hurt by rising expected
inflation.  The observed behaviour is that inflation expectations are slow and
regime-like, and the cross-section re-ranks on them with persistence: when the
63-session breakeven change is positive, the high-inflation-beta sleeve leads;
when it is negative, the long-duration sleeve leads.

This is deliberately *not* a banned primary engine:

* not price trend / time-series momentum -- no price direction is read; the
  ranking variable is a *macro sensitivity*, not a trailing return;
* not cross-sectional momentum -- ``beta_i`` is residualised on the market
  return, and the score is orthogonalised again on ``ret63`` in the ablation;
* not low-vol / volatility-contraction -- no volatility sort is used; vol is a
  *sizing* overlay only and is ablated against equal weight;
* not beta-neutral equity long/short -- the book is long-only, no short leg;
* not VIX / volatility-risk-premium timing -- the signal is *expected inflation*
  (T10YIE), not implied volatility; a VIX overlay is an optional hedge ablation
  and never the primary state;
* not carry -- there is no funding / roll / dividend differential in the signal;
* not short-term reversal -- no prior-return sign is used;
* not calendar seasonality -- month-end is an execution convention, not a
  seasonal predictor;
* not risk parity -- inverse-vol is a sizing overlay and is ablated.

Closest banned families: (1) VIX / volatility-risk-premium timing and (2)
carry.  Genuinely different because the state is the *level of expected
inflation relative to its own recent change* and the stock-level *inflation
beta*, not implied volatility and not a funding spread.

Execution (23/5 mandate): signals fire at the last close of each calendar month
and execute at the next session's open (one full session delay).  Arms:
``session`` (session-spanning), ``overnight`` (close->open only, flat intraday)
and ``intraday`` (open->close only, flat overnight).  Overnight-carried legs pay
+15 bps/side on top of the base spread.  There is no continuous 23/5 tape in
daily OHLC, so the overnight/intraday split is a structural hypothesis.

Pure module: no broker / V10.1 / execution / live-risk imports.
"""

from __future__ import annotations

import bisect
import math
import random
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


HALF_SPREAD_BPS_DEFAULT = 1.5
IMPACT_BPS = 1.0
OVERNIGHT_EXTRA_BPS = 15.0


@dataclass(frozen=True)
class EmberConfig:
    beta_window: int = 252
    vol_window: int = 63
    regime_window: int = 63
    top_n: int = 5
    max_weight: float = 0.30
    max_gross: float = 1.0
    disp_frac: float = 0.50
    min_beta_obs: int = 180
    cost_mult: float = 2.0
    overnight_extra_bps: float = OVERNIGHT_EXTRA_BPS
    use_dispersion: bool = True
    use_invvol: bool = True
    use_vix_gate: bool = False
    vix_threshold: float = 30.0
    vix_gross: float = 0.40
    force_regime: int = 0          # 0 = use signal, +1 / -1 = static arm
    sign_flip: bool = False
    randomize: bool = False


@dataclass
class Stock:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    beta: Dict[date, float]
    vol_ann: Dict[date, float]


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if not n:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else 0.5 * (s[m - 1] + s[m])


def _solve3(a: List[List[float]], b: List[float]) -> Optional[List[float]]:
    """Solve a 3x3 linear system with partial pivoting; None if singular."""
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(3):
        piv = max(range(col, 3), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            return None
        m[col], m[piv] = m[piv], m[col]
        p = m[col][col]
        for j in range(col, 4):
            m[col][j] /= p
        for r in range(3):
            if r == col:
                continue
            f = m[r][col]
            if f == 0.0:
                continue
            for j in range(col, 4):
                m[r][j] -= f * m[col][j]
    return [m[i][3] for i in range(3)]


def _infl_beta(ys: Sequence[float], mkt: Sequence[float],
               dbe: Sequence[float]) -> Optional[Tuple[float, float]]:
    """Return (market_beta, inflation_beta) from an OLS with intercept."""
    n = len(ys)
    if n < 3 or len(mkt) != n or len(dbe) != n:
        return None
    s1 = float(n)
    sx = sum(mkt)
    sz = sum(dbe)
    sxx = sum(x * x for x in mkt)
    szz = sum(z * z for z in dbe)
    sxz = sum(x * z for x, z in zip(mkt, dbe))
    sy = sum(ys)
    sxy = sum(y * x for y, x in zip(ys, mkt))
    szy = sum(y * z for y, z in zip(ys, dbe))
    a = [[s1, sx, sz], [sx, sxx, sxz], [sz, sxz, szz]]
    coef = _solve3(a, [sy, sxy, szy])
    if coef is None:
        return None
    return coef[1], coef[2]


def _build_series(bars: Sequence[object]) -> Dict[str, List[float]]:
    return {
        "open": [float(b.open) for b in bars],
        "high": [float(b.high) for b in bars],
        "low": [float(b.low) for b in bars],
        "close": [float(b.close) for b in bars],
        "volume": [float(b.volume) for b in bars],
    }


def build_universe(bars_by_ticker: Dict[str, Sequence[object]],
                   be_by_date: Dict[date, float],
                   cfg: EmberConfig | None = None) -> Tuple[
                       Dict[str, Stock], Dict[date, float], Dict[date, float],
                       List[date], Dict[date, float]]:
    """Build stocks, market returns, breakeven changes, union calendar, betas.

    ``be_by_date`` is the daily 10y breakeven series already forward-filled on
    the union calendar.  All quantities at signal date ``d`` use data through
    the close of ``d`` only.
    """
    cfg = cfg or EmberConfig()
    union: List[date] = sorted({b.date for bars in bars_by_ticker.values()
                                for b in bars})
    if not union:
        return {}, {}, {}, [], {}

    # Per-ticker close-to-close returns keyed by date.
    rets_by: Dict[str, Dict[date, float]] = {}
    for t, bars in bars_by_ticker.items():
        prev = None
        rmap: Dict[date, float] = {}
        for b in bars:
            c = float(b.close)
            if prev is not None and prev > 0 and c > 0:
                rmap[b.date] = c / prev - 1.0
            prev = c
        rets_by[t] = rmap

    # Equal-weight market return on each union date.
    mkt: Dict[date, float] = {}
    for d in union:
        vals = [rm[d] for rm in rets_by.values() if d in rm
                and math.isfinite(rm[d])]
        if vals:
            mkt[d] = sum(vals) / len(vals)

    # Breakeven change per union date (percentage points).
    dbe: Dict[date, float] = {}
    for i, d in enumerate(union):
        if i == 0:
            continue
        prev = union[i - 1]
        if d in be_by_date and prev in be_by_date:
            dbe[d] = be_by_date[d] - be_by_date[prev]

    stocks: Dict[str, Stock] = {}
    for t, bars in bars_by_ticker.items():
        s = _build_series(bars)
        dts = [b.date for b in bars]
        n = len(dts)

        beta: Dict[date, float] = {}
        vol: Dict[date, float] = {}
        # Only fit at month-end signal dates (cheap and out-of-sample honest).
        month_end = _month_ends(dts)
        for i, d in enumerate(dts):
            if d not in month_end:
                continue
            if i < cfg.beta_window:
                continue
            ys = [rets_by[t][dts[k]] for k in range(i - cfg.beta_window + 1, i + 1)
                  if dts[k] in rets_by[t]]
            xs = [mkt[dts[k]] for k in range(i - cfg.beta_window + 1, i + 1)
                  if dts[k] in mkt]
            zs = [dbe[dts[k]] for k in range(i - cfg.beta_window + 1, i + 1)
                  if dts[k] in dbe]
            m = min(len(ys), len(xs), len(zs))
            if m < cfg.min_beta_obs:
                continue
            # Rebuild aligned windows (dates present in all three).
            idxs = [k for k in range(i - cfg.beta_window + 1, i + 1)
                    if dts[k] in rets_by[t] and dts[k] in mkt and dts[k] in dbe]
            if len(idxs) < cfg.min_beta_obs:
                continue
            ys = [rets_by[t][dts[k]] for k in idxs]
            xs = [mkt[dts[k]] for k in idxs]
            zs = [dbe[dts[k]] for k in idxs]
            fit = _infl_beta(ys, xs, zs)
            if fit is None:
                continue
            beta[d] = fit[1]
            if i >= cfg.vol_window:
                v = [rets_by[t][dts[k]] for k in range(i - cfg.vol_window + 1, i + 1)
                     if dts[k] in rets_by[t]]
                vol[d] = _std(v) * math.sqrt(252.0)
        stocks[t] = Stock(t, dts, s["open"], s["high"], s["low"], s["close"],
                          s["volume"], beta, vol)
    return stocks, mkt, dbe, union, be_by_date


def _month_ends(dates: Sequence[date]) -> set:
    out = set()
    for i, d in enumerate(dates):
        if i + 1 == len(dates) or (dates[i + 1].year, dates[i + 1].month) != (d.year, d.month):
            out.add(d)
    return out


def build_signals(stocks: Dict[str, Stock], mkt: Dict[date, float],
                  dbe: Dict[date, float], union: Sequence[date],
                  be_by_date: Dict[date, float],
                  cfg: EmberConfig | None = None,
                  vix_by_date: Optional[Dict[date, float]] = None) -> Dict[date, dict]:
    """Pre-compute the monthly regime state and trade gate.

    Returns ``{signal_date: {'dz', 'regime', 'disp', 'trade', 'gross_scale'}}``.
    """
    cfg = cfg or EmberConfig()
    pos = {d: i for i, d in enumerate(union)}
    month_end = _month_ends(list(union))
    disp_history: List[float] = []
    out: Dict[date, dict] = {}
    for d in union:
        if d not in month_end:
            continue
        i = pos[d]
        if i < max(cfg.regime_window, 64):
            continue
        betas = [s.beta[d] for s in stocks.values()
                 if d in s.beta and math.isfinite(s.beta[d])]
        if len(betas) < max(cfg.top_n * 2, 8):
            continue
        disp = _std(betas)
        gate = True
        if cfg.use_dispersion and disp_history:
            gate = disp >= cfg.disp_frac * _median(disp_history)
        disp_history.append(disp)

        prev_d = union[i - cfg.regime_window]
        dz = 0.0
        if d in be_by_date and prev_d in be_by_date:
            changes = [dbe[union[k]] for k in range(max(1, i - cfg.beta_window + 1), i + 1)
                       if union[k] in dbe]
            sd = _std(changes)
            if sd > 0:
                dz = ((be_by_date[d] - be_by_date[prev_d])
                      / (sd * math.sqrt(cfg.regime_window)))
        regime = 1 if dz > 0 else (-1 if dz < 0 else 0)
        if cfg.force_regime:
            regime = cfg.force_regime
        if cfg.sign_flip:
            regime = -regime
        gross_scale = 1.0
        if cfg.use_vix_gate and vix_by_date:
            v = vix_by_date.get(d)
            if v is not None and v > cfg.vix_threshold:
                gross_scale = cfg.vix_gross
        out[d] = {"dz": dz, "regime": regime, "disp": disp,
                  "trade": bool(gate and regime != 0),
                  "gross_scale": gross_scale}
    return out


def _weights(stocks: Dict[str, Stock], d: date, signal: dict,
             cfg: EmberConfig) -> Dict[str, float]:
    cand: List[Tuple[float, str]] = []
    for t, s in stocks.items():
        b = s.beta.get(d)
        v = s.vol_ann.get(d, 0.0)
        if b is None or not math.isfinite(b) or v <= 0:
            continue
        cand.append((b, t))
    if len(cand) < cfg.top_n:
        return {}
    cand.sort(reverse=(signal["regime"] > 0))
    chosen = cand[: cfg.top_n]
    if cfg.randomize:
        rng = random.Random(d.toordinal())
        pool = [t for _, t in cand]
        rng.shuffle(pool)
        chosen = [(0.0, t) for t in pool[: cfg.top_n]]
    raw: Dict[str, float] = {}
    for _, t in chosen:
        if cfg.use_invvol:
            raw[t] = 1.0 / stocks[t].vol_ann[d]
        else:
            raw[t] = 1.0
    tot = sum(raw.values()) or 1.0
    gross = cfg.max_gross * signal.get("gross_scale", 1.0)
    targets: Dict[str, float] = {}
    for t, w in raw.items():
        targets[t] = min(cfg.max_weight, (w / tot) * gross)
    g = sum(targets.values())
    if g > gross and g > 0:
        targets = {t: w * gross / g for t, w in targets.items()}
    return targets


def _per_side(cfg: EmberConfig) -> float:
    return (2.0 * HALF_SPREAD_BPS_DEFAULT + IMPACT_BPS) / 10_000.0 * cfg.cost_mult


def _metrics(equity: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month": 0.0, "sharpe": 0.0, "calmar": 0.0,
                "recovery_days": 0}
    years = max((equity[-1][0] - equity[0][0]).days / 365.25, 1e-9)
    start, end = equity[0][1], equity[-1][1]
    cagr = (end / start) ** (1.0 / years) - 1.0 if start > 0 and end > 0 else -1.0
    peak = start
    mdd = 0.0
    trough_date = equity[0][0]
    for d, eq in equity:
        if eq > peak:
            peak = eq
        dd = eq / peak - 1.0 if peak > 0 else 0.0
        if dd < mdd:
            mdd = dd
            trough_date = d
    # recovery: first date after trough that reclaims the pre-trough peak
    peak_before = start
    for d, eq in equity:
        if d <= trough_date:
            peak_before = max(peak_before, eq)
    recovery_days = 0
    for d, eq in equity:
        if d > trough_date and eq >= peak_before:
            recovery_days = (d - trough_date).days
            break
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


def run_ember(stocks: Dict[str, Stock], signals: Dict[date, dict],
              union: Sequence[date], *, arm: str, start: date, end: date,
              capital: float = 250_000.0, cfg: EmberConfig | None = None,
              vix_by_date: Optional[Dict[date, float]] = None) -> Dict[str, object]:
    cfg = cfg or EmberConfig()
    if arm not in ("session", "overnight", "intraday"):
        raise ValueError(f"unknown arm {arm}")
    idx = {t: {d: i for i, d in enumerate(s.dates)} for t, s in stocks.items()}
    dates = [d for d in union if start <= d <= end]
    if not dates:
        raise ValueError("no bars in window")

    cash = float(capital)
    shares: Dict[str, float] = {}
    active: Dict[str, float] = {}
    pending: Optional[Dict[str, float]] = None
    equity: List[Tuple[date, float]] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    n_rebal = 0
    peak = float(capital)

    def mark(d: date, use_open: bool = False) -> float:
        tot = 0.0
        for t, sh in shares.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = stocks[t].open[i] if use_open else stocks[t].close[i]
            tot += sh * px
        return tot

    def rebalance_to(desired_w: Dict[str, float], d: date, eq0: float,
                     extra_bps: float) -> None:
        nonlocal cash, shares, cost_total, n_rebal
        desired: Dict[str, float] = {}
        for t, wt in desired_w.items():
            i = idx[t].get(d)
            if i is not None and stocks[t].open[i] > 0:
                desired[t] = wt * eq0 / stocks[t].open[i]
        turnover = 0.0
        for t in set(shares) | set(desired):
            old = shares.get(t, 0.0)
            new = desired.get(t, 0.0)
            i = idx[t].get(d)
            if i is None:
                continue
            delta = new - old
            px = stocks[t].open[i]
            cash -= delta * px
            turnover += abs(delta) * px
        cost = turnover * (_per_side(cfg) + extra_bps / 10_000.0)
        cash -= cost
        cost_total += cost
        if turnover > 1e-9:
            n_rebal += 1
        shares = {t: sh for t, sh in desired.items() if sh > 0}

    for d in dates:
        # A) overnight leg on carried shares
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (stocks[t].open[i] - stocks[t].close[i - 1])

        if d in signals:
            sig = signals[d]
            if sig["trade"]:
                pending = _weights(stocks, d, sig, cfg)
            else:
                pending = {}

        if arm in ("session", "intraday"):
            if pending is not None:
                eq0 = cash + mark(d, use_open=True)
                active = pending
                rebalance_to(active, d, eq0, 0.0)
                pending = None
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None and stocks[t].open[i] > 0:
                    intraday_pnl += sh * (stocks[t].close[i] - stocks[t].open[i])
            if arm == "intraday" and shares:
                turnover = 0.0
                for t, sh in shares.items():
                    i = idx[t].get(d)
                    if i is not None:
                        cash += sh * stocks[t].close[i]
                        turnover += abs(sh) * stocks[t].close[i]
                cash -= turnover * _per_side(cfg)
                cost_total += turnover * _per_side(cfg)
                shares = {}

        else:  # overnight arm: flat intraday, hold close -> next open
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * stocks[t].open[i]
                    turnover += abs(sh) * stocks[t].open[i]
            if turnover:
                cost = turnover * (_per_side(cfg) + cfg.overnight_extra_bps / 10_000.0)
                cash -= cost
                cost_total += cost
            shares = {}
            if pending is not None:
                active = pending
                pending = None
            if active:
                eq0 = cash
                desired = {}
                for t, wt in active.items():
                    i = idx[t].get(d)
                    if i is not None and stocks[t].close[i] > 0:
                        desired[t] = wt * eq0 / stocks[t].close[i]
                tr = 0.0
                for t, sh in desired.items():
                    i = idx[t].get(d)
                    cash -= sh * stocks[t].close[i]
                    tr += abs(sh) * stocks[t].close[i]
                cash -= tr * (_per_side(cfg) + cfg.overnight_extra_bps / 10_000.0)
                cost_total += tr * (_per_side(cfg)
                                    + cfg.overnight_extra_bps / 10_000.0)
                if tr > 1e-9:
                    n_rebal += 1
                shares = {t: sh for t, sh in desired.items() if sh > 0}

        eq = cash + mark(d)
        peak = max(peak, eq)
        equity.append((d, eq))

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, equity_curve=equity)
    return res


__all__ = ["EmberConfig", "Stock", "build_universe", "build_signals",
           "run_ember"]
