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
"""

from __future__ import annotations

#: The plan bar the ladder is measured against: 8 x $50k every six months after
#: 3.75 years from $100k needs this CAGR on the Sep/May academic grid.
PLAN_REQUIRED_CAGR_PCT = 29.62

#: ``turnover_x_nav`` from the same audit run, in multiples of NAV per year.
TURNOVER_X_NAV = 34.5663

#: Sessions in the replay the ladder was measured on (2017-01-03 -> 2025-12-30).
REPLAY_SESSIONS = 2260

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

__all__ = [
    "FRICTION_SCENARIOS",
    "PLAN_REQUIRED_CAGR_PCT",
    "REPLAY_SESSIONS",
    "TURNOVER_X_NAV",
]
