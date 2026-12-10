"""V19 event lane: VOLSHOCK-ABSORB (from-scratch state machine).

Mechanism (the council's named decisive experiment, not a named public model):
a large single-session decline that arrives on a volume explosion is treated
as forced / panicked selling that temporarily dislocates price.  We buy the
*next open* (one-session signal delay), hold for at most ``hold_days``
sessions, and leave early when volume has normalised (the forced flow is
finished) or a 2.25xATR stop is breached (filled at the next open, so a gap
through the stop is modelled rather than hidden).

The whole test is the ablation: the identical down-day rule *without* the
volume gate.  If the volume gate does not add return, the idea is relabelled
short-term reversal and must die.

Survivorship: the only price panel is today's 69 large-cap survivors.  Every
number produced here is survivorship-biased and NON-PROMOTABLE until a
point-in-time membership file exists.

Costs / fills: 10 bps one-way spread on entry and exit, plus 15 bps extra
overnight spread for every close->open night held (session-spanning).  There
is no continuous 23/5 history, so the overnight arm is a structural cost
hypothesis, not a measured overnight edge.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import math
import statistics
from typing import Dict, List, Optional, Sequence, Tuple

from trading.services.historical_simulator import V11Bar, load_yahoo_csv


@dataclass(frozen=True)
class Params:
    vol_mult: float = 3.0          # volume >= 3x trailing 20-session median
    atr_mult: float = 3.0          # down move <= -3x ATR20%
    hold_days: int = 10            # max sessions held
    stop_atr: float = 2.25         # stop distance in ATR20 units
    vol_decay: float = 1.5         # exit when volume < 1.5x median
    max_pos: int = 5
    gross: float = 0.90
    cost_bps: float = 10.0
    overnight_bps: float = 15.0
    start_equity: float = 100_000.0
    warmup: int = 25


@dataclass
class Trade:
    ticker: str
    signal_day: date
    entry_day: date
    exit_day: date
    entry_open: float
    exit_open: float
    held_sessions: int
    vol_surprise: float
    overnight_log: float
    intraday_log: float

    @property
    def gross_return(self) -> float:
        return self.exit_open / self.entry_open - 1.0


def load_panel(data_dir: str | Path) -> Dict[str, List[V11Bar]]:
    panel: Dict[str, List[V11Bar]] = {}
    for path in sorted(Path(data_dir).glob("*.csv")):
        bars = load_yahoo_csv(path)
        if len(bars) > 300:
            panel[path.stem] = bars
    return panel


def features(bars: Sequence[V11Bar]) -> Tuple[List[float], List[float], List[float]]:
    """Return per-bar (ret, atr_pct, vol_surprise).  NaN where unavailable."""
    n = len(bars)
    ret = [float("nan")] * n
    atrp = [float("nan")] * n
    vsur = [float("nan")] * n
    tr = [float("nan")] * n
    for i in range(1, n):
        prev_close = bars[i - 1].close
        if prev_close > 0:
            ret[i] = bars[i].close / prev_close - 1.0
        if i >= 2:
            tr[i] = max(
                bars[i].high - bars[i].low,
                abs(bars[i].high - bars[i - 1].close),
                abs(bars[i].low - bars[i - 1].close),
            )
        if i >= 20:
            window = [x for x in tr[i - 19:i + 1] if not math.isnan(x)]
            if window and bars[i].close > 0:
                atrp[i] = (sum(window) / len(window)) / bars[i].close
            vols = [bars[j].volume for j in range(i - 20, i) if bars[j].volume > 0]
            if vols and bars[i].volume > 0:
                vsur[i] = bars[i].volume / statistics.median(vols)
    return ret, atrp, vsur


def _passes(mode: str, ret_i: float, atrp_i: float, vsur_i: float,
            params: Params) -> bool:
    if math.isnan(ret_i) or math.isnan(atrp_i) or atrp_i <= 0:
        return False
    down = ret_i <= -params.atr_mult * atrp_i
    if mode == "down_only":
        return down
    if mode == "volshock":
        return down and not math.isnan(vsur_i) and vsur_i >= params.vol_mult
    raise ValueError(mode)


def build_trades(panel: Dict[str, List[V11Bar]], params: Params, mode: str,
                 start: date, end: date) -> List[Trade]:
    trades: List[Trade] = []
    for ticker, bars in panel.items():
        ret, atrp, vsur = features(bars)
        n = len(bars)
        i = params.warmup
        while i < n - 1:
            if not (start <= bars[i].date <= end):
                i += 1
                continue
            if not _passes(mode, ret[i], atrp[i], vsur[i], params):
                i += 1
                continue
            e = i + 1
            if e >= n or bars[e].open <= 0:
                i += 1
                continue
            entry_open = bars[e].open
            atr_pct = atrp[i]
            stop_level = entry_open * (1.0 - params.stop_atr * atr_pct)
            exit_i: Optional[int] = None
            for j in range(e, min(e + params.hold_days, n - 1)):
                if j == e:
                    continue
                if bars[j].close <= stop_level:
                    exit_i = j + 1
                    break
                vols = [bars[k].volume for k in range(j - 20, j) if bars[k].volume > 0]
                if vols:
                    med = statistics.median(vols)
                    if med > 0 and bars[j].volume < params.vol_decay * med:
                        exit_i = j + 1
                        break
            if exit_i is None:
                exit_i = min(e + params.hold_days, n - 1)
            if exit_i >= n:
                exit_i = n - 1
            if exit_i <= e:
                i = e
                continue
            overnight_log = 0.0
            intraday_log = 0.0
            for k in range(e, exit_i):
                if bars[k].open > 0:
                    intraday_log += math.log(bars[k].close / bars[k].open)
                if k + 1 < n and bars[k].close > 0:
                    overnight_log += math.log(bars[k + 1].open / bars[k].close)
            trades.append(Trade(
                ticker=ticker,
                signal_day=bars[i].date,
                entry_day=bars[e].date,
                exit_day=bars[exit_i].date,
                entry_open=entry_open,
                exit_open=bars[exit_i].open,
                held_sessions=exit_i - e,
                vol_surprise=vsur[i] if not math.isnan(vsur[i]) else 0.0,
                overnight_log=overnight_log,
                intraday_log=intraday_log,
            ))
            i = e
    trades.sort(key=lambda t: (t.entry_day, -t.vol_surprise, t.ticker))
    return trades


def _calendar(panel: Dict[str, List[V11Bar]], start: date, end: date) -> List[date]:
    days = sorted({b.date for bars in panel.values() for b in bars
                   if start <= b.date <= end})
    return days


def _local_index(panel: Dict[str, List[V11Bar]]) -> Dict[str, Dict[date, int]]:
    return {t: {b.date: k for k, b in enumerate(bars)} for t, bars in panel.items()}


def _max_drawdown(curve: Sequence[float]) -> float:
    peak = curve[0] if curve else 0.0
    worst = 0.0
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            worst = min(worst, v / peak - 1.0)
    return worst


def _cagr(curve: Sequence[float], days: int) -> float:
    if len(curve) < 2 or curve[0] <= 0 or days <= 0:
        return float("nan")
    years = days / 365.25
    return (curve[-1] / curve[0]) ** (1.0 / years) - 1.0


def _worst_window(days: Sequence[date], curve: Sequence[float], kind: str) -> float:
    worst = 0.0
    if kind == "month":
        buckets: Dict[Tuple[int, int], List[float]] = {}
        for d, v in zip(days, curve):
            buckets.setdefault((d.year, d.month), []).append(v)
        for vals in buckets.values():
            worst = min(worst, vals[-1] / vals[0] - 1.0)
    elif kind == "day":
        for a, b in zip(curve, curve[1:]):
            if a > 0:
                worst = min(worst, b / a - 1.0)
    return worst


def portfolio_curve(panel: Dict[str, List[V11Bar]], params: Params, mode: str,
                    start: date, end: date) -> Dict:
    trades = build_trades(panel, params, mode, start, end)
    days = _calendar(panel, start, end)
    if not days:
        return {}
    per_name = params.gross / params.max_pos
    # greedy accept, cap concurrent positions
    accepted: List[Trade] = []
    for tr in trades:
        active = sum(1 for a in accepted if a.entry_day <= tr.entry_day < a.exit_day)
        if active < params.max_pos:
            accepted.append(tr)
    # daily return per accepted trade
    local = _local_index(panel)
    day_index = {d: k for k, d in enumerate(days)}
    daily = [0.0] * len(days)
    entry_cost = params.cost_bps / 1e4
    exit_cost = params.cost_bps / 1e4
    night_cost = params.overnight_bps / 1e4
    for tr in accepted:
        k_entry = day_index.get(tr.entry_day)
        k_exit = day_index.get(tr.exit_day)
        if k_entry is None or k_exit is None or k_exit <= k_entry:
            continue
        # intraday on entry session
        daily[k_entry] += per_name * (panel[tr.ticker][local[tr.ticker][tr.entry_day]].close /
                                       tr.entry_open - 1.0)
        daily[k_entry] -= per_name * entry_cost
        # overnight exit leg on the exit session (open vs prior close)
        # handled below via the generic loop for sessions strictly between
        for k in range(k_entry + 1, k_exit + 1):
            prev = days[k - 1]
            cur = days[k]
            f = panel[tr.ticker][local[tr.ticker][cur]]
            # close-to-close approximation for intermediate, open for exit
            if k == k_exit:
                prev_bar = panel[tr.ticker][local[tr.ticker][prev]]
                daily[k] += per_name * (f.open / prev_bar.close - 1.0)
                daily[k] -= per_name * exit_cost
            else:
                prev_bar = panel[tr.ticker][local[tr.ticker][prev]]
                daily[k] += per_name * (f.close / prev_bar.close - 1.0)
            daily[k] -= per_name * night_cost
    equity = [params.start_equity]
    for r in daily:
        equity.append(equity[-1] * (1.0 + r))
    equity = equity[1:]
    overnight_log = sum(t.overnight_log for t in accepted)
    intraday_log = sum(t.intraday_log for t in accepted)
    return {
        "mode": mode,
        "trades": len(accepted),
        "days": len(days),
        "cagr": _cagr(equity, (days[-1] - days[0]).days),
        "max_drawdown": _max_drawdown(equity),
        "worst_month": _worst_window(days, equity, "month"),
        "worst_day": _worst_window(days, equity, "day"),
        "final_equity": equity[-1],
        "avg_hold_sessions": (sum(t.held_sessions for t in accepted) / len(accepted)) if accepted else 0.0,
        "overnight_pnl_share": overnight_log / (overnight_log + intraday_log) if (overnight_log + intraday_log) != 0 else 0.0,
    }


def event_study(panel: Dict[str, List[V11Bar]], spy: Sequence[V11Bar], params: Params,
                mode: str, start: date, end: date, horizon: int = 10) -> Dict:
    spy_days = [b.date for b in spy]
    spy_at = {b.date: k for k, b in enumerate(spy)}
    rets: List[float] = []
    alphas: List[float] = []
    for ticker, bars in panel.items():
        ret, atrp, vsur = features(bars)
        n = len(bars)
        for i in range(params.warmup, n - 1 - horizon):
            if not (start <= bars[i].date <= end):
                continue
            if not _passes(mode, ret[i], atrp[i], vsur[i], params):
                continue
            e = i + 1
            x = i + 1 + horizon
            if x >= n or bars[e].open <= 0:
                continue
            spy_k = None
            for sd in spy_days:
                if sd >= bars[i].date:
                    spy_k = spy_at[sd]
                    break
            if spy_k is None or spy_k + horizon >= len(spy):
                continue
            r = bars[x].close / bars[e].open - 1.0
            s = spy[spy_k + horizon].close / spy[spy_k].open - 1.0
            rets.append(r)
            alphas.append(r - s)

    def _stat(xs: List[float]) -> Tuple[float, float]:
        if len(xs) < 2:
            return float("nan"), float("nan")
        m = sum(xs) / len(xs)
        sd = statistics.pstdev(xs) if len(xs) > 1 else 0.0
        if sd <= 0:
            return m, float("nan")
        t = m / (sd / math.sqrt(len(xs)))
        return m, t

    mean_r, t_r = _stat(rets)
    mean_a, t_a = _stat(alphas)
    return {
        "mode": mode,
        "n": len(rets),
        "mean_return": mean_r,
        "t_return": t_r,
        "mean_alpha": mean_a,
        "t_alpha": t_a,
        "hit_rate": (sum(1 for r in rets if r > 0) / len(rets)) if rets else float("nan"),
    }
