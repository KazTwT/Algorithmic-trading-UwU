"""V8 vs V9 — the published comparison, the binding bar and the promotion gate.

Every number in this module is copied from ``docs/v9_research_decision.md``
(iteration 12, H33 ``t0.18_h1.1``) and ``results/v9_iter12.json``.  ``results/``
is gitignored, so the figures live here and ``trading/tests/test_v9_compare.py``
pins them: a silent drift fails the suite.  Nothing is recomputed at request
time — the page labels the table as the published backtest, not live state.

The promotion gate is the second half.  V9 is a paper candidate: it is never
promoted without an explicit operator decision, and the decision is refused
while the flag is off or the isolated paper book is missing, shared with V8 or
broker-connected.  ``promotion_blockers`` is the single source of truth for
that refusal; the view, the template and the tests all read it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

#: The frozen V8 baseline (``results/headline4_returns.csv``, 2,260 sessions,
#: 2017-01-04 .. 2025-12-30) — the live production book.
V8_HEADLINE: Dict[str, Any] = {
    "name": "V8",
    "role": "Production",
    "cagr": 53.80,
    "sharpe": 1.4859,
    "maxdd": -25.85,
    "vol": 32.52,
    "underwater_pct": 88.3,
    "longest_underwater": 371,
    "worst_12m": -11.67,
    "p5": None,
    "turnover": 0.652,
    "financing_cagr": 52.50,
    "cost2x_cagr": 52.55,
    "covid": -3.80,
    "y2022": 0.88,
    "momcrash": 6.74,
    "mean_lev": 1.475,
}

#: The iteration-12 GO candidate (H33 thr 0.18, hi 1.10) — paper only.
V9_HEADLINE: Dict[str, Any] = {
    "name": "V9",
    "role": "Candidate · Paper",
    "cagr": 55.18,
    "sharpe": 1.6055,
    "maxdd": -23.51,
    "vol": 30.20,
    "underwater_pct": 87.6,
    "longest_underwater": 211,
    "worst_12m": -4.50,
    "p5": 0.0374,
    "turnover": 0.6357,
    "financing_cagr": 54.21,
    "cost2x_cagr": 53.94,
    "covid": -3.54,
    "y2022": 4.08,
    "momcrash": 9.48,
    "mean_lev": 1.3772,
}

#: The binding bar (docs/v9_research_decision.md §1) and how V9 cleared it.
BAR: tuple = (
    {
        "id": "B1",
        "clause": "Net CAGR after costs > V8",
        "v8": "53.80%",
        "v9": "55.18%",
        "passed": True,
    },
    {
        "id": "B1b",
        "clause": "CAGR at bill+1.5% financing > V8",
        "v8": "52.50%",
        "v9": "54.21%",
        "passed": True,
    },
    {
        "id": "B2",
        "clause": "maxDD no deeper than V8",
        "v8": "−25.85%",
        "v9": "−23.51%",
        "passed": True,
    },
    {
        "id": "B3",
        "clause": "flat / underwater stretches shorter",
        "v8": "371 sessions longest",
        "v9": "211 sessions longest",
        "passed": True,
    },
    {
        "id": "B4",
        "clause": "Sharpe ≥ V8",
        "v8": "1.4859",
        "v9": "1.6055",
        "passed": True,
    },
    {
        "id": "B5",
        "clause": "no worse cost / capacity / stress",
        "v8": "turnover 0.652",
        "v9": "turnover 0.6357",
        "passed": True,
    },
    {
        "id": "boot",
        "clause": "paired bootstrap dSharpe p5 > 0",
        "v8": "—",
        "v9": "+0.0374",
        "passed": True,
    },
    {
        "id": "flat",
        "clause": "parameter-neighbourhood flatness",
        "v8": "—",
        "v9": "11 of 16 trials clear the bar",
        "passed": True,
    },
)

#: What V9 changes against V8 — one change, everything else inherited.
KNOBS: tuple = (
    {
        "name": "Selection",
        "v8": "top 4 by 60-day t-stat, four beta caps",
        "v9": "identical (inherited)",
    },
    {
        "name": "Regime vote",
        "v8": "11-window SPY SMA vote, clipped 0..1",
        "v9": "identical (inherited)",
    },
    {
        "name": "Rebalance grid",
        "v8": "5 sessions",
        "v9": "identical (inherited)",
    },
    {
        "name": "Gross rule",
        "v8": "vote × vol scale × cap scale, ceiling 3.50×",
        "v9": "vote × 3.5 × m_eff × cap scale, ceiling 3.85×",
    },
    {
        "name": "Vol target",
        "v8": "target 0.99 vol over 60 sessions",
        "v9": "off (vol_look 20)",
    },
    {
        "name": "Correlation multiplier",
        "v8": "—",
        "v9": "m = clip(0.28 / ρ, 0.5, 1.10), ρ = mean pairwise 60-day correlation of the picks",
    },
    {
        "name": "Drawdown gate",
        "v8": "—",
        "v9": "m_eff = 1 + (m − 1) · expo · 1{dd_base ≥ −0.18}",
    },
)

#: The exact phrase the operator has to type to promote V9.
PROMOTE_PHRASE = "PROMOTE V9"


def promotion_blockers(settings) -> List[str]:
    """Hard refusals: why V9 cannot be promoted right now (empty = allowed).

    The flag, the isolated paper book and the broker fence are the same rules
    ``AutoTraderService._v9_book`` enforces at cycle time — a promotion that
    would leave the engine refusing every cycle is refused here instead.
    """

    from trading.services.order_router import _is_broker_connected

    blockers: List[str] = []
    if not getattr(settings, "v9_enabled", False):
        blockers.append("the V9 flag (v9_enabled) is off")
    book = getattr(settings, "v9_portfolio", None)
    if book is None:
        blockers.append("no isolated V9 paper book is configured")
        return blockers
    if not book.is_active:
        blockers.append(f"the V9 paper book {book.name!r} is inactive")
    if book.pk == getattr(settings, "target_portfolio_id", None):
        blockers.append(
            f"the V9 paper book {book.name!r} is the V8 target book; V9 must "
            "trade its own isolated paper book"
        )
    if _is_broker_connected(book):
        blockers.append(
            f"the V9 paper book {book.name!r} is broker-connected; V9 is a "
            "paper candidate and never routes to a broker"
        )
    return blockers


def forward_gate(settings) -> Dict[str, Any]:
    """The pre-registered forward-test status, cheap enough for a page render.

    Only the session count is read (SPY bars on or after
    ``settings.v9_forward_start``); the verdict itself is the management
    command's job (``manage.py v9_forward_report``).  Before the first V9
    paper cycle the window has not started and the gate is closed.
    """

    from trading.services import v9_forward

    start = getattr(settings, "v9_forward_start", None)
    if start is None:
        return {
            "started": False,
            "start": None,
            "sessions": 0,
            "stage": v9_forward.STAGE_NOT_DUE,
            "interim_sessions": v9_forward.INTERIM_SESSIONS,
            "decision_sessions": v9_forward.DECISION_SESSIONS,
            "sessions_to_interim": v9_forward.INTERIM_SESSIONS,
            "sessions_to_decision": v9_forward.DECISION_SESSIONS,
            "cleared": False,
        }
    sessions = v9_forward.sessions_since(start)
    stage = v9_forward.stage_for(sessions)
    return {
        "started": True,
        "start": start,
        "sessions": sessions,
        "stage": stage,
        "interim_sessions": v9_forward.INTERIM_SESSIONS,
        "decision_sessions": v9_forward.DECISION_SESSIONS,
        "sessions_to_interim": max(0, v9_forward.INTERIM_SESSIONS - sessions),
        "sessions_to_decision": max(0, v9_forward.DECISION_SESSIONS - sessions),
        # The gate is only "cleared" once the decision point is reached; the
        # verdict itself is read from the report command, never guessed here.
        "cleared": stage == v9_forward.STAGE_DECISION,
    }


def promotion_state(settings) -> Dict[str, Any]:
    """Everything the compare page needs to render the promotion controls."""

    blockers = promotion_blockers(settings)
    gate = forward_gate(settings)
    strategy = str(getattr(settings, "strategy", "v8") or "v8").strip().lower()
    return {
        "blockers": blockers,
        "ready": not blockers,
        "forward": gate,
        "strategy": strategy,
        "is_v9": strategy == "v9",
        "needs_override": not gate["cleared"],
        "phrase": PROMOTE_PHRASE,
    }


__all__ = [
    "BAR",
    "KNOBS",
    "PROMOTE_PHRASE",
    "V8_HEADLINE",
    "V9_HEADLINE",
    "forward_gate",
    "promotion_blockers",
    "promotion_state",
]
