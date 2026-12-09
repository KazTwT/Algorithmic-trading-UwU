"""V19 event lane: Gap-Absorption Drift (GAT).

Novel interaction
-----------------
A stock's daily move is decomposed into two *sessions*:

* overnight gap  = open_t / close_{t-1} - 1
* intraday flow  = close_t / open_t - 1

An "absorbed-selloff" event is a large negative overnight gap that the
continuous session *rejects*: the stock closes up on the session (intraday
flow positive), near the top of its range, on abnormal volume.  The economic
claim is that the overnight sellers (global / retail / ETF flow) are trapped
while the continuous-session buyer absorbs supply; the unwinding of that
trapped overnight inventory produces a multi-session post-event drift.

The engine only trades the *disagreement* state (gap sign opposite the
intraday session sign).  A gap that is confirmed by the session is information
and is deliberately ignored, so this is not price momentum.  The entry is with
the absorbing session flow, not against the latest cumulative return, so this
is not plain short-term reversal either.  The distinguishing signal is the
overnight-vs-intraday path split, a behaviour earlier V19 candidates did not
use.

This module is deterministic and free-data only.  It is research: the 69-name
snapshot is survivorship-biased and non-promotable until a point-in-time
membership file exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import math
from pathlib import Path
import statistics
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from trading.services.historical_simulator import V11Bar, load_yahoo_csv


@dataclass(frozen=True)
class Params:
    """Frozen rules.  No parameter is chosen on the holdout."""

    gap_min: float = 0.015          # overnight gap down of at least 1.5%
    intra_min: float = 0.005        # intraday session up at least 0.5%
    vol_min: float = 1.5            # volume >= 1.5x trailing 20-session median
    clv_min: float = 0.25           # close in the top 37.5% of the day's range
    max_pos: int = 8                # concurrent names
    hold_days: int = 10             # time stop in sessions
    atr_n: int = 14
    stop_atr: float = 2.5           # hard stop below entry
    trail_atr: float = 4.0          # chandelier give-back from peak close
    cost_bps: float = 10.0          # one-way base spread
    overnight_bps: float = 15.0     # extra spread charged on the overnight leg
    warmup: int = 60
    start_equity: float = 100_000.0


@dataclass
class Feature:
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: float
    gap: float
    intraday: float
    clv: float
    vol_surprise: float
    atr: float
    prev_close: float


@dataclass
class Trade:
    ticker: str
    entry_day: date
    exit_day: date
    entry_price: float
    exit_price: float
    shares: float
    pnl: float
    held_days: int
    overnight_log: float
    intraday_log: float


@dataclass
class Position:
    ticker: str
    entry_index: int          # global date index of the fill
    entry_local: int          # ticker-local bar index of the fill
    entry_price: float
    shares: float
    atr: float
    peak_close: float


def load_panel(data_dir: str | Path) -> Dict[str, List[V11Bar]]:
    """Load every daily CSV in *data_dir*, dropping too-short series."""
    panel: Dict[str, List[V11Bar]] = {}
    for path in sorted(Path(data_dir).glob("*.csv")):
        ticker = path.stem.upper()
        if not (len(ticker) <= 5 or ticker.startswith("^")):
            # skip helper files such as sectors.json
            continue
        bars = load_yahoo_csv(path)
        if len(bars) > 120:
            panel[ticker] = bars
    return panel


def _features_for(bars: Sequence[V11Bar], params: Params) -> Dict[int, Feature]:
    """Compute one Feature per bar index (index -> Feature)."""
    out: Dict[int, Feature] = {}
    n = len(bars)
    closes = [b.close for b in bars]
    for i in range(1, n):
        bar = bars[i]
        prev_close = closes[i - 1]
        if prev_close <= 0 or bar.open <= 0:
            continue
        gap = bar.open / prev_close - 1.0
        intraday = bar.close / bar.open - 1.0
        rng = bar.high - bar.low
        clv = 0.0 if rng <= 0 else ((bar.close - bar.low) - (bar.high - bar.close)) / rng
        lo = max(0, i - 20)
        hist = [bars[k].volume for k in range(lo, i) if bars[k].volume > 0]
        med = statistics.median(hist) if hist else 0.0
        vol_surprise = (bar.volume / med) if med > 0 else 0.0
        trs = []
        for k in range(max(1, i - params.atr_n + 1), i + 1):
            h = bars[k].high
            l = bars[k].low
            pc = closes[k - 1]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr = sum(trs) / len(trs) if trs else 0.0
        out[i] = Feature(
            day=bar.date,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            gap=gap,
            intraday=intraday,
            clv=clv,
            vol_surprise=vol_surprise,
            atr=atr,
            prev_close=prev_close,
        )
    return out


def build_features(panel: Dict[str, List[V11Bar]], params: Params) -> Dict[str, Dict[int, Feature]]:
    return {ticker: _features_for(bars, params) for ticker, bars in panel.items()}


def _passes(f: Feature, params: Params, mode: str) -> bool:
    """Event classifier.  mode selects the ablation."""
    volume_ok = f.vol_surprise >= params.vol_min
    gap_ok = f.gap <= -params.gap_min
    absorption_ok = (
        f.intraday >= params.intra_min
        and f.clv >= params.clv_min
        and f.close > f.open
    )
    if mode == "full":
        return volume_ok and gap_ok and absorption_ok
    if mode == "gap_only":
        return volume_ok and gap_ok
    if mode == "absorption_only":
        return volume_ok and absorption_ok
    # placebo controls: same volume/absorption/close-location, gap sign varied.
    if mode == "placebo_flat":
        return volume_ok and absorption_ok and -0.0025 <= f.gap <= 0.0025
    if mode == "placebo_gap_up":
        return volume_ok and absorption_ok and f.gap >= params.gap_min
    raise ValueError(f"unknown filter mode {mode!r}")


def _score(f: Feature) -> float:
    # ranked by the strength of the absorbed flow, not by prior return
    return f.intraday * f.vol_surprise * max(f.clv, 0.0)


def _global_calendar(panel: Dict[str, List[V11Bar]]) -> List[date]:
    return sorted({b.date for bars in panel.values() for b in bars})


def _local_index(panel: Dict[str, List[V11Bar]]) -> Dict[str, Dict[date, int]]:
    return {t: {b.date: i for i, b in enumerate(bars)} for t, bars in panel.items()}


def _max_drawdown(curve: Sequence[float]) -> float:
    peak = curve[0]
    worst = 0.0
    for value in curve:
        peak = max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1.0)
    return worst


def _cagr(curve: Sequence[float], days: int) -> float:
    if len(curve) < 2 or curve[0] <= 0 or days <= 0:
        return 0.0
    years = days / 365.25
    return (curve[-1] / curve[0]) ** (1.0 / years) - 1.0


def _monthly_returns(days: Sequence[date], curve: Sequence[float]) -> List[float]:
    out: List[float] = []
    anchor = None
    month_last = curve[0]
    prev_month_last = None
    for d, v in zip(days, curve):
        key = (d.year, d.month)
        if anchor is None:
            anchor = key
        elif key != anchor:
            if prev_month_last and prev_month_last > 0 and month_last is not None:
                out.append(month_last / prev_month_last - 1.0)
            prev_month_last = month_last
            anchor = key
        month_last = v
    if prev_month_last and prev_month_last > 0 and month_last is not None:
        out.append(month_last / prev_month_last - 1.0)
    return out


def simulate_spanning(
    panel: Dict[str, List[V11Bar]],
    features: Dict[str, Dict[int, Feature]],
    params: Params,
    mode: str = "full",
) -> Dict:
    """Session-spanning engine: signal at close t, fill at open t+1."""
    dates = _global_calendar(panel)
    local = _local_index(panel)
    cash = params.start_equity
    positions: Dict[str, Position] = {}
    pending_sell: List[str] = []
    pending_buy: List[Tuple[str, float]] = []  # ticker, score
    curve: List[float] = []
    curve_days: List[date] = []
    trades: List[Trade] = []
    invested_fraction: List[float] = []

    def bar_at(ticker: str, gd: date) -> Optional[V11Bar]:
        li = local[ticker].get(gd)
        return None if li is None else panel[ticker][li]

    for gi, gd in enumerate(dates):
        # ---- execute at the open ----
        for ticker in pending_sell:
            pos = positions.get(ticker)
            bar = bar_at(ticker, gd)
            if pos is None or bar is None or bar.open <= 0:
                continue
            px = bar.open * (1.0 - params.cost_bps / 1e4)
            exit_local = local[ticker][gd]
            # Per-night overnight spread: charge every close->open leg actually
            # held, on that night's notional, not once per round trip.
            overnight_cost = pos.shares * sum(
                panel[ticker][k].close for k in range(pos.entry_local, exit_local)
            ) * (params.overnight_bps / 1e4)
            cash += pos.shares * px - overnight_cost
            pnl = pos.shares * (px - pos.entry_price) - overnight_cost
            overnight_log = 0.0
            intraday_log = 0.0
            for k in range(pos.entry_local, exit_local):
                if k < len(panel[ticker]) - 1:
                    overnight_log += math.log(panel[ticker][k + 1].open / panel[ticker][k].close)
                intraday_log += math.log(panel[ticker][k].close / panel[ticker][k].open)
            trades.append(Trade(
                ticker=ticker,
                entry_day=dates[pos.entry_index],
                exit_day=gd,
                entry_price=pos.entry_price,
                exit_price=px,
                shares=pos.shares,
                pnl=pnl,
                held_days=gi - pos.entry_index,
                overnight_log=overnight_log,
                intraday_log=intraday_log,
            ))
            positions.pop(ticker, None)
        pending_sell = []

        # ---- mark at open to size new buys ----
        equity_open = cash + sum(
            p.shares * (bar_at(t, gd).open if bar_at(t, gd) else p.entry_price)
            for t, p in positions.items()
        )
        slots = params.max_pos - len(positions)
        if pending_buy and slots > 0:
            picks = sorted(pending_buy, key=lambda x: x[1], reverse=True)[:slots]
            per_name = equity_open / params.max_pos
            for ticker, _score_value in picks:
                bar = bar_at(ticker, gd)
                if bar is None or bar.open <= 0:
                    continue
                notional = min(per_name, max(cash, 0.0))
                if notional <= 1.0:
                    break
                entry_px = bar.open * (1.0 + params.cost_bps / 1e4)
                shares = notional / entry_px
                if shares <= 0:
                    continue
                cash -= shares * entry_px
                feat = features[ticker].get(local[ticker][gd])
                atr = feat.atr if feat and feat.atr > 0 else bar.close * 0.03
                positions[ticker] = Position(
                    ticker=ticker,
                    entry_index=gi,
                    entry_local=local[ticker][gd],
                    entry_price=entry_px,
                    shares=shares,
                    atr=atr,
                    peak_close=bar.close,
                )
        pending_buy = []

        # ---- mark at close ----
        equity_close = cash
        for t, p in positions.items():
            bar = bar_at(t, gd)
            if bar is not None:
                equity_close += p.shares * bar.close
                p.peak_close = max(p.peak_close, bar.close)
        curve.append(equity_close)
        curve_days.append(gd)
        invested = 0.0
        for t, p in positions.items():
            bar = bar_at(t, gd)
            if bar is not None:
                invested += p.shares * bar.close
        invested_fraction.append(invested / equity_close if equity_close > 0 else 0.0)

        # ---- decide at the close, fill next open ----
        if gi >= params.warmup and gi + 1 < len(dates):
            for t, p in list(positions.items()):
                bar = bar_at(t, gd)
                if bar is None:
                    pending_sell.append(t)
                    continue
                held = gi - p.entry_index
                stop = p.entry_price - params.stop_atr * p.atr
                trail = p.peak_close - params.trail_atr * p.atr
                if held >= params.hold_days or bar.close <= stop or bar.close <= trail:
                    pending_sell.append(t)
            held_or_exiting = set(positions) | set(pending_sell)
            candidates: List[Tuple[str, float]] = []
            for ticker, feat_map in features.items():
                li = local[ticker].get(gd)
                if li is None or ticker in held_or_exiting:
                    continue
                feat = feat_map.get(li)
                if feat is None or not _passes(feat, params, mode):
                    continue
                candidates.append((ticker, _score(feat)))
            pending_buy = sorted(candidates, key=lambda x: x[1], reverse=True)[: params.max_pos]

    # force-close at the final close to realise the curve cleanly
    final_day = dates[-1]
    for t, p in list(positions.items()):
        bar = bar_at(t, final_day)
        if bar is None:
            continue
        px = bar.close * (1.0 - params.cost_bps / 1e4)
        exit_local = local[t].get(final_day, len(panel[t]) - 1)
        overnight_cost = p.shares * sum(
            panel[t][k].close for k in range(p.entry_local, exit_local)
        ) * (params.overnight_bps / 1e4)
        cash += p.shares * px - overnight_cost
        trades.append(Trade(
            ticker=t,
            entry_day=dates[p.entry_index],
            exit_day=final_day,
            entry_price=p.entry_price,
            exit_price=px,
            shares=p.shares,
            pnl=p.shares * (px - p.entry_price) - overnight_cost,
            held_days=len(dates) - 1 - p.entry_index,
            overnight_log=0.0,
            intraday_log=0.0,
        ))
    positions.clear()

    return _summarize(curve, curve_days, trades, invested_fraction, params, mode, "spanning")


def simulate_single_session(
    panel: Dict[str, List[V11Bar]],
    features: Dict[str, Dict[int, Feature]],
    params: Params,
    mode: str,
    leg: str,
) -> Dict:
    """One-session arm.

    leg="overnight": enter at the signal close (MOC), exit next open.
    leg="intraday": enter next open, exit same-day close (flatten-at-close).

    The overnight arm assumes a market-on-close fill on the signal bar, so it is
    a structural 23/5 hypothesis, not delayed-fill promotion evidence.
    """
    dates = _global_calendar(panel)
    local = _local_index(panel)
    equity = params.start_equity
    curve: List[float] = []
    curve_days: List[date] = []
    trade_returns: List[float] = []

    for gi, gd in enumerate(dates):
        if gi < params.warmup or gi + 1 >= len(dates):
            continue
        next_day = dates[gi + 1]
        candidates: List[Tuple[str, float]] = []
        for ticker, feat_map in features.items():
            li = local[ticker].get(gd)
            if li is None:
                continue
            feat = feat_map.get(li)
            if feat is None or not _passes(feat, params, mode):
                continue
            candidates.append((ticker, _score(feat)))
        picks = sorted(candidates, key=lambda x: x[1], reverse=True)[: params.max_pos]
        if not picks:
            curve.append(equity)
            curve_days.append(gd)
            continue
        weight = 1.0 / params.max_pos
        day_pnl = 0.0
        for ticker, _s in picks:
            li_next = local[ticker].get(next_day)
            if li_next is None:
                continue
            b_now = panel[ticker][local[ticker][gd]]
            b_next = panel[ticker][li_next]
            if leg == "overnight":
                gross = b_next.open / b_now.close - 1.0
                cost = (2.0 * params.cost_bps + params.overnight_bps) / 1e4
            elif leg == "intraday":
                gross = b_next.close / b_next.open - 1.0
                cost = (2.0 * params.cost_bps) / 1e4
            else:
                raise ValueError(leg)
            net = gross - cost
            day_pnl += weight * net
            trade_returns.append(net)
        equity *= (1.0 + day_pnl)
        curve.append(equity)
        curve_days.append(next_day)

    summary = _summarize(curve, curve_days, [], [], params, mode, leg)
    if trade_returns:
        summary["hit_rate"] = sum(1 for r in trade_returns if r > 0) / len(trade_returns)
        summary["avg_trade_net"] = sum(trade_returns) / len(trade_returns)
    return summary


def _summarize(
    curve: Sequence[float],
    days: Sequence[date],
    trades: Sequence[Trade],
    invested_fraction: Sequence[float],
    params: Params,
    mode: str,
    arm: str,
) -> Dict:
    if len(curve) < 2:
        return {"arm": arm, "mode": mode, "cagr": 0.0, "max_drawdown": 0.0}
    span_days = (days[-1] - days[0]).days
    daily = [curve[i] / curve[i - 1] - 1.0 for i in range(1, len(curve)) if curve[i - 1] > 0]
    monthly = _monthly_returns(days, curve)
    vol = (statistics.pstdev(daily) * math.sqrt(252)) if len(daily) > 1 else 0.0
    sharpe = 0.0
    if vol > 0 and len(daily) > 1:
        sharpe = (statistics.fmean(daily) * 252) / vol
    overnight_log = sum(t.overnight_log for t in trades)
    intraday_log = sum(t.intraday_log for t in trades)
    total_abs = abs(overnight_log) + abs(intraday_log)
    result = {
        "arm": arm,
        "mode": mode,
        "start": days[0].isoformat(),
        "end": days[-1].isoformat(),
        "cagr": _cagr(curve, span_days),
        "max_drawdown": _max_drawdown(curve),
        "worst_month": min(monthly) if monthly else 0.0,
        "worst_day": min(daily) if daily else 0.0,
        "sharpe": sharpe,
        "ann_vol": vol,
        "final_equity": curve[-1],
        "avg_invested": (statistics.fmean(invested_fraction) if invested_fraction else 0.0),
        "trades": len(trades),
        "avg_hold_days": (statistics.fmean([t.held_days for t in trades]) if trades else 0.0),
        "overnight_pnl_share": (abs(overnight_log) / total_abs) if total_abs > 0 else 0.0,
        "intraday_pnl_share": (abs(intraday_log) / total_abs) if total_abs > 0 else 0.0,
        "params": {
            "gap_min": params.gap_min,
            "intra_min": params.intra_min,
            "vol_min": params.vol_min,
            "clv_min": params.clv_min,
            "max_pos": params.max_pos,
            "hold_days": params.hold_days,
            "stop_atr": params.stop_atr,
            "trail_atr": params.trail_atr,
            "cost_bps_one_way": params.cost_bps,
            "overnight_bps": params.overnight_bps,
        },
    }
    if trades:
        wins = sum(1 for t in trades if t.pnl > 0)
        result["hit_rate"] = wins / len(trades)
    return result


def event_study(
    panel: Dict[str, List[V11Bar]],
    features: Dict[str, Dict[int, Feature]],
    params: Params,
    mode: str,
    spy_bars: Sequence[V11Bar],
    horizon: int = 10,
) -> Dict:
    """Forward event return regressed on the matching SPY window.

    Entry at the open after the signal; exit at the close *horizon* sessions
    later.  SPY uses its own open on the entry date and close on the exit date,
    so ``alpha`` is the beta-adjusted event drift the strategy would earn.
    """
    if not spy_bars:
        return {"n": 0}
    spy_idx = {b.date: i for i, b in enumerate(spy_bars)}
    pairs: List[Tuple[float, float]] = []
    for ticker, feat_map in features.items():
        bars = panel[ticker]
        for li, feat in feat_map.items():
            if not _passes(feat, params, mode):
                continue
            xi = li + 1 + horizon
            if li + 1 >= len(bars) or xi >= len(bars):
                continue
            entry, exit_bar = bars[li + 1], bars[xi]
            if entry.open <= 0:
                continue
            si = spy_idx.get(entry.date)
            if si is None or si + horizon >= len(spy_bars):
                continue
            spy_entry, spy_exit = spy_bars[si], spy_bars[si + horizon]
            if spy_entry.open <= 0:
                continue
            pairs.append(
                (exit_bar.close / entry.open - 1.0, spy_exit.close / spy_entry.open - 1.0)
            )
    n = len(pairs)
    if n < 20:
        return {"n": n}
    xs = [p[1] for p in pairs]
    ys = [p[0] for p in pairs]
    mx, my = sum(xs) / n, sum(ys) / n
    varx = sum((x - mx) ** 2 for x in xs)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = cov / varx if varx > 0 else 0.0
    alpha = my - beta * mx
    resid = [y - (alpha + beta * x) for x, y in zip(xs, ys)]
    dof = n - 2
    if dof > 0 and varx > 0:
        se_alpha = math.sqrt(sum(e * e for e in resid) / dof * (1.0 / n + mx * mx / varx))
    else:
        se_alpha = float("inf")
    t_alpha = alpha / se_alpha if se_alpha > 0 and se_alpha != float("inf") else 0.0
    return {
        "n": n,
        "mean_event": my,
        "mean_spy": mx,
        "alpha": alpha,
        "beta": beta,
        "t_alpha": t_alpha,
    }


def equal_weight_control(
    panel: Dict[str, List[V11Bar]], start: Optional[date] = None, end: Optional[date] = None
) -> Dict:
    """Survivorship-biased equal-weight buy-and-hold of the same 69 names."""
    dates = _global_calendar(panel)
    local = _local_index(panel)
    if start:
        dates = [d for d in dates if d >= start]
    if end:
        dates = [d for d in dates if d <= end]
    if len(dates) < 2:
        return {"cagr": 0.0, "max_drawdown": 0.0}
    curve = [1.0]
    curve_days = [dates[0]]
    prev = dates[0]
    for gd in dates[1:]:
        rets = []
        for ticker, bars in panel.items():
            li = local[ticker].get(gd)
            lp = local[ticker].get(prev)
            if li is None or lp is None:
                continue
            if bars[lp].close > 0:
                rets.append(bars[li].close / bars[lp].close - 1.0)
        r = statistics.fmean(rets) if rets else 0.0
        curve.append(curve[-1] * (1.0 + r))
        curve_days.append(gd)
        prev = gd
    span = (curve_days[-1] - curve_days[0]).days
    daily = [curve[i] / curve[i - 1] - 1.0 for i in range(1, len(curve))]
    return {
        "arm": "buy_and_hold",
        "universe_size": len(panel),
        "start": curve_days[0].isoformat(),
        "end": curve_days[-1].isoformat(),
        "cagr": _cagr(curve, span),
        "max_drawdown": _max_drawdown(curve),
        "worst_month": min(_monthly_returns(curve_days, curve) or [0.0]),
        "worst_day": min(daily or [0.0]),
        "final_equity": curve[-1],
    }


def slice_panel(
    panel: Dict[str, List[V11Bar]], start: Optional[date], end: Optional[date]
) -> Dict[str, List[V11Bar]]:
    out: Dict[str, List[V11Bar]] = {}
    for ticker, bars in panel.items():
        chosen = [b for b in bars if (start is None or b.date >= start) and (end is None or b.date <= end)]
        if len(chosen) > 120:
            out[ticker] = chosen
    return out
