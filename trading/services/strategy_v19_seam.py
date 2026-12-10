"""V19 SEAM — inflation-expectation seam, macro lane (builder invention).

Observed behaviour (the data-generating process this engine starts from):
the market's long-horizon inflation compensation (the 5y5y forward breakeven,
f5y5y = 2*BEI10 - BEI5) does not track the crude-oil inflation impulse one for
one.  When oil has moved a lot but breakevens have not re-priced (or vice
versa) the *basis* between the two is dislocated and mean-reverts as the
inflation-expectation curve catches up to the real-economy cost impulse.  The
trade is a DURATION-MATCHED RELATIVE-VALUE spread: long TIP / short IEF or the
reverse, so net duration is ~0 and the return comes from convergence of the
inflation-expectation seam, not from the level of rates and not from carrying a
fixed yield differential.

Why it should persist after costs: the dislocation is driven by slow-moving,
rationally-bounded expectation updating (professional forecasters and TIPS
market-makers anchor on the recent oil path), so the correction is a
forecast-error, not a price-trend.  A direction is only taken at |seam|>=1.0
and held with hysteresis to convergence, so an always-on carry book is the
explicit control that must be beaten.

This module is deterministic and self-contained.  It is research code only; it
does not touch broker/execution/live-risk code.

Data note: the committed ETF CSVs label columns ``...,close,adjclose,volume``
but actually store ``...,close,volume,adjclose`` (adjclose is the LAST column).
``_load_px`` reads the final column as the adjusted price.

Reproduce::

    python tools/v19_seam.py --extras /tmp/v19_extra --macro /tmp/v19_macro \
        --start 2011-01-01 --end 2024-12-31 --cost-bps 20 --cost-multiplier 2.0 --json
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

DEFAULT_EXTRAS = Path("/tmp/v19_extra")
DEFAULT_MACRO = Path("/tmp/v19_macro")

TRADING_DAYS = 252
Z_WIN = 252          # trailing window for the breakeven / oil z-scores (daily)


@dataclass
class Result:
    name: str
    equity: pd.Series
    stats: dict = field(default_factory=dict)
    overnight: pd.Series | None = None
    intraday: pd.Series | None = None


# --------------------------------------------------------------------------- #
# data loading
# --------------------------------------------------------------------------- #
def _load_px(path: Path) -> pd.Series:
    df = pd.read_csv(path)
    # last column is the adjusted close in the committed snapshot
    px = pd.to_numeric(df.iloc[:, -1], errors="coerce")
    px.index = pd.to_datetime(df["date"])
    px = px[~px.index.duplicated(keep="last")].sort_index()
    return px.dropna()


def _load_macro(path: Path) -> pd.Series:
    df = pd.read_csv(path)
    s = pd.to_numeric(df.iloc[:, -1], errors="coerce")
    s.index = pd.to_datetime(df["observation_date"])
    return s[~s.index.duplicated(keep="last")].sort_index()


# --------------------------------------------------------------------------- #
# signal
# --------------------------------------------------------------------------- #
def build_signal(macro_dir: Path, index: pd.DatetimeIndex,
                 use_oil: bool = True) -> pd.DataFrame:
    """Return a daily frame with the seam z-score, reindexed to trading days."""
    bei10 = _load_macro(macro_dir / "T10YIE.csv")
    bei5 = _load_macro(macro_dir / "T5YIE.csv")
    oil = _load_macro(macro_dir / "DCOILWTICO.csv")

    f55 = 2.0 * bei10 - bei5                      # percent
    oi = np.log(oil).diff(TRADING_DAYS)            # 252d log change in WTI

    df = pd.DataFrame({"f55": f55, "oil": oil, "oi": oi}).sort_index()
    df = df.reindex(df.index.union(index)).ffill().reindex(index)

    def z(s: pd.Series) -> pd.Series:
        mu = s.rolling(Z_WIN, min_periods=120).mean()
        sd = s.rolling(Z_WIN, min_periods=120).std()
        return (s - mu) / sd

    z_be = z(df["f55"])
    z_oil = z(df["oi"])
    seam = z_be - z_oil if use_oil else z_be
    out = pd.DataFrame({"f55": df["f55"], "z_be": z_be,
                        "z_oil": z_oil, "seam": seam})
    return out


def target_weight(seam: pd.Series, entry: float = 1.0,
                  exit_: float = 0.5) -> pd.Series:
    """+1 = long breakeven (long TIP / short IEF); -1 = inverse; 0 = flat.

    Hysteresis: enter on |seam|>=entry, hold until |seam|<exit_.
    """
    w = np.zeros(len(seam))
    pos = 0.0
    for i, s in enumerate(seam.to_numpy()):
        if not np.isfinite(s):
            w[i] = pos
            continue
        if pos == 0.0:
            if s >= entry:
                pos = -1.0        # breakevens rich -> short breakeven
            elif s <= -entry:
                pos = 1.0         # breakevens cheap -> long breakeven
        elif pos > 0:
            if s > -exit_:
                pos = 0.0
        else:
            if s < exit_:
                pos = 0.0
        w[i] = pos
    return pd.Series(w, index=seam.index)


# --------------------------------------------------------------------------- #
# backtest
# --------------------------------------------------------------------------- #
def _weekly(series: pd.Series) -> pd.Series:
    return series.resample("W-FRI").last().dropna()


def _load_legs(extras_dir: Path, start: str, end: str):
    """Return (close, open) frames for TIP and IEF, restricted to the window."""
    out = {}
    for t in ("TIP", "IEF"):
        df = pd.read_csv(extras_dir / f"{t}.csv")
        idx = pd.to_datetime(df["date"])
        adj = pd.to_numeric(df.iloc[:, -1], errors="coerce")
        opn = pd.to_numeric(df["open"], errors="coerce")
        c = pd.Series(adj.to_numpy(), index=idx)
        o = pd.Series(opn.to_numpy(), index=idx)
        out[t] = (c[~c.index.duplicated(keep="last")].sort_index(),
                  o[~o.index.duplicated(keep="last")].sort_index())
    close = pd.DataFrame({t: out[t][0] for t in out}).dropna()
    opn = pd.DataFrame({t: out[t][1] for t in out}).dropna()
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    close = close.loc[(close.index >= lo) & (close.index <= hi)]
    opn = opn.reindex(close.index).dropna()
    return close, opn


def run_once(extras_dir: Path, macro_dir: Path, start: str, end: str,
             cost_bps: float = 20.0, cost_multiplier: float = 2.0,
             use_oil: bool = True, mode: str = "session",
             overnight_extra_bps: float = 20.0,
             entry: float = 1.0, exit_: float = 0.5,
             fixed_weight: float | None = None) -> Result:
    close, opn = _load_legs(extras_dir, start, end)

    sig = build_signal(macro_dir, close.index, use_oil=use_oil)
    if fixed_weight is not None:
        wdaily = pd.Series(float(fixed_weight), index=close.index)
    else:
        wweekly = target_weight(_weekly(sig["seam"]), entry=entry, exit_=exit_)
        wnext = wweekly.copy()
        wnext.index = wnext.index + pd.Timedelta(days=3)   # Friday close -> Mon
        wdaily = wnext.reindex(close.index, method="ffill").fillna(0.0).shift(1)
        wdaily = wdaily.fillna(0.0)                        # 1-session delay

    if mode == "session":
        tip_r = close["TIP"].pct_change()
        ief_r = close["IEF"].pct_change()
    elif mode == "overnight":
        tip_r = opn["TIP"] / close["TIP"].shift(1) - 1.0    # close -> next open
        ief_r = opn["IEF"] / close["IEF"].shift(1) - 1.0
    elif mode == "intraday":
        tip_r = close["TIP"] / opn["TIP"] - 1.0             # open -> close
        ief_r = close["IEF"] / opn["IEF"] - 1.0
    else:
        raise ValueError(mode)

    gross = wdaily.abs()
    book = wdaily * (tip_r - ief_r)                        # duration-matched spread
    cost = gross.diff().abs().fillna(gross) * (cost_bps / 1e4) * cost_multiplier
    if mode == "overnight":
        cost = cost + gross * (overnight_extra_bps / 1e4) / 5.0
    net = (book - cost).fillna(0.0)
    eq = (1.0 + net).cumprod()

    return Result(name=mode, equity=eq, stats=summarize(eq, net),
                  overnight=net if mode == "overnight" else None)


def summarize(eq: pd.Series, net: pd.Series | None = None) -> dict:
    eq = eq.dropna()
    if len(eq) < 20:
        return {"cagr": float("nan"), "max_drawdown": float("nan"),
                "worst_day": float("nan"), "worst_month": float("nan"),
                "recovery_months": float("nan"), "n_days": len(eq)}
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    cagr = eq.iloc[-1] ** (1.0 / yrs) - 1.0 if eq.iloc[-1] > 0 else -1.0
    peak = eq.cummax()
    dd = eq / peak - 1.0
    mdd = float(dd.min())
    # recovery
    trough_i = dd.idxmin()
    after = eq.loc[trough_i:]
    rec = after[after >= eq.loc[:trough_i].max()]
    rec_m = ((rec.index[0] - trough_i).days / 30.44) if len(rec) else float("nan")
    r = net if net is not None else eq.pct_change()
    r = r.dropna()
    worst_day = float(r.min()) if len(r) else float("nan")
    m = (1.0 + r).resample("ME").prod() - 1.0
    worst_month = float(m.min()) if len(m) else float("nan")
    return {"cagr": float(cagr), "max_drawdown": mdd,
            "worst_day": worst_day, "worst_month": worst_month,
            "recovery_months": float(rec_m), "n_days": len(eq)}


def beta_to_spy(extras_dir: Path, net: pd.Series) -> float:
    spy = _load_px(extras_dir / "SPY.csv")
    df = pd.DataFrame({"b": net, "m": spy.pct_change()}).dropna()
    if len(df) < 30 or df["m"].var() == 0:
        return float("nan")
    return float(df.cov().iloc[0, 1] / df["m"].var())
