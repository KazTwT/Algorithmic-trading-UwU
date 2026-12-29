"""Strategy V8 — the cross-sectional momentum book the audit published.

This module is the **single source of truth** for V8.  The live engine
(``trading/services/engine_v8.py``) and the backtest
(``manage.py backtest_v8``) both call :func:`replay` and :func:`select` from
here, so a backtest number and a live plan can never drift apart: they are the
same arithmetic over the same panel.

The book
--------
* **Signal** — a 60-session t-stat of daily returns
  (``mean/std * sqrt(60)``), z-scored across the universe each session.  It is
  the only *risk-adjusted* signal in the research set; every raw-momentum
  variant tested collapsed at this configuration (Addendum 35 §35.6).
* **Eligibility** — close above its own 200-session SMA, 60-session median
  dollar volume above ``min_dollar_vol``, positive ATR, positive volume.
* **Selection** — top ``top_n`` by signal, with a ``rank_buffer`` keep rule so
  an incumbent is not churned out while it is still inside the top 40.
* **Regime** — the fraction of 11 SMA windows (10..300 sessions) in which SPY
  closes above its own average.  Continuous, not binary: the vote is a gross
  multiplier in ``[0, 1]``.
* **Vol target** — 60-session realised vol of the equal-weight picks, scaled to
  ``target_vol`` and clipped to ``[0.2, gross_ceiling]``.
* **Caps** — four beta caps (SPY 0.95, QQQ-residual 1.25, HYG-residual 0.75,
  IWM-residual 0.50) each multiply gross by ``min(1, cap/beta)``.  The caps are
  what turn a 62% CAGR / -59% drawdown book into a 53.8% / -25.9% one.
* **Ceiling** — gross never exceeds ``gross_ceiling`` (3.50x).  The realised
  average is ~1.49x because the regime vote and the vol target spend most of
  their time cutting it down.

Provenance: ``tmp/audit_rebuild.py`` (Addendum 33) reproduces the headline
bit-for-bit; ``results/audit_decomp.json`` (Addendum 35) decomposes it.  The
constants below are copied from that script and must not be tuned here — the
sweep in Addendum 34 found the surface flat and every neighbour worse.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

#: Sessions of history required before the first decision.  The 300-session
#: regime window is the binding constraint; 260 is the audit's warmup.
WARMUP = 260

#: The backtest's first decision session.  The rebalance grid is anchored here
#: (``(i - i0 - 1) % rebal == 0``), so a replay that starts later has to recover
#: the same phase or it trades on the wrong sessions.
REBAL_ANCHOR = "2017-01-03"

#: The 11 SMA windows whose votes form the regime multiplier.
REGIME_WINDOWS: Tuple[int, ...] = (10, 30, 60, 100, 125, 150, 175, 200, 225, 250, 300)

#: The four beta caps, in application order.  The first is the book's own beta
#: against SPY; the rest are betas against each reference's residual vs SPY.
CAPS: Tuple[Tuple[str, float], ...] = (
    ("SPY", 0.95),
    ("QQQ", 1.25),
    ("HYG", 0.75),
    ("IWM", 0.50),
)

#: Tickers the engine must be able to price to compute the caps and the regime.
REFERENCE_TICKERS: Tuple[str, ...] = ("SPY", "QQQ", "HYG", "IWM")

#: Index-membership tickers whose stored price series is filed under a different
#: symbol (renames and ticker changes).  The survivorship mask is keyed on the
#: index's own ticker, so it has to be translated to the panel's column name.
PRICE_ALIASES: Dict[str, str] = {
    "ABC": "COR",
    "ANTM": "ELV",
    "BK": "BNY",
    "BLL": "BALL",
    "FLT": "CPAY",
    "JEC": "J",
    "MMC": "MRSH",
    "PKI": "RVTY",
    "RE": "EG",
    "TMK": "GL",
}

#: Names whose stored series is not a tradable price series, so a signal
#: computed on them is fiction.  ``ABMD`` is the only one: its tail is a stale
#: flat print at the J&J acquisition price (381.02 on zero volume from
#: 2022-12-22), which would rank as a zero-volatility winner.  The audit excludes
#: it explicitly; excluding it here keeps the live engine and the backtest on
#: the same universe instead of leaving the difference in a throwaway script.
EXCLUDED_TICKERS: Tuple[str, ...] = ("ABMD",)


@dataclass(frozen=True)
class V8Config:
    """Every knob the book has.  Defaults are the published configuration."""

    top_n: int = 4
    rank_buffer: int = 40
    rebal: int = 5
    vol_look: int = 60
    target_vol: float = 0.99
    look: int = 85
    min_dollar_vol: float = 1e8
    windows: Tuple[int, ...] = REGIME_WINDOWS
    gross_ceiling: float = 3.50
    #: The caps are derived from a book run at this ceiling, not at
    #: ``gross_ceiling``.  The audit derives them from the 2.50x stage-1 book
    #: and applies them to both the 2.50x and 3.50x runs; deriving them from the
    #: 3.50x book inflates every beta by 3.50/2.50 and the caps then bind far
    #: too hard (38.2%% CAGR instead of 53.8%%).
    cap_reference_ceiling: float = 2.50
    signal_window: int = 60
    warmup: int = WARMUP
    cost_bps: float = 2.5
    financing: float = 0.025
    caps: Tuple[Tuple[str, float], ...] = CAPS

    def as_dict(self) -> Dict[str, Any]:
        return {
            "top_n": self.top_n,
            "rank_buffer": self.rank_buffer,
            "rebal": self.rebal,
            "vol_look": self.vol_look,
            "target_vol": self.target_vol,
            "look": self.look,
            "min_dollar_vol": self.min_dollar_vol,
            "windows": list(self.windows),
            "gross_ceiling": self.gross_ceiling,
            "cap_reference_ceiling": self.cap_reference_ceiling,
            "signal_window": self.signal_window,
            "warmup": self.warmup,
            "cost_bps": self.cost_bps,
            "financing": self.financing,
            "caps": [list(c) for c in self.caps],
        }


DEFAULT_V8_CONFIG = V8Config()


# --------------------------------------------------------------------- panel
@dataclass
class V8Panel:
    """A rectangular daily panel.  ``close``/``volume`` are date x ticker."""

    close: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    volume: pd.DataFrame
    #: Optional survivorship mask; ``None`` means "every column is a member on
    #: every date", which is what the live engine uses (it only ever sees the
    #: names that exist today).
    member: Optional[pd.DataFrame] = None

    @property
    def dates(self) -> pd.DatetimeIndex:
        return self.close.index

    @property
    def tickers(self) -> List[str]:
        return list(self.close.columns)

    def membership(self) -> pd.DataFrame:
        if self.member is not None:
            frame = self.member
        else:
            frame = pd.DataFrame(True, index=self.close.index, columns=self.close.columns)
        excluded = [t for t in EXCLUDED_TICKERS if t in frame.columns]
        if excluded:
            frame = frame.copy()
            frame[excluded] = False
        return frame


# ------------------------------------------------------------------- signals
def zscore(frame: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional z-score per row."""

    return frame.sub(frame.mean(axis=1), axis=0).div(
        frame.std(axis=1).replace(0, np.nan), axis=0
    )


def build_signals(panel: V8Panel, config: V8Config = DEFAULT_V8_CONFIG) -> Dict[str, pd.DataFrame]:
    """Return ``comp``/``sma200``/``dollar_vol``/``atr_pct``/``ret`` frames."""

    close, high, low, volume = panel.close, panel.high, panel.low, panel.volume
    ret = close.pct_change(fill_method=None)
    prev = close.shift()
    tr = pd.DataFrame(
        np.fmax(
            np.fmax((high - low).to_numpy(float), (high - prev).abs().to_numpy(float)),
            (low - prev).abs().to_numpy(float),
        ),
        index=close.index,
        columns=close.columns,
    )
    atr14 = tr.rolling(14).mean()
    window = config.signal_window
    tstat = (
        ret.rolling(window).mean()
        / ret.rolling(window).std().replace(0, np.nan)
        * np.sqrt(window)
    )
    member = panel.member
    comp = zscore(tstat if member is None else tstat.where(member))
    return {
        "comp": comp,
        "sma200": close.rolling(200).mean(),
        "dollar_vol": (close * volume).rolling(60).median(),
        "atr_pct": atr14 / close,
        "ret": ret,
    }


def sma_votes(spy: pd.Series, windows: Sequence[int] = REGIME_WINDOWS) -> pd.Series:
    """Fraction of the SMA windows in which ``spy`` closes above its average."""

    votes = []
    for n in windows:
        ma = spy.rolling(n).mean()
        votes.append((spy > ma).astype(float).where(ma.notna()))
    return sum(votes) / float(len(windows))


# --------------------------------------------------------------- beta plumbing
def beta_path(book_ret: pd.Series, ref_ret: pd.Series, look: int = 85) -> pd.Series:
    """Rolling beta of the book's returns against a reference's returns."""

    b = book_ret.rolling(look).cov(ref_ret) / ref_ret.rolling(look).var()
    return b.replace([np.inf, -np.inf], np.nan)


def residual(price: pd.Series, spy_ret: pd.Series, look: int = 85) -> pd.Series:
    """Reference return with its SPY beta stripped out."""

    r = price.pct_change()
    b = r.rolling(look).cov(spy_ret) / spy_ret.rolling(look).var()
    return (r - b * spy_ret).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def cap_multiplier(beta: pd.Series, cap: float, index: pd.Index) -> np.ndarray:
    """``min(1, cap/beta)`` per date; 1.0 where beta is unknown or non-positive."""

    arr = beta.reindex(index).to_numpy(dtype=float)
    out = np.ones(len(arr), dtype=float)
    ok = np.isfinite(arr) & (arr > 1e-6)
    out[ok] = np.minimum(1.0, cap / arr[ok])
    return out


def cap_paths(
    book_ret: pd.Series,
    references: Mapping[str, pd.Series],
    index: pd.Index,
    config: V8Config = DEFAULT_V8_CONFIG,
) -> List[np.ndarray]:
    """The four cap multipliers, aligned to ``index``."""

    spy_ret = references["SPY"].pct_change()
    paths: List[np.ndarray] = []
    for k, (ticker, cap) in enumerate(config.caps):
        if k == 0:
            beta = beta_path(book_ret, spy_ret, config.look)
        else:
            beta = beta_path(book_ret, residual(references[ticker], spy_ret, config.look), config.look)
        paths.append(cap_multiplier(beta, cap, index))
    return paths


# ------------------------------------------------------------------ selection
@dataclass
class V8Selection:
    """One session's target book, before sizing."""

    picks: List[str]
    weights: Dict[str, float]
    gross: float
    regime: float
    vol_scale: float
    cap_scale: float
    realised_vol: Optional[float]
    ranked: List[str] = field(default_factory=list)

    @property
    def gross_weight(self) -> float:
        return float(sum(self.weights.values()))


def select(
    panel: V8Panel,
    signals: Mapping[str, pd.DataFrame],
    regime: pd.Series,
    j: int,
    held: Iterable[str] = (),
    config: V8Config = DEFAULT_V8_CONFIG,
    cap_scale: float = 1.0,
) -> V8Selection:
    """Pick the target book for panel row ``j``.

    ``held`` is the current book; the ``rank_buffer`` keep rule uses it so an
    incumbent inside the top 40 is not sold just to buy the same name back.
    """

    close = panel.close
    volume = panel.volume
    comp = signals["comp"]
    sma200 = signals["sma200"]
    dollar_vol = signals["dollar_vol"]
    atr_pct = signals["atr_pct"]
    ret = signals["ret"]
    member = panel.membership()

    g = float(regime.iloc[j]) if np.isfinite(regime.iloc[j]) else 0.5
    gross = g

    row = comp.iloc[j]
    eligible = (
        row.notna()
        & (close.iloc[j] > sma200.iloc[j])
        & (dollar_vol.iloc[j] > config.min_dollar_vol)
        & (atr_pct.iloc[j] > 0)
        & (volume.iloc[j] > 0)
        & member.iloc[j]
    )
    ranked = list(row[eligible].sort_values(ascending=False).index)

    held_list = [t for t in held if t in ranked[: config.rank_buffer]]
    fresh = [t for t in ranked[: config.top_n] if t not in held_list]
    picks = (held_list + fresh)[: config.top_n]

    if not picks:
        return V8Selection(
            picks=[],
            weights={},
            gross=0.0,
            regime=g,
            vol_scale=0.0,
            cap_scale=cap_scale,
            realised_vol=None,
            ranked=ranked,
        )

    equal = 1.0 / len(picks)
    look = ret.iloc[max(0, j - config.vol_look) : j][picks]
    vol_scale = 1.0
    realised: Optional[float] = None
    if look.shape[0] > 20:
        arr = look.to_numpy(float)
        if np.isfinite(arr).all():
            rv = float((arr @ np.full(len(picks), equal)).std(ddof=1) * np.sqrt(252.0))
            if np.isfinite(rv) and rv > 1e-6:
                realised = rv
                vol_scale = float(np.clip(config.target_vol / rv, 0.2, config.gross_ceiling))
                gross *= vol_scale

    gross = min(gross, config.gross_ceiling)
    gross = min(gross * cap_scale, config.gross_ceiling)

    per_name_cap = config.gross_ceiling / config.top_n
    weights = {
        t: float(min(equal * gross, per_name_cap)) for t in picks
    }
    return V8Selection(
        picks=picks,
        weights=weights,
        gross=float(sum(weights.values())),
        regime=g,
        vol_scale=vol_scale,
        cap_scale=cap_scale,
        realised_vol=realised,
        ranked=ranked,
    )


# --------------------------------------------------------------------- replay
def trade_notional(current: Mapping[str, float], target: Mapping[str, float]) -> float:
    return sum(
        abs(target.get(t, 0.0) - current.get(t, 0.0))
        for t in sorted(set(current) | set(target))
    )


def size_targets(
    current: Mapping[str, float],
    portfolio_value: float,
    weights: Mapping[str, float],
    cost_bps: float,
    limit: float,
) -> Dict[str, float]:
    """Dollar targets that leave enough cash to pay the trade's own cost."""

    if (
        not np.isfinite(portfolio_value)
        or portfolio_value <= 0
        or limit <= 0
        or any(w < 0 for w in weights.values())
        or sum(weights.values()) > limit + 1e-12
    ):
        raise ValueError("invalid equity or target weights")
    net = portfolio_value
    for _ in range(12):
        target = {t: net * float(w) for t, w in weights.items() if w > 0}
        after_fee = portfolio_value - trade_notional(current, target) * cost_bps / 1e4
        if abs(after_fee - net) <= 1e-13 * portfolio_value:
            return target
        net = after_fee
    raise ValueError("cannot size net of costs")


@dataclass
class V8Replay:
    """The result of replaying the book over a panel."""

    equity: pd.Series
    plans: Dict[pd.Timestamp, Dict[str, float]]
    info: Dict[str, Any]
    #: The combined cap multiplier per session (``np.prod`` of the four cap
    #: paths), aligned to the panel index.  ``None`` when ``apply_caps=False``.
    #: The live engine reads the decision bar's multiplier from here rather
    #: than recomputing it: the caps are derived from the *pass-1* replay
    #: (uncapped, at ``cap_reference_ceiling``), not from the capped book.
    cap_scale: Optional[pd.Series] = None

    def returns(self) -> pd.Series:
        return self.equity.pct_change(fill_method=None).iloc[1:]

    def sample_returns(self, start: Optional[str] = None) -> pd.Series:
        """Returns from ``start`` onward, matching the audit's slicing.

        ``equity.loc[start:]`` then ``pct_change().iloc[1:]`` -- the first
        session inside the window has no return of its own, so the series
        begins one session later.  The cap paths are derived from this series,
        which is why the window matters: a beta path built from the full panel
        is already warm on day one of the sample, while the audit's is not.
        """

        if start is None:
            return self.returns()
        window = self.equity.loc[pd.Timestamp(start) :]
        return window.pct_change(fill_method=None).iloc[1:]


def replay(
    panel: V8Panel,
    references: Mapping[str, pd.Series],
    config: V8Config = DEFAULT_V8_CONFIG,
    start: Optional[str] = None,
    strict: bool = True,
    apply_caps: bool = True,
) -> V8Replay:
    """Replay the book over ``panel`` and return the equity curve.

    ``references`` must contain SPY/QQQ/HYG/IWM aligned to ``panel.dates``.
    ``strict`` raises on a mid-life data gap (the backtest); ``strict=False``
    drops the position to cash instead (the live engine, where a hole in one
    name must not stop the book).
    """

    dates = panel.dates
    n = len(dates)
    close = panel.close
    volume = panel.volume
    signals = build_signals(panel, config)
    ret = signals["ret"]
    regime = sma_votes(references["SPY"], config.windows).fillna(0.0).clip(0.0, 1.0)

    i0 = 0
    if start is not None:
        i0 = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(start))))

    cols = list(close.columns)
    colpos = {t: k for k, t in enumerate(cols)}
    close_n = close.to_numpy(float)
    ret_n = ret.to_numpy(float)
    regime_n = regime.to_numpy(float)

    # The caps need the book's own return series, which only exists after a
    # first pass.  Pass 1 runs uncapped; pass 2 re-runs with the caps derived
    # from pass 1's returns.  That is exactly what the audit does.
    if apply_caps:
        reference_config = replace(config, gross_ceiling=config.cap_reference_ceiling)
        first = replay(
            panel, references, reference_config, start=start, strict=strict, apply_caps=False
        )
        book_ret = first.sample_returns(start)
        paths = cap_paths(book_ret, references, dates, config)
        cap_arr = np.prod(np.vstack(paths), axis=0)
        cap_series: Optional[pd.Series] = pd.Series(cap_arr, index=dates)
    else:
        cap_arr = np.ones(n, dtype=float)
        cap_series = None

    positions: Dict[str, float] = {}
    cash = 1.0
    equity = np.ones(n)
    gross_hist: List[float] = []
    fill_lev: List[float] = []
    turnover = 0.0
    rebalances = 0
    plans: Dict[pd.Timestamp, Dict[str, float]] = {}

    for i in range(n):
        decision_positions = dict(positions)
        if i > 0:
            marked: Dict[str, float] = {}
            for ticker, dollars in positions.items():
                k = colpos[ticker]
                price, change = close_n[i, k], ret_n[i, k]
                if np.isfinite(price) and price > 0 and np.isfinite(change) and change > -1:
                    marked[ticker] = dollars * (1.0 + change)
                    continue
                if strict:
                    future = close_n[i + 1 :, k]
                    if (np.isfinite(future) & (future > 0)).any():
                        raise ValueError(f"{ticker}: mid-life data gap on {dates[i].date()}")
                cash += dollars
            positions = marked

        pv = cash + sum(positions.values())
        if config.financing > 0 and i > 0:
            leverage = sum(positions.values()) / max(pv, 1e-9) - 1.0
            if leverage > 0:
                fee = pv * leverage * config.financing / 252.0
                cash -= fee
                pv -= fee
        equity[i] = pv

        if i < max(config.warmup, i0 + 1):
            continue
        if (i - i0 - 1) % config.rebal != 0:
            continue
        j = i - 1
        if j < config.warmup:
            continue

        selection = select(
            panel,
            signals,
            regime,
            j,
            held=positions.keys(),
            config=config,
            cap_scale=float(cap_arr[j]) if np.isfinite(cap_arr[j]) else 1.0,
        )
        if not selection.picks:
            continue
        plans[dates[j]] = dict(selection.weights)

        planned = size_targets(
            decision_positions, equity[j], selection.weights, config.cost_bps, config.gross_ceiling
        )

        day = dates[i]
        for ticker in set(positions) | set(planned):
            price = close.at[day, ticker]
            vol = volume.at[day, ticker]
            if not (np.isfinite(price) and price > 0 and np.isfinite(vol) and vol > 0):
                if strict:
                    raise ValueError(f"{ticker}: invalid fill on {day.date()}")
                planned.pop(ticker, None)
        target = {
            t: d * (close.at[day, t] / close.at[dates[j], t]) for t, d in planned.items()
        }
        traded = trade_notional(positions, target)
        net = pv - traded * config.cost_bps / 1e4
        if not np.isfinite(net) or net <= 0:
            if strict:
                raise ValueError(f"nonpositive equity on {day.date()}")
            continue
        positions, equity[i], cash = target, net, net - sum(target.values())

        turnover += traded / pv
        rebalances += 1
        gross_hist.append(selection.gross_weight)
        fill_lev.append(sum(positions.values()) / equity[i])

    eq = pd.Series(equity, index=dates)
    info = {
        "rebalances": rebalances,
        "avg_gross": float(np.mean(gross_hist)) if gross_hist else 0.0,
        "turnover_per_rebal": turnover / max(1, rebalances),
        "avg_lev": float(np.mean(fill_lev)) if fill_lev else 0.0,
        "peak_lev": float(np.max(fill_lev)) if fill_lev else 0.0,
        "over_cap_fills": int((np.asarray(fill_lev) > config.gross_ceiling + 1e-12).sum()),
        "universe": len(cols),
        "sessions": n,
    }
    return V8Replay(equity=eq, plans=plans, info=info, cap_scale=cap_series)


# -------------------------------------------------------------------- metrics
def stats(returns: pd.Series) -> Dict[str, Any]:
    """CAGR / Sharpe / max drawdown / vol, annualised on 252 sessions."""

    r = returns.dropna()
    if r.empty:
        return {"cagr": 0.0, "sharpe": 0.0, "maxdd": 0.0, "vol": 0.0, "n": 0}
    eq = (1.0 + r).cumprod()
    years = len(r) / 252.0
    # The curve starts at 1.0 before the first return, so the opening equity is
    # a peak too: a window that opens at its high must count the drop from it
    # (a slice of the published book that starts at the 2021 high is -25.85%,
    # not the -24.70% measured from the second session).
    peak = eq.cummax().clip(lower=1.0)
    return {
        "cagr": float(eq.iloc[-1] ** (1.0 / years) - 1.0),
        "sharpe": float(r.mean() / r.std() * np.sqrt(252.0)),
        "maxdd": float((eq / peak - 1.0).min()),
        "vol": float(r.std() * np.sqrt(252.0)),
        "n": int(len(r)),
        "start": str(r.index[0].date()),
        "end": str(r.index[-1].date()),
        "final_100k": float(100_000.0 * eq.iloc[-1]),
    }


__all__ = [
    "CAPS",
    "DEFAULT_V8_CONFIG",
    "EXCLUDED_TICKERS",
    "PRICE_ALIASES",
    "REFERENCE_TICKERS",
    "REGIME_WINDOWS",
    "REBAL_ANCHOR",
    "V8Config",
    "V8Panel",
    "V8Replay",
    "V8Selection",
    "WARMUP",
    "beta_path",
    "build_signals",
    "cap_multiplier",
    "cap_paths",
    "replay",
    "residual",
    "select",
    "size_targets",
    "sma_votes",
    "stats",
    "trade_notional",
    "zscore",
]
