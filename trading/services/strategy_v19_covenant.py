"""V19 COVENANT -- point-in-time as-filed corporate capital allocation.

Primary engine family: **net share-repurchase commitment read from as-filed
SEC facts**.  The trigger is a *filed* cash commitment (buybacks) that
mechanically shrinks the share count; it is not a price forecast.  The book
holds winners past the 365-day long-term boundary, so the tax lane's mechanism
(structural long-term deferral) is part of the construction, not an overlay
bolted onto a fast-turnover carrier.

Mechanism
---------
* Quarterly, using only facts whose ``accepted`` timestamp is <= the signal
  close: ``BBY = PaymentsForRepurchaseOfCommonStock (latest annual) /
  (CommonStockSharesOutstanding * close)``.  Require year-over-year shares not
  increasing and positive operating cash flow.  ``prevrpt`` rows are dropped;
  duplicate periods keep the *earliest* accepted filing (never a later
  restatement).
* Rank BBY, equal-weight the top ``top_n``.  A held name that falls out of the
  target is not sold before ``min_hold_days`` (the long-term-deferral arm).
* Sell-to-cash tax-loss harvest only: lots older than 365 days with an
  unrealised loss >= ``harvest_loss`` are sold to cash (no peer redeploy, so
  the ablation isolates tax timing, never cross-sectional rotation).  A wash
  block forbids re-buying the harvested name for ``wash_days``.
* Costs: base spread both legs plus the mandated overnight surcharge; fills are
  next-open after a one-session signal delay.  Session-spanning, so P&L is
  decomposed into overnight and intraday legs.

Pure module: no broker, V10.1, execution, live-risk or settings imports.
"""

from __future__ import annotations

import bisect
import csv
import gzip
import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from trading.services.strategy_v19_sequester import (
    LONG_TERM_DAYS,
    Lot,
    Panel,
    Trade,
    stats,
)

BUYBACK = "PaymentsForRepurchaseOfCommonStock"
# ``CommonStockSharesOutstanding`` is scale-inconsistent across filers in FSDS
# (1.0, 391, 9000, 5.17e9 ...).  The diluted weighted-average share count is a
# consistent actual-count series, so it is the share basis here.
SHARES = "WeightedAverageNumberOfDilutedSharesOutstanding"
CFO = "NetCashProvidedByUsedInOperatingActivities"
STALE_DAYS = 460


@dataclass
class CovenantConfig:
    top_n: int = 5
    min_hold_days: int = LONG_TERM_DAYS
    harvest_loss: float = 0.08
    wash_days: int = 30
    use_harvest: bool = True
    use_min_hold: bool = True
    # ``bby`` ranks raw buyback yield; ``ncs`` ranks net share contraction
    # (the mechanical float shrink) with no price in the denominator.
    rank_mode: str = "bby"
    max_weight: float = 0.30
    target_gross: float = 1.0
    cost_bps: float = 40.0
    overnight_surcharge_bps: float = 25.0
    financing_bps: float = 750.0
    st_rate: float = 0.37
    lt_rate: float = 0.20
    stale_days: int = 460


def _parse_day(raw: str) -> Optional[date]:
    raw = (raw or "").strip()
    if len(raw) < 8:
        return None
    try:
        return date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None


class Fundamentals:
    """As-of, as-filed facts keyed by CIK.  Single streaming pass."""

    def __init__(self, path, ciks: Sequence[int], tags=(BUYBACK, SHARES, CFO)):
        self.ciks = set(int(c) for c in ciks)
        self.present = {t: False for t in tags}
        # (cik, tag) -> {period: (accepted_day, qtrs, value)}
        self.facts: Dict[Tuple[int, str], Dict[date, Tuple[date, int, float]]] = {}
        with gzip.open(str(path), "rt", newline="") as handle:
            reader = csv.DictReader(handle)
            for row in reader:
                if row["tag"] not in tags:
                    continue
                try:
                    cik = int(row["cik"])
                except (TypeError, ValueError):
                    continue
                if cik not in self.ciks:
                    continue
                if str(row.get("prevrpt", "0")).strip() not in ("0", "0.0", ""):
                    continue
                period = _parse_day(row.get("period", ""))
                accepted = _parse_day((row.get("accepted") or "").replace("-", "")[:8])
                ddate = _parse_day(row.get("ddate", ""))
                if accepted is None:
                    continue
                key_day = ddate or period
                if key_day is None:
                    continue
                try:
                    qtrs = int(float(row.get("qtrs") or 0))
                    value = float(row.get("value"))
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(value):
                    continue
                bucket = self.facts.setdefault((cik, row["tag"]), {})
                prev = bucket.get(key_day)
                if prev is None or accepted < prev[0]:
                    bucket[key_day] = (accepted, qtrs, value)
                self.present[row["tag"]] = True

    def _latest(self, cik: int, tag: str, day: date, qtrs: Optional[int] = None):
        bucket = self.facts.get((cik, tag)) or {}
        best = None
        for key_day, (accepted, q, value) in bucket.items():
            if accepted > day or key_day > day:
                continue
            if qtrs is not None and q != qtrs:
                continue
            if best is None or key_day > best[0]:
                best = (key_day, q, value)
        return best

    def buyback_annual(self, cik: int, day: date) -> Optional[float]:
        best = self._latest(cik, BUYBACK, day, qtrs=4)
        if best is None or (day - best[0]).days > STALE_DAYS:
            return None
        return best[2]

    def cfo_annual(self, cik: int, day: date) -> Optional[float]:
        best = self._latest(cik, CFO, day, qtrs=4)
        if best is None or (day - best[0]).days > STALE_DAYS:
            return None
        return best[2]

    def shares_now(self, cik: int, day: date) -> Optional[float]:
        # Diluted weighted-average share count: annual preferred, else latest
        # available duration row.  Actual counts, not the class-level cover tag.
        best = self._latest(cik, SHARES, day, qtrs=4)
        if best is None:
            best = self._latest(cik, SHARES, day)
        if best is None or (day - best[0]).days > STALE_DAYS:
            return None
        return best[2]

    def shares_yoy(self, cik: int, day: date) -> Optional[float]:
        now = self._latest(cik, SHARES, day, qtrs=4)
        if now is None:
            return None
        bucket = self.facts.get((cik, SHARES)) or {}
        cutoff = now[0] - timedelta(days=365)
        prior = None
        for key_day, (accepted, q, value) in bucket.items():
            if accepted > day or key_day > day or key_day > cutoff:
                continue
            if q not in (1, 2, 3, 4) or value <= 0:
                continue
            if prior is None or key_day > prior[0]:
                prior = (key_day, value)
        if prior is None or prior[1] <= 0:
            return None
        return now[2] / prior[1] - 1.0


class CovenantBook:
    def __init__(self, panel: Panel, fundamentals: Fundamentals, cik_of: Dict[str, int],
                 cfg: CovenantConfig):
        self.panel = panel
        self.fund = fundamentals
        self.cik_of = cik_of
        self.cfg = cfg
        self.lots: Dict[str, List[Lot]] = {}
        self.cash = 1.0
        self.wash: Dict[str, date] = {}
        self.realized_st = 0.0
        self.realized_lt = 0.0
        self.carry_st = 0.0
        self.carry_lt = 0.0
        self.year_st = 0.0
        self.year_lt = 0.0
        self.tax_paid = 0.0
        self.trades: List[Trade] = []
        self.harvest_notional = 0.0
        self.harvest_saved = 0.0
        self.cik_quality: Dict[Tuple[str, date], bool] = {}

    # ---- valuation -------------------------------------------------
    def mark(self, day: date) -> float:
        val = self.cash
        for t, lots in self.lots.items():
            px = self.panel.last_close(t, day)
            if px is not None:
                val += sum(l.qty for l in lots) * px
        return val

    def _settle_year(self, day: date, final: bool = False) -> None:
        st = self.year_st + self.carry_st
        lt = self.year_lt + self.carry_lt
        if st < 0:
            lt += st
            st = 0.0
        if lt < 0:
            st += lt
            lt = 0.0
        tax = self.cfg.st_rate * max(st, 0.0) + self.cfg.lt_rate * max(lt, 0.0)
        self.cash -= tax
        self.tax_paid += tax
        self.realized_st += st
        self.realized_lt += lt
        self.year_st = 0.0
        self.year_lt = 0.0
        self.carry_st = min(st, 0.0)
        self.carry_lt = min(lt, 0.0)

    def _cost(self) -> float:
        return (self.cfg.cost_bps + self.cfg.overnight_surcharge_bps) / 1e4

    # ---- trading ---------------------------------------------------
    def sell(self, ticker, day, px, qty_to_sell, reason, allow_locked=False,
             only_losers=False) -> float:
        lots = self.lots.get(ticker, [])
        if not lots or qty_to_sell <= 0 or px <= 0:
            return 0.0
        order = sorted(lots, key=lambda l: -l.basis)  # HIFO
        sold = 0.0
        for lot in list(order):
            if sold >= qty_to_sell - 1e-12:
                break
            age = (day - lot.opened).days
            locked = self.cfg.use_min_hold and age < self.cfg.min_hold_days
            losing = px < lot.basis * (1.0 - self.cfg.harvest_loss)
            if only_losers and px >= lot.basis:
                continue
            if locked and not allow_locked and not (self.cfg.use_harvest and losing):
                continue
            take = min(lot.qty, qty_to_sell - sold)
            lot.qty -= take
            sold += take
            gain = (px - lot.basis) * take
            long_term = age >= LONG_TERM_DAYS
            self.trades.append(Trade(day, ticker, "sell", take, px, reason, gain, long_term))
            if long_term:
                self.year_lt += gain
            else:
                self.year_st += gain
            self.cash += take * px * (1.0 - self._cost())
            if lot.qty <= 1e-12:
                lots.remove(lot)
        if not lots:
            self.lots.pop(ticker, None)
        return sold

    def buy(self, ticker, day, px, dollars, reason) -> None:
        if dollars <= 0 or px <= 0:
            return
        last = self.wash.get(ticker)
        if last is not None and (day - last).days < self.cfg.wash_days:
            return
        fee = 1.0 + self._cost()
        if dollars * fee > self.cash:
            dollars = max(0.0, self.cash / fee)
        if dollars <= 0:
            return
        qty = dollars / px
        self.cash -= qty * px * fee
        self.lots.setdefault(ticker, []).append(Lot(qty, px, day))
        self.trades.append(Trade(day, ticker, "buy", qty, px, reason))

    def harvest(self, day: date) -> None:
        if not self.cfg.use_harvest:
            return
        px_map = {t: p for t in self.panel.raw
                  if (p := self.panel.open_on(t, day)) is not None}
        for t in list(self.lots.keys()):
            px = px_map.get(t)
            if px is None:
                continue
            losers = [l for l in self.lots.get(t, [])
                      if px < l.basis * (1.0 - self.cfg.harvest_loss)
                      and (day - l.opened).days >= LONG_TERM_DAYS]
            if not losers:
                continue
            qty = sum(l.qty for l in losers)
            before = self.cash
            sold = self.sell(t, day, px, qty, "harvest", only_losers=True,
                             allow_locked=False)
            if sold > 0:
                self.harvest_notional += sold * px
                self.harvest_saved += (before - self.cash) * 0.0  # filled annually
                self.wash[t] = day

    def quality(self, ticker: str, day: date) -> bool:
        cik = self.cik_of.get(ticker)
        if cik is None:
            return False
        cfo = self.fund.cfo_annual(cik, day)
        bby = self.fund.buyback_annual(cik, day)
        sy = self.fund.shares_yoy(cik, day)
        sh = self.fund.shares_now(cik, day)
        px = self.panel.last_close(ticker, day)
        if cfo is None or cfo <= 0 or bby is None or bby <= 0:
            return False
        if sy is None or sy > 0.0:
            return False
        if sh is None or px is None or sh * px <= 0:
            return False
        return True

    def bby(self, ticker: str, day: date) -> Optional[float]:
        cik = self.cik_of.get(ticker)
        if cik is None:
            return None
        bby = self.fund.buyback_annual(cik, day)
        sh = self.fund.shares_now(cik, day)
        px = self.panel.last_close(ticker, day)
        if bby is None or sh is None or px is None or sh * px <= 0:
            return None
        return bby / (sh * px)

    def ncs(self, ticker: str, day: date) -> Optional[float]:
        cik = self.cik_of.get(ticker)
        if cik is None:
            return None
        sy = self.fund.shares_yoy(cik, day)
        if sy is None or sy > 0.0:
            return None
        return -sy  # larger = more float retired

    def rank_targets(self, day: date) -> List[str]:
        scores = {}
        for t in self.panel.raw:
            if not self.quality(t, day):
                continue
            if self.cfg.rank_mode == "ncs":
                v = self.ncs(t, day)
            elif self.cfg.rank_mode == "bby":
                v = self.bby(t, day)
            else:
                raise ValueError(f"unknown rank_mode {self.cfg.rank_mode!r}")
            if v is not None and v > 0:
                scores[t] = v
        return sorted(scores, key=lambda k: scores[k], reverse=True)[: self.cfg.top_n]

    def _shares_rising(self, ticker: str, day: date) -> bool:
        cik = self.cik_of.get(ticker)
        if cik is None:
            return False
        sy = self.fund.shares_yoy(cik, day)
        return sy is not None and sy > 0.02

    def step_rebalance(self, day: date, target: Sequence[str]) -> None:
        px_map = {t: p for t in self.panel.raw
                  if (p := self.panel.open_on(t, day)) is not None}
        # exits: hard share-dilution, or target drop once min hold elapsed
        for t in list(self.lots.keys()):
            if t not in px_map:
                continue
            q = sum(l.qty for l in self.lots[t])
            age = min((day - l.opened).days for l in self.lots[t])
            drop = t not in target and (not self.cfg.use_min_hold or age >= self.cfg.min_hold_days)
            if drop or self._shares_rising(t, day):
                self.sell(t, day, px_map[t], q, "rebalance_exit", allow_locked=True)
        # slots: retained min-hold names first, then fresh targets
        retained = list(self.lots.keys())
        slots = max(0, self.cfg.top_n - len(retained))
        desired = retained + [t for t in target if t not in retained][:slots]
        if not desired:
            return
        total = self.mark(day) * self.cfg.target_gross
        w = min(self.cfg.max_weight, 1.0 / len(desired))
        for t in desired:
            px = px_map.get(t)
            if px is None:
                continue
            held = sum(l.qty for l in self.lots.get(t, []))
            delta = total * w - held * px
            if delta > 0:
                self.buy(t, day, px, delta, "rebalance_add")
            elif delta < 0:
                self.sell(t, day, px, -delta / px, "rebalance_trim")

    def run(self, start: date, end: date, signal_days: Sequence[date],
            harvest_days: Sequence[date] = ()) -> Dict[str, object]:
        dates = self.panel.dates_in(start, end)
        if len(dates) < 2:
            raise SystemExit("no bars in window")
        signals = set(signal_days)
        harvests = set(harvest_days)
        pending = None
        tax_year = dates[0].year
        eq_dates: List[date] = []
        eq_values: List[float] = []
        overnight_pnl = 0.0
        intraday_pnl = 0.0
        prev_day = None
        for day in dates:
            if day.year != tax_year:
                self._settle_year(day)
                tax_year = day.year
            if pending is not None:
                self.step_rebalance(day, pending)
                pending = None
            elif day in harvests:
                self.harvest(day)
            value = self.mark(day)
            if prev_day is not None:
                for t, lots in self.lots.items():
                    q = sum(l.qty for l in lots)
                    b = self.panel.bar[t].get(day)
                    prev = self.panel.last_close(t, prev_day)
                    if b is None or q <= 0 or prev is None:
                        continue
                    overnight_pnl += q * (b.open - prev)
                    intraday_pnl += q * (b.close - b.open)
            prev_day = day
            eq_dates.append(day)
            eq_values.append(value)
            if day in signals:
                pending = self.rank_targets(day)
        if prev_day is not None:
            for t in list(self.lots.keys()):
                px = self.panel.last_close(t, dates[-1])
                if px is None:
                    continue
                q = sum(l.qty for l in self.lots[t])
                self.sell(t, dates[-1], px, q, "final", allow_locked=True)
        self._settle_year(dates[-1], final=True)
        return {
            "dates": eq_dates,
            "equity": eq_values,
            "pre_tax_final": eq_values[-1],
            "after_tax_final": self.cash,
            "realized_st": self.realized_st,
            "realized_lt": self.realized_lt,
            "tax_paid": self.tax_paid,
            "trades": self.trades,
            "overnight_pnl": overnight_pnl,
            "intraday_pnl": intraday_pnl,
            "harvest_notional": self.harvest_notional,
        }
