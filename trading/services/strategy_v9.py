"""Strategy V9 — the V8 book with the drawdown-gated correlation up-scale (H33).

V9 is the **paper candidate** that cleared the binding V9 bar in iteration 12 of
the research loop (``docs/v9_research_decision.md``): 55.18% CAGR / 1.6055
Sharpe / −23.51% maxDD against V8's 53.80 / 1.4859 / −25.85, with the bootstrap
gate and the parameter-neighbourhood flatness test passed.  V8 stays the frozen
production default; V9 is never promoted without an explicit user decision.

The book
--------
V9 is V8's selection, regime vote and four beta caps, with **one** change: the
vol target is replaced by a correlation-conditioned gross multiplier that is
switched off while the base book is in a deep drawdown.

At each rebalance decision date ``j`` (the close the signal reads):

* ``rho(j)`` — mean pairwise correlation of the picks' daily returns over the
  ``corr_look`` (60) sessions before ``j``.
* ``m(j) = clip(c_ref / rho(j), lo, hi)`` — the raw up-scale (``c_ref`` 0.28,
  ``lo`` 0.5, ``hi`` 1.10).  Low correlation → more gross; high → less.
* ``expo(j)`` — the four-cap headroom at ``j`` (the product of the four cap
  multipliers, the same path V8's ``cap_scale`` carries).
* ``dd_base(j)`` — the drawdown of the frozen four-cap headline book at the
  close of ``j`` (equity / running max − 1, known at the decision date).
* ``gate(j) = 1{dd_base(j) >= -thr}`` — in a drawdown deeper than ``thr``
  (0.18) the multiplier is pinned to 1.0: the research's ``1 + (pre - 1) *
  gate`` switches the whole deviation off, up-scale and de-gross alike.
* ``m_eff(j) = 1 + (m(j) - 1) * expo(j) * gate(j)``.

Gross is then ``min(G(j) * 3.5 * m_eff(j), lev) * expo(j)`` with ``lev = 3.5 *
hi`` (3.85) and the per-name cap ``lev / top_n``.  ``vol_look = 20`` disables
the vol target (the engine's ``len(look) > 20`` guard), which is the
vol-target-free form iteration 11 selected.

Provenance: ``tools/loop/v9_iter12.py`` (H33 ``t0.18_h1.1``) and
``results/v9_iter12.json``.  ``manage.py backtest_v9`` replays this module over
the CSV panel and must reproduce 55.18 / 1.6055 / −23.51.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from trading.services import strategy_v8 as v8
from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    V8Config,
    V8Panel,
    V8Replay,
    build_signals,
    size_targets,
    sma_votes,
    stats,
    trade_notional,
)

#: The adopted H33 parameters (iteration 12, docs/v9_research_decision.md).
C_REF = 0.28
LO = 0.5
HI = 1.10
THR = 0.18
CORR_LOOK = 60
#: ``lev = 3.5 * hi`` — the gross ceiling the up-scale is allowed to reach.
LEV = 3.50 * HI
#: ``vol_look = 20`` disables the vol target (``len(look) > 20`` is false).
VOL_LOOK = 20


@dataclass(frozen=True)
class V9Config:
    """Every knob V9 has.  Defaults are the adopted H33 configuration."""

    c_ref: float = C_REF
    lo: float = LO
    hi: float = HI
    thr: float = THR
    corr_look: int = CORR_LOOK
    lev: float = LEV
    vol_look: int = VOL_LOOK
    base: V8Config = DEFAULT_V8_CONFIG

    def as_dict(self) -> Dict[str, Any]:
        return {
            "c_ref": self.c_ref,
            "lo": self.lo,
            "hi": self.hi,
            "thr": self.thr,
            "corr_look": self.corr_look,
            "lev": self.lev,
            "vol_look": self.vol_look,
            "base": self.base.as_dict(),
        }


DEFAULT_V9_CONFIG = V9Config()


# ------------------------------------------------------------------ multiplier
def correlation_at(
    returns: pd.DataFrame,
    picks: Sequence[str],
    j: int,
    look: int = CORR_LOOK,
) -> Optional[float]:
    """Mean pairwise correlation of ``picks`` over the ``look`` sessions before row ``j``.

    ``None`` when fewer than two picks have a full window — the caller then
    leaves the multiplier at 1.0, exactly as the research script does.
    """

    names = [t for t in picks if t in returns.columns]
    if len(names) < 2:
        return None
    window = returns.iloc[max(0, j - look) : j][names].dropna(axis=1)
    if window.shape[1] < 2:
        return None
    cm = window.corr().to_numpy()
    iu = np.triu_indices(cm.shape[0], 1)
    c = float(np.nanmean(cm[iu]))
    return c if np.isfinite(c) else None


def multiplier(
    rho: Optional[float],
    expo: float,
    dd_base: float,
    config: V9Config = DEFAULT_V9_CONFIG,
) -> float:
    """``m_eff = 1 + (m - 1) * expo * gate`` with ``m = clip(c_ref / rho, lo, hi)``.

    ``gate = 1{dd_base >= -thr}``: in a drawdown deeper than ``thr`` the
    multiplier is pinned to 1.0 — the research's ``1 + (pre - 1) * gate``
    switches the whole deviation off, up-scale and de-gross alike.  A missing
    correlation leaves the multiplier at 1.0; a negative one clips to ``lo``
    (the research's ``np.clip(c_ref / rho, lo, hi)``), which de-grosses the book.
    """

    if rho is None or not np.isfinite(rho):
        return 1.0
    with np.errstate(divide="ignore", invalid="ignore"):
        m = float(np.clip(config.c_ref / rho, config.lo, config.hi))
    gate = 1.0 if dd_base >= -config.thr else 0.0
    return 1.0 + (m - 1.0) * float(expo) * gate


def gross_at(
    regime: float,
    m_eff: float,
    expo: float,
    config: V9Config = DEFAULT_V9_CONFIG,
) -> float:
    """``min(min(G * 3.5 * m_eff, lev) * expo, lev)`` — the research engine's order."""

    gross = min(float(regime) * config.base.gross_ceiling * float(m_eff), config.lev)
    return min(gross * float(expo), config.lev)


# ---------------------------------------------------------------------- replay
@dataclass
class V9Replay:
    """The result of replaying V9 over a panel."""

    equity: pd.Series
    plans: Dict[pd.Timestamp, Dict[str, float]]
    info: Dict[str, Any]
    #: The frozen four-cap V8 book the multiplier is conditioned on.
    base: V8Replay
    #: ``m_eff`` at each decision date.
    multiplier: pd.Series
    #: Mean pairwise pick correlation at each decision date (missing → 1.0).
    rho: pd.Series
    #: Drawdown of the base book at each decision date.
    dd_base: pd.Series
    #: Four-cap headroom at each decision date.
    expo: pd.Series

    def returns(self) -> pd.Series:
        return self.equity.pct_change(fill_method=None).iloc[1:]

    def sample_returns(self, start: Optional[str] = None) -> pd.Series:
        if start is None:
            return self.returns()
        window = self.equity.loc[pd.Timestamp(start) :]
        return window.pct_change(fill_method=None).iloc[1:]


def replay_v9(
    panel: V8Panel,
    references: Mapping[str, pd.Series],
    config: V9Config = DEFAULT_V9_CONFIG,
    start: Optional[str] = None,
    strict: bool = True,
) -> V9Replay:
    """Replay V9 over ``panel``: V8's picks, V9's gross.

    The picks are read from the base replay's plans — selection does not depend
    on gross, so the two books hold the same names on the same sessions and the
    only difference is the size of the position.
    """

    base = v8.replay(panel, references, config.base, start=start, strict=strict)
    dates = panel.dates
    n = len(dates)
    close = panel.close
    volume = panel.volume
    signals = build_signals(panel, config.base)
    ret = signals["ret"]
    regime = sma_votes(references["SPY"], config.base.windows).fillna(0.0).clip(0.0, 1.0)

    i0 = 0
    if start is not None:
        i0 = int(np.searchsorted(dates.values, np.datetime64(pd.Timestamp(start))))

    cols = list(close.columns)
    colpos = {t: k for k, t in enumerate(cols)}
    close_n = close.to_numpy(float)
    ret_n = ret.to_numpy(float)
    regime_n = regime.to_numpy(float)
    cap_arr = (
        base.cap_scale.to_numpy(float)
        if base.cap_scale is not None
        else np.ones(n, dtype=float)
    )

    # dd_base: the drawdown of the frozen four-cap headline book at the close of
    # the decision date, measured on the sample return series (the research's
    # ``(1 + base).cumprod()``), so the running max starts at the first sample
    # session rather than at the panel's warmup.
    base_ret = base.sample_returns(start)
    eqb = (1.0 + base_ret).cumprod()
    ddb = eqb / eqb.cummax() - 1.0
    dd_arr = ddb.reindex(dates).fillna(0.0).to_numpy(float)

    positions: Dict[str, float] = {}
    cash = 1.0
    equity = np.ones(n)
    gross_hist: List[float] = []
    fill_lev: List[float] = []
    turnover = 0.0
    rebalances = 0
    plans: Dict[pd.Timestamp, Dict[str, float]] = {}
    mult: Dict[pd.Timestamp, float] = {}
    rho_hist: Dict[pd.Timestamp, float] = {}
    dd_hist: Dict[pd.Timestamp, float] = {}
    expo_hist: Dict[pd.Timestamp, float] = {}
    gated = 0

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
        if config.base.financing > 0 and i > 0:
            leverage = sum(positions.values()) / max(pv, 1e-9) - 1.0
            if leverage > 0:
                fee = pv * leverage * config.base.financing / 252.0
                cash -= fee
                pv -= fee
        equity[i] = pv

        if i < max(config.base.warmup, i0 + 1):
            continue
        if (i - i0 - 1) % config.base.rebal != 0:
            continue
        j = i - 1
        if j < config.base.warmup:
            continue

        plan = base.plans.get(dates[j])
        if not plan:
            continue
        picks = list(plan)

        rho_j = correlation_at(ret, picks, j, config.corr_look)
        expo_j = float(cap_arr[j]) if np.isfinite(cap_arr[j]) else 1.0
        dd_j = float(dd_arr[j])
        m_eff = multiplier(rho_j, expo_j, dd_j, config)
        g = float(regime_n[j]) if np.isfinite(regime_n[j]) else 0.5
        gross = gross_at(g, m_eff, expo_j, config)

        equal = 1.0 / len(picks)
        max_name = config.lev / config.base.top_n
        weights = {t: float(min(equal * gross, max_name)) for t in picks}

        plans[dates[j]] = dict(weights)
        mult[dates[j]] = m_eff
        dd_hist[dates[j]] = dd_j
        expo_hist[dates[j]] = expo_j
        if rho_j is not None:
            rho_hist[dates[j]] = rho_j
        if dd_j < -config.thr:
            gated += 1

        planned = size_targets(
            decision_positions, equity[j], weights, config.base.cost_bps, config.lev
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
        net = pv - traded * config.base.cost_bps / 1e4
        if not np.isfinite(net) or net <= 0:
            if strict:
                raise ValueError(f"nonpositive equity on {day.date()}")
            continue
        positions, equity[i], cash = target, net, net - sum(target.values())

        turnover += traded / pv
        rebalances += 1
        gross_hist.append(float(sum(weights.values())))
        fill_lev.append(sum(positions.values()) / equity[i])

    eq = pd.Series(equity, index=dates)
    info = {
        "rebalances": rebalances,
        "avg_gross": float(np.mean(gross_hist)) if gross_hist else 0.0,
        "turnover_per_rebal": turnover / max(1, rebalances),
        "avg_lev": float(np.mean(fill_lev)) if fill_lev else 0.0,
        "peak_lev": float(np.max(fill_lev)) if fill_lev else 0.0,
        "over_cap_fills": int((np.asarray(fill_lev) > config.lev + 1e-12).sum()),
        "gated_rebalances": gated,
        "universe": len(cols),
        "sessions": n,
    }
    return V9Replay(
        equity=eq,
        plans=plans,
        info=info,
        base=base,
        multiplier=pd.Series(mult).sort_index(),
        rho=pd.Series(rho_hist).sort_index(),
        dd_base=pd.Series(dd_hist).sort_index(),
        expo=pd.Series(expo_hist).sort_index(),
    )


__all__ = [
    "C_REF",
    "CORR_LOOK",
    "DEFAULT_V9_CONFIG",
    "HI",
    "LEV",
    "LO",
    "THR",
    "V9Config",
    "V9Replay",
    "VOL_LOOK",
    "correlation_at",
    "gross_at",
    "multiplier",
    "replay_v9",
    "stats",
]
