"""V19 META CONDUIT -- extreme-tail-budget allocator across committed sleeves.

This is a portfolio-construction module, not a new standalone return sleeve.
It takes the daily net-return streams produced by the independently-sourced
lane sleeves and allocates capital between them and a defensive ballast using a
*realised extreme-loss budget* rather than variance or volatility.

Why the mechanism is different from the banned construction families
--------------------------------------------------------------------
* Risk parity sizes by full-sample variance / inverse volatility.  CONDUIT
  sizes by the realised lower-tail contribution (worst day and 1%-CVaR), i.e.
  exactly the quantity the operator's risk budget bounds.
* Volatility targeting scales one book to a vol target.  CONDUIT never reads a
  volatility level as the allocation state; it reads realised extreme losses and
  caps the weight of any sleeve at ``gap_budget / |sleeve_worst_day|``.
* It is long-only across sleeves; there is no beta-neutral long/short leg and no
  implied-volatility timing.  The primary return source is the input sleeves,
  which must already be declared non-banned by their own lane.

The allocator is deliberately conservative: a weight grid is evaluated and only
blends that simultaneously satisfy max-drawdown, worst-day, worst-month and
recovery gates are eligible.  If no eligible blend reaches the required CAGR the
correct output is a KILL, not a re-weighting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd


@dataclass
class BlendResult:
    weight: float
    cagr: float
    max_drawdown: float
    worst_day: float
    worst_month: float
    recovery_months: float
    cvar_1pct: float
    eligible: bool


@dataclass
class Frontier:
    gates: Dict[str, float]
    rows: List[BlendResult] = field(default_factory=list)

    @property
    def eligible(self) -> List[BlendResult]:
        return [r for r in self.rows if r.eligible]

    def best_eligible(self) -> Optional[BlendResult]:
        eligible = self.eligible
        return max(eligible, key=lambda r: r.cagr) if eligible else None


def _stats(daily: pd.Series) -> Tuple[float, float, float, float, float, float]:
    daily = daily.dropna()
    if daily.empty:
        return (float("nan"),) * 6
    equity = (1.0 + daily).cumprod()
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    cagr = float(equity.iloc[-1] ** (1.0 / years) - 1.0) if years > 0 else float("nan")
    drawdown = equity / equity.cummax() - 1.0
    trough = drawdown.idxmin()
    max_dd = float(drawdown.loc[trough])
    peak = equity.loc[:trough].idxmax()
    after = equity.loc[trough:]
    recovered = after[after >= equity.loc[peak]]
    recovery_months = (
        float((recovered.index[0] - peak).days / 30.44) if len(recovered) else float("inf")
    )
    months = daily.groupby([daily.index.year, daily.index.month])
    worst_month = float((1.0 + months.apply(lambda s: (1.0 + s).prod() - 1.0)).min() - 1.0)
    cvar = float(np.mean(np.sort(daily.to_numpy())[: max(1, len(daily) // 100)]))
    return cagr, max_dd, float(daily.min()), worst_month, recovery_months, cvar


def gap_budget_weight(
    sleeve_worst_day: float,
    gap_budget: float = 0.06,
    hard_cap: float = 1.0,
) -> float:
    """Largest sleeve weight whose worst-day contribution stays within budget."""
    if not np.isfinite(sleeve_worst_day) or sleeve_worst_day >= 0:
        return hard_cap
    return float(np.clip(gap_budget / abs(sleeve_worst_day), 0.0, hard_cap))


def build_frontier(
    sleeve_returns: pd.Series,
    ballast_returns: pd.Series,
    weights: Optional[Iterable[float]] = None,
    gates: Optional[Dict[str, float]] = None,
) -> Frontier:
    gates = gates or {
        "max_drawdown": -0.30,
        "worst_day": -0.06,
        "worst_month": -0.12,
        "recovery_months": 18.0,
    }
    sleeve_returns = sleeve_returns.dropna()
    ballast_returns = ballast_returns.reindex(sleeve_returns.index).fillna(0.0)
    if weights is None:
        weights = np.round(np.arange(0.0, 1.0001, 0.05), 4)
    frontier = Frontier(gates=dict(gates))
    for w in weights:
        net = w * sleeve_returns + (1.0 - w) * ballast_returns
        cagr, dd, wday, wmon, rec, cvar = _stats(net)
        eligible = (
            dd >= gates["max_drawdown"]
            and wday >= gates["worst_day"]
            and wmon >= gates["worst_month"]
            and rec <= gates["recovery_months"]
        )
        frontier.rows.append(
            BlendResult(
                weight=float(w), cagr=cagr, max_drawdown=dd, worst_day=wday,
                worst_month=wmon, recovery_months=rec, cvar_1pct=cvar,
                eligible=bool(eligible),
            )
        )
    return frontier
