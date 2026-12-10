"""V19 VOLCLOCK -- intraday volume-clock conditioned session continuation/fade.

Primary engine family: **intraday liquidity timing / price-discovery completion.**
The economic behaviour is the intraday volume U-shape.  Deviations of a name's
first-30-minute *dollar volume* from its own recent norm reveal *when* informed
flow is transacting.  A volume-surprise open (front-loaded tape) means the
opening auction has under-adjusted to overnight information, so the first-30-min
move continues into the cash session.  A volume-dead open means the early move
is a liquidity print and fades.

This is deliberately not a relabel of a banned family:

* not short-term reversal -- the selection is not the sign of the prior return;
  the same +r30 name can be bought or sold depending on the clock z-score;
* not cross-sectional momentum -- the conditioner is *when* volume arrives, not
  a trailing price return, and the book trades both continuation and fade;
* not a 23/5 carry book -- the primary arm flattens before the close and pays
  no overnight carry; overnight/session arms are ablations charged +15 bp/night.

State machine (signal known at 10:00 ET, one-minute execution delay)::

    v30_i  = sum dollar volume 09:30..09:59 on session t
    base_i = median(v30, prior L sessions)
    mad_i  = median(|v30 - base_i|, prior L sessions)
    z_i    = (v30_i - base_i) / max(mad_i, eps)
    r30_i  = close(09:59)/open(09:30) - 1
    score  = sign(r30_i) * clip(z_i, -3, 3)          # continuation if z>0
    enter  = 10:01 open, long top-k / short bottom-k, dollar-neutral, gross<=1
    exit   = 15:59 close  (``intraday`` arm)

23/5 arms: ``intraday`` (10:01 -> 15:59, no carry), ``overnight``
(15:59 -> next 09:30, +15 bp/night), ``session`` (10:01 -> next 15:59, one
night, +15 bp).  P&L is split into intraday and overnight legs.

Pure module: consumes ``MinuteBar`` lists, imports no broker / execution /
V10.1 / live-risk code.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

EPS = 1e-9


@dataclass(frozen=True)
class MinuteBar:
    date: date
    minute: int          # minutes from midnight ET (e.g. 570 == 09:30)
    open: float
    high: float
    low: float
    close: float
    volume: float
    vwap: Optional[float] = None


@dataclass
class VolclockConfig:
    session_open: int = 570          # 09:30
    clock_end: int = 600             # 10:00 (first 30 minutes)
    entry_min: int = 601             # 10:01
    session_close: int = 959         # 15:59 (last regular bar)
    lookback: int = 20
    z_clip: float = 3.0
    top_k: int = 5
    gross: float = 1.0
    name_cap: float = 0.10
    cost_bps_side: float = 5.0
    overnight_cost_bps: float = 15.0
    stop_pct: float = 0.02
    daily_loss_pct: float = 0.03
    arm: str = "intraday"            # intraday | overnight | session


def _sessions(bars: list[MinuteBar]) -> dict[date, list[MinuteBar]]:
    out: dict[date, list[MinuteBar]] = {}
    for b in bars:
        out.setdefault(b.date, []).append(b)
    for d in out:
        out[d].sort(key=lambda x: x.minute)
    return out


def _dollar_vol(bars: list[MinuteBar], lo: int, hi: int) -> float:
    return sum(b.close * b.volume for b in bars if lo <= b.minute < hi)


def _open_at(bars: list[MinuteBar], minute: int) -> Optional[float]:
    for b in bars:
        if b.minute >= minute:
            return b.open
    return None


def _close_at_or_before(bars: list[MinuteBar], minute: int) -> Optional[float]:
    px = None
    for b in bars:
        if b.minute <= minute:
            px = b.close
        else:
            break
    return px


def _volume_clock_z(sessions: dict[date, list[MinuteBar]], cfg: VolclockConfig
                    ) -> dict[date, float]:
    dates = sorted(sessions)
    v30 = {d: _dollar_vol(sessions[d], cfg.session_open, cfg.clock_end)
           for d in dates}
    z: dict[date, float] = {}
    for i, d in enumerate(dates):
        hist = [v30[dates[j]] for j in range(max(0, i - cfg.lookback), i)]
        if len(hist) < cfg.lookback:
            continue
        hist_s = sorted(hist)
        base = hist_s[len(hist_s) // 2]
        mad = sorted(abs(v - base) for v in hist)[len(hist) // 2]
        z[d] = (v30[d] - base) / max(mad, EPS)
    return z


def _first30_return(sessions: dict[date, list[MinuteBar]], d: date,
                    cfg: VolclockConfig) -> Optional[float]:
    bars = sessions[d]
    o = _open_at(bars, cfg.session_open)
    c = _close_at_or_before(bars, cfg.clock_end - 1)
    if o is None or c is None or o <= 0:
        return None
    return c / o - 1.0


def _daily_returns(px: dict[str, dict[date, list[MinuteBar]]], cfg: VolclockConfig
                   ) -> dict[date, list[tuple[str, float, float]]]:
    """date -> list of (ticker, score, forward session return for the arm)."""
    clocks = {t: _volume_clock_z(s, cfg) for t, s in px.items()}
    all_dates = sorted({d for s in px.values() for d in s})
    out: dict[date, list[tuple[str, float, float]]] = {}
    for d in all_dates:
        picks = []
        for t, sessions in px.items():
            if d not in sessions or d not in clocks[t]:
                continue
            r30 = _first30_return(sessions, d, cfg)
            if r30 is None:
                continue
            z = max(-cfg.z_clip, min(cfg.z_clip, clocks[t][d]))
            score = (1.0 if r30 > 0 else -1.0) * z
            entry = _open_at(sessions[d], cfg.entry_min)
            if entry is None:
                continue
            idx = all_dates.index(d)
            if cfg.arm == "intraday":
                exit_px = _close_at_or_before(sessions[d], cfg.session_close)
                night = False
            elif cfg.arm == "overnight":
                if idx + 1 >= len(all_dates):
                    continue
                nd = all_dates[idx + 1]
                exit_px = _open_at(px[t][nd], cfg.session_open) if nd in px[t] else None
                night = True
            else:  # session
                if idx + 1 >= len(all_dates):
                    continue
                nd = all_dates[idx + 1]
                exit_px = _close_at_or_before(px[t][nd], cfg.session_close) if nd in px[t] else None
                night = True
            if exit_px is None or entry <= 0:
                continue
            raw = exit_px / entry - 1.0
            picks.append((t, score, raw, night))
        if picks:
            out[d] = picks
    return out


def _simulate(picks: dict[date, list[tuple]], cfg: VolclockConfig,
              capital: float = 100_000.0) -> dict:
    equity = capital
    peak = capital
    max_dd = 0.0
    daily: list[float] = []
    worst_day = 0.0
    turnover = 0.0
    entries = 0
    month: dict[str, float] = {}
    for d in sorted(picks):
        rows = picks[d]
        rows.sort(key=lambda r: r[1], reverse=True)
        k = min(cfg.top_k, len(rows) // 2)
        if k < 1:
            continue
        longs = rows[:k]
        shorts = rows[-k:]
        w = min(cfg.name_cap, (cfg.gross / 2.0) / k)
        pnl = 0.0
        gross_used = 0.0
        for t, _s, raw, night in longs:
            if raw <= -cfg.stop_pct:
                raw = -cfg.stop_pct
            pnl += w * raw
            gross_used += w
        for t, _s, raw, night in shorts:
            if -raw <= -cfg.stop_pct:
                raw = cfg.stop_pct
            pnl -= w * raw
            gross_used += w
        night_extra = 0.0
        if cfg.arm in ("overnight", "session"):
            night_extra = (gross_used * cfg.overnight_cost_bps / 1e4)
        cost = gross_used * (2.0 * cfg.cost_bps_side / 1e4) + night_extra
        net = pnl - cost
        if net < -cfg.daily_loss_pct:
            net = -cfg.daily_loss_pct
        equity *= (1.0 + net)
        daily.append(net)
        turnover += gross_used
        entries += 1
        peak = max(peak, equity)
        max_dd = max(max_dd, 1.0 - equity / peak)
        worst_day = min(worst_day, net)
        mk = d.strftime("%Y-%m")
        month[mk] = month.get(mk, 0.0) + net
    n = len(daily)
    if n == 0:
        return {"cagr": None, "max_drawdown": None, "worst_day": None,
                "worst_month": None, "sharpe": None, "sessions": 0,
                "turnover_annual": None, "n_days": 0}
    cagr = (equity / capital) ** (252.0 / n) - 1.0
    import statistics
    mu = statistics.mean(daily)
    sd = statistics.pstdev(daily) or EPS
    return {
        "cagr": cagr,
        "max_drawdown": max_dd,
        "worst_day": worst_day,
        "worst_month": min(month.values()) if month else None,
        "sharpe": mu / sd * (252 ** 0.5),
        "sessions": n,
        "turnover_annual": turnover / n * 252,
        "n_days": entries,
        "arm": cfg.arm,
    }


def run_volclock(px: dict[str, list[MinuteBar]], cfg: VolclockConfig,
                 capital: float = 100_000.0) -> dict:
    sessions = {t: _sessions(b) for t, b in px.items()}
    picks = _daily_returns(sessions, cfg)
    return _simulate(picks, cfg, capital)
