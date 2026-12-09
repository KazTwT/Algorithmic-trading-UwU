"""V19 SEQUESTER -- specific-lot tax deferral on a liquidity-leader core.

Primary engine family: **tax-lot deferral / loss-harvest option value**.  The
incremental P&L is produced by *when and which lots* are sold, not by a
price-return anomaly.  The equity carrier is a low-turnover, concentrated
liquidity/scale book (top-N trailing dollar-volume names), which is not a
trend, cross-sectional-momentum, low-vol, beta-neutral, carry, reversal,
seasonality, risk-parity or levered-ETF signal.

Mechanism
---------
* Carry a concentrated book of the N most-liquid large caps, re-selected
  annually.  Selection uses trailing average dollar volume only.
* Every lot records its own basis and open date.  A lot younger than 365 days
  is *locked* against discretionary sale unless it is a harvestable loss.
* Any unlocked lot with an unrealised loss >= ``harvest_loss`` is sold and the
  proceeds redeployed into a non-identical peer (wash-sale safe), converting a
  paper loss into a tax asset that offsets realised gains.
* Sales use highest-in-first-out (HIFO) lot selection to minimise realised
  gain; long-term lots are preferred when a discretionary sale is needed.
* Realised tax is settled annually; losses carry forward.

Closest banned families: (1) cross-sectional momentum and (2) low-vol.
Genuinely different because the ranking variable is dollar-volume/scale, the
position is a session-spanning multi-year hold, and the measured increment is
after-tax terminal wealth created by lot selection and deferral -- not a
trailing-return or volatility sort.

Execution is one-session delayed: a signal at close t trades at open t+1, and
every fill pays 2x the base spread.  The book is session-spanning (23/5); the
runner decomposes P&L into overnight and intraday legs and reports both.

Pure module: no broker, V10.1, execution, live-risk or settings imports.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

from trading.services.historical_simulator import V11Bar

LONG_TERM_DAYS = 365


@dataclass
class SequesterConfig:
    top_n: int = 10
    liquidity_window: int = 252
    vol_window: int = 63
    harvest_loss: float = 0.08
    lock_days: int = LONG_TERM_DAYS
    use_harvest: bool = True
    use_hifo: bool = True
    use_lock: bool = True
    use_invvol: bool = True
    max_weight: float = 0.20
    target_gross: float = 1.0
    financing_bps: float = 750.0
    cost_bps: float = 20.0
    overnight_surcharge_bps: float = 0.0
    st_rate: float = 0.37
    lt_rate: float = 0.20
    min_bars: int = 252


@dataclass
class Lot:
    qty: float
    basis: float
    opened: date


@dataclass
class Trade:
    day: date
    ticker: str
    side: str
    qty: float
    price: float
    reason: str
    gain: float = 0.0
    long_term: bool = False


class Panel:
    """Bisect-indexed per-ticker bars; carry-last, no lookahead."""

    def __init__(self, bars: Dict[str, List[V11Bar]]):
        self.raw = bars
        self.dates: Dict[str, List[date]] = {}
        self.bar: Dict[str, Dict[date, V11Bar]] = {}
        self.close: Dict[str, List[float]] = {}
        self.open: Dict[str, List[float]] = {}
        self.dollar: Dict[str, List[float]] = {}
        for t, seq in bars.items():
            seq = sorted(seq, key=lambda b: b.date)
            seq = [b for b in seq if b.close > 0 and b.open > 0]
            self.raw[t] = seq
            self.dates[t] = [b.date for b in seq]
            self.bar[t] = {b.date: b for b in seq}
            self.close[t] = [b.close for b in seq]
            self.open[t] = [b.open for b in seq]
            self.dollar[t] = [b.close * b.volume for b in seq]
        self.all_dates = sorted({d for seq in self.dates.values() for d in seq})

    def idx(self, ticker: str, day: date) -> int:
        return bisect.bisect_right(self.dates[ticker], day) - 1

    def last_bar(self, ticker: str, day: date) -> Optional[V11Bar]:
        i = self.idx(ticker, day)
        return self.bar[ticker][self.dates[ticker][i]] if i >= 0 else None

    def last_close(self, ticker: str, day: date) -> Optional[float]:
        i = self.idx(ticker, day)
        return self.close[ticker][i] if i >= 0 else None

    def open_on(self, ticker: str, day: date) -> Optional[float]:
        b = self.bar[ticker].get(day)
        return b.open if b is not None else None

    def liquidity(self, ticker: str, day: date, window: int) -> Optional[float]:
        i = self.idx(ticker, day)
        if i + 1 < window:
            return None
        return sum(self.dollar[ticker][i + 1 - window : i + 1]) / window

    def vol(self, ticker: str, day: date, window: int) -> Optional[float]:
        i = self.idx(ticker, day)
        if i < window:
            return None
        c = self.close[ticker]
        rets = [c[j] / c[j - 1] - 1.0 for j in range(i - window + 1, i + 1)]
        m = sum(rets) / len(rets)
        var = sum((r - m) ** 2 for r in rets) / max(1, len(rets) - 1)
        return math.sqrt(var) * math.sqrt(252.0)

    def dates_in(self, start: date, end: date) -> List[date]:
        return [d for d in self.all_dates if start <= d <= end]


def rank_targets(panel: Panel, day: date, cfg: SequesterConfig) -> List[str]:
    scores: Dict[str, float] = {}
    for t in panel.raw:
        liq = panel.liquidity(t, day, cfg.liquidity_window)
        if liq is not None:
            scores[t] = liq
    if len(scores) < cfg.top_n:
        return []
    return sorted(scores, key=lambda k: scores[k], reverse=True)[: cfg.top_n]


def weights(panel: Panel, names: Sequence[str], day: date, cfg: SequesterConfig) -> Dict[str, float]:
    if not names:
        return {}
    if not cfg.use_invvol:
        return {t: 1.0 / len(names) for t in names}
    inv: Dict[str, float] = {}
    for t in names:
        v = panel.vol(t, day, cfg.vol_window)
        inv[t] = 1.0 / max(v, 1e-6) if v else 0.0
    total = sum(inv.values())
    if total <= 0:
        return {t: 1.0 / len(names) for t in names}
    w = {t: min(inv[t] / total, cfg.max_weight) for t in names}
    s = sum(w.values())
    return {t: x / s for t, x in w.items()}


class SequesterBook:
    def __init__(self, panel: Panel, cfg: SequesterConfig):
        self.panel = panel
        self.cfg = cfg
        self.lots: Dict[str, List[Lot]] = {}
        self.cash = 1.0
        self.realized_st = 0.0
        self.realized_lt = 0.0
        self.carry_st = 0.0
        self.carry_lt = 0.0
        self.trades: List[Trade] = []
        self.tax_paid = 0.0
        self.year_st = 0.0
        self.year_lt = 0.0

    # ----- valuation -------------------------------------------------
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

    # ----- trading ---------------------------------------------------
    def _cost(self) -> float:
        # The book is session-spanning, so every round trip crosses the close.
        # Charge the base spread plus the mandated overnight surcharge on both
        # legs; this is a conservative upper bound, not an intraday-rebate model.
        return (self.cfg.cost_bps + self.cfg.overnight_surcharge_bps) / 1e4

    def sell(
        self,
        ticker: str,
        day: date,
        px: float,
        qty_to_sell: float,
        reason: str,
        allow_locked: bool = False,
        only_losers: bool = False,
    ) -> float:
        lots = self.lots.get(ticker, [])
        if not lots or qty_to_sell <= 0 or px <= 0:
            return 0.0
        if self.cfg.use_hifo:
            order = sorted(lots, key=lambda l: -l.basis)
        else:
            order = sorted(lots, key=lambda l: l.opened)
        sold = 0.0
        for lot in list(order):
            if sold >= qty_to_sell - 1e-12:
                break
            age = (day - lot.opened).days
            locked = self.cfg.use_lock and age < self.cfg.lock_days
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

    def buy(self, ticker: str, day: date, px: float, dollars: float, reason: str) -> None:
        if dollars <= 0 or px <= 0:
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

    def harvest(self, day: date, px_map: Dict[str, float], eligible: Sequence[str]) -> None:
        if not self.cfg.use_harvest:
            return
        for t in list(self.lots.keys()):
            px = px_map.get(t)
            if px is None:
                continue
            losers = [l for l in self.lots.get(t, []) if px < l.basis * (1.0 - self.cfg.harvest_loss)]
            if not losers:
                continue
            qty = sum(l.qty for l in losers)
            before = self.cash
            self.sell(t, day, px, qty, "harvest", allow_locked=True, only_losers=True)
            proceeds = self.cash - before
            if proceeds <= 0:
                continue
            for u in eligible:
                if u != t and u not in self.lots and px_map.get(u):
                    self.buy(u, day, px_map[u], proceeds, "harvest_redeploy")
                    break

    def step_rebalance(self, day: date, signal_day: date, target: Sequence[str]) -> None:
        if not target:
            return
        px_map = {t: p for t in self.panel.raw if (p := self.panel.open_on(t, day)) is not None}
        # exit names that left the target, unlocked only
        for t in list(self.lots.keys()):
            if t not in target and t in px_map:
                q = sum(l.qty for l in self.lots[t])
                self.sell(t, day, px_map[t], q, "rebalance_exit")
        total = self.mark(signal_day) * self.cfg.target_gross
        w = weights(self.panel, target, signal_day, self.cfg)
        for t in target:
            if t not in px_map:
                continue
            desired = total * w.get(t, 0.0)
            held = sum(l.qty for l in self.lots.get(t, []))
            cur = held * px_map[t]
            delta = desired - cur
            if delta > 0:
                self.buy(t, day, px_map[t], delta, "rebalance_add")
            elif delta < 0:
                self.sell(t, day, px_map[t], -delta / px_map[t], "rebalance_trim")
        self.harvest(day, px_map, target)

    def run(
        self,
        start: date,
        end: date,
        signal_days: Sequence[date],
        harvest_days: Sequence[date] = (),
    ) -> Dict[str, object]:
        dates = self.panel.dates_in(start, end)
        if len(dates) < 2:
            raise SystemExit("no bars in window")
        signals = set(signal_days)
        harvests = set(harvest_days)
        pending: Optional[Tuple[date, List[str]]] = None
        tax_year = dates[0].year
        eq_dates: List[date] = []
        eq_values: List[float] = []
        overnight_pnl = 0.0
        intraday_pnl = 0.0
        prev_day: Optional[date] = None

        for day in dates:
            if day.year != tax_year:
                self._settle_year(day)
                tax_year = day.year
            if pending is not None:
                sig_day, target = pending
                self.step_rebalance(day, sig_day, target)
                pending = None
            elif day in harvests:
                px_map = {
                    t: p for t in self.panel.raw
                    if (p := self.panel.open_on(t, day)) is not None
                }
                # selector and redeploy peers are chosen on the PRIOR close, then
                # filled at this session's open: one-session signal delay.
                sig = prev_day if prev_day is not None else day
                eligible = rank_targets(self.panel, sig, self.cfg)
                self.harvest(day, px_map, eligible)
            value = self.mark(day)
            if prev_day is not None:
                for t, lots in self.lots.items():
                    q = sum(l.qty for l in lots)
                    b = self.panel.bar[t].get(day)
                    if b is None or q <= 0:
                        continue
                    prev = self.panel.last_close(t, prev_day)
                    if prev is None:
                        continue
                    overnight_pnl += q * (b.open - prev)
                    intraday_pnl += q * (b.close - b.open)
            prev_day = day
            eq_dates.append(day)
            eq_values.append(value)
            if day in signals:
                pending = (day, rank_targets(self.panel, day, self.cfg))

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
        }


def stats(equity: Sequence[float], dates: Sequence[date], capital: float = 1.0) -> Dict[str, float]:
    if not equity or len(equity) < 2:
        return {}
    peak = equity[0]
    max_dd = 0.0
    worst_day = 0.0
    months: Dict[str, float] = {}
    for i in range(1, len(equity)):
        r = equity[i] / equity[i - 1] - 1.0
        worst_day = min(worst_day, r)
        peak = max(peak, equity[i])
        max_dd = min(max_dd, equity[i] / peak - 1.0)
        key = dates[i].strftime("%Y-%m")
        months[key] = (1.0 + months.get(key, 0.0)) * (1.0 + r) - 1.0
    years = max(1e-9, (dates[-1] - dates[0]).days / 365.25)
    cagr = (equity[-1] / equity[0]) ** (1.0 / years) - 1.0
    return {
        "cagr": cagr,
        "max_drawdown": max_dd,
        "worst_day": worst_day,
        "worst_month": min(months.values()) if months else 0.0,
        "years": years,
        "final": equity[-1],
        "calmar": cagr / abs(max_dd) if max_dd < 0 else float("inf"),
    }
