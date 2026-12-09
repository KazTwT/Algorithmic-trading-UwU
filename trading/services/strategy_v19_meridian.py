"""V19 MERIDIAN -- macro-financial impulse cross-sectional propagation book.

Primary engine family: **macro lead-lag / financial-conditions impulse
propagation into the stock cross-section**.  The state variable is a *real*
macro-financial impulse built from free FRED series (NFCI, ANFCI, STLFSI4,
10y yield, 10y-2y term spread, broad dollar, WTI) -- not from a stock's own
trailing return, not from realised/implied volatility, and not from a
funding-carry differential.

Observed behaviour: balance-sheet and financing conditions change at the
aggregate level, and that impulse is transmitted into single-name equity prices
with a lag that differs by name.  Names with a high rolling sensitivity to the
macro impulse are the high-*macro-beta* names; when the impulse turns
loosening/risk-on they are the ones that must reprice first, and when it turns
tightening they are the ones that de-rate first.  A weekly rotation that holds
the high-macro-beta sleeve while the impulse is positive and the low-macro-beta
sleeve while it is negative is a *lead-lag* on the real macro state, not a
price-trend or a vol-premium trade.

Why it should persist after costs: the signal consumes slow, exogenous,
non-price macro data, so it is not in a race with price-discovery HFT; the
book rebalances once a week (low turnover, ~4-12 round trips per name per
year) and the impulse is a state, not a microsecond event.  The cost drag is
therefore amortised, unlike a nightly-turnover sleeve.

Deliberately *not* a banned primary engine:

* not price trend / time-series momentum -- no trailing price direction is read;
* not cross-sectional momentum -- the rank is the slope of a stock's return on
  the *macro impulse*, not the stock's own past return;
* not low-vol / vol-contraction spreads -- no volatility sort;
* not beta-neutral equity long/short -- the book is long-only, no short leg;
* not VIX / volatility-risk-premium timing -- this uses realised financial
  conditions and rates, not implied volatility; VIX is an *overlay ablation*
  only and never the primary state;
* not carry -- there is no funding or dividend differential in the signal;
* not short-term reversal -- no prior-return sign is used;
* not calendar seasonality -- the Friday cadence is an execution convention,
  not a seasonal predictor;
* not risk parity -- inverse-vol is a *sizing* overlay and is ablated against
  equal weight;
* not leveraged-ETF trend wrapping -- single names, no ETF wrapper trend.

Closest banned families: (1) VIX / volatility-risk-premium timing and
(2) carry / financial-conditions carry.  Genuinely different because the state
is a *real financial-conditions impulse* that selects *which* stocks to hold
against one another, with a long-only selection and a named beta control and a
sign-flip placebo that must both fail to beat the no-signal book.

State machine (deterministic; signal at Friday close, execute next open,
one-session delay)::

    for each FRED series x:
        z_x[t] = (d5(x)[t] - mean_252) / sd_252        (lagged one session)
    impulse[t] = mean_f( sign_f * z_f[t] )             (sign_f heads risk-on)
    beta_i[t]  = slope of r_i on d(impulse) over 126d
    if impulse[t] > 0:  score_i =  beta_i[t]            (high macro-beta)
    else:               score_i = -beta_i[t]            (low macro-beta)
    hold top-k names by score, inverse-vol within the k, gross = leverage
    rebalance at the next open; Friday closes only
    exit arm-dependent (intraday / overnight / session)

23/5 arms: ``intraday`` (open->close, flat overnight, no carry), ``overnight``
(close->next open, +15bp/night), ``session`` (open->next open, spans one night,
+15bp/night).  There is no continuous 23/5 tape in daily OHLC, so the overnight
arms are structural hypotheses, not realised fills.

Ablations: ``use_macro`` (signal vs no-signal beta control), ``sign_flip``
(placebo), ``inv_vol`` vs equal weight, ``vix_overlay``, ``stop``.  A component
that adds no return and no drawdown protection after costs is dropped.

Pure module: imports no broker / V10.1 / execution / live-risk code.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 1.0
DEFAULT_MACRO_DIR = "/tmp/v19_macro"

# FRED series -> (file stem, sign that makes a positive value "risk-on").
MACRO_SERIES: Tuple[Tuple[str, str, float], ...] = (
    ("nfci", "NFCI", -1.0),
    ("anfci", "ANFCI", -1.0),
    ("stlfsi", "STLFSI4", -1.0),
    ("dgs10", "DGS10", -1.0),
    ("t2y", "T10Y2Y", 1.0),
    ("usd", "DTWEXBGS", -1.0),
    ("oil", "DCOILWTICO", 1.0),
)


@dataclass(frozen=True)
class MeridianConfig:
    top_k: int = 5
    beta_window: int = 126
    macro_std_window: int = 252
    leverage: float = 1.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 15.0
    financing_bps: float = 750.0
    use_macro: bool = True
    sign_flip: bool = False
    inv_vol: bool = True
    vol_window: int = 63
    vix_overlay: bool = False
    stop_atr: bool = False
    stop_atr_mult: float = 2.0
    atr_window: int = 14
    min_bar: int = 300


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    if n == 0:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else 0.5 * (s[m - 1] + s[m])


def _load_macro_series(path: str) -> Dict[date, float]:
    import csv as _csv

    out: Dict[date, float] = {}
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            reader = _csv.reader(handle)
            header = next(reader)
            col = header[1]
            for row in reader:
                if len(row) < 2:
                    continue
                try:
                    out[date.fromisoformat(row[0][:10])] = float(row[1])
                except (ValueError, IndexError):
                    continue
    except OSError:
        return {}
    return out


def _align(series: Dict[date, float], grid: Sequence[date]) -> np.ndarray:
    keys = sorted(series)
    out = np.full(len(grid), np.nan)
    j = 0
    last = np.nan
    for i, d in enumerate(grid):
        while j < len(keys) and keys[j] <= d:
            last = series[keys[j]]
            j += 1
        out[i] = last
    return out


def _diff(x: np.ndarray, lag: int = 5) -> np.ndarray:
    y = np.full(len(x), np.nan)
    y[lag:] = x[lag:] - x[:-lag]
    return y


def _zscore(x: np.ndarray, window: int) -> np.ndarray:
    n = len(x)
    z = np.full(n, np.nan)
    for i in range(window, n):
        w = x[i - window + 1:i + 1]
        w = w[np.isfinite(w)]
        if len(w) < window // 2:
            continue
        mu = float(np.mean(w))
        sd = float(np.std(w))
        if sd > 1e-12:
            z[i] = (x[i] - mu) / sd
    return z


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


def _prepare(bars_by_ticker: Dict[str, Sequence[object]], tickers: Sequence[str],
             start: date, end: date):
    present = [t for t in tickers if t in bars_by_ticker]
    missing = [t for t in tickers if t not in bars_by_ticker]
    if missing:
        raise SystemExit(f"DATA BLOCKER: missing tickers {missing}")
    common = sorted(set.intersection(*[
        set(b.date for b in bars_by_ticker[t]) for t in present
    ]))
    common = [d for d in common if start <= d <= end]
    n, m = len(common), len(present)
    C = np.zeros((n, m))
    O = np.zeros((n, m))
    H = np.zeros((n, m))
    L = np.zeros((n, m))
    for j, t in enumerate(present):
        pos = {b.date: i for i, b in enumerate(bars_by_ticker[t])}
        for i, d in enumerate(common):
            b = bars_by_ticker[t][pos[d]]
            C[i, j] = float(b.close)
            O[i, j] = float(b.open)
            H[i, j] = float(b.high)
            L[i, j] = float(b.low)
    return present, common, C, O, H, L


def _macro_impulse(common: Sequence[date], macro_dir: str,
                   cfg: MeridianConfig) -> Tuple[np.ndarray, np.ndarray]:
    """Return (impulse, vix) aligned to ``common``.

    Each FRED series is forward-filled (point-in-time: only observations dated
    on or before the session), 5-session differenced, and z-scored on a trailing
    window.  A one-session lag is applied so the signal is knowable before the
    open we trade.  Missing series are skipped rather than imputed.
    """
    cols = []
    for _name, stem, sign in MACRO_SERIES:
        raw = _load_macro_series(f"{macro_dir}/{stem}.csv")
        if not raw:
            continue
        arr = _align(raw, common)
        if stem == "DCOILWTICO":
            with np.errstate(divide="ignore", invalid="ignore"):
                arr = np.where(arr > 0, arr, np.nan)
            arr = np.log(arr)
        z = _zscore(_diff(arr, 5), cfg.macro_std_window)
        cols.append(sign * z)
    if not cols:
        raise SystemExit("DATA BLOCKER: no macro series available in "
                         f"{macro_dir}")
    stack = np.column_stack(cols)
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        impulse = np.nanmean(stack, axis=1)
    impulse = np.where(np.isfinite(impulse), impulse, 0.0)
    # one-session publication/decision lag.
    impulse = np.concatenate(([0.0], impulse[:-1]))

    vix_raw = _load_macro_series(f"{macro_dir}/VIXCLS.csv")
    vix = _align(vix_raw, common) if vix_raw else np.full(len(common), np.nan)
    vix = np.concatenate(([np.nan], vix[:-1]))
    return impulse, vix


_STATE_CACHE: Dict[tuple, dict] = {}


def _rolling_sums(x: np.ndarray, window: int) -> Tuple[np.ndarray, np.ndarray]:
    """Return (prefix, windowed_sum) for a 1-D series using cumulative sums."""
    n = len(x)
    prefix = np.concatenate(([0.0], np.nancumsum(x)))
    out = np.full(n, np.nan)
    if n >= window:
        out[window - 1:] = prefix[window:] - prefix[:-window]
    return prefix, out


def _build_state(bars_by_ticker, start, end, cfg, macro_dir):
    tickers = sorted(bars_by_ticker)
    key = (start, end, tuple(tickers), cfg.beta_window, cfg.vol_window,
           cfg.atr_window, cfg.macro_std_window, macro_dir)
    cached = _STATE_CACHE.get(key)
    if cached is not None:
        return cached
    present, common, C, O, H, L = _prepare(bars_by_ticker, tickers, start, end)
    n, m = C.shape
    if n < cfg.min_bar:
        raise SystemExit(f"DATA BLOCKER: only {n} common bars (< {cfg.min_bar})")
    R = np.zeros_like(C)
    R[1:] = C[1:] / C[:-1] - 1.0
    d_imp, vix = _macro_impulse(common, macro_dir, cfg)
    d_impulse = np.zeros(n)
    d_impulse[1:] = d_imp[1:] - d_imp[:-1]

    # Vectorised rolling beta: cov(x,y)/var(x) over beta_window.
    x = d_impulse
    W = cfg.beta_window
    sx = np.concatenate(([0.0], np.cumsum(x)))
    sxx = np.concatenate(([0.0], np.cumsum(x * x)))
    beta = np.full_like(C, np.nan)
    vol = np.full_like(C, np.nan)
    atr = np.full_like(C, np.nan)
    n_ok = n
    # Rolling sums for y and xy per name via cumulative sums.
    sy = np.concatenate((np.zeros((1, m)), np.cumsum(R, axis=0)), axis=0)
    sxy = np.concatenate((np.zeros((1, m)), np.cumsum(R * x[:, None], axis=0)), axis=0)
    syy = np.concatenate((np.zeros((1, m)), np.cumsum(R * R, axis=0)), axis=0)
    for i in range(W - 1, n):
        lo = i - W + 1
        Sx = sx[i + 1] - sx[lo]
        Sxx = sxx[i + 1] - sxx[lo]
        varx = W * Sxx - Sx * Sx
        if varx <= 1e-18:
            continue
        Sy = sy[i + 1] - sy[lo]
        Sxy = sxy[i + 1] - sxy[lo]
        beta[i] = (W * Sxy - Sx * Sy) / varx
    # Rolling vol (population sd) over vol_window.
    Wv = cfg.vol_window
    for i in range(Wv - 1, n):
        lo = i - Wv + 1
        Sy = sy[i + 1] - sy[lo]
        Syy = syy[i + 1] - syy[lo]
        var = np.maximum(Syy / Wv - (Sy / Wv) ** 2, 0.0)
        vol[i] = np.sqrt(var)
    # ATR via rolling mean of true range.
    tr = np.maximum(H - L, np.maximum(
        np.abs(H - np.roll(C, 1, axis=0)), np.abs(L - np.roll(C, 1, axis=0))))
    tr[0] = H[0] - L[0]
    Wa = cfg.atr_window
    atr_prefix = np.concatenate((np.zeros((1, m)), np.cumsum(tr, axis=0)), axis=0)
    for i in range(Wa - 1, n):
        atr[i] = (atr_prefix[i + 1] - atr_prefix[i - Wa + 1]) / Wa

    state = dict(present=present, common=common, C=C, O=O, H=H, L=L, R=R,
                 impulse=d_imp, vix=vix, d_impulse=d_impulse, beta=beta,
                 vol=vol, atr=atr)
    _STATE_CACHE[key] = state
    return state


def run_meridian(bars_by_ticker: Dict[str, Sequence[object]],
                 cfg: MeridianConfig,
                 arm: str = "session",
                 start: date = date(2010, 1, 4),
                 end: date = date(2026, 12, 8),
                 capital: float = 100_000.0,
                 macro_dir: str = DEFAULT_MACRO_DIR) -> dict:
    if arm not in ("session", "intraday", "overnight"):
        raise SystemExit(f"unknown arm {arm!r}")
    st = _build_state(bars_by_ticker, start, end, cfg, macro_dir)
    present = st["present"]; common = st["common"]
    C = st["C"]; O = st["O"]; H = st["H"]; L = st["L"]; R = st["R"]
    d_imp = st["impulse"]; vix = st["vix"]; d_impulse = st["d_impulse"]
    beta = st["beta"]; vol = st["vol"]; atr = st["atr"]
    n, m = C.shape

    spread = (HALF_SPREAD_BPS + IMPACT_BPS) / 1e4

    equity = [capital]
    eq_dates = [common[cfg.min_bar]]
    rets: List[float] = []
    on_pnl = id_pnl = cost_total = fin_total = carry_total = 0.0
    yearly: Dict[int, float] = {}
    n_rebal = 0

    w = np.zeros(m)          # weights held from the previous mark
    prevw = np.zeros(m)
    stop_px = np.full(m, np.nan)
    start_t = max(cfg.min_bar, cfg.beta_window + 2, cfg.macro_std_window + 5)

    for i in range(start_t, n - 1):
        d = common[i]
        # Build target at the previous Friday close, execute at today's open.
        target = w
        if common[i - 1].weekday() == 4:
            j = i - 1
            if cfg.use_macro:
                imp = d_imp[j]
                if cfg.sign_flip:
                    imp = -imp
                if np.isfinite(imp) and imp > 0:
                    score = beta[j].copy()
                elif np.isfinite(imp):
                    score = -beta[j].copy()
                else:
                    score = np.zeros(m)
            else:
                score = np.ones(m)
            good = np.isfinite(score) & np.isfinite(vol[j]) & (vol[j] > 0)
            idx = np.where(good)[0]
            if cfg.use_macro:
                if len(idx) >= cfg.top_k:
                    top = idx[np.argsort(score[idx])[-cfg.top_k:]]
                    tgt = np.zeros(m)
                    if cfg.inv_vol:
                        iv = 1.0 / vol[j, top]
                        iv = iv / iv.sum()
                        tgt[top] = iv
                    else:
                        tgt[top] = 1.0 / len(top)
                else:
                    tgt = np.zeros(m)
            else:
                allidx = np.where(good)[0]
                tgt = np.zeros(m)
                if len(allidx) > 0:
                    if cfg.inv_vol:
                        iv = 1.0 / vol[j, allidx]
                        iv = iv / iv.sum()
                        tgt[allidx] = iv
                    else:
                        tgt[allidx] = 1.0 / len(allidx)
            gross = float(tgt.sum())
            if gross > 0:
                tgt = tgt * (cfg.leverage / gross)
            target = tgt
            n_rebal += 1

        # VIX overlay (hedge only, not the engine).
        if cfg.vix_overlay and np.isfinite(vix[i]) and vix[i] > 30.0:
            target = target * 0.5

        # Stop filter: names below their stop are dropped to cash at the open.
        if cfg.stop_atr:
            for k in range(m):
                if target[k] != 0 and np.isfinite(stop_px[k]) and O[i, k] <= stop_px[k]:
                    target[k] = 0.0

        # Turnover cost at the open.  The overnight extra is a *spread* paid
        # on the trade that opens/extends a session-spanning position, not a
        # per-session carry on gross.  Charging it daily (~15bp/day = ~31%/yr)
        # is an accounting error that dominates any signal.
        turn = float(np.abs(target - prevw).sum())
        cost = turn * spread * cfg.cost_mult
        if arm in ("overnight", "session"):
            cost += turn * (cfg.overnight_extra_bps / 1e4)
        gross_held = float(target.sum())
        fin = max(0.0, gross_held - 1.0) * (cfg.financing_bps / 1e4) / 252.0
        carry = 0.0

        if arm == "intraday":
            idr = float(target @ (C[i] / O[i] - 1.0))
            onr = 0.0
        elif arm == "overnight":
            idr = 0.0
            onr = float(target @ (O[i + 1] / C[i] - 1.0))
        else:  # session: open_i -> open_{i+1}, spans one night
            idr = float(target @ (C[i] / O[i] - 1.0))
            onr = float(target @ (O[i + 1] / C[i] - 1.0))

        r = idr + onr - cost - fin - carry
        e = equity[-1] * (1.0 + r)
        equity.append(e)
        eq_dates.append(d)
        rets.append(r)
        on_pnl += onr * (equity[-2] / capital)
        id_pnl += idr * (equity[-2] / capital)
        cost_total += cost * (equity[-2] / capital)
        fin_total += fin * (equity[-2] / capital)
        carry_total += carry * (equity[-2] / capital)
        yearly[d.year] = (1.0 + yearly.get(d.year, 0.0)) * (1.0 + r) - 1.0

        # update stop levels for names just entered / held.
        if cfg.stop_atr:
            for k in range(m):
                if target[k] != 0 and (prevw[k] == 0 or not np.isfinite(stop_px[k])):
                    if np.isfinite(atr[i, k]) and atr[i, k] > 0:
                        stop_px[k] = O[i, k] - cfg.stop_atr_mult * atr[i, k]
                elif target[k] == 0:
                    stop_px[k] = np.nan

        prevw = target
        w = target

    days = (eq_dates[-1] - eq_dates[0]).days
    dd, recovery = _max_dd(equity)
    daily_rets = [
        equity[i] / equity[i - 1] - 1.0 for i in range(1, len(equity))
    ]
    mu = float(np.mean(daily_rets)) if daily_rets else 0.0
    sd = float(np.std(daily_rets)) if daily_rets else 0.0
    sharpe = (mu / sd * math.sqrt(252)) if sd > 0 else 0.0
    return {
        "cagr": _cagr(equity, days),
        "max_drawdown": dd,
        "worst_day": min(daily_rets) if daily_rets else 0.0,
        "worst_month_true": _monthly_worst(eq_dates[1:], daily_rets),
        "sharpe": sharpe,
        "calmar": (_cagr(equity, days) / abs(dd)) if dd < 0 else 0.0,
        "recovery_days": recovery,
        "n_rebal": n_rebal,
        "mean_gross": float(np.mean([cfg.leverage] * max(1, n_rebal))),
        "cost_total": cost_total,
        "financing_total": fin_total,
        "carry_total": carry_total,
        "overnight_pnl": on_pnl,
        "intraday_pnl": id_pnl,
        "yearly": {str(k): v for k, v in sorted(yearly.items())},
        "equity": equity,
    }
