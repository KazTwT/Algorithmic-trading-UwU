"""V19 OVERHANG -- volume-at-price supply-asymmetry book.

Primary engine family: **volume-at-price (VAP) supply overhang**.  The signal is
the *geometry of accumulated traded volume* around the current price, a
path-dependent measure of trapped supply and holder cost bases -- not a trailing
return, not a volatility level, not a fund-flow share.

Mechanism
---------
For each stock, allocate every daily bar's volume uniformly over the prices it
traded (typical price used as the bar's centre) and measure, over a trailing
window ``W``:

* ``overhead`` = share of trailing volume transacted in ``(close, close*1.12]``
  (holders now underwater who sell to break even),
* ``support``  = share of trailing volume transacted in ``[close*0.94, close)``
  (holders in profit who provide a bid shelf).

``score = support - overhead``.  Long the top-N names with positive score,
weekly, inverse-vol sized, session-spanning.  The novel interaction is the
*conjunction* of two VAP limbs: a clear-air demand shelf (low overhead supply)
AND realised support accumulation -- neither limb alone defines the trade.

Closest banned families: (1) cross-sectional momentum and (2) short-term
reversal.  It is genuinely different because the ranking variable is the
volume-at-price distribution (supply geometry), not any return; the hold is a
multi-week session-spanning position, not a one-day fade.

Execution is session aware (23/5 mandate).  Three arms: ``next_open``
(session-spanning), ``overnight`` (close->open only, flat intraday),
``intraday`` (open->close only, flat overnight).  Signals at a Friday close
execute at the next session's open (one-session delay).  Every open-side fill
carries the base spread; overnight legs carry +15 bps extra.

Pure module: no broker / V10.1 / execution imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple


HALF_SPREAD_BPS_DEFAULT = 1.5
IMPACT_BPS = 1.0
OVERNIGHT_EXTRA_BPS = 15.0


@dataclass
class OverhangConfig:
    lookback: int = 120
    overhead_hi: float = 1.12
    support_lo: float = 0.94
    top_n: int = 10
    vol_window: int = 63
    max_weight: float = 0.20
    max_gross: float = 1.0
    dd_stop: float = 0.25
    cost_mult: float = 2.0
    use_overhead: bool = True
    use_support: bool = True
    use_invvol: bool = True
    use_dd_stop: bool = False


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


@dataclass
class Stock:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    overhead: List[float]
    support: List[float]
    vol_ann: List[float]


def build_stock(ticker: str, bars: Sequence[object], cfg: OverhangConfig) -> Stock:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]
    tp = [(h[i] + lo[i] + c[i]) / 3.0 for i in range(n)]

    overhead = [float("nan")] * n
    support = [float("nan")] * n
    W = int(cfg.lookback)
    for i in range(W, n):
        a = i - W
        tot = sum(v[a:i])
        if tot <= 0 or c[i] <= 0:
            continue
        hi = c[i] * cfg.overhead_hi
        slo = c[i] * cfg.support_lo
        ov = 0.0
        sp = 0.0
        for k in range(a, i):
            if c[i] < tp[k] <= hi:
                ov += v[k]
            elif slo <= tp[k] < c[i]:
                sp += v[k]
        overhead[i] = ov / tot
        support[i] = sp / tot

    vol_ann = [0.0] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        vol_ann[i] = _std(rets) * math.sqrt(252.0)

    return Stock(ticker, d, o, h, lo, c, v, overhead, support, vol_ann)


def _per_side(ticker: str, cfg: OverhangConfig) -> float:
    base = (2.0 * HALF_SPREAD_BPS_DEFAULT + IMPACT_BPS) / 10_000.0
    return base * cfg.cost_mult


def _score(s: Stock, i: int, cfg: OverhangConfig):
    ov = s.overhead[i]
    sp = s.support[i]
    if not math.isfinite(ov) or not math.isfinite(sp):
        return None
    if cfg.use_overhead and cfg.use_support:
        return sp - ov
    if cfg.use_support:
        return sp
    if cfg.use_overhead:
        return -ov
    return None


def _metrics(equity: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month": 0.0, "sharpe": 0.0, "calmar": 0.0}
    days = (equity[-1][0] - equity[0][0]).days
    years = max(days / 365.25, 1e-9)
    start, end = equity[0][1], equity[-1][1]
    cagr = (end / start) ** (1.0 / years) - 1.0 if start > 0 and end > 0 else -1.0
    peak = start
    mdd = 0.0
    for _, eq in equity:
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1.0 if peak > 0 else 0.0)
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
            "n_days": len(equity)}


def _weekly_targets(stocks: Dict[str, Stock], idx: Dict[str, Dict[date, int]],
                    d: date, equity: float, cfg: OverhangConfig):
    ranked = []
    for t, s in stocks.items():
        i = idx[t].get(d)
        if i is None:
            continue
        sc = _score(s, i, cfg)
        if sc is None:
            continue
        if (cfg.use_overhead and cfg.use_support) and sc <= 0:
            continue
        ranked.append((sc, t, i))
    ranked.sort(reverse=True)
    chosen = ranked[: int(cfg.top_n)]
    if not chosen:
        return {}
    raw: Dict[str, float] = {}
    for _, t, i in chosen:
        if cfg.use_invvol:
            vol = stocks[t].vol_ann[i]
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


def run_overhang(stocks: Dict[str, Stock], *, arm: str, start: date, end: date,
                 capital: float = 250_000.0,
                 cfg: OverhangConfig | None = None) -> Dict[str, object]:
    cfg = cfg or OverhangConfig()
    if arm not in ("next_open", "overnight", "intraday"):
        raise ValueError(f"unknown arm {arm}")
    tickers = sorted(stocks)
    idx = {t: {d: i for i, d in enumerate(stocks[t].dates)} for t in tickers}
    all_dates = sorted({d for s in stocks.values() for d in s.dates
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
            px = stocks[t].open[i] if use_open else stocks[t].close[i]
            tot += sh * px
        return tot

    for n, d in enumerate(all_dates):
        # A) overnight leg close(prev) -> open(today) for carried book
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (stocks[t].open[i] - stocks[t].close[i - 1])

        if arm in ("next_open", "intraday"):
            # B) execute rebalance at today's open if a Friday signal is pending
            if pending:
                eq0 = cash + mark(d, use_open=True)
                desired = {}
                for t, wt in target.items():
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
                cost = turnover * _per_side("X", cfg)
                cash -= cost
                cost_total += cost
                if turnover > 1e-9:
                    n_rebal += 1
                shares = {t: sh for t, sh in desired.items() if sh > 0}
                pending = False

            # C) intraday leg open -> close
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None and stocks[t].open[i] > 0:
                    intraday_pnl += sh * (stocks[t].close[i] - stocks[t].open[i])

            if arm == "intraday":
                # flatten at the close
                turnover = 0.0
                for t, sh in shares.items():
                    i = idx[t].get(d)
                    if i is not None:
                        cash += sh * stocks[t].close[i]
                        turnover += abs(sh) * stocks[t].close[i]
                cost = turnover * _per_side("X", cfg)
                cash -= cost
                cost_total += cost
                shares = {}

        else:  # overnight arm: flat intraday, hold close -> next open
            # sell any carried shares at today's open
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * stocks[t].open[i]
                    turnover += abs(sh) * stocks[t].open[i]
            cost = turnover * _per_side("X", cfg)
            cash -= cost
            cost_total += cost
            shares = {}
            # re-enter at today's close on the current target
            eq0 = cash
            desired = {}
            for t, wt in target.items():
                i = idx[t].get(d)
                if i is not None and stocks[t].close[i] > 0:
                    desired[t] = wt * eq0 / stocks[t].close[i]
            turnover = 0.0
            for t, sh in desired.items():
                i = idx[t].get(d)
                cash -= sh * stocks[t].close[i]
                turnover += abs(sh) * stocks[t].close[i]
            cost = turnover * (_per_side("X", cfg) + OVERNIGHT_EXTRA_BPS / 10_000.0)
            cash -= cost
            cost_total += cost
            if turnover > 1e-9:
                n_rebal += 1
            shares = {t: sh for t, sh in desired.items() if sh > 0}

        eq = cash + mark(d)
        peak_eq = max(peak_eq, eq)
        equity.append((d, eq))

        # D) weekly signal at Friday close -> next session
        if d.weekday() == 4 and n + 1 < len(all_dates):
            if cfg.use_dd_stop and eq / peak_eq - 1.0 <= -cfg.dd_stop:
                target = {}
            else:
                target = _weekly_targets(stocks, idx, d, eq, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal,
               equity_curve=equity)
    return res


__all__ = ["OverhangConfig", "Stock", "build_stock", "run_overhang"]
