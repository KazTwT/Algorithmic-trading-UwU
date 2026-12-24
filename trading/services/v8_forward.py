"""Pre-registered V8 forward-test evaluation (``docs/v8_forward_test.md``).

The forward test was pre-registered on 2026-12-24: two candidates, a fixed
window, fixed evaluation dates and a fixed decision bar.  This module is the
mechanical reading of that document, so the decision is arithmetic rather than
a judgement call made after seeing the data.

The rule that matters most is the one that refuses to look: before the interim
date (126 forward sessions) :func:`evaluate_forward` returns ``not_due`` and
computes no forward statistic at all.  A partial window is not evidence.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional, Sequence

import numpy as np
import pandas as pd

from trading.services.strategy_v8 import REBAL_ANCHOR, stats

#: First live V8 cycle (``v8_decay.V8_LIVE_START``); the forward window starts here.
FORWARD_START = date(2026, 12, 21)
INTERIM_SESSIONS = 126
DECISION_SESSIONS = 252
INTERIM_DATE = date(2027, 6, 23)
DECISION_DATE = date(2027, 12, 21)

#: The candidate knob: ``V8Config.rebal`` 7 against the incumbent 5.
REBAL_CANDIDATE = 7

#: Decision bar (docs/v8_forward_test.md, "Decision rule").
CLOSE_DSHARPE = -0.30
CLOSE_CAGR_TRAIL_PP = 5.0
LIVE_SHARPE_REVIEW = 0.75

#: The same bootstrap the sweep used (``tmp/sweep_audit2.py::paired_boot``,
#: ``results/audit_sweep.json``): 2,000 draws, mean block 20, seed 20260101.
#: With these the harness reproduces the published rebal-7 read exactly
#: (dSharpe +0.1065, p5 -0.1725, P(>0) 0.7325 on the 2,260-session sample).
N_BOOT = 2000
MEAN_BLOCK = 20
SEED = 20260101

STAGE_NOT_DUE = "not_due"
STAGE_INTERIM = "interim"
STAGE_DECISION = "decision"

VERDICT_NOT_DUE = "not_due"
VERDICT_RECORDED = "recorded"
VERDICT_ADOPT = "adopt"
VERDICT_CLOSE = "close"
VERDICT_CANDIDATE = "candidate"
VERDICT_REVIEW = "review"
VERDICT_HOLD = "hold"
VERDICT_INSUFFICIENT = "insufficient_data"


def forward_sessions(dates: Sequence[Any]) -> int:
    """Panel sessions on or after ``FORWARD_START``."""

    idx = pd.DatetimeIndex(dates)
    if idx.empty:
        return 0
    return int((idx >= pd.Timestamp(FORWARD_START)).sum())


def stage_for(sessions: int) -> str:
    """Which read the session count allows: none, the interim, or the decision."""

    if sessions >= DECISION_SESSIONS:
        return STAGE_DECISION
    if sessions >= INTERIM_SESSIONS:
        return STAGE_INTERIM
    return STAGE_NOT_DUE


def stationary_idx(
    n: int,
    rng: np.random.Generator,
    mean_block: float = MEAN_BLOCK,
    *,
    length: Optional[int] = None,
) -> np.ndarray:
    """Draw ``length`` indices from a circular history of ``n`` observations."""

    length = n if length is None else length
    if n < 1 or length < 1 or not np.isfinite(mean_block) or mean_block < 1:
        raise ValueError("Require positive history, path length and mean block >= 1")
    p = 1.0 / mean_block
    idx = np.empty(length, dtype=np.int64)
    i = rng.integers(0, n)
    for k in range(length):
        if k == 0 or rng.random() < p:
            i = rng.integers(0, n)
        else:
            i = (i + 1) % n
        idx[k] = i
    return idx


def _sharpe(x: np.ndarray) -> float:
    s = x.std()
    return float(x.mean() / s * np.sqrt(252.0)) if s > 0 else 0.0


def paired_bootstrap(
    ra: pd.Series,
    rb: pd.Series,
    n_boot: int = N_BOOT,
    mean_block: float = MEAN_BLOCK,
    seed: int = SEED,
) -> Dict[str, Any]:
    """Paired stationary block bootstrap of the Sharpe difference (a - b).

    ``evaluate_forward`` passes the candidate first, so ``dsharpe`` is
    candidate minus incumbent -- the sweep's convention (rebal 7: +0.1065).
    """

    a, b = ra.align(rb, join="inner")
    x = a.to_numpy(dtype=float)
    y = b.to_numpy(dtype=float)
    n = len(x)
    if n < 2:
        return {
            "n": n,
            "n_boot": 0,
            "mean_block": mean_block,
            "seed": seed,
            "dsharpe": 0.0,
            "p5": 0.0,
            "p50": 0.0,
            "p95": 0.0,
            "mean": 0.0,
            "p_gt0": 0.0,
        }
    rng = np.random.default_rng(seed)
    d = np.empty(n_boot)
    for k in range(n_boot):
        idx = stationary_idx(n, rng, mean_block=mean_block, length=n)
        d[k] = _sharpe(x[idx]) - _sharpe(y[idx])
    return {
        "n": n,
        "n_boot": n_boot,
        "mean_block": mean_block,
        "seed": seed,
        "dsharpe": round(_sharpe(x) - _sharpe(y), 4),
        "p5": round(float(np.percentile(d, 5)), 4),
        "p50": round(float(np.percentile(d, 50)), 4),
        "p95": round(float(np.percentile(d, 95)), 4),
        "mean": round(float(d.mean()), 4),
        "p_gt0": round(float((d > 0).mean()), 4),
    }


def window_returns(equity: pd.Series, start: date = FORWARD_START) -> pd.Series:
    """Returns inside the forward window: slice, then ``pct_change``."""

    window = pd.Series(equity).loc[pd.Timestamp(start) :]
    return window.pct_change(fill_method=None).dropna()


def sample_returns(
    equity: pd.Series, start: Optional[str] = REBAL_ANCHOR
) -> pd.Series:
    """Returns from ``start`` onward, matching ``V8Replay.sample_returns``.

    The replay's equity curve is flat at 1.0 through the warmup, so a plain
    ``pct_change`` over the whole curve would feed the bootstrap a block of
    zeros that the sweep never had.  The sweep's sample starts at
    ``REBAL_ANCHOR``; the first session inside the window has no return of its
    own, so the series begins one session later.
    """

    eq = pd.Series(equity).dropna()
    if start is None:
        return eq.pct_change(fill_method=None).dropna()
    window = eq.loc[pd.Timestamp(start) :]
    return window.pct_change(fill_method=None).iloc[1:].dropna()


def forward_stats(equity: pd.Series, start: date = FORWARD_START) -> Dict[str, Any]:
    """``stats()`` on the forward-window returns; zeros when the window is empty."""

    r = window_returns(equity, start)
    if len(r) < 2:
        return {"cagr": 0.0, "sharpe": 0.0, "maxdd": 0.0, "vol": 0.0, "n": int(len(r))}
    return stats(r)


def rebal_verdict(
    *,
    boot_p5: float,
    forward_dsharpe: float,
    forward_cagr_inc: float,
    forward_cagr_cand: float,
) -> str:
    """The pre-registered rule for ``rebal 7``.

    Both dSharpe figures are candidate minus incumbent.  Close first: a
    decisive forward-window failure (dSharpe <= -0.30 or a CAGR trail > 5pp)
    closes the candidate whatever the extended-sample bootstrap says.
    Otherwise adopt only if the extended-sample dSharpe p5 clears zero, the
    bar every candidate in the sweep failed.  Otherwise it stays a candidate,
    which is the default.
    """

    trail_pp = (forward_cagr_inc - forward_cagr_cand) * 100.0
    if forward_dsharpe <= CLOSE_DSHARPE or trail_pp > CLOSE_CAGR_TRAIL_PP:
        return VERDICT_CLOSE
    if boot_p5 > 0:
        return VERDICT_ADOPT
    return VERDICT_CANDIDATE


def window_verdict(live_sharpe: Optional[float]) -> str:
    """The 60-day window read: review if the live forward Sharpe < 0.75."""

    if live_sharpe is None:
        return VERDICT_INSUFFICIENT
    return VERDICT_REVIEW if live_sharpe < LIVE_SHARPE_REVIEW else VERDICT_HOLD


def evaluate_forward(
    inc_equity: pd.Series,
    cand_equity: pd.Series,
    *,
    live_returns: Optional[pd.Series] = None,
    start: Optional[str] = REBAL_ANCHOR,
    n_boot: int = N_BOOT,
    seed: int = SEED,
) -> Dict[str, Any]:
    """Apply the pre-registered rule to two full-panel equity curves.

    ``inc_equity`` is the incumbent book's replay equity and ``cand_equity``
    the ``rebal 7`` replay over the same panel.  Both are full-panel curves:
    the caps are estimated on full history and the forward window is only the
    evaluation slice.  The extended-sample bootstrap runs on the sweep's own
    sample -- returns from ``start`` (``REBAL_ANCHOR``) onward, not the flat
    warmup -- so it is the same series the sweep bootstrapped, extended.
    Before the interim date nothing is computed.
    """

    inc = pd.Series(inc_equity).dropna()
    cand = pd.Series(cand_equity).dropna()
    sessions = forward_sessions(inc.index)
    stage = stage_for(sessions)
    report: Dict[str, Any] = {
        "stage": stage,
        "sessions": sessions,
        "interim_sessions": INTERIM_SESSIONS,
        "decision_sessions": DECISION_SESSIONS,
        "sessions_to_interim": max(0, INTERIM_SESSIONS - sessions),
        "sessions_to_decision": max(0, DECISION_SESSIONS - sessions),
        "forward_start": str(FORWARD_START),
        "interim_date": str(INTERIM_DATE),
        "decision_date": str(DECISION_DATE),
        "sample_start": str(start) if start is not None else None,
    }
    if stage == STAGE_NOT_DUE:
        report["verdict"] = VERDICT_NOT_DUE
        return report

    inc_fwd = forward_stats(inc)
    cand_fwd = forward_stats(cand)
    a = window_returns(inc)
    b = window_returns(cand)
    a, b = a.align(b, join="inner")
    # dSharpe is candidate minus incumbent, the sweep's convention: the
    # published rebal-7 figure is +0.1065, and the close rule fires when the
    # candidate trails by 0.30.
    forward_dsharpe = round(
        _sharpe(b.to_numpy(dtype=float)) - _sharpe(a.to_numpy(dtype=float)), 4
    )
    boot = paired_bootstrap(
        sample_returns(cand, start),
        sample_returns(inc, start),
        n_boot=n_boot,
        seed=seed,
    )
    live_sharpe: Optional[float] = None
    if live_returns is not None:
        lr = pd.Series(live_returns).dropna()
        if len(lr) > 1:
            live_sharpe = round(_sharpe(lr.to_numpy(dtype=float)), 4)

    verdict = rebal_verdict(
        boot_p5=boot["p5"],
        forward_dsharpe=forward_dsharpe,
        forward_cagr_inc=inc_fwd["cagr"],
        forward_cagr_cand=cand_fwd["cagr"],
    )
    report.update(
        {
            "incumbent": inc_fwd,
            "candidate": cand_fwd,
            "forward_dsharpe": forward_dsharpe,
            "extended_bootstrap": boot,
            "live_sharpe": live_sharpe,
            "rebal_verdict": verdict,
            "window_verdict": window_verdict(live_sharpe),
            # The interim read is recorded, never acted on.
            "verdict": VERDICT_RECORDED if stage == STAGE_INTERIM else verdict,
        }
    )
    return report


__all__ = [
    "CLOSE_CAGR_TRAIL_PP",
    "CLOSE_DSHARPE",
    "DECISION_DATE",
    "DECISION_SESSIONS",
    "FORWARD_START",
    "INTERIM_DATE",
    "INTERIM_SESSIONS",
    "LIVE_SHARPE_REVIEW",
    "MEAN_BLOCK",
    "N_BOOT",
    "REBAL_CANDIDATE",
    "SEED",
    "STAGE_DECISION",
    "STAGE_INTERIM",
    "STAGE_NOT_DUE",
    "VERDICT_ADOPT",
    "VERDICT_CANDIDATE",
    "VERDICT_CLOSE",
    "VERDICT_HOLD",
    "VERDICT_INSUFFICIENT",
    "VERDICT_NOT_DUE",
    "VERDICT_RECORDED",
    "VERDICT_REVIEW",
    "evaluate_forward",
    "forward_sessions",
    "forward_stats",
    "paired_bootstrap",
    "rebal_verdict",
    "sample_returns",
    "stage_for",
    "stationary_idx",
    "window_returns",
    "window_verdict",
]
