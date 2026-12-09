"""V19 RIFT -- opening-auction liquidity-provision (session-boundary) engine.

Primary engine family: **opening-auction order-flow imbalance / liquidity
provision at the auction execution boundary**.  The candidate behaviour: an
opening auction that overshoots away from the prior close, against a prior close
that was itself weak, is filled by impatient market-on-open flow; the same
session then reverts toward fair value as that flow is absorbed.

This is deliberately NOT a trailing-return trend, NOT a per-name rank, and NOT a
close-to-close reversal: the trigger is the *auction print* relative to the
prior close (an execution-boundary imbalance), and the hold is one session.

Deterministic state machine::

    atr20_t   = mean(TR_t-19..t)
    I_t       = (auction_open_t - prior_close_{t-1}) / atr20_t   # auction overshoot
    clv_{t-1} = ((close-low) - (high-close)) / (high-low)
    fire long  = I_t <= -imb  AND clv_{t-1} <= -clv_thr
    fire short = I_t >= +imb  AND clv_{t-1} >= +clv_thr
    weight    = 1/k over k names that fired, gross <= 1
    exit      = same-session close (intraday) or next open (flatten_at_open)

REQUIRED DATA: per-bar ``auction_open`` (opening-auction print) and
``prior_close``.  The committed 17-ETF CSVs carry regular-session
date,open,high,low,close,adjclose,volume only -- there is NO auction print, NO
MOC/LOO imbalance and NO overnight tape -- so ``run_rift`` refuses to run and
raises an exact DATA BLOCKER.  A daily proxy (regular open for auction open) is
provided but is labelled non-promotable: it collapses to session-split
reversal, which every prior round killed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Sequence

REQUIRED_FIELDS = ("auction_open", "prior_close", "high", "low", "close")


@dataclass(frozen=True)
class RiftConfig:
    imb: float = 1.0
    clv_thr: float = 0.30
    atr_window: int = 20
    max_gross: float = 1.0
    cost_mult: float = 2.0
    overnight_extra_bps: float = 20.0
    min_bar: int = 60


def _missing_fields(bars_by_ticker: Dict[str, Sequence[object]]) -> List[str]:
    for bars in bars_by_ticker.values():
        b = bars[0] if bars else None
        if b is None:
            continue
        return [f for f in REQUIRED_FIELDS if not hasattr(b, f)]
    return []


def run_rift(bars_by_ticker: Dict[str, Sequence[object]], cfg: RiftConfig,
             arm: str = "intraday") -> dict:
    missing = _missing_fields(bars_by_ticker)
    if missing:
        raise SystemExit(
            "DATA BLOCKER: V19 RIFT requires opening-auction and prior-close "
            f"fields {missing}; committed CSVs provide regular-session OHLCV "
            "only (no auction print / MOC-LOO imbalance / overnight tape). "
            "Cannot run deterministically on free committed data."
        )
    raise SystemExit("DATA BLOCKER: auction tape unavailable (see docstring).")


def _pstdev(v: Sequence[float]) -> float:
    if len(v) < 2:
        return 0.0
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def run_daily_proxy(bars_by_ticker: Dict[str, Sequence[object]],
                    cfg: RiftConfig, arm: str = "intraday",
                    start: date = date(2010, 1, 4),
                    end: date = date(2026, 12, 2),
                    capital: float = 100_000.0) -> dict:
    """Non-promotable proxy: uses regular open for auction open.

    This is the session-split reversal proxy every prior round killed; it is
    included only so the runner produces a deterministic number that shows the
    proxy is not the edge.  Label: survivorship-free but NOT the declared DGP.
    """
    tickers = list(bars_by_ticker)
    pos = {t: {b.date: i for i, b in enumerate(bars_by_ticker[t])} for t in tickers}
    common = sorted(set.intersection(*[
        set(b.date for b in bars_by_ticker[t]) for t in tickers]))
    common = [d for d in common if start <= d <= end]
    A = {t: bars_by_ticker[t] for t in tickers}
    eq: List[float] = [capital]
    rets: List[float] = []
    for k in range(cfg.min_bar, len(common) - 1):
        d, dn = common[k], common[k + 1]
        fired = []
        for t in tickers:
            i = pos[t].get(d)
            if i is None or i < cfg.min_bar:
                continue
            bars = A[t]
            trs = [max(bars[j].high - bars[j].low,
                       abs(bars[j].high - bars[j - 1].close),
                       abs(bars[j].low - bars[j - 1].close))
                   for j in range(i - cfg.atr_window + 1, i + 1)]
            atr = sum(trs) / len(trs)
            if atr <= 0:
                continue
            b = bars[i]
            I = (b.open - bars[i - 1].close) / atr
            p = bars[i - 1]
            rng = p.high - p.low
            clv = (((p.close - p.low) - (p.high - p.close)) / rng) if rng > 0 else 0.0
            if I <= -cfg.imb and clv <= -cfg.clv_thr:
                fired.append((t, +1))
            elif I >= cfg.imb and clv >= cfg.clv_thr:
                fired.append((t, -1))
        if not fired:
            eq.append(eq[-1]); rets.append(0.0); continue
        w = cfg.max_gross / len(fired)
        pret = 0.0
        for t, sgn in fired:
            j = pos[t].get(dn)
            if j is None:
                continue
            entry = A[t][pos[t][d]].close  # proxy: close of decision bar
            exitp = A[t][j].close if arm == "intraday" else A[t][j].open
            pret += sgn * w * (exitp / entry - 1.0)
        cost = sum(w * 6e-4 for _ in fired) * cfg.cost_mult
        if arm != "intraday":
            cost += sum(w for _ in fired) * cfg.overnight_extra_bps / 1e4
        pret -= cost
        eq.append(eq[-1] * (1 + pret)); rets.append(pret)
    days = (common[-1] - common[0]).days
    curr = eq[-1]
    growth = curr / capital
    cagr = growth ** (365.25 / days) - 1 if days > 0 else 0.0
    peak = max(eq) if eq else 0
    # simple max dd
    pk = eq[0]; dd = 0.0
    for e in eq:
        pk = max(pk, e); dd = min(dd, e / pk - 1)
    sd = _pstdev(rets)
    return {"arm": arm, "cagr": cagr, "max_drawdown": dd,
            "worst_day": min(rets) if rets else 0.0,
            "sharpe": (sum(rets) / len(rets) / sd * math.sqrt(252)) if sd > 0 else 0.0,
            "final_equity": curr}
