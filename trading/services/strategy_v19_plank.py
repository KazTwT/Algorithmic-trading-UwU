"""V19 PLANK -- post-liquidation opening-auction rebound, settled intraday.

Primary engine family: **liquidity provision after a volume-confirmed
capitulation**, expressed as an auction-to-auction rebound.  A session that
closes sharply lower on abnormal volume is taken as evidence that a
price-insensitive seller (margin / vol-target / redemption flow) offloaded size.
The claim under test is that the *next opening auction* still carries residual
impatient supply, and that the same-session close then reverts toward fair
value.  The trade buys the next open and sells the same close: it is a
session-boundary / auction microstructure effect, not a multi-day directional
forecast and not a trailing-return trend.

Deliberately *not* a generic short-term reversal or cross-sectional momentum:

* the trigger is the **joint (return, volume) shock signature** -- a quiet dip
  never fires, and volume (not price direction) is half the gate;
* the hold is **one session**, flattened at the close, so the book pays **zero
  overnight carry** by construction (the session-spanning arm that would carry
  it is an ablation and is expected to die on the +15bp/night hurdle);
* no cross-sectional ranking: names are equal-weighted as they fire.

Deterministic state machine, signal at the close of bar ``i``, one-session delay::

    r_i     = close_i / close_{i-1} - 1
    volx_i  = volume_i / median(volume_{i-V..i-1})
    fire    = r_i <= -drop_pct  AND  volx_i >= vol_mult        (V = vol_window)
    enter   = open_{i+1}, weight = 1/k over the k names that fired, cash
              otherwise (gross <= 1, no leverage)
    exit    = close_{i+1}  (``intraday`` arm, no carry)

Arms (23/5 mandate): ``intraday`` (open->close, no carry), ``flatten_at_open``
(open_{i+1}->open_{i+2}, one night, +15bp carry), ``session`` (open_{i+1}->
close_{i+2}, one night, +15bp carry).  P&L is decomposed into overnight and
intraday legs.

Pure module: operates on ``V11Bar`` lists loaded elsewhere, imports no broker /
V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple

RISK_TICKERS: Tuple[str, ...] = (
    "SPY", "QQQ", "IWM", "EFA", "XLK", "XLY", "XLF", "XLI", "XLB", "XLE",
)

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5, "EFA": 1.0,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class PlankConfig:
    drop_pct: float = 0.020
    vol_mult: float = 2.0
    vol_window: int = 63
    use_vol_gate: bool = True
    inv_vol: bool = False
    vol_sizing_window: int = 63
    max_gross: float = 1.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    min_bar: int = 70


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if n == 0:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else 0.5 * (s[m - 1] + s[m])


def _pstdev(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    mu = sum(v) / len(v)
    return math.sqrt(sum((x - mu) ** 2 for x in v) / (len(v) - 1))


def _cagr(equity: List[float], days: float) -> float:
    if len(equity) < 2 or equity[0] <= 0 or equity[-1] <= 0 or days <= 0:
        return 0.0
    growth = equity[-1] / equity[0]
    return growth ** (365.25 / days) - 1.0


def _max_dd(equity: List[float]) -> Tuple[float, int]:
    peak = equity[0] if equity else 0.0
    peak_i = 0
    worst = 0.0
    trough_i = 0
    worst_peak_i = 0
    for i, e in enumerate(equity):
        if e > peak:
            peak, peak_i = e, i
        dd = e / peak - 1.0 if peak > 0 else 0.0
        if dd < worst:
            worst, trough_i, worst_peak_i = dd, i, peak_i
    recovery = 0
    if worst < 0:
        peak_val = equity[worst_peak_i]
        for i in range(trough_i + 1, len(equity)):
            if equity[i] >= peak_val:
                recovery = i - trough_i
                break
        else:
            recovery = len(equity) - trough_i
    return worst, recovery


def _monthly_worst(dates: List[date], rets: List[float]) -> float:
    acc: Dict[Tuple[int, int], float] = {}
    for d, r in zip(dates, rets):
        key = (d.year, d.month)
        acc[key] = (1.0 + acc.get(key, 0.0)) * (1.0 + r) - 1.0
    return min(acc.values()) if acc else 0.0


def _prepare(bars_by_ticker, tickers, start, end):
    present = [t for t in tickers if t in bars_by_ticker]
    if len(present) != len(tickers):
        missing = [t for t in tickers if t not in bars_by_ticker]
        raise SystemExit(f"DATA BLOCKER: missing tickers {missing}")
    common = sorted(set.intersection(*[
        set(b.date for b in bars_by_ticker[t]) for t in tickers
    ]))
    common = [d for d in common if start <= d <= end]
    arrays = {}
    for t in present:
        bars = list(bars_by_ticker[t])
        arrays[t] = {
            "dates": [b.date for b in bars],
            "open": [float(b.open) for b in bars],
            "close": [float(b.close) for b in bars],
            "volume": [float(b.volume) for b in bars],
            "pos": {b.date: i for i, b in enumerate(bars)},
        }
    return present, common, arrays


def run_plank(bars_by_ticker: Dict[str, Sequence[object]],
              cfg: PlankConfig,
              arm: str = "intraday",
              start: date = date(2010, 1, 4),
              end: date = date(2026, 12, 2),
              capital: float = 250_000.0) -> dict:
    if arm not in ("intraday", "flatten_at_open", "session"):
        raise SystemExit(f"unknown arm {arm!r}")
    present, common, A = _prepare(bars_by_ticker, RISK_TICKERS, start, end)

    def spread_frac(t: str) -> float:
        return (HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS) + IMPACT_BPS) / 1e4

    equity: List[float] = [capital]
    eq_dates: List[date] = [common[0]] if common else []
    rets: List[float] = []
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    cost_total = 0.0
    n_entries = 0
    n_days_traded = 0
    yearly: Dict[int, float] = {}

    for k in range(cfg.min_bar, len(common) - 2):
        d = common[k]
        dn = common[k + 1]
        trig: List[str] = []
        for t in present:
            pos = A[t]["pos"]
            i = pos.get(d)
            if i is None or i < cfg.min_bar:
                continue
            r = A[t]["close"][i] / A[t]["close"][i - 1] - 1.0
            if cfg.use_vol_gate:
                lo = max(0, i - cfg.vol_window)
                med = _median(A[t]["volume"][lo:i])
                volx = (A[t]["volume"][i] / med) if med > 0 else 0.0
                if not (r <= -cfg.drop_pct and volx >= cfg.vol_mult):
                    continue
            else:
                if not (r <= -cfg.drop_pct):
                    continue
            trig.append(t)
        if not trig:
            eq_dates.append(dn)
            equity.append(equity[-1])
            rets.append(0.0)
            continue

        if cfg.inv_vol:
            invs = []
            for t in trig:
                i = A[t]["pos"][d]
                lo = max(1, i - cfg.vol_sizing_window)
                rr = [A[t]["close"][j] / A[t]["close"][j - 1] - 1.0
                      for j in range(lo, i + 1)]
                vol = _pstdev(rr)
                invs.append(1.0 / vol if vol > 0 else 0.0)
            s = sum(invs)
            wts = {t: (iv / s if s > 0 else 1.0 / len(trig))
                   for t, iv in zip(trig, invs)}
        else:
            wts = {t: 1.0 / len(trig) for t in trig}

        gross = sum(wts.values())
        scale = min(1.0, cfg.max_gross / gross) if gross > 0 else 0.0
        wts = {t: w * scale for t, w in wts.items()}

        port_ret = 0.0
        o_pnl = 0.0
        i_pnl = 0.0
        cost = 0.0
        taken = 0
        for t, w in wts.items():
            j = A[t]["pos"].get(dn)
            if j is None:
                continue
            entry = A[t]["open"][j]
            if entry <= 0:
                continue
            if arm == "intraday":
                exit_px = A[t]["close"][j]
                o_seg = 0.0
            elif arm == "flatten_at_open":
                j2 = A[t]["pos"].get(common[k + 2])
                if j2 is None:
                    continue
                exit_px = A[t]["open"][j2]
                o_seg = exit_px / entry - 1.0
            else:  # session
                j2 = A[t]["pos"].get(common[k + 2])
                if j2 is None:
                    continue
                exit_px = A[t]["close"][j2]
                o_seg = A[t]["open"][j2] / entry - 1.0
            seg = exit_px / entry - 1.0
            i_seg = seg - o_seg
            c = w * spread_frac(t) * 2.0 * cfg.cost_mult
            if arm != "intraday":
                c += w * (cfg.overnight_extra_bps / 1e4)
            port_ret += w * seg - c
            o_pnl += w * o_seg
            i_pnl += w * i_seg
            cost += c
            taken += 1
        if taken == 0:
            eq_dates.append(dn)
            equity.append(equity[-1])
            rets.append(0.0)
            continue
        n_entries += taken
        n_days_traded += 1
        prev = equity[-1]
        equity.append(prev * (1.0 + port_ret))
        eq_dates.append(dn)
        rets.append(port_ret)
        overnight_pnl += o_pnl * prev
        intraday_pnl += i_pnl * prev
        cost_total += cost * prev
        yr = dn.year
        yearly[yr] = (1.0 + yearly.get(yr, 0.0)) * (1.0 + port_ret) - 1.0

    days = (common[-1] - common[0]).days if len(common) > 1 else 0
    dd, rec_days = _max_dd(equity)
    sd_r = _pstdev(rets) if len(rets) > 1 else 0.0
    mean_r = sum(rets) / len(rets) if rets else 0.0
    return {
        "arm": arm,
        "cagr": _cagr(equity, days),
        "max_drawdown": dd,
        "worst_day": min(rets) if rets else 0.0,
        "worst_month_true": _monthly_worst(eq_dates[1:], rets),
        "sharpe": (mean_r / sd_r * math.sqrt(252)) if sd_r > 0 else 0.0,
        "calmar": (_cagr(equity, days) / abs(dd)) if dd < 0 else 0.0,
        "recovery_days": rec_days,
        "n_entries": n_entries,
        "n_days_traded": n_days_traded,
        "cost_total": cost_total,
        "overnight_pnl": overnight_pnl,
        "intraday_pnl": intraday_pnl,
        "yearly": {y: round(v, 4) for y, v in sorted(yearly.items())},
        "final_equity": equity[-1],
        "days": days,
        "equity_curve": equity,
        "dates": [d.isoformat() for d in eq_dates],
    }
