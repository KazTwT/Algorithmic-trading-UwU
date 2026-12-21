"""The V8 research book's friction ladder, as published in the audit.

``results/audit_haircut.json`` is the source of these numbers, but ``results/``
is gitignored, so that file is not on the deploy host.  The four rows are copied
here verbatim so the "what it costs" table on ``/how/`` renders the figures the
audit actually reported instead of a hardcoded mock.

**These are V8 numbers, not V10.1 numbers.**  The 53.77% headline in row A is
the cross-sectional momentum book (TOP_N=4, four caps, 3.50x ceiling), which is
a different strategy from the live V10.1 ETF rotation.  The page labels the
table accordingly; do not present it as V10.1's performance.

Provenance: ``tmp/audit_haircut.py`` -> ``results/audit_haircut.json``
(Addendum 32 of ``results/FINAL.md``).  Regenerate there, then update this
table; ``trading/tests/test_ui_how_page.py`` pins the values so a silent drift
fails the suite.

The ladder is a *backtest* result, not live state.  Nothing here is recomputed
at request time -- it is a published table, and the page labels it as one.

The second half of the module is the **live** friction model the V8 engine
reads: the audit's cost curve (NAV -> bp per side), the realistic financing
rate, and the capacity bands.  ``V8Engine.plan()`` refuses to rebalance above
``CAPACITY_CEILING`` and reports ``friction_at(equity)`` in its payload.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Tuple

#: The plan bar the ladder is measured against: 8 x $50k every six months after
#: 3.75 years from $100k needs this CAGR on the Sep/May academic grid.
PLAN_REQUIRED_CAGR_PCT = 29.62

#: ``turnover_x_nav`` from the same audit run, in multiples of NAV per year.
TURNOVER_X_NAV = 34.5663

#: Sessions in the replay the ladder was measured on (2017-01-03 -> 2025-12-30).
REPLAY_SESSIONS = 2260

#: The backtest's own cost assumption: 2.5bp/side x turnover = 0.86%/yr.
BACKTEST_COST_BPS = 2.5
BACKTEST_COST_PCT = 0.8642

#: The audit's realistic financing rate: fed funds + 1.5% (scenarios B and C).
#: The headline's flat 2.5% is generous for 2022-2025; charging this instead
#: costs 2.03pp of CAGR (``results/audit_financing.json``).
REALISTIC_FINANCING_PCT = 3.88
FINANCING_DRAG_PP = 2.03

#: The audit's cost curve: NAV -> bp per side (half-spread + square-root
#: impact at k=100bp).  ``tmp/audit_costs_fixed.py`` ->
#: ``results/audit_costs_fixed.json`` (``by_nav[*].avg_bp_per_side``).
COST_CURVE: Tuple[Tuple[float, float], ...] = (
    (100_000, 4.64),
    (1_000_000, 7.17),
    (10_000_000, 15.16),
    (25_000_000, 21.94),
    (50_000_000, 29.60),
    (100_000_000, 40.41),
)

#: Capacity bands from the audit: comfortable to ~$10M, strained $25-50M,
#: broken above $100M.  The live engine refuses to rebalance above the ceiling.
CAPACITY_CEILING = 10_000_000
CAPACITY_BROKEN = 100_000_000

FRICTION_SCENARIOS = (
    {
        "key": "A",
        "name": "Backtest",
        "cagr": 53.77,
        "sharpe": 1.486,
        "maxdd": -25.83,
        "survival": 89.3,
        "financing_pct": 2.5,
        "spread_bp": 2.5,
        "note": "The 9-year replay, no frictions",
    },
    {
        "key": "B",
        "name": "Realistic \u00b7 $100k\u20131M",
        "cagr": 49.92,
        "sharpe": 1.408,
        "maxdd": -25.86,
        "survival": 84.9,
        "financing_pct": 3.88,
        "spread_bp": 6.0,
        "note": "Financing and spread at retail size",
    },
    {
        "key": "C",
        "name": "Realistic \u00b7 $10M",
        "cagr": 45.33,
        "sharpe": 1.312,
        "maxdd": -26.03,
        "survival": 78.0,
        "financing_pct": 3.88,
        "spread_bp": 15.0,
        "note": "Same book, institutional spread",
    },
    {
        "key": "D",
        "name": "Stressed \u00b7 $25\u201350M",
        "cagr": 34.82,
        "sharpe": 1.081,
        "maxdd": -29.12,
        "survival": 56.7,
        "financing_pct": 5.38,
        "spread_bp": 25.0,
        "note": "Capacity starts to bite",
    },
)

def cost_bps_at(nav: float) -> float:
    """Half-spread + impact in bp per side at this book size.

    Log-linear between the audit's curve points -- impact is a square-root
    function of size, so the curve is linear in log NAV -- and clamped at the
    ends: below $100k the $100k row is the floor, above $100M the $100M row is
    the ceiling.
    """

    nav = float(nav)
    if not math.isfinite(nav) or nav <= COST_CURVE[0][0]:
        return COST_CURVE[0][1]
    if nav >= COST_CURVE[-1][0]:
        return COST_CURVE[-1][1]
    for (lo_nav, lo_bps), (hi_nav, hi_bps) in zip(COST_CURVE, COST_CURVE[1:]):
        if nav <= hi_nav:
            t = math.log(nav / lo_nav) / math.log(hi_nav / lo_nav)
            return lo_bps + t * (hi_bps - lo_bps)
    return COST_CURVE[-1][1]


def cost_drag_pct(nav: float) -> float:
    """Annual cost drag in percent of NAV: turnover x bp per side."""

    return TURNOVER_X_NAV * cost_bps_at(nav) / 100.0


def capacity_state(nav: float) -> str:
    """The audit's capacity band for this book size."""

    nav = float(nav)
    if nav <= CAPACITY_CEILING:
        return "comfortable"
    if nav <= CAPACITY_BROKEN:
        return "strained"
    return "broken"


def friction_at(nav: float) -> Dict[str, Any]:
    """The live friction picture at this book size.

    ``drag_pp`` is the sum of the two measured haircuts: the financing drag
    (2.03pp, fed funds + 1.5% against the flat 2.5% headline) and the cost
    drag above the backtest's own 2.5bp/side.  The audit's ladder rows are the
    authoritative combined numbers; this is the per-size read-out the engine
    reports, not a re-run of the replay.
    """

    nav = float(nav)
    bps = cost_bps_at(nav)
    drag = cost_drag_pct(nav)
    return {
        "state": capacity_state(nav),
        "equity": nav,
        "ceiling": CAPACITY_CEILING,
        "cost_bps": round(bps, 2),
        "cost_drag_pct": round(drag, 2),
        "financing_pct": REALISTIC_FINANCING_PCT,
        "financing_drag_pp": FINANCING_DRAG_PP,
        "drag_pp": round(FINANCING_DRAG_PP + drag - BACKTEST_COST_PCT, 2),
    }


__all__ = [
    "BACKTEST_COST_BPS",
    "BACKTEST_COST_PCT",
    "CAPACITY_BROKEN",
    "CAPACITY_CEILING",
    "COST_CURVE",
    "FINANCING_DRAG_PP",
    "FRICTION_SCENARIOS",
    "PLAN_REQUIRED_CAGR_PCT",
    "REALISTIC_FINANCING_PCT",
    "REPLAY_SESSIONS",
    "TURNOVER_X_NAV",
    "capacity_state",
    "cost_bps_at",
    "cost_drag_pct",
    "friction_at",
]
