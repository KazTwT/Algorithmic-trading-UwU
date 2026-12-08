"""V19 REFLUX -- cross-sectional dollar-volume-share migration (flow rotation).

Primary engine family: **fund-flow / rebalancing migration between the defensive
and risk complexes**, observed through the *share of total dollar volume* flowing
into each complex.  The thesis is that mechanical rebalancers, risk-parity and
vol-target funds move volume across asset classes on a schedule that is partly
independent of contemporaneous price; the migration shows up as a change in the
defensive complex's share of dollar volume before it shows up in price.

This is deliberately *not* momentum or risk parity:

* the trigger is the **dollar-volume share z-score**, not any trailing return;
* the trade is a **rotation of the whole complex**, not a selection of the best
  names (no cross-sectional ranking);
* size is vol-targeted on the *basket*, not a name-by-name inverse-vol weighting
  of a risk-on/risk-off book.

The ablation ``use_flow_gate=0`` holds the risk complex unconditionally on the
same universe/dates/costs.  If flow timing does not beat that, the mechanism is
just long beta and the family is killed.

Execution is session aware (23/5 mandate): the runner reports ``next_open``
(session-spanning), ``overnight`` (close -> open), ``intraday`` (open -> close)
and ``close_hold`` arms.  Signals at close i execute at bar i+1 (one-session
delay).  Overnight legs carry an explicit extra spread.

Pure module: no broker / V10.1 / execution imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple


DEF_TICKERS: Tuple[str, ...] = ("TLT", "GLD", "XLP", "XLU", "XLV")
RISK_TICKERS: Tuple[str, ...] = ("XLK", "XLY", "XLF", "XLI", "XLB", "XLE")

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0, "TLT": 1.0, "GLD": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class RefluxConfig:
    def_tickers: Tuple[str, ...] = DEF_TICKERS
    risk_tickers: Tuple[str, ...] = RISK_TICKERS
    share_window: int = 60
    z_enter: float = 1.0
    vol_window: int = 20
    vol_target: float = 0.15
    max_gross: float = 1.0
    max_per_name: float = 0.40
    stop_dd: float = 0.15
    use_flow_gate: bool = True
    use_stop: bool = True
    use_weekly: bool = True
    use_vol_target: bool = True
    overnight_extra_bps: float = 15.0


def _mean(v: Sequence[float]) -> float:
    return sum(v) / len(v) if v else 0.0


def _pstd(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    mu = _mean(v)
    return math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1))


@dataclass
class Panel:
    dates: List[date]
    open: Dict[str, List[float]]
    close: Dict[str, List[float]]
    volume: Dict[str, List[float]]
    tickers: Tuple[str, ...] = field(default_factory=tuple)


def build_panel(bars_by_ticker: Dict[str, Sequence[object]],
                tickers: Tuple[str, ...]) -> Panel:
    present = [t for t in tickers if t in bars_by_ticker]
    if len(present) != len(tickers):
        missing = [t for t in tickers if t not in bars_by_ticker]
        raise SystemExit(f"DATA BLOCKER: missing tickers {missing}")
    common = sorted(set.intersection(*[set(b.date for b in bars_by_ticker[t]) for t in tickers]))
    idx = {t: {b.date: b for b in bars_by_ticker[t]} for t in tickers}
    o = {t: [float(idx[t][d].open) for d in common] for t in tickers}
    c = {t: [float(idx[t][d].close) for d in common] for t in tickers}
    v = {t: [float(idx[t][d].volume) for d in common] for t in tickers}
    return Panel(common, o, c, v, tuple(tickers))


def _ret(c: List[float], i: int) -> float:
    return c[i] / c[i - 1] - 1.0 if i >= 1 and c[i - 1] else 0.0


def _targets(panel: Panel, cfg: RefluxConfig) -> List[Dict[str, float]]:
    n = len(panel.dates)
    tickers = panel.tickers
    defs = [t for t in cfg.def_tickers if t in tickers]
    risks = [t for t in cfg.risk_tickers if t in tickers]
    allt = defs + risks

    share: List[float] = [0.0] * n
    for i in range(n):
        dv_def = sum(panel.close[t][i] * panel.volume[t][i] for t in defs)
        dv_all = sum(panel.close[t][i] * panel.volume[t][i] for t in allt)
        share[i] = dv_def / dv_all if dv_all > 0 else 0.0

    z: List[float] = [0.0] * n
    w = cfg.share_window
    for i in range(n):
        if i >= w:
            prior = share[i - w:i]
            sd = _pstd(prior)
            z[i] = (share[i] - _mean(prior)) / sd if sd > 0 else 0.0

    targets: List[Dict[str, float]] = []
    regime = "RISK"
    stopped = False
    last_target: Dict[str, float] = {t: 0.0 for t in tickers}

    for i in range(n):
        is_rebal = (panel.dates[i].weekday() == 4) if cfg.use_weekly else True
        if i < w + 1:
            targets.append(dict(last_target))
            continue
        if not is_rebal:
            targets.append(dict(last_target))
            continue

        if cfg.use_flow_gate:
            if z[i] >= cfg.z_enter:
                regime = "DEF"
                stopped = False
            elif z[i] <= -cfg.z_enter:
                regime = "RISK"
                stopped = False
        else:
            regime = "RISK"

        if cfg.use_stop and stopped:
            target = {t: 0.0 for t in tickers}
            targets.append(target)
            last_target = target
            continue

        basket = defs if regime == "DEF" else risks
        if not basket:
            target = {t: 0.0 for t in tickers}
        else:
            if cfg.use_vol_target:
                br = []
                for k in range(max(1, i - cfg.vol_window), i):
                    br.append(sum(_ret(panel.close[t], k) for t in basket) / len(basket))
                ann_vol = _pstd(br) * math.sqrt(252.0) if len(br) > 1 else 0.20
                gross = min(cfg.max_gross, cfg.vol_target / ann_vol) if ann_vol > 0 else cfg.max_gross
            else:
                gross = cfg.max_gross
            per = min(cfg.max_per_name, gross / len(basket))
            target = {t: (per if t in basket else 0.0) for t in tickers}
        targets.append(target)
        last_target = target

    return targets


def _side_frac(t: str, overnight: bool, cfg: RefluxConfig) -> float:
    hs = HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS)
    base = (2.0 * hs + IMPACT_BPS) / 10_000.0
    return base + (cfg.overnight_extra_bps / 10_000.0 if overnight else 0.0)


def run_reflux(panel: Panel, arm: str, cfg: RefluxConfig, capital: float,
               start: Optional[date] = None, end: Optional[date] = None) -> Dict[str, object]:
    n = len(panel.dates)
    targets = _targets(panel, cfg)

    start_i = 0
    if start is not None:
        while start_i < n and panel.dates[start_i] < start:
            start_i += 1
    end_i = n - 1
    if end is not None:
        while end_i > 0 and panel.dates[end_i] > end:
            end_i -= 1

    flat = {t: 0.0 for t in panel.tickers}
    equity = capital
    peak = capital
    maxdd = 0.0
    curve: List[Tuple[date, float]] = []
    daily: List[float] = []
    w_prev: Dict[str, float] = dict(flat)
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    rebalances = 0
    prev_equity = capital
    cooldown = 0

    for i in range(max(start_i, 1), end_i + 1):
        d = panel.dates[i]
        tgt = dict(targets[i - 1])
        if cfg.use_stop and cooldown > 0:
            tgt = dict(flat)
            cooldown -= 1

        ovn = sum(w_prev[t] * (panel.open[t][i] / panel.close[t][i - 1] - 1.0)
                  for t in panel.tickers if w_prev[t] != 0.0 and panel.close[t][i - 1] > 0)
        intr = sum(tgt[t] * (panel.close[t][i] / panel.open[t][i] - 1.0)
                   for t in panel.tickers if tgt[t] != 0.0 and panel.open[t][i] > 0)

        if arm == "overnight":
            intr = 0.0
            cost_frac = sum(w_prev[t] for t in panel.tickers) * 2.0 * _side_frac("TLT", True, cfg)
            w_new = dict(tgt)
        elif arm == "intraday":
            ovn = 0.0
            gross = sum(tgt[t] for t in panel.tickers)
            cost_frac = gross * 2.0 * _side_frac("TLT", False, cfg)
            w_new = dict(flat)
        else:
            cost_frac = 0.0
            for t in panel.tickers:
                dw = abs(tgt[t] - w_prev[t])
                if dw > 0:
                    cost_frac += dw * _side_frac(t, True, cfg)
            w_new = dict(tgt)

        turnover = sum(abs(tgt[t] - w_prev[t]) for t in panel.tickers)
        if turnover > 1e-9:
            rebalances += 1

        eq_factor = (1.0 + ovn) * (1.0 + intr) * (1.0 - cost_frac)
        equity = equity * eq_factor
        overnight_pnl += prev_equity * ovn
        intraday_pnl += prev_equity * (1.0 + ovn) * intr
        cost_total += prev_equity * cost_frac
        prev_equity = equity
        w_prev = w_new

        peak = max(peak, equity)
        dd = equity / peak - 1.0
        maxdd = min(maxdd, dd)
        if cfg.use_stop and dd <= -cfg.stop_dd and cooldown == 0:
            cooldown = 10
        curve.append((d, equity))
        if len(curve) > 1:
            daily.append(equity / curve[-2][1] - 1.0)

    return _metrics(curve, daily, capital, maxdd, overnight_pnl, intraday_pnl,
                    cost_total, rebalances)


def _metrics(curve, daily, capital, maxdd, ovn, intr, cost_total, rebalances):
    if not curve:
        return {"cagr": 0.0, "max_drawdown": 0.0, "worst_day": 0.0, "worst_month": 0.0,
                "sharpe": 0.0, "calmar": 0.0, "recovery_months": 0.0, "trades": 0,
                "overnight_pnl": 0.0, "intraday_pnl": 0.0, "cost_total": 0.0,
                "equity_curve": []}
    years = max((curve[-1][0] - curve[0][0]).days / 365.25, 1e-9)
    cagr = (curve[-1][1] / capital) ** (1.0 / years) - 1.0
    mu = _mean(daily)
    sd = _pstd(daily)
    sharpe = (mu / sd) * math.sqrt(252.0) if sd > 0 else 0.0
    worst_day = min(daily) if daily else 0.0

    month_end: Dict[Tuple[int, int], float] = {}
    for d, eq in curve:
        month_end[(d.year, d.month)] = eq
    keys = sorted(month_end)
    worst_month = 0.0
    prev = capital
    for k in keys:
        m = month_end[k] / prev - 1.0
        worst_month = min(worst_month, m)
        prev = month_end[k]

    peak = capital
    trough_date = curve[0][0]
    peak_date = curve[0][0]
    recovery_months = 0.0
    for d, eq in curve:
        if eq > peak:
            peak = eq
            peak_date = d
        if eq == peak:
            if peak_date > trough_date:
                pass
    # deepest dd recovery: find max drawdown peak/trough then recovery date
    peak = capital
    peak_idx = 0
    dd_info = (0.0, 0, 0)
    vals = [e for _, e in curve]
    for i, e in enumerate(vals):
        if e > peak:
            peak = e
            peak_idx = i
        dd = e / peak - 1.0
        if dd < dd_info[0]:
            dd_info = (dd, peak_idx, i)
    _, pk, tr = dd_info
    for j in range(tr, len(vals)):
        if vals[j] >= vals[pk]:
            recovery_months = (curve[j][0] - curve[tr][0]).days / 30.44
            break
    else:
        recovery_months = (curve[-1][0] - curve[tr][0]).days / 30.44

    return {
        "cagr": cagr,
        "max_drawdown": maxdd,
        "worst_day": worst_day,
        "worst_month": worst_month,
        "sharpe": sharpe,
        "calmar": (cagr / abs(maxdd)) if maxdd < 0 else 0.0,
        "recovery_months": recovery_months,
        "trades": rebalances,
        "overnight_pnl": ovn,
        "intraday_pnl": intr,
        "cost_total": cost_total,
        "equity_curve": [(str(d), e) for d, e in curve],
    }
