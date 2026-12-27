"""Pre-registered V9 forward test (``docs/v9_forward_test.md``).

The forward test was pre-registered on 2026-12-27, before the V9 paper book
has traded a single session.  The window starts at the first V9 paper cycle
(``SystemSettings.v9_forward_start``, recorded by the autotrader when the
first V9 rebalance executes), the interim read is 126 sessions later and the
decision point 252 sessions later.  This module is the mechanical reading of
that document: the rule is arithmetic, not a judgement call made after seeing
the data.

The rule that matters most is the one that refuses to look: before the interim
date :func:`evaluate_forward` returns ``not_due`` and computes no forward
statistic at all.  A partial window is not evidence.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional, Sequence

import pandas as pd

from trading.services import v8_forward
from trading.services.strategy_v8 import REBAL_ANCHOR, stats

INTERIM_SESSIONS = 126
DECISION_SESSIONS = 252

#: Decision bar (docs/v9_forward_test.md, "Decision rule").
CLOSE_DSHARPE = -0.30
CLOSE_CAGR_TRAIL_PP = 5.0

#: The same bootstrap the sweep used: 2,000 draws, mean block 20, seed 20260101.
N_BOOT = v8_forward.N_BOOT
MEAN_BLOCK = v8_forward.MEAN_BLOCK
SEED = v8_forward.SEED

STAGE_NOT_DUE = "not_due"
STAGE_INTERIM = "interim"
STAGE_DECISION = "decision"

VERDICT_NOT_DUE = "not_due"
VERDICT_RECORDED = "recorded"
VERDICT_ADOPT = "adopt"
VERDICT_CLOSE = "close"
VERDICT_CANDIDATE = "candidate"


def sessions_since(start: date) -> int:
    """SPY sessions on or after ``start`` from the stored price table.

    The cheap count the compare page and the report command share: one
    ``SELECT DISTINCT date`` over the SPY bars, no panel load.
    """

    from trading.models import PriceData

    return (
        PriceData.objects.filter(stock__ticker="SPY", date__gte=start)
        .values_list("date", flat=True)
        .distinct()
        .count()
    )


def forward_sessions(dates: Sequence[Any], start: date) -> int:
    """Panel sessions on or after ``start``."""

    idx = pd.DatetimeIndex(dates)
    if idx.empty:
        return 0
    return int((idx >= pd.Timestamp(start)).sum())


def stage_for(sessions: int) -> str:
    """Which read the session count allows: none, the interim, or the decision."""

    if sessions >= DECISION_SESSIONS:
        return STAGE_DECISION
    if sessions >= INTERIM_SESSIONS:
        return STAGE_INTERIM
    return STAGE_NOT_DUE


def verdict_for(
    *,
    boot_p5: float,
    forward_dsharpe: float,
    forward_cagr_inc: float,
    forward_cagr_cand: float,
) -> str:
    """The pre-registered rule for V9.

    Both dSharpe figures are candidate (V9) minus incumbent (V8).  Close
    first: a decisive forward-window failure (dSharpe <= -0.30 or a CAGR
    trail > 5pp) closes the candidate whatever the extended-sample bootstrap
    says.  Otherwise adopt only if the extended-sample dSharpe p5 clears zero
    — the bar every candidate in the loop had to clear.  Otherwise it stays a
    candidate, which is the default.
    """

    trail_pp = (forward_cagr_inc - forward_cagr_cand) * 100.0
    if forward_dsharpe <= CLOSE_DSHARPE or trail_pp > CLOSE_CAGR_TRAIL_PP:
        return VERDICT_CLOSE
    if boot_p5 > 0:
        return VERDICT_ADOPT
    return VERDICT_CANDIDATE


def evaluate_forward(
    v8_equity: pd.Series,
    v9_equity: pd.Series,
    *,
    start: date,
    live_returns: Optional[pd.Series] = None,
    sample_start: Optional[str] = REBAL_ANCHOR,
    n_boot: int = N_BOOT,
    seed: int = SEED,
) -> Dict[str, Any]:
    """Apply the pre-registered rule to the V8 and V9 full-panel equity curves.

    ``v8_equity`` is the incumbent book's replay equity and ``v9_equity`` the
    V9 replay over the same panel.  Both are full-panel curves: the caps are
    estimated on full history and the forward window is only the evaluation
    slice.  The extended-sample bootstrap runs on the sweep's own sample —
    returns from ``sample_start`` (``REBAL_ANCHOR``) onward, not the flat
    warmup — so it is the same series the loop bootstrapped, extended.
    Before the interim date nothing is computed.
    """

    inc = pd.Series(v8_equity).dropna()
    cand = pd.Series(v9_equity).dropna()
    sessions = forward_sessions(inc.index, start)
    stage = stage_for(sessions)
    report: Dict[str, Any] = {
        "stage": stage,
        "sessions": sessions,
        "interim_sessions": INTERIM_SESSIONS,
        "decision_sessions": DECISION_SESSIONS,
        "sessions_to_interim": max(0, INTERIM_SESSIONS - sessions),
        "sessions_to_decision": max(0, DECISION_SESSIONS - sessions),
        "forward_start": str(start),
        "sample_start": str(sample_start) if sample_start is not None else None,
    }
    if stage == STAGE_NOT_DUE:
        report["verdict"] = VERDICT_NOT_DUE
        return report

    inc_fwd = v8_forward.forward_stats(inc, start)
    cand_fwd = v8_forward.forward_stats(cand, start)
    a = v8_forward.window_returns(inc, start)
    b = v8_forward.window_returns(cand, start)
    a, b = a.align(b, join="inner")
    # dSharpe is candidate minus incumbent: the close rule fires when V9
    # trails V8 by 0.30.
    forward_dsharpe = round(
        v8_forward._sharpe(b.to_numpy(dtype=float))
        - v8_forward._sharpe(a.to_numpy(dtype=float)),
        4,
    )
    boot = v8_forward.paired_bootstrap(
        v8_forward.sample_returns(cand, sample_start),
        v8_forward.sample_returns(inc, sample_start),
        n_boot=n_boot,
        seed=seed,
    )
    live_sharpe: Optional[float] = None
    if live_returns is not None:
        lr = pd.Series(live_returns).dropna()
        if len(lr) > 1:
            live_sharpe = round(
                v8_forward._sharpe(lr.to_numpy(dtype=float)), 4
            )

    verdict = verdict_for(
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
            "verdict": VERDICT_RECORDED if stage == STAGE_INTERIM else verdict,
        }
    )
    return report


def live_returns_from_equity(points: Sequence[Any]) -> Optional[pd.Series]:
    """Daily returns from ``[(date, equity), ...]`` (``v8_decay.daily_equity``)."""

    if len(points) < 2:
        return None
    return (
        pd.Series(
            [value for _, value in points],
            index=pd.to_datetime([day for day, _ in points]),
        )
        .pct_change(fill_method=None)
        .dropna()
    )


__all__ = [
    "CLOSE_CAGR_TRAIL_PP",
    "CLOSE_DSHARPE",
    "DECISION_SESSIONS",
    "INTERIM_SESSIONS",
    "MEAN_BLOCK",
    "N_BOOT",
    "SEED",
    "STAGE_DECISION",
    "STAGE_INTERIM",
    "STAGE_NOT_DUE",
    "VERDICT_ADOPT",
    "VERDICT_CANDIDATE",
    "VERDICT_CLOSE",
    "VERDICT_NOT_DUE",
    "VERDICT_RECORDED",
    "evaluate_forward",
    "forward_sessions",
    "live_returns_from_equity",
    "sessions_since",
    "stage_for",
    "verdict_for",
]
