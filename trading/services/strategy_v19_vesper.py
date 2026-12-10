"""V19 VESPER -- overnight-gap dispersion control (session-split liquidity fade).

STATUS: CONTROL / REFERENCE ONLY.  This module is a pre-registered negative
control for the statarb lane, not a promotable engine.  The screening result in
``tools/v19_vesper.py`` shows the mechanism is a relabel of the banned
``short-term reversal`` family and is a cost artifact (positive only at 1x cost,
negative at 2x), so it is deliberately implemented as a control.

Mechanism under test: the session boundary splits the day into an overnight leg
(prior close -> open) driven by MOC / opening-auction / global-macro imbalance,
and an intraday leg (open -> close) where liquidity providers absorb the gap.
The control trades the cross-sectional *dispersion* of the overnight gap: it
goes long the most negative residual gaps and short the most positive, dollar
neutral, and exits at the close (intraday arm) or the next open (session arm).

Exact state machine (deterministic; no lookahead):
  signal   : g_i = open_t / close_{t-1} - 1  (known at the open of day t)
             u_i = g_i - mean_i(g_i)         (cross-sectional, beta proxy)
  entry    : at the open of day t, long bottom-q u_i, short top-q u_i,
             equal weight inside each leg, gross = GROSS (100% + 100%)
  exit     : intraday arm -> same-day close;  session arm -> next-day open
  rebalance: every session; no holding across more than one boundary
  risk     : dollar-neutral by construction; no leverage beyond GROSS
  costs    : COST_BPS per side x full daily turnover, +OVERNIGHT_EXTRA_BPS on
             any leg carried across a night; 2x stress multiplies both

No 23/5 continuous tape exists in daily OHLC; overnight arms are structural.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

HALF_SPREAD_BPS = 1.5
IMPACT_BPS = 2.0
COST_BPS = HALF_SPREAD_BPS + IMPACT_BPS
OVERNIGHT_EXTRA_BPS = 15.0
GROSS = 2.0


@dataclass
class VesperConfig:
    quantile: float = 0.2
    min_names: int = 20
    min_book: int = 40
    cost_bps: float = COST_BPS
    overnight_extra_bps: float = OVERNIGHT_EXTRA_BPS
    cost_mult: float = 1.0
    arm: str = "intraday"  # "intraday" | "session"


def _quintile_fade(g_row, r_row, q: float, min_book: int):
    m = g_row.notna() & r_row.notna()
    if int(m.sum()) < min_book:
        return None
    g = g_row[m]
    u = g - g.mean()
    r = r_row[m]
    lo = u <= u.quantile(q)
    hi = u >= u.quantile(1 - q)
    if int(lo.sum()) < 5 or int(hi.sum()) < 5:
        return None
    return float(r[lo].mean() - r[hi].mean())


def run_vesper(open_px, close_px, cfg: VesperConfig) -> Dict[str, object]:
    """open_px/close_px: DataFrame[date x ticker]. Returns equity metrics."""
    import numpy as np
    import pandas as pd

    gap = open_px / close_px.shift(1) - 1.0
    intra = close_px / open_px - 1.0
    if cfg.arm == "intraday":
        held = intra
    elif cfg.arm == "session":
        held = open_px.shift(-1) / open_px - 1.0
    else:
        raise ValueError(cfg.arm)

    dates = gap.index.intersection(held.index)
    recs = []
    for dt in dates:
        s = _quintile_fade(gap.loc[dt], held.loc[dt], cfg.quantile, cfg.min_book)
        if s is None:
            continue
        c = 2.0 * cfg.cost_bps * cfg.cost_mult / 1e4
        if cfg.arm == "session":
            c += cfg.overnight_extra_bps * cfg.cost_mult / 1e4
        recs.append((dt, s * (GROSS / 2.0) - c))

    r = pd.Series([v for _, v in recs], dtype="float64")
    if len(r) < 2:
        return {"n": len(r), "cagr": None, "maxdd": None}
    eq = (1.0 + r).cumprod()
    n = len(r)
    cagr = float(eq.iloc[-1] ** (252.0 / n) - 1.0)
    dd = float((eq / eq.cummax() - 1.0).min())
    worst_day = float(r.min())
    by_year = {}
    for dt, v in recs:
        by_year[int(dt.year)] = by_year.get(int(dt.year), 0.0)
    acc = {}
    for dt, v in recs:
        acc.setdefault(int(dt.year), []).append(v)
    for y, vals in acc.items():
        by_year[y] = float((1.0 + pd.Series(vals)).prod() - 1.0)
    return {
        "n": n,
        "cagr": cagr,
        "maxdd": dd,
        "worst_day": worst_day,
        "mean_bps": float(r.mean() * 1e4),
        "by_year": by_year,
        "arm": cfg.arm,
        "cost_mult": cfg.cost_mult,
    }
