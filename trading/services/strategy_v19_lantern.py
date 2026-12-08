"""V19 LANTERN -- cross-asset defensive-bid lead into the risk complex.

Primary engine family: **information transmission across the safe-haven / risk
boundary**.  The claim under test is not that equities trend; it is that a
*defensive bid* (TLT and GLD both bought) today carries information about the
risk complex's next session that is not present in the equity cross-section.
The signal is built ONLY from the defensive complex's close-to-close returns, so
it is not the equity book's own trailing return.

State machine (deterministic):

* ``bid_t = 0.5 * ret(TLT)_t + 0.5 * ret(GLD)_t``
* ``s_t   = mean(bid_{t-w+1..t})``   (w = ``bid_window``)
* flat -> long when ``s_t >= enter_bid`` ; long -> flat when ``s_t < exit_bid``
  (hysteresis so state changes are events, not every-bar churn).
* when long, the 15-name risk book is inverse-vol weighted (1/vol63),
  normalised to gross <= ``max_gross`` with a per-name cap.
* signals fire at the close of bar *i* and execute at the **open of bar i+1**
  (a full one-session delay).

Session arms (23/5 mandate):

* ``next_open`` : session-spanning long book; pays base spread only.
* ``intraday``  : enter at the open and flatten at the close of the same
  session; pays two base spreads but never carries overnight risk.
* ``night_carry_bps`` charges an explicit per-night spread on held gross, so the
  same book can be re-billed at +10/+15/+25 bps/night.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

HALF_SPREAD_BPS = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0

RISK_TICKERS: Tuple[str, ...] = (
    "SPY", "QQQ", "IWM", "EFA",
    "XLK", "XLY", "XLF", "XLI", "XLB", "XLE", "XLV", "XLP", "XLU", "XLRE", "XLC",
)
DEF_TICKERS: Tuple[str, ...] = ("TLT", "GLD")


@dataclass
class LanternConfig:
    risk_tickers: Tuple[str, ...] = RISK_TICKERS
    def_tickers: Tuple[str, ...] = DEF_TICKERS
    bid_window: int = 3
    enter_bid: float = 0.005
    exit_bid: float = 0.001
    vol_window: int = 63
    max_gross: float = 1.0
    max_per_name: float = 0.25
    rebalance_weekday: int = 4          # Friday close weight refresh
    cost_mult: float = 2.0
    night_carry_bps: float = 0.0
    dd_breaker: float = 0.0             # halve gross once equity DD breaches this
    use_breaker: bool = True
    min_names: int = 8
    invvol: bool = True


@dataclass
class Asset:
    ticker: str
    dates: List[date]
    open: List[float]
    high: List[float]
    low: List[float]
    close: List[float]
    volume: List[float]
    vol_ann: List[float]


def _std(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def build_asset(ticker: str, bars: Sequence[object], cfg: LanternConfig) -> Asset:
    n = len(bars)
    o = [float(b.open) for b in bars]
    h = [float(b.high) for b in bars]
    lo = [float(b.low) for b in bars]
    c = [float(b.close) for b in bars]
    v = [float(b.volume) for b in bars]
    vol_ann = [float("nan")] * n
    vw = int(cfg.vol_window)
    for i in range(vw + 1, n):
        rets = [c[k] / c[k - 1] - 1.0 for k in range(i - vw, i) if c[k - 1] > 0]
        if len(rets) >= vw - 2:
            vol_ann[i] = _std(rets) * math.sqrt(252.0)
    return Asset(ticker, [b.date for b in bars], o, h, lo, c, v, vol_ann)


def _per_side(ticker: str, cfg: LanternConfig, overnight: bool) -> float:
    half = HALF_SPREAD_BPS.get(ticker, DEFAULT_HALF_SPREAD_BPS)
    base = (2.0 * half + IMPACT_BPS) / 10_000.0
    extra = (cfg.night_carry_bps / 10_000.0) if overnight else 0.0
    return base * cfg.cost_mult + extra


def _metrics(equity: List[Tuple[date, float]], capital: float) -> Dict[str, object]:
    if len(equity) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0,
                "worst_month_true": 0.0, "sharpe": 0.0, "calmar": 0.0,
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
    recovery_days = (recovered - trough_day).days if recovered else (
        equity[-1][0] - trough_day).days
    daily = [equity[i][1] / equity[i - 1][1] - 1.0
             for i in range(1, len(equity)) if equity[i - 1][1] > 0]
    worst_day = min(daily) if daily else 0.0
    sd = _std(daily)
    sharpe = (_mean(daily) / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    by_month: Dict[Tuple[int, int], List[float]] = {}
    for i in range(1, len(equity)):
        if equity[i - 1][1] > 0:
            by_month.setdefault(
                (equity[i][0].year, equity[i][0].month), []).append(
                equity[i][1] / equity[i - 1][1] - 1.0)
    true_m = []
    for _, rs in by_month.items():
        acc = 1.0
        for r in rs:
            acc *= 1.0 + r
        true_m.append(acc - 1.0)
    yearly: Dict[int, float] = {}
    for y in sorted({d.year for d, _ in equity}):
        pts = [(d, eq) for d, eq in equity if d.year == y]
        if len(pts) >= 2 and pts[0][1] > 0:
            yearly[y] = pts[-1][1] / pts[0][1] - 1.0
    return {"cagr": cagr, "max_drawdown": mdd, "worst_day": worst_day,
            "worst_month_true": min(true_m) if true_m else 0.0,
            "sharpe": sharpe,
            "calmar": cagr / abs(mdd) if mdd < 0 else 0.0,
            "recovery_days": recovery_days, "n_days": len(equity),
            "yearly": yearly}


def _weights(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
             d: date, cfg: LanternConfig, gross_mult: float) -> Dict[str, float]:
    raw: Dict[str, float] = {}
    for t in cfg.risk_tickers:
        a = assets.get(t)
        if a is None:
            continue
        i = idx[t].get(d)
        if i is None or not math.isfinite(a.vol_ann[i]) or a.vol_ann[i] <= 0:
            continue
        raw[t] = (1.0 / a.vol_ann[i]) if cfg.invvol else 1.0
    if len(raw) < cfg.min_names:
        return {}
    tot = sum(raw.values()) or 1.0
    cap = cfg.max_gross * max(0.0, gross_mult)
    out = {t: min(cfg.max_per_name, (w / tot) * cap) for t, w in raw.items()}
    g = sum(out.values())
    if g > cap and g > 0:
        out = {t: w * cap / g for t, w in out.items()}
    return out


def _bid_series(assets: Dict[str, Asset], idx: Dict[str, Dict[date, int]],
                all_dates: Sequence[date], window: int) -> Dict[date, float]:
    """Rolling mean of the daily defensive bid 0.5*(r_TLT + r_GLD)."""
    daily: Dict[date, float] = {}
    for k in range(1, len(all_dates)):
        d, p = all_dates[k], all_dates[k - 1]
        vals = []
        ok = True
        for t in DEF_TICKERS:
            a = assets.get(t)
            if a is None:
                ok = False
                break
            i, j = idx[t].get(d), idx[t].get(p)
            if i is None or j is None or i <= 0 or j <= 0 or a.close[j] <= 0:
                ok = False
                break
            vals.append(math.log(a.close[i] / a.close[j]))
        if ok and len(vals) == 2:
            daily[d] = 0.5 * (vals[0] + vals[1])
    out: Dict[date, float] = {}
    for k, d in enumerate(all_dates):
        if k < window:
            continue
        hist = [daily.get(all_dates[m]) for m in range(k - window + 1, k + 1)]
        if all(x is not None for x in hist):
            out[d] = _mean(hist)  # type: ignore[arg-type]
    return out


def run_lantern(assets: Dict[str, Asset], *, arm: str = "next_open",
                start: date, end: date, capital: float = 250_000.0,
                cfg: Optional[LanternConfig] = None) -> Dict[str, object]:
    cfg = cfg or LanternConfig()
    if arm not in ("next_open", "intraday"):
        raise ValueError(f"unknown arm {arm}")
    all_dates = sorted({d for a in assets.values() for d in a.dates
                        if start <= d <= end})
    if not all_dates:
        raise ValueError("no bars in window")
    idx = {t: {d: i for i, d in enumerate(a.dates)} for t, a in assets.items()}
    bid = _bid_series(assets, idx, all_dates, cfg.bid_window)

    cash = float(capital)
    shares: Dict[str, float] = {}
    target: Dict[str, float] = {}
    pending: Optional[Dict[str, float]] = None
    state_on = False
    equity: List[Tuple[date, float]] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    n_rebal = 0
    n_entries = 0
    last_px: Dict[str, float] = {}
    eq_peak = float(capital)

    for t in assets:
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
        cost = turnover * _per_side("SPY", cfg, overnight)
        cash -= cost
        cost_total += cost
        if turnover > 1e-9:
            n_rebal += 1
        shares = {t: sh for t, sh in desired.items() if sh > 0}

    def target_shares(d: date, wts: Dict[str, float]) -> Dict[str, float]:
        eq0 = cash + mark(d, use_open=True)
        out = {}
        for t, wt in wts.items():
            i = idx[t].get(d)
            if i is None:
                continue
            px = assets[t].open[i]
            if px > 0:
                out[t] = wt * eq0 / px
        return out

    for n, d in enumerate(all_dates):
        for t, sh in list(shares.items()):
            i = idx[t].get(d)
            if i is not None and i >= 1:
                overnight_pnl += sh * (assets[t].open[i] - assets[t].close[i - 1])

        if cfg.night_carry_bps > 0 and shares:
            held = 0.0
            for t, sh in shares.items():
                i = idx[t].get(d)
                px = assets[t].open[i] if i is not None else last_px.get(t, 0.0)
                held += abs(sh) * px
            carry = held * cfg.night_carry_bps / 10_000.0
            cash -= carry
            cost_total += carry

        if arm == "next_open" and pending is not None:
            eq_now = cash + mark(d, use_open=True)
            eq_peak = max(eq_peak, eq_now)
            dd = eq_now / eq_peak - 1.0 if eq_peak > 0 else 0.0
            mult = 0.5 if (cfg.use_breaker and cfg.dd_breaker > 0
                           and dd <= -cfg.dd_breaker) else 1.0
            if pending:
                scaled = {t: w * mult for t, w in pending.items()}
                trade_to(target_shares(d, scaled), d, overnight=False)
            else:
                trade_to({}, d, overnight=False)
            pending = None

        if arm == "next_open":
            for t, sh in shares.items():
                i = idx[t].get(d)
                if i is not None:
                    intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])

        # ---- signal at the close of d, execute next open (one-session delay) ----
        s = bid.get(d)
        if s is not None and n + 1 < len(all_dates):
            if state_on and s < cfg.exit_bid:
                state_on = False
                pending = {}
            elif (not state_on) and s >= cfg.enter_bid:
                state_on = True
                n_entries += 1
                pending = _weights(assets, idx, d, cfg, 1.0)
            elif state_on and d.weekday() == cfg.rebalance_weekday:
                pending = _weights(assets, idx, d, cfg, 1.0)

        if arm == "intraday":
            # one-session-delay intraday arm: hold only open->close of d when
            # the prior close left us state-on. Flat every night.
            if state_on and s is not None:
                wts = _weights(assets, idx, d, cfg, 1.0)
                if wts:
                    desired = target_shares(d, wts)
                    turnover = 0.0
                    for t, sh in desired.items():
                        i = idx[t].get(d)
                        cash -= sh * assets[t].open[i]
                        turnover += abs(sh) * assets[t].open[i]
                    cash -= turnover * _per_side("SPY", cfg, False)
                    cost_total += turnover * _per_side("SPY", cfg, False)
                    for t, sh in desired.items():
                        i = idx[t].get(d)
                        intraday_pnl += sh * (assets[t].close[i] - assets[t].open[i])
                        cash += sh * assets[t].close[i]
                        turnover2 = abs(sh) * assets[t].close[i]
                        cash -= turnover2 * _per_side("SPY", cfg, False)
                        cost_total += turnover2 * _per_side("SPY", cfg, False)
                    if turnover > 1e-9:
                        n_rebal += 1

        eq = cash + mark(d)
        equity.append((d, eq))
        eq_peak = max(eq_peak, eq)

    res = _metrics(equity, capital)
    res.update(overnight_pnl=overnight_pnl, intraday_pnl=intraday_pnl,
               cost_total=cost_total, n_rebal=n_rebal, n_entries=n_entries,
               equity_curve=equity)
    return res


__all__ = ["LanternConfig", "Asset", "build_asset", "run_lantern"]
