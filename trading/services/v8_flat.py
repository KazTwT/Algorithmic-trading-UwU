"""What the V8 book's flat stretches look like, as published in the audit.

``results/flat_lab.json``, ``results/flat_diag.json`` and
``results/flat_test.json`` are the source of these numbers, but ``results/`` is
gitignored, so the figures are copied here verbatim for the ``/how/`` page.

Provenance: ``tmp/flat_lab.py`` (quantify), ``tmp/flat_diag.py`` (decompose),
``tmp/flat_test.py`` (lever tests).  Regenerate there, then update this table;
``trading/tests/test_ui_how_page.py`` pins the values.

The point the page has to make: the flat stretches are the regime gate doing
its job, not a broken engine.  In the two longest flat windows the same signal
book without the gate lost 19-45% a year.  The one window where the book was
fully invested and still went nowhere (2023-12 -> 2024-03) is the momentum
crash, and every lever tried against it failed the pre-registered bar.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

#: The replay the numbers were measured on.
SESSIONS = 2260
START = "2017-01-04"
END = "2025-12-30"

#: Monthly shape of the headline book (108 months).
MONTHS = 108
MONTHS_NEGATIVE = 40
MONTHS_FLAT = 45          # |return| < 3%
MONTHS_BEAT_SPY = 69

#: Rolling 6-month (126-session) return distribution.
ROLL126_NEG_PCT = 13.4
ROLL126_LT5_PCT = 19.4
ROLL126_MIN_PCT = -20.59
ROLL126_MIN_DATE = "2025-06-10"

#: Share of sessions spent below the prior high-water mark.
DD_TIME = (
    ("5%", 42.7),
    ("10%", 20.5),
    ("15%", 7.0),
    ("20%", 1.5),
)

#: Leverage path: the 3.50x is a ceiling, not the average.
LEV_MEAN = 1.48
LEV_MEDIAN = 1.28
LEV_LT_HALF_PCT = 24.3
LEV_LT_ONE_PCT = 43.4
LEV_GT_25_PCT = 22.3
REGIME_OFF_PCT = 48.6

#: Annualised return by realised leverage bucket (share of sessions).
LEV_BUCKETS = (
    ("0 - 0.5x", 19.0, 2.1),
    ("0.5 - 1.0x", 19.0, -3.9),
    ("1.0 - 1.5x", 12.5, 70.6),
    ("1.5 - 2.0x", 14.9, 81.1),
    ("2.0 - 2.5x", 6.9, 235.2),
    ("2.5 - 3.5x", 21.2, 298.8),
)

#: The long flat windows: headline vs the same signal book without the gate
#: (uncapped 2.50x) vs SPY, all annualised.
FLAT_WINDOWS: Tuple[Dict[str, Any], ...] = (
    {
        "window": "Sep 2021 \u2192 Mar 2023",
        "sessions": 373,
        "headline": 0.8,
        "uncapped": -18.9,
        "spy": -6.8,
        "lev_mean": 1.02,
        "regime_off": 84,
        "note": "The gate sat in cash most of the time",
    },
    {
        "window": "Feb 2025 \u2192 Jul 2025",
        "sessions": 107,
        "headline": 6.0,
        "uncapped": -45.3,
        "spy": 11.3,
        "lev_mean": 1.70,
        "regime_off": 60,
        "note": "The gate avoided a 45% drawdown",
    },
    {
        "window": "Jan 2018 \u2192 Sep 2018",
        "sessions": 161,
        "headline": 2.7,
        "uncapped": -23.3,
        "spy": 5.7,
        "lev_mean": 0.77,
        "regime_off": 52,
        "note": "Defensive again",
    },
    {
        "window": "Dec 2023 \u2192 Mar 2024",
        "sessions": 66,
        "headline": 9.4,
        "uncapped": 6.7,
        "spy": 53.1,
        "lev_mean": 3.09,
        "regime_off": 17,
        "note": "Fully invested: the momentum crash",
    },
)

#: Levers tested against the flat stretches (paired block bootstrap, 2000
#: draws, block 20).  None clears dSharpe p5 > 0, so the book is unchanged.
LEVERS = (
    ("Rebalance on regime flip (0.75)", 0.029, -0.055),
    ("Regime hysteresis 0.75 / 0.25", 0.034, -0.148),
    ("Binary regime at 0.5", -0.012, -0.193),
    ("Idle cash in TLT", -0.026, -0.124),
    ("Idle cash in IEF", 0.023, -0.023),
)
