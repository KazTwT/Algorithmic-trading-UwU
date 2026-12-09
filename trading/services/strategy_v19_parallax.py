"""V19 PARALLAX -- factor-frame relative-value flow-origin fade (beta-hedged).

Primary engine family: **relative-value liquidity provision to the flow-shocked
leg of a stock/sector pair**.  The state variable is not a trailing return, not
a volatility level and not a valuation factor.  It is *which leg of a co-moving
stock/sector pair is carrying the abnormal participation*::

    r_res[t,i]  = r[t,i] - beta_i * r[t,sector_etf]      (rolling 60d beta)
    resid_t     = sum_{last 5d}(r_res) / (sd_60d(r_res) * sqrt(5))
    zvol[i]     = z-score of log(volume_i) vs its own 20d norm
    flow_origin = zvol[i] - zvol[sector_etf]

A large ``resid_t`` accompanied by ``flow_origin > 0`` says the *stock* leg, not
the sector, absorbed a burst of participation (block/index/option-hedge flow).
The engine provides liquidity to that leg -- it fades the residual -- and holds
a sector-ETF hedge that neutralises the pair's market beta.  When the flow shock
sits in the ETF leg instead (``flow_origin < 0``) the pair is not traded, because
ETF-creation flow is not what this book is designed to absorb.

This is deliberately **not** a relabel of the banned families:

* not beta-neutral equity long/short: there is no long cheap / short expensive
  valuation leg; the *only* time a pair trades is when one leg's abnormal
  volume diverges from its partner's, and the hedge exists solely to zero beta;
* not short-term reversal: the pure residual-reversal control (``flow_thr``
  disabled) is the falsifier.  If the volume-origin gate does not beat that
  control after 2x costs, the engine is just reversal and is killed;
* not cross-sectional momentum: the book fades, and the continuation mirror
  (``fade=False``) is a separate pre-registered control;
* not low-vol: residual volatility is used for sizing, never for selection.

Execution is session aware (23/5 mandate).  Arms:
``session`` (signal at rebalance close -> next open, held across nights),
``intraday`` (open -> same close, flat overnight) and ``overnight``
(close -> next open, flat intraday).  Every overnight-carried leg pays an
explicit +15 bps/side extra spread; the base case charges no per-night
financing (``night_carry_bps=0``), and the ``carry25`` ablation adds a
+25 bps/night financing charge.  Daily OHLC has no continuous 23/5 tape; the
overnight arms are structural hypotheses, not measured 23h fills.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0
OVERNIGHT_EXTRA_BPS = 15.0

SECTOR_OF: Dict[str, str] = {
    "AAPL": "Technology", "ACN": "Technology", "ADBE": "Technology",
    "AMAT": "Technology", "AMD": "Technology", "AVGO": "Technology",
    "CRM": "Technology", "CSCO": "Technology", "IBM": "Technology",
    "INTU": "Technology", "LRCX": "Technology", "MSFT": "Technology",
    "MU": "Technology", "NOW": "Technology", "NVDA": "Technology",
    "ORCL": "Technology", "QCOM": "Technology", "TXN": "Technology",
    "CMCSA": "Communication Services", "DIS": "Communication Services",
    "GOOGL": "Communication Services", "META": "Communication Services",
    "NFLX": "Communication Services", "T": "Communication Services",
    "VZ": "Communication Services",
    "AMZN": "Consumer Discretionary", "HD": "Consumer Discretionary",
    "MCD": "Consumer Discretionary", "NKE": "Consumer Discretionary",
    "SBUX": "Consumer Discretionary", "TSLA": "Consumer Discretionary",
    "COST": "Consumer Staples", "KO": "Consumer Staples",
    "MDLZ": "Consumer Staples", "PEP": "Consumer Staples",
    "PG": "Consumer Staples", "WMT": "Consumer Staples",
    "AXP": "Financials", "BAC": "Financials", "BLK": "Financials",
    "GS": "Financials", "JPM": "Financials", "MA": "Financials",
    "MS": "Financials", "PYPL": "Financials", "V": "Financials",
    "ABBV": "Health Care", "JNJ": "Health Care", "LLY": "Health Care",
    "MRK": "Health Care", "PFE": "Health Care", "TMO": "Health Care",
    "UNH": "Health Care",
    "COP": "Energy", "CVX": "Energy", "XOM": "Energy",
    "BA": "Industrials", "CAT": "Industrials", "DE": "Industrials",
    "GE": "Industrials", "HON": "Industrials", "UBER": "Industrials",
    "UPS": "Industrials",
    "DUK": "Utilities", "NEE": "Utilities", "SO": "Utilities",
    "LIN": "Materials",
    "AMT": "Real Estate", "PLD": "Real Estate",
}

SECTOR_ETF: Dict[str, str] = {
    "Technology": "XLK",
    "Communication Services": "XLC",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Financials": "XLF",
    "Health Care": "XLV",
    "Energy": "XLE",
    "Industrials": "XLI",
    "Materials": "XLB",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
}


@dataclass
class ParallaxConfig:
    beta_window: int = 60
    resid_window: int = 60
    signal_window: int = 5
    vol_window: int = 20
    top_frac: float = 0.20
    min_names: int = 4
    max_names: int = 10
    max_weight: float = 0.10
    stock_gross: float = 0.50
    max_gross: float = 1.00
    disp_thr: float = 1.5          # |resid_t| gate
    flow_thr: float = 0.75         # flow_origin gate (stock-specific participation)
    cost_mult: float = 2.0
    night_carry_bps: float = 0.0
    overnight_extra_bps: float = OVERNIGHT_EXTRA_BPS
    dd_breaker: float = 0.20
    use_breaker: bool = True
    use_flow_gate: bool = True
    fade: bool = True              # False = continuation (momentum control)
    use_invvol: bool = True
    use_hedge: bool = True
    long_only: bool = False
    rebalance_weekday: int = 4     # Friday
    rebalance_every: int = 2       # 2=biweekly (ISO-week parity); 1=weekly control


@dataclass
class Asset:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    ret: List[float]
    logvol: List[float]


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _zscore_last(v: Sequence[float], n: int, m: int) -> float:
    if len(v) < m + n:
        return 0.0
    base = list(v[-m - n:-n])
    cur = v[-n:]
    mu, sd = _mean(base), _std(base)
    if sd <= 1e-12:
        return 0.0
    return (_mean(cur) - mu) / sd


def build_asset(ticker: str, bars: Sequence[object]) -> Asset:
    n = len(bars)
    d = [b.date for b in bars]
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]
    ret = [float("nan")] * n
    logvol = [float("nan")] * n
    for i in range(1, n):
        if c[i - 1] > 0:
            ret[i] = c[i] / c[i - 1] - 1.0
    for i in range(n):
        if v[i] > 0:
            logvol[i] = math.log(v[i])
    return Asset(ticker, d, o, h, lo, c, v, ret, logvol)


def _regress(y: Sequence[float], x: Sequence[float]) -> Tuple[float, float]:
    """OLS y = a + b*x -> (b, resid_sd)."""
    if len(y) < 10 or len(y) != len(x):
        return 1.0, 0.0
    mx, my = _mean(x), _mean(y)
    sxx = sum((xi - mx) ** 2 for xi in x)
    if sxx <= 1e-12:
        return 1.0, 0.0
    b = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / sxx
    a = my - b * mx
    resid = [yi - (a + b * xi) for xi, yi in zip(x, y)]
    return b, _std(resid)


def _resid_state(stock: Asset, etf: Asset, d: date, cfg: ParallaxConfig,
                 idx_s: Dict[date, int], idx_e: Dict[date, int]
                 ) -> Optional[Tuple[float, float, float]]:
    """Return (beta, resid_t, resid_vol_daily) at close of ``d``."""
    i = idx_s.get(d)
    j = idx_e.get(d)
    if i is None or j is None:
        return None
    lo = max(1, i - max(cfg.beta_window, cfg.resid_window))
    rets_i: List[float] = []
    rets_e: List[float] = []
    k = i
    while k > lo and len(rets_i) < cfg.beta_window:
        dk1 = stock.dates[k]
        je = idx_e.get(dk1)
        if je is None or je < 1:
            k -= 1
            continue
        ri = stock.ret[k]
        re = etf.ret[je]
        if math.isfinite(ri) and math.isfinite(re):
            rets_i.append(ri)
            rets_e.append(re)
        k -= 1
    if len(rets_i) < 20:
        return None
    beta, resid_sd = _regress(rets_i, rets_e)
    # residual t-stat over the last signal_window on the freshest pairs
    window: List[float] = []
    k = i
    while k > 1 and len(window) < cfg.signal_window:
        dk1 = stock.dates[k]
        je = idx_e.get(dk1)
        if je is not None and math.isfinite(stock.ret[k]) and math.isfinite(etf.ret[je]):
            window.append(stock.ret[k] - beta * etf.ret[je])
        k -= 1
    if len(window) < 2:
        return None
    denom = resid_sd * math.sqrt(len(window))
    resid_t = sum(window) / denom if denom > 1e-12 else 0.0
    return beta, resid_t, resid_sd


def _targets(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
             d: date, cfg: ParallaxConfig,
             gross_mult: float = 1.0) -> Dict[str, float]:
    rows: List[Tuple[str, float, float, float, float]] = []
    vol_cache: Dict[str, float] = {}
    for t, a in assets.items():
        sector = SECTOR_OF.get(t)
        if sector is None:
            continue
        e = SECTOR_ETF.get(sector)
        if e is None or e not in assets:
            continue
        st = _resid_state(a, assets[e], d, cfg, idx[t], idx[e])
        if st is None:
            continue
        beta, resid_t, resid_sd = st
        i = idx[t].get(d)
        if i is None:
            continue
        # volume z-scores
        li = [x for x in a.logvol[max(0, i - cfg.vol_window * 2):i + 1]
              if math.isfinite(x)]
        if len(li) < cfg.vol_window + 2:
            continue
        zi = _zscore_last(li, 3, cfg.vol_window)
        je = idx[e].get(d)
        if je is None:
            continue
        le = [x for x in assets[e].logvol[max(0, je - cfg.vol_window * 2):je + 1]
              if math.isfinite(x)]
        if len(le) < cfg.vol_window + 2:
            continue
        ze = _zscore_last(le, 3, cfg.vol_window)
        flow_origin = zi - ze
        if cfg.use_flow_gate and flow_origin < cfg.flow_thr:
            continue
        if abs(resid_t) < cfg.disp_thr:
            continue
        rows.append((t, beta, resid_t, resid_sd, flow_origin))

    if len(rows) < cfg.min_names:
        return {}
    rows.sort(key=lambda r: abs(r[2]), reverse=True)
    k = max(cfg.min_names, min(cfg.max_names, int(round(cfg.top_frac * len(rows)))))
    chosen = rows[:k]

    sign = -1.0 if cfg.fade else 1.0
    stock_raw: Dict[str, float] = {}
    betas: Dict[str, float] = {}
    for t, beta, resid_t, resid_sd, _ in chosen:
        rv = resid_sd if resid_sd > 1e-6 else 1e-6
        w = (1.0 / rv) if cfg.use_invvol else 1.0
        sgn = sign * (1.0 if resid_t >= 0 else -1.0)
        if cfg.long_only and sgn < 0:
            continue
        stock_raw[t] = sgn * w
        betas[t] = beta
    tot = sum(abs(v) for v in stock_raw.values())
    if tot <= 0:
        return {}
    targets: Dict[str, float] = {}
    etf_raw: Dict[str, float] = {}
    for t, w in stock_raw.items():
        wt = (w / tot) * cfg.stock_gross
        targets[t] = max(-cfg.max_weight, min(cfg.max_weight, wt))
        if cfg.use_hedge:
            e = SECTOR_ETF[SECTOR_OF[t]]
            etf_raw[e] = etf_raw.get(e, 0.0) - betas[t] * targets[t]
    for e, w in etf_raw.items():
        targets[e] = targets.get(e, 0.0) + w
    gross = sum(abs(w) for w in targets.values())
    cap = cfg.max_gross * max(0.0, gross_mult)
    if gross > cap and gross > 0:
        targets = {t: w * cap / gross for t, w in targets.items()}
    return {t: w for t, w in targets.items() if abs(w) > 1e-9}


def _per_side(cfg: ParallaxConfig, overnight: bool) -> float:
    base = (2.0 * HALF_SPREAD_BPS + IMPACT_BPS) / 10_000.0
    extra = cfg.overnight_extra_bps / 10_000.0 if overnight else 0.0
    return base * cfg.cost_mult + extra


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
    peak_at_trough = peak
    for dd, eq in equity:
        if dd > trough_day and eq >= peak_at_trough:
            recovered = dd
            break
    recovery_days = ((recovered - trough_day).days if recovered
                     else (equity[-1][0] - trough_day).days)
    daily = [equity[i][1] / equity[i - 1][1] - 1.0
             for i in range(1, len(equity)) if equity[i - 1][1] > 0]
    worst_day = min(daily) if daily else 0.0
    sd = _std(daily)
    sharpe = (_mean(daily) / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    by_month: Dict[Tuple[int, int], List[float]] = {}
    for i in range(1, len(equity)):
        if equity[i - 1][1] > 0:
            by_month.setdefault((equity[i][0].year, equity[i][0].month),
                                []).append(equity[i][1] / equity[i - 1][1] - 1.0)
    true_m = []
    for rs in by_month.values():
        acc = 1.0
        for r in rs:
            acc *= 1.0 + r
        true_m.append(acc - 1.0)
    worst_month_true = min(true_m) if true_m else 0.0
    yearly: Dict[int, float] = {}
    for y in sorted({d.year for d, _ in equity}):
        pts = [(d, eq) for d, eq in equity if d.year == y]
        if len(pts) >= 2 and pts[0][1] > 0:
            yearly[y] = pts[-1][1] / pts[0][1] - 1.0
    return {"cagr": cagr, "max_drawdown": mdd, "worst_day": worst_day,
            "worst_month_true": worst_month_true, "sharpe": sharpe,
            "calmar": cagr / abs(mdd) if mdd < 0 else 0.0,
            "recovery_days": recovery_days, "n_days": len(equity),
            "yearly": yearly}


def run_parallax(assets: Dict[str, Asset], *, arm: str, start: date, end: date,
                 capital: float = 250_000.0,
                 cfg: ParallaxConfig | None = None) -> Dict[str, object]:
    cfg = cfg or ParallaxConfig()
    if arm not in ("session", "intraday", "overnight"):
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
    overnight_pnl = intraday_pnl = 0.0
    long_pnl = short_pnl = 0.0
    cost_total = 0.0
    n_rebal = 0
    last_px: Dict[str, float] = {}
    eq_peak = float(capital)
    prev_px: Dict[str, float] = {}

    for t in tickers:
        i = idx[t].get(all_dates[0])
        if i is not None and assets[t].close[i] > 0:
            last_px[t] = assets[t].close[i]
            prev_px[t] = assets[t].close[i]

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

    def pnl_split(d: date) -> None:
        nonlocal long_pnl, short_pnl
        for t, sh in shares.items():
            i = idx[t].get(d)
            if i is None or i < 1:
                continue
            c0 = assets[t].close[i - 1]
            c1 = assets[t].close[i]
            p = sh * (c1 - c0)
            if sh > 0:
                long_pnl += p
            else:
                short_pnl += p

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
        shares = {t: sh for t, sh in desired.items() if abs(sh) > 1e-9}

    def target_shares(d: date, price_field: str, mult: float = 1.0) -> Dict[str, float]:
        eq0 = cash + mark(d, use_open=(price_field == "open"))
        out: Dict[str, float] = {}
        for t, wt in target.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = assets[t].open[i] if price_field == "open" else assets[t].close[i]
            if px > 0:
                out[t] = wt * mult * eq0 / px
        return out

    def is_rebalance(d: date) -> bool:
        if d.weekday() != cfg.rebalance_weekday:
            return False
        if cfg.rebalance_every > 1:
            return d.isocalendar()[1] % cfg.rebalance_every == 0
        return True

    for n, d in enumerate(all_dates):
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (assets[t].open[i] - assets[t].close[i - 1])

        # per-night financing/spread on the session arm
        if arm == "session" and cfg.night_carry_bps > 0 and shares:
            gross_held = 0.0
            for t, sh in shares.items():
                i = idx[t].get(d)
                px = assets[t].open[i] if i is not None else last_px.get(t, 0.0)
                gross_held += abs(sh) * px
            carry = gross_held * cfg.night_carry_bps / 10_000.0
            cash -= carry
            cost_total += carry

        if arm == "intraday":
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

        elif arm == "overnight":
            # flatten any prior overnight book at this open
            turnover = 0.0
            for t, sh in list(shares.items()):
                i = idx[t].get(d)
                if i is not None:
                    cash += sh * assets[t].open[i]
                    turnover += abs(sh) * assets[t].open[i]
            cash -= turnover * _per_side(cfg, False)
            shares = {}
            if turnover > 1e-9:
                n_rebal += 1
            if target:
                desired: Dict[str, float] = {}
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
                shares = {t: sh for t, sh in desired.items() if abs(sh) > 1e-9}

        else:  # session
            if pending:
                eq_now = cash + mark(d, use_open=True)
                eq_peak = max(eq_peak, eq_now)
                dd = eq_now / eq_peak - 1.0 if eq_peak > 0 else 0.0
                mult = 0.5 if (cfg.use_breaker and cfg.dd_breaker > 0
                               and dd <= -cfg.dd_breaker) else 1.0
                trade_to(target_shares(d, "open", mult), d, overnight=True)
                pending = False
            pnl_split(d)

        eq = cash + mark(d)
        equity.append((d, eq))
        eq_peak = max(eq_peak, eq)

        if is_rebalance(d) and n + 1 < len(all_dates):
            target = _targets(assets, idx, d, cfg)
            pending = True

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               long_pnl=long_pnl, short_pnl=short_pnl, cost_total=cost_total,
               n_rebal=n_rebal, equity_curve=equity)
    return res


def _corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    if len(xs) < 3:
        return 0.0
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx <= 0 or sy <= 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def beta_to_spy(assets: Dict[str, Asset], result: Dict[str, object],
                start: date, end: date) -> Optional[float]:
    spy = assets.get("SPY")
    if not spy:
        return None
    eq = result["equity_curve"]
    by_date = {d: v for d, v in eq}
    xs: List[float] = []
    ys: List[float] = []
    for i in range(1, len(spy.dates)):
        d = spy.dates[i]
        if not (start <= d <= end):
            continue
        if d in by_date and spy.dates[i - 1] in by_date:
            if spy.close[i - 1] > 0 and by_date[spy.dates[i - 1]] > 0:
                xs.append(spy.close[i] / spy.close[i - 1] - 1.0)
                ys.append(by_date[d] / by_date[spy.dates[i - 1]] - 1.0)
    if len(xs) < 30:
        return None
    mx, my = _mean(xs), _mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    var = sum((x - mx) ** 2 for x in xs)
    return cov / var if var > 0 else None


__all__ = ["ParallaxConfig", "Asset", "build_asset", "run_parallax",
           "beta_to_spy", "SECTOR_OF", "SECTOR_ETF", "_corr"]
