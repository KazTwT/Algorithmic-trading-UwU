"""V19 event/flow lane: Reclaim (issuer-repurchase execution flow).

Lineage
-------
GAT (gap-absorption drift) is retired: measured +2.41%/-23.1% best case with a
sign that flips across admissible cost models (+2.4% .. -9.0%).  This module is
the council's next lineage, not a rename: the primary signal is a *filing
event* and *execution intensity*, not a price path.

New mechanism
-------------
An issuer buying back its own shares is a scheduled, price-insensitive bid.
It persists after costs because the buyer is contractually compelled to
execute (10b5-1 plans / board authorisations), not because a price pattern
predicts.  We trade the first session after a point-in-time as-filed repurchase
report, sized by shares repurchased relative to free-float and to dollar ADV.
The closest banned families are (a) cross-sectional momentum (recent
repurchasers are also recent winners) and (b) carry / payout yield (buybacks
are a shareholder-yield signal).  It is genuinely different because entry is
conditioned on the *execution cadence* disclosed in an SEC filing, and exit is
on intensity *collapse* at a later filing -- neither a return rank nor a yield
level.

Data contract (point-in-time, all free)
---------------------------------------
FSDS repurchase panel, one row per as-filed fact:
    ticker, cik, accession, accepted_utc, period_end, form,
    repurchase_usd, shares_repurchased, shares_outstanding
Rules: only rows with accepted_utc <= decision_time; never restated
companyfacts; no forward-filled membership; shares_outstanding is the value
filed with the same accession (dei:EntityCommonStockSharesOutstanding).

Dated membership panel:
    ticker, start, end   (inclusive; blank end = open)

The runner refuses to simulate without both files.  The 69-name survivor
snapshot is never used as a promotion proxy.

This is research code only.  Nothing here is a live or paper signal.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from trading.services.historical_simulator import V11Bar


@dataclass(frozen=True)
class Params:
    """Frozen state machine. No value is selected on the holdout."""

    lookback_adv: int = 252          # trailing sessions for dollar ADV
    vol_n: int = 60                  # trailing sessions for inverse-vol size
    top_fraction: float = 1.0 / 3.0  # top tercile of contemporaneous triggers
    min_triggers: int = 3            # otherwise use absolute intensity floor
    min_intensity: float = 0.02      # floor: >=2% of trailing dollar ADV
    min_hold_days: int = 5           # ignore same-week re-filings for exit
    max_hold_days: int = 252         # 12-month cap
    max_positions: int = 5           # concentrated lane
    gross_cap: float = 0.90
    vol_target: float = 0.22         # book vol target for inverse-vol weights
    per_name_cap: float = 0.30       # hard single-name weight cap
    derisk_dd: float = 0.20          # hard de-risk at 20% portfolio drawdown
    reenter_dd: float = 0.10          # resume only after recovering to -10%
    cost_bps: float = 10.0           # one-way base spread
    overnight_bps: float = 15.0      # extra spread per close->open held
    signal_delay_sessions: int = 1   # accepted+1 session before trading
    start_equity: float = 100_000.0


@dataclass(frozen=True)
class Filing:
    ticker: str
    accepted: date
    period_end: date
    repurchase_usd: float
    shares_repurchased: float
    shares_outstanding: float
    accession: str = ""


@dataclass
class Position:
    ticker: str
    entry_day: date
    entry_price: float
    shares: float
    entry_intensity: float
    entry_score: float


@dataclass
class RebalanceResult:
    equity_curve: List[Tuple[date, float]]
    cagr: float
    max_drawdown: float
    worst_day: float
    worst_month: float
    trades: int
    avg_hold_days: float
    overnight_pnl: float
    intraday_pnl: float
    final_equity: float


def _sessions(panel: Dict[str, List[V11Bar]]) -> List[date]:
    days = {b.date for bars in panel.values() for b in bars}
    return sorted(days)


def _bar_index(bars: Sequence[V11Bar]) -> Dict[date, int]:
    return {b.date: i for i, b in enumerate(bars)}


def dollar_adv(bars: Sequence[V11Bar], i: int, n: int) -> Optional[float]:
    if i < n:
        return None
    window = bars[i - n + 1 : i + 1]
    total = sum(b.close * b.volume for b in window)
    return total / n if total > 0 else None


def realized_vol(bars: Sequence[V11Bar], i: int, n: int) -> Optional[float]:
    if i < n + 1:
        return None
    window = bars[i - n : i + 1]
    rets = [
        math.log(window[k].close / window[k - 1].close)
        for k in range(1, len(window))
        if window[k - 1].close > 0 and window[k].close > 0
    ]
    if len(rets) < 8:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var * 252.0) or None


def intensity(filing: Filing, adv: float) -> float:
    """Primary flow signal: repurchase dollars as a fraction of dollar ADV."""
    if adv <= 0:
        return 0.0
    return filing.repurchase_usd / adv


def intensity_float(filing: Filing) -> float:
    """Secondary: shares repurchased / shares outstanding (float proxy)."""
    if filing.shares_outstanding <= 0:
        return 0.0
    return filing.shares_repurchased / filing.shares_outstanding


def _is_member(
    membership: Dict[str, List[Tuple[Optional[date], Optional[date]]]],
    ticker: str,
    day: date,
) -> bool:
    spans = membership.get(ticker)
    if not spans:
        return False
    for start, end in spans:
        if start is not None and day < start:
            continue
        if end is not None and day > end:
            continue
        return True
    return False


def _drawdown(curve: Sequence[float]) -> float:
    peak = curve[0]
    dd = 0.0
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            dd = min(dd, v / peak - 1.0)
    return dd


def _cagr(first: float, last: float, days: int) -> float:
    if first <= 0 or last <= 0 or days <= 0:
        return -1.0
    return (last / first) ** (365.25 / days) - 1.0


def _monthly(curve: Sequence[Tuple[date, float]]) -> float:
    worst = 0.0
    month_start = None
    prev = None
    for day, v in curve:
        if prev is None:
            prev = v
            month_start = day
            continue
        if day.month != month_start.month or day.year != month_start.year:
            if prev > 0:
                worst = min(worst, v / prev - 1.0)
            month_start = day
        prev = v
    return worst


def simulate(
    panel: Dict[str, List[V11Bar]],
    filings: Sequence[Filing],
    membership: Dict[str, List[Tuple[Optional[date], Optional[date]]]],
    params: Params,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
    derisk: bool = True,
    charge_overnight: bool = True,
) -> RebalanceResult:
    """Deterministic state machine: filing event -> next-open entry -> exit.

    Entry: on the first session t with t >= accepted + signal_delay, if the
    name is a member and its intensity is top-tercile (or above the absolute
    floor when too few triggers), buy at open(t+1).
    Exit: next-open after a later filing's intensity < 0.5x entry intensity,
    or after max_hold_days, or hard de-risk.
    Sizing: inverse-vol to the larger of book vol target and gross cap.
    """
    days = _sessions(panel)
    if start is not None:
        days = [d for d in days if d >= start]
    if end is not None:
        days = [d for d in days if d <= end]
    if len(days) < params.vol_n + 2:
        raise ValueError("insufficient sessions for the frozen state machine")

    idx = {t: _bar_index(b) for t, b in panel.items()}
    by_accepted: Dict[date, List[Filing]] = {}
    for f in filings:
        by_accepted.setdefault(f.accepted, []).append(f)

    cash = params.start_equity
    positions: Dict[str, Position] = {}
    pending_entry: Dict[str, Filing] = {}
    pending_exit: set[str] = set()
    peak_equity = params.start_equity
    derisked = False

    curve: List[Tuple[date, float]] = []
    entry_intensity: Dict[str, float] = {}
    hold_start: Dict[str, date] = {}
    overnight_pnl = 0.0
    intraday_pnl = 0.0
    trade_count = 0
    held_days_total = 0

    def price_on(ticker: str, day: date, field: str) -> Optional[float]:
        i = idx.get(ticker, {}).get(day)
        if i is None:
            return None
        return getattr(panel[ticker][i], field)

    for d in days:
        # 1) execute pending exits at today's open
        for ticker in list(pending_exit):
            pos = positions.pop(ticker, None)
            if pos is None:
                continue
            px = price_on(ticker, d, "open")
            if px is None:
                positions[ticker] = pos
                continue
            gross = pos.shares * px
            fee = gross * (params.cost_bps / 1e4)
            overnight_fee = gross * (params.overnight_bps / 1e4) if charge_overnight else 0.0
            cash += gross - fee - overnight_fee
            entry_intensity.pop(ticker, None)
            trade_count += 1
        pending_exit.clear()

        # 2) execute pending entries at today's open
        investable_cash = cash
        candidates: List[Tuple[float, str, Filing]] = []
        for ticker, filing in pending_entry.items():
            if ticker in positions:
                continue
            if not _is_member(membership, ticker, d):
                continue
            i = idx.get(ticker, {}).get(d)
            if i is None:
                continue
            adv = dollar_adv(panel[ticker], i - 1, params.lookback_adv)
            if adv is None:
                continue
            score = intensity(filing, adv)
            candidates.append((score, ticker, filing))
        candidates.sort(reverse=True)
        pending_entry.clear()

        # selection: top tercile, or absolute floor when breadth is thin
        selected: List[Tuple[float, str, Filing]] = []
        if candidates:
            k = max(1, int(math.ceil(len(candidates) * params.top_fraction)))
            top = candidates[:k]
            if len(candidates) >= params.min_triggers:
                selected = top
            else:
                selected = [c for c in top if c[0] >= params.min_intensity]

        free_slots = max(0, params.max_positions - len(positions))
        selected = selected[:free_slots]
        if selected and not derisked and investable_cash > 0:
            weights: Dict[str, float] = {}
            vols: List[float] = []
            inv_total = 0.0
            for score, ticker, _f in selected:
                i = idx.get(ticker, {}).get(d)
                vol = realized_vol(panel[ticker], i - 1, params.vol_n) if i else None
                if not vol or vol <= 0:
                    continue
                w = min(params.per_name_cap, 1.0 / vol)
                weights[ticker] = w
                inv_total += w
                vols.append(vol)
            if inv_total > 0:
                avg_vol = sum(vols) / len(vols) if vols else 0.22
                deployed = min(params.gross_cap, params.vol_target / max(avg_vol, 1e-6))
                deployed = max(deployed, 0.10)
                deployed = min(deployed, params.gross_cap)
                for score, ticker, filing in selected:
                    if ticker not in weights:
                        continue
                    px = price_on(ticker, d, "open")
                    if px is None or px <= 0:
                        continue
                    notional = min(
                        params.start_equity * deployed * weights[ticker] / inv_total,
                        investable_cash,
                    )
                    if notional <= 0:
                        continue
                    fee = notional * (params.cost_bps / 1e4)
                    overnight_fee = notional * (params.overnight_bps / 1e4) if charge_overnight else 0.0
                    shares = notional / px
                    cash -= notional + fee + overnight_fee
                    positions[ticker] = Position(ticker, d, px, shares, score, score)
                    entry_intensity[ticker] = score
                    hold_start[ticker] = d
                    trade_count += 1

        # 3) mark to market at today's close and account overnight/intraday legs
        equity = cash
        for ticker, pos in positions.items():
            px = price_on(ticker, d, "close")
            if px is None:
                px = pos.entry_price
            equity += pos.shares * px
            prev = price_on(ticker, d, "open")
            if prev is not None:
                prev_close_i = idx.get(ticker, {}).get(d)
                if prev_close_i is not None and prev_close_i > 0:
                    prev_close = panel[ticker][prev_close_i - 1].close
                    overnight_pnl += pos.shares * (prev - prev_close)
                    intraday_pnl += pos.shares * (px - prev)
        curve.append((d, equity))
        peak_equity = max(peak_equity, equity)

        # 4) hard de-risk / re-entry state
        dd = equity / peak_equity - 1.0 if peak_equity > 0 else 0.0
        if derisk:
            if not derisked and dd <= -params.derisk_dd:
                derisked = True
                pending_exit.update(positions.keys())
            elif derisked and dd >= -params.reenter_dd:
                derisked = False

        # 5) process filings known by this close; schedule next-open actions
        for f in by_accepted.get(d, []):
            if not _is_member(membership, f.ticker, d):
                continue
            if f.ticker in positions:
                i = idx.get(f.ticker, {}).get(d)
                if i is None:
                    continue
                adv = dollar_adv(panel[f.ticker], i, params.lookback_adv)
                if adv is None:
                    continue
                if intensity(f, adv) < 0.5 * entry_intensity.get(f.ticker, 0.0):
                    if (d - hold_start.get(f.ticker, d)).days >= params.min_hold_days:
                        pending_exit.add(f.ticker)
            else:
                pending_entry[f.ticker] = f

        # 6) time stop
        for ticker, pos in list(positions.items()):
            held = (d - hold_start.get(ticker, d)).days
            if held >= int(params.max_hold_days * 365.25 / 252.0):
                pending_exit.add(ticker)
            held_days_total += 1

    last_equity = curve[-1][1] if curve else params.start_equity
    elapsed = (days[-1] - days[0]).days
    # close any residual position at the final close for a clean mark
    return RebalanceResult(
        equity_curve=curve,
        cagr=_cagr(params.start_equity, last_equity, elapsed),
        max_drawdown=_drawdown([v for _d, v in curve]),
        worst_day=_worst_day(curve),
        worst_month=_monthly(curve),
        trades=trade_count,
        avg_hold_days=(held_days_total / trade_count) if trade_count else 0.0,
        overnight_pnl=overnight_pnl,
        intraday_pnl=intraday_pnl,
        final_equity=last_equity,
    )


def _worst_day(curve: Sequence[Tuple[date, float]]) -> float:
    worst = 0.0
    for k in range(1, len(curve)):
        prev = curve[k - 1][1]
        if prev > 0:
            worst = min(worst, curve[k][1] / prev - 1.0)
    return worst


def always_long_control(
    panel: Dict[str, List[V11Bar]],
    membership: Dict[str, List[Tuple[Optional[date], Optional[date]]]],
    params: Params,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> RebalanceResult:
    """Diversified equal-weight always-long member control, same costs."""
    days = _sessions(panel)
    if start is not None:
        days = [d for d in days if d >= start]
    if end is not None:
        days = [d for d in days if d <= end]
    idx = {t: _bar_index(b) for t, b in panel.items()}
    cash = params.start_equity
    curve: List[Tuple[date, float]] = []
    for d in days:
        members = [
            t for t in panel
            if d in idx[t] and _is_member(membership, t, d)
        ]
        equity = 0.0
        for t in members:
            i = idx[t][d]
            equity += cash / max(1, len(members)) * panel[t][i].close / panel[t][0].close
        curve.append((d, equity if members else cash))
    return RebalanceResult(
        equity_curve=curve,
        cagr=_cagr(params.start_equity, curve[-1][1], (days[-1] - days[0]).days),
        max_drawdown=_drawdown([v for _d, v in curve]),
        worst_day=_worst_day(curve),
        worst_month=_monthly(curve),
        trades=0,
        avg_hold_days=0.0,
        overnight_pnl=0.0,
        intraday_pnl=0.0,
        final_equity=curve[-1][1],
    )
