"""What the V8 book's flat stretches cost, as published in the audit.

``results/opportunity_cost.json`` is the source of these numbers, but
``results/`` is gitignored, so the figures are copied here verbatim for the
``/how/`` page.

Provenance: ``tools/loop/opportunity_cost.py`` (21 s, reads
``results/headline4_returns.csv``).  Regenerate there, then update this table;
``trading/tests/test_ui_how_page.py`` pins the values.

The point the page has to make: the book is underwater 88% of the time and
holds cash a quarter of NAV, and that is the price of the gate, not a defect.
The worst six-month stretch cost 20.6% while SPY was flat and T-bills paid 2.2%.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

#: The replay the numbers were measured on.
SESSIONS = 2260
START = "2017-01-04"
END = "2025-12-30"

#: The headline book, same series as ``v8_friction`` row A.
BOOK_CAGR = 53.8
BOOK_SHARPE = 1.4859
BOOK_MAXDD = -25.85
BOOK_VOL = 32.52
BOOK_UNDERWATER_PCT = 88.3

#: What the same money earned elsewhere over the same 2,260 sessions.
BENCHMARKS: Tuple[Dict[str, Any], ...] = (
    {"name": "SPY", "cagr": 15.08, "sharpe": 0.8525, "maxdd": -33.72,
     "vol": 18.49, "underwater": 84.4},
    {"name": "QQQ", "cagr": 20.96, "sharpe": 0.9446, "maxdd": -35.12,
     "vol": 22.94, "underwater": 84.6},
    {"name": "T-bills", "cagr": 2.49, "sharpe": 19.9294, "maxdd": 0.0,
     "vol": 0.12, "underwater": 0.0},
    {"name": "60/40", "cagr": 10.32, "sharpe": 0.9413, "maxdd": -21.28,
     "vol": 11.09, "underwater": 81.8},
)

#: Worst rolling window of each length, and what the benchmarks did over the
#: exact same sessions.
WORST_ROLLING: Tuple[Dict[str, Any], ...] = (
    {"label": "3 months", "min": -17.84, "date": "2025-05-14",
     "spy": -2.32, "qqq": -1.67, "bills": 1.09, "sixty_forty": -0.64},
    {"label": "6 months", "min": -20.59, "date": "2025-06-10",
     "spy": 0.04, "qqq": 2.69, "bills": 2.2, "sixty_forty": 1.29},
    {"label": "12 months", "min": -11.67, "date": "2022-09-08",
     "spy": -9.94, "qqq": -20.64, "bills": 0.86, "sixty_forty": -5.26},
)

#: Share of sessions spent below the prior high-water mark.
UNDERWATER = (
    ("5%", 42.7),
    ("10%", 20.5),
    ("15%", 7.0),
    ("20%", 1.5),
)
UNDERWATER_5_PCT = 42.7
UNDERWATER_10_PCT = 20.5

#: The longest peak-to-recovery stretch: 371 sessions, 2021-09-08 -> 2023-03-02.
LONGEST_PEAK = "2021-09-08"
LONGEST_RECOVERED = "2023-03-02"
LONGEST_SESSIONS = 371
LONGEST_DEPTH_PCT = 25.85
LONGEST_SPY = -9.85
LONGEST_QQQ = -22.41
LONGEST_BILLS = 2.92
LONGEST_SIXTY_FORTY = -4.15

#: Leverage path: the 3.50x is a ceiling, not the average.
LEV_MEAN = 1.475
LEV_MEDIAN = 1.277
CASH_WEIGHT_PCT = 23.4
LEV_LT_ONE_PCT = 43.4
LEV_LT_HALF_PCT = 24.3
LEV_ZERO_PCT = 5.3
LEV_GT_25_PCT = 22.3

#: Monthly shape of the same series (108 months).
MONTHS = 108
MONTHS_NEGATIVE = 40
MONTHS_FLAT = 45
WORST_MONTH = -15.21
WORST_MONTH_LABEL = "2021-09"
BEST_MONTH = 91.56
BEST_MONTH_LABEL = "2025-09"
