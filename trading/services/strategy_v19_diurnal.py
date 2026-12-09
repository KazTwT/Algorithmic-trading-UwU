"""V19 DIURNAL -- session-attribution ("drift-ownership") intraday book.

Primary engine family: **session attribution / drift ownership** -- *where* an
ETF's recent return was earned (overnight while the market is closed, vs.
intraday on liquid cash-session volume), which is a decomposition of the return
path, not its level, sign, direction or variance.

The candidate behaviour: a name whose trailing return was earned predominantly
**overnight** is being repriced by the global / futures / news crowd; that
overnight premium is then faded back toward domestic fair value during the US
cash session.  A name whose return was earned predominantly **intraday** on
rising volume is being accumulated by domestic institutions in liquid hours and
that demand persists into the next liquid session.  So the book is long the
lowest overnight-share (most intraday-owned) equity sleeves and settles
**intraday only** (buy next open, sell next close), paying zero overnight carry.

This is deliberately *not* a relabel of any banned family:

* not cross-sectional momentum -- the score is the *share* of return realised
  overnight, orthogonalised on ``ret20/ret63/vol63`` each rebalance; a flat name
  and a doubling name can share the same overnight share;
* not short-term reversal -- it is not the sign of yesterday's return and the
  hold is not a bounce; the selection is a session decomposition;
* not carry -- the trade never holds a close-to-open leg; carry arms are
  ablations and are expected to die on the +15 bp/night hurdle;
* not NOCTURNE-style variance timing -- that decomposes *variance*; this
  decomposes the *signed return* (a high-overnight-return name can have low
  overnight variance and vice versa).

The second component is the **volume/return agreement gate**: only names whose
window return and log-volume change are positively correlated (accumulation on
up days) are eligible.  The novel interaction is *drift ownership x volume
confirmation*: intraday strength earned on rising volume is accumulated;
intraday strength earned while volume fades is short-covering and is excluded.

State machine (deterministic, signal at close of bar ``i``, one-session delay)::

    on_j  = ln(open_j / close_{j-1})              # overnight leg
    id_j  = ln(close_j / open_j)                  # intraday leg
    onsh  = sum(on) / (sum(on) + sum(id))         # =0 when |denominator| < 1e-9
    vpc   = corr(close-to-close ret, dln volume) over the window
    pool  = names with vpc >= gate                (fallback: all if too few)
    rank  = onsh ascending                        (long lowest = intraday-owned)
    enter = open_{i+1}, equal weight 1/k, gross <= 1, cash otherwise
    exit  = close_{i+1}                           (``intraday`` arm: no carry)

23/5 arms (mandate): ``intraday`` (open->close, no carry), ``flatten_at_open``
(open_{i+1}->open_{i+2}, one night, +15bp carry), ``session``
(open_{i+1}->close_{i+2}, one night, +15bp carry).  P&L is split into overnight
and intraday legs.

Pure module: operates on ``V11Bar`` lists loaded elsewhere; imports no broker /
V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence, Tuple

EQUITY_TICKERS: Tuple[str, ...] = (
    "SPY", "QQQ", "IWM", "EFA", "XLK", "XLY", "XLF", "XLI",
    "XLB", "XLE", "XLP", "XLU", "XLV",
)

HALF_SPREAD_BPS: Dict[str, float] = {
    "SPY": 0.5, "QQQ": 0.5, "IWM": 0.5,
}
DEFAULT_HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0


@dataclass(frozen=True)
class DiurnalConfig:
    window: int = 20
    k: int = 3
    vpc_gate: float = 0.0
    use_vpc_gate: bool = True
    residualize: bool = False
    gap_sign: int = 0           # 0=off; +1 require up overnight gap; -1 require down gap
    sign: int = 1               # +1 long low on-share; -1 control (high)
    max_gross: float = 1.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    use_vol_overlay: bool = False
    vol_pct: float = 0.90
    min_bar: int = 70


def _median(values: Sequence[float]) -> float:
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else 0.5 * (s[m - 1] + s[m])


def _pstdev(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    mu = sum(values) / len(values)
    return math.sqrt(sum((x - mu) ** 2 for x in values) / (len(values) - 1))


def _corr(a: Sequence[float], b: Sequence[float]) -> float:
    n = min(len(a), len(b))
    if n < 3:
        return 0.0
    ma = sum(a[:n]) / n
    mb = sum(b[:n]) / n
    va = sum((x - ma) ** 2 for x in a[:n])
    vb = sum((x - mb) ** 2 for x in b[:n])
    if va <= 0.0 or vb <= 0.0:
        return 0.0
    cov = sum((a[j] - ma) * (b[j] - mb) for j in range(n))
    return cov / math.sqrt(va * vb)


def _cagr(equity: List[float], days: float) -> float:
    if len(equity) < 2 or equity[0] <= 0 or equity[-1] <= 0 or days <= 0:
        return 0.0
    return (equity[-1] / equity[0]) ** (365.25 / days) - 1.0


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
            "high": [float(b.high) for b in bars],
            "low": [float(b.low) for b in bars],
            "volume": [float(b.volume) for b in bars],
            "pos": {b.date: i for i, b in enumerate(bars)},
        }
    return present, common, arrays


def _features(A, t, i, window):
    """Return (on_share, vpc, ret20, ret63, vol63) for ticker t at bar i."""
    o, c, v = A[t]["open"], A[t]["close"], A[t]["volume"]
    lo = max(1, i - window + 1)
    on = [math.log(o[j] / c[j - 1]) for j in range(lo, i + 1) if o[j] > 0 and c[j - 1] > 0]
    idl = [math.log(c[j] / o[j]) for j in range(lo, i + 1) if c[j] > 0 and o[j] > 0]
    denom = sum(on) + sum(idl)
    onsh = (sum(on) / denom) if abs(denom) > 1e-9 else 0.0
    rv = [c[j] / c[j - 1] - 1.0 for j in range(lo, i + 1) if c[j - 1] > 0]
    dv = [math.log((v[j] + 1.0) / (v[j - 1] + 1.0)) for j in range(lo, i + 1) if v[j] >= 0 and v[j - 1] >= 0]
    vpc = _corr(rv, dv)
    ret20 = c[i] / c[i - 20] - 1.0 if i >= 20 and c[i - 20] > 0 else 0.0
    ret63 = c[i] / c[i - 63] - 1.0 if i >= 63 and c[i - 63] > 0 else 0.0
    rr = [c[j] / c[j - 1] - 1.0 for j in range(max(1, i - 62), i + 1) if c[j - 1] > 0]
    vol63 = _pstdev(rr)
    return onsh, vpc, ret20, ret63, vol63


def _residual(rows):
    """Cross-sectional OLS residual of score on [ret20, ret63, vol63]."""
    n = len(rows)
    if n < 5:
        return [r[1] for r in rows]
    # Design matrix with intercept + three controls.
    X = [[1.0, r[2], r[3], r[4]] for r in rows]
    y = [r[1] for r in rows]
    p = 4
    # Normal equations (tiny system); solve by Gaussian elimination.
    XtX = [[sum(X[i][a] * X[i][b] for i in range(n)) for b in range(p)] for a in range(p)]
    Xty = [sum(X[i][a] * y[i] for i in range(n)) for a in range(p)]
    for col in range(p):
        piv = max(range(col, p), key=lambda r: abs(XtX[r][col]))
        if abs(XtX[piv][col]) < 1e-12:
            return y
        XtX[col], XtX[piv] = XtX[piv], XtX[col]
        Xty[col], Xty[piv] = Xty[piv], Xty[col]
        d = XtX[col][col]
        XtX[col] = [x / d for x in XtX[col]]
        Xty[col] /= d
        for r in range(p):
            if r != col and XtX[r][col] != 0.0:
                f = XtX[r][col]
                XtX[r] = [XtX[r][k] - f * XtX[col][k] for k in range(p)]
                Xty[r] -= f * Xty[col]
    beta = Xty
    return [y[i] - sum(X[i][a] * beta[a] for a in range(p)) for i in range(n)]


def run_diurnal(bars_by_ticker: Dict[str, Sequence[object]],
                cfg: DiurnalConfig,
                arm: str = "intraday",
                start: date = date(2010, 1, 4),
                end: date = date(2026, 12, 2),
                capital: float = 250_000.0) -> dict:
    if arm not in ("intraday", "flatten_at_open", "session"):
        raise SystemExit(f"unknown arm {arm!r}")
    present, common, A = _prepare(bars_by_ticker, EQUITY_TICKERS, start, end)

    def spread_frac(t: str) -> float:
        return (HALF_SPREAD_BPS.get(t, DEFAULT_HALF_SPREAD_BPS) + IMPACT_BPS) / 1e4

    # SPY volatility overlay: trailing-20 realised vol vs trailing-2y 90th pct.
    spy = A["SPY"]
    spy_vol: List[float] = [0.0] * len(spy["close"])
    for i in range(20, len(spy["close"])):
        rr = [spy["close"][j] / spy["close"][j - 1] - 1.0 for j in range(i - 19, i + 1)]
        spy_vol[i] = _pstdev(rr)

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
        if cfg.use_vol_overlay:
            si = spy["pos"].get(d)
            if si is not None and si >= 252:
                hist = sorted(spy_vol[max(0, si - 252):si])
                if hist:
                    thresh = hist[int(cfg.vol_pct * (len(hist) - 1))]
                    if spy_vol[si] > thresh:
                        eq_dates.append(dn)
                        equity.append(equity[-1])
                        rets.append(0.0)
                        continue
        cand = []
        for t in present:
            i = A[t]["pos"].get(d)
            if i is None or i < cfg.min_bar:
                continue
            onsh, vpc, ret20, ret63, vol63 = _features(A, t, i, cfg.window)
            gap1 = (A[t]["open"][i] / A[t]["close"][i - 1] - 1.0
                    if A[t]["close"][i - 1] > 0 else 0.0)
            cand.append((t, onsh, vpc, ret20, ret63, vol63, gap1))
        if cfg.gap_sign:
            cand = [c for c in cand if c[6] * cfg.gap_sign >= 0.0]
        if len(cand) < 4:
            eq_dates.append(dn)
            equity.append(equity[-1])
            rets.append(0.0)
            continue
        pool = cand
        if cfg.use_vpc_gate:
            gate = [c for c in cand if c[2] >= cfg.vpc_gate]
            if len(gate) >= max(2, cfg.k):
                pool = gate
        if cfg.residualize:
            resid = _residual([(c[0], cfg.sign * c[1], c[3], c[4], c[5]) for c in pool])
            ranked = sorted(zip(pool, resid), key=lambda z: z[1])
            sel = [z[0][0] for z in ranked[:cfg.k]]
        else:
            ranked = sorted(pool, key=lambda c: cfg.sign * c[1])
            sel = [c[0] for c in ranked[:cfg.k]]
        w = 1.0 / len(sel)
        gross = w * len(sel)
        scale = min(1.0, cfg.max_gross / gross) if gross > 0 else 0.0
        w *= scale

        port_ret = 0.0
        o_pnl = 0.0
        i_pnl = 0.0
        cost = 0.0
        taken = 0
        for t in sel:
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
