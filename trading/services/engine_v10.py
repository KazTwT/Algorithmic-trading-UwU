"""Live dispatch host for Strategy V10.1 — the only strategy in the system.

V10.1 is a single-fund leveraged-ETF rotation on a QQQ regime ladder (see
``trading/services/strategy_v10.py`` and ``docs/strategy_v10_scorecard.md``).
There is no cross-sectional screening, no tranche pyramid and no short book:
the strategy produces one target allocation at each session's close and the
execution host reconciles the portfolio to it.

This module is the bridge between the strategy and the database:

* **Price data** comes from ``trading_pricedata`` (``PriceData``).  This module
  only ever *reads* that table.
* **State** is not persisted.  The decision state machine is replayed over the
  available history on every cycle, so the outcome is a pure function of the
  stored bars: no stale counter can survive a missed cycle, a restart or a
  manual run.  The replay is cheap (a few hundred sessions).
* **Sizing** converts target weights into whole-share allocations against the
  portfolio's own equity, capped at 100 % gross with no borrowing — leverage
  lives inside the fund (TQQQ 3x / QLD 2x), so margin interest is always zero.
* **Execution** is left to ``AutoTraderService.rebalance()``; ``plan()`` is
  side-effect free so the same numbers can be inspected before anything trades.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from django.core.cache import cache
from django.db.models import Count, Max, Min, Q, Sum

from trading.models import PriceData, Stock
from trading.services.market_calendar import expected_decision_session, is_trading_day
from trading.services.overnight_policy import rth_close_problem
from trading.services.strategy_v10 import (
    CALM,
    CHOPPY,
    DEFAULT_V10_CONFIG,
    ELEVATED,
    V10Decision,
    V10State,
    generate_v10_decision,
)
from trading.services.v10_simulator import V10Feed

logger = logging.getLogger(__name__)

STRATEGY_KEY = "v10"
STRATEGY_LABEL = "Strategy V10.1 (Leveraged ETF Rotation)"
REGIME_TICKER = "QQQ"
# Every fund the ladder can name, plus the cash proxy.
ASSET_TICKERS: Tuple[str, ...] = ("TQQQ", "QLD", "QQQ", "BIL")
BENCHMARK_TICKERS: Tuple[str, ...] = ("SPY",)
# Fraction of equity that may be committed; the rest absorbs the open gap.
CASH_CUSHION = Decimal("0.997")
FALLBACK_CAPITAL = Decimal("250000.00")
# Sizing only needs the newest usable RTH close.  Reading a small tail per
# ticker skips night-session prints without scanning years of stored bars.
LATEST_QUOTE_LOOKBACK_BARS = 10


@dataclass(frozen=True)
class V10LiveBar:
    """The bar shape ``V10Feed`` expects."""

    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int


def _dec(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


class V10Engine:
    """Compute, size and describe one V10.1 target allocation."""

    def __init__(
        self,
        portfolio: Any = None,
        settings: Any = None,
        config: Optional[Mapping[str, Any]] = None,
        decision_date: Optional[date] = None,
    ):
        self.portfolio = portfolio
        self.settings = settings
        merged = dict(DEFAULT_V10_CONFIG)
        if config:
            merged.update(dict(config))
        self.config: Dict[str, Any] = merged
        # The session whose completed close the decision must use.  Live
        # cycles default to the previous NYSE session; tests and replays pass
        # an explicit date.  A later bar (e.g. a partial same-day bar) makes
        # the projection stale and the cycle refuses to trade.
        self.decision_date = decision_date
        self.last_frame_ready = False
        self.sessions_available = 0
        # Bars that were present but could not be proven to be regular-session
        # closes.  They are never replayed; ``plan()`` reports them when they
        # sit on a session the strategy needs.
        self.unverified_bars: List[Dict[str, Any]] = []

    # -- universe ----------------------------------------------------------

    @staticmethod
    def tickers() -> Tuple[str, ...]:
        ordered = (REGIME_TICKER,) + ASSET_TICKERS + BENCHMARK_TICKERS
        return tuple(dict.fromkeys(ordered))

    def _decision_cutoff(self) -> date:
        """Newest session whose close is final and usable by V10.1.

        Any stored bar newer than this is an unfinished same-day bar (or a
        foreign future timestamp).  The legacy ingestion paths did not filter
        those, and letting one into the replay moved the strategy clock off the
        completed session.
        """
        return self.decision_date or expected_decision_session()

    def ensure_universe(self) -> Dict[str, Stock]:
        """Return ``ticker -> Stock`` for the V10 universe, creating rows."""

        stocks: Dict[str, Stock] = {}
        for ticker in self.tickers():
            stock, _ = Stock.objects.get_or_create(
                ticker=ticker,
                defaults={"name": f"{ticker} ETF", "sector": "ETF"},
            )
            stocks[ticker] = stock
        return stocks

    # -- data --------------------------------------------------------------

    def load_bars(self) -> Dict[str, List[V10LiveBar]]:
        """Read the universe's daily bars as one fully adjusted OHLC series.

        The strategy was calibrated on split/dividend-adjusted bars, so every
        price field is put on the adjusted scale: ``open``/``high``/``low`` are
        multiplied by ``adjusted_close / close`` and volume is divided by that
        same factor (which preserves dollar volume).  Without this the live
        table -- raw OHLC plus an adjusted close -- would hand the simulator a
        mixed series, and a window that straddles a fund split would mark equity
        at the raw open and the adjusted close and be wrong by the split factor.

        Sizing is different: a share actually trades at the **raw** close, which
        is what :meth:`latest_quotes` returns.  This method only feeds the
        regime/backtest series.
        """

        tickers = self.tickers()
        cutoff = self._decision_cutoff()
        self.unverified_bars = []
        rows = (
            PriceData.objects.filter(
                stock__ticker__in=tickers,
                date__lte=cutoff,
            )
            .values_list(
                "stock__ticker",
                "date",
                "open_price",
                "high",
                "low",
                "close",
                "adjusted_close",
                "volume",
                "session_kind",
                "close_minute_et",
            )
            .order_by("date")
        )
        bars: Dict[str, List[V10LiveBar]] = {}
        for (
            ticker,
            day,
            open_,
            high,
            low,
            close,
            adjusted,
            volume,
            session_kind,
            close_minute,
        ) in rows:
            if close is None or float(close) <= 0:
                continue
            # A NULL adjusted close means the row is raw-only.  Using it as if
            # it were adjusted hides split gaps; drop the session instead so the
            # replay cannot silently construct a mixed series.
            if adjusted is None or float(adjusted) <= 0:
                continue
            # Strategy V10.1 is calibrated on RTH closes.  From the 23/5 launch
            # a daily bar that cannot prove an RTH close (a night-session or
            # unfinished bar, or an unstamped new-era row) is dropped, never
            # substituted with the newest available price.
            problem = rth_close_problem(day, session_kind, close_minute)
            if problem:
                self.unverified_bars.append({"ticker": ticker, "reason": problem})
                continue
            raw_close = float(close)
            adjusted_close = float(adjusted)
            # One factor for the whole bar: the adjusted series must stay
            # internally consistent (high >= max(open, close), low <= min(...)).
            factor = adjusted_close / raw_close
            share_volume = int(volume or 0)
            if factor > 0 and share_volume:
                share_volume = int(share_volume / factor)
            bars.setdefault(ticker, []).append(
                V10LiveBar(
                    date=day,
                    open=float(open_ or close) * factor,
                    high=float(high or close) * factor,
                    low=float(low or close) * factor,
                    close=adjusted_close,
                    volume=share_volume,
                )
            )
        return bars

    def latest_quotes(self) -> Dict[str, Tuple[date, Decimal]]:
        """Most recent raw close per ticker, with the date it was struck.

        Sizing uses the raw close because that is the price a share trades at.
        The date is returned as well so :meth:`plan` can refuse a stale quote
        instead of sizing an order off a bar from an older session.  One query
        replaces the six per-ticker lookups the old ``sizing_prices`` made.
        """

        quotes: Dict[str, Tuple[date, Decimal]] = {}
        cutoff = self._decision_cutoff()
        for ticker in self.tickers():
            rows = (
                PriceData.objects.filter(
                    stock__ticker=ticker,
                    date__lte=cutoff,
                )
                .exclude(close__isnull=True)
                .order_by("-date")
                .values_list("date", "close", "session_kind", "close_minute_et")[
                    :LATEST_QUOTE_LOOKBACK_BARS
                ]
            )
            for day, close, session_kind, close_minute in rows:
                if close is None or float(close) <= 0:
                    continue
                # Sizing a share at a 20:00 or night-session print would size
                # the order at a price that is not the audited daily close.
                if rth_close_problem(day, session_kind, close_minute):
                    continue
                quotes[ticker] = (day, Decimal(str(close)))
                break
        return quotes

    def sizing_prices(self) -> Dict[str, Decimal]:
        """Latest raw close per ticker — what a share is worth today."""

        return {ticker: price for ticker, (_day, price) in self.latest_quotes().items()}

    # -- decision ----------------------------------------------------------

    def latest_provenance(self) -> Dict[str, Dict[str, Any]]:
        """Newest stored bar provenance per V10 ticker (date/kind/minute/verified)."""

        from trading.services.overnight_policy import rth_close_problem

        cutoff = self._decision_cutoff()
        tickers = list(self.tickers())
        # One grouped aggregate plus one date-bounded scan instead of a
        # ``order_by('-date').first()`` round trip per ticker: five tickers
        # meant five queries on every desk render.
        newest = dict(
            PriceData.objects.filter(stock__ticker__in=tickers, date__lte=cutoff)
            .values("stock__ticker")
            .annotate(last=Max("date"))
            .values_list("stock__ticker", "last")
        )
        if not newest:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for ticker, day, kind, minute in (
            PriceData.objects.filter(
                stock__ticker__in=list(newest), date__in=set(newest.values())
            ).values_list("stock__ticker", "date", "session_kind", "close_minute_et")
        ):
            if newest.get(ticker) != day:
                continue
            out[ticker] = {
                "date": day.isoformat(),
                "session_kind": kind,
                "close_minute_et": minute,
                "verified": rth_close_problem(day, kind, minute) is None,
            }
        return out

    def decision(self) -> Tuple[Optional[V10Decision], str]:
        """Replayed decision, cached by the stored V10 data fingerprint.

        A rapid-fire cycle used to load every stored bar and replay the whole
        state machine on each wake-up.  The replay is still the source of truth,
        but the same stored series/config/decision date yields the same result,
        so cache it for a short window (and invalidate naturally when a bar is
        added/repaired and the fingerprint changes).
        """

        cutoff = self._decision_cutoff()
        stats = PriceData.objects.filter(
            stock__ticker__in=self.tickers(), date__lte=cutoff
        ).aggregate(
            rows=Count("id"),
            max_id=Max("id"),
            last=Max("date"),
            first=Min("date"),
            close_sum=Sum("close"),
            adjusted_sum=Sum("adjusted_close"),
            volume_sum=Sum("volume"),
            rth_rows=Count(
                "id",
                filter=Q(
                    session_kind=PriceData.SESSION_RTH,
                    close_minute_et__isnull=False,
                ),
            ),
        )
        fingerprint_raw = "|".join(
            [
                "v10_decision:v4",
                str(cutoff),
                str(stats["rows"]),
                str(stats["max_id"]),
                str(stats["last"]),
                str(stats["first"]),
                str(stats["close_sum"]),
                str(stats["adjusted_sum"]),
                str(stats["volume_sum"]),
                str(stats["rth_rows"]),
                str(sorted(self.config.items())),
            ]
        )
        fingerprint = (
            "v10_decision:" + hashlib.sha256(
                fingerprint_raw.encode("utf-8")
            ).hexdigest()
        )
        cached = cache.get(fingerprint)
        if cached is not None:
            decision, error, frame_ready, sessions = cached
            self.last_frame_ready = bool(frame_ready)
            self.sessions_available = int(sessions)
            return decision, error

        decision, error = self._compute_decision()
        if decision is not None:
            cache.set(
                fingerprint,
                (
                    decision,
                    error,
                    self.last_frame_ready,
                    self.sessions_available,
                ),
                60,
            )
        return decision, error

    def _compute_decision(self) -> Tuple[Optional[V10Decision], str]:
        """Replay the state machine over stored history and return today's call.

        Sets ``self.last_frame_ready`` so the caller can tell a genuine cash
        signal apart from "the data is not there yet".  The two must never be
        confused: the first means sell, the second means do nothing.
        """

        self.last_frame_ready = False
        self.sessions_available = 0
        bars = self.load_bars()
        if not bars.get(REGIME_TICKER):
            return None, f"no {REGIME_TICKER} price history in trading_pricedata"

        try:
            feed = V10Feed(bars, self.config)
        except ValueError as exc:
            return None, f"cannot build the V10 feed: {exc}"

        # The regime fund's own sessions *are* the strategy clock.  A date that
        # exists only in another series (an extra/stale BIL or SPY bar) must not
        # produce a V10 decision: a frame would be missing there and the replay
        # would sit in cash for a day the market never offered.
        days = list(feed.regime_series.dates)
        if not days:
            return None, f"no sessions available for {REGIME_TICKER}"
        self.sessions_available = len(days)

        state = V10State()
        decision: Optional[V10Decision] = None
        for day in days:
            frame = feed.frame(day)
            self.last_frame_ready = bool(frame is not None and frame.ready)
            decision = generate_v10_decision(frame, state, self.config)
            state = decision.state
        return decision, ""

    # -- sizing ------------------------------------------------------------

    def equity(self) -> Decimal:
        if self.portfolio is None:
            return Decimal("0.00")
        try:
            value = self.portfolio.calculate_total_value()
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("[V10Engine] calculate_total_value failed: %s", exc)
            value = getattr(self.portfolio, "total_value", None)
        equity = _dec(value) or Decimal("0.00")
        if equity <= 0:
            equity = _dec(getattr(self.portfolio, "current_cash", None)) or Decimal("0.00")
        return equity

    def plan(self) -> Dict[str, Any]:
        """Target allocation for the next open, with no side effects."""

        expected = self.decision_date or expected_decision_session()
        from datetime import timedelta

        from trading.services.v10_history import (
            DIAGNOSTIC_LOOKBACK_DAYS,
            history_diagnostics,
        )

        # Only rows inside the indicator lookback can affect the plan.  An
        # ancient raw-only bar must not deadlock every cycle (SPY is a display
        # benchmark and is excluded from ASSET_TICKERS anyway).
        window_start = expected - timedelta(days=DIAGNOSTIC_LOOKBACK_DAYS)

        # The expected session's bars must themselves prove an RTH close.  A
        # 23/5 feed can overwrite the date with an aggregate that closes at
        # 20:00; refusing here is the difference between "no close yet" and
        # "a close we are not allowed to use".  Only the decision tickers can
        # block the plan; the SPY benchmark is display-only.
        unverified = []
        for ticker, kind, minute in PriceData.objects.filter(
            stock__ticker__in=ASSET_TICKERS,
            date=expected,
        ).values_list("stock__ticker", "session_kind", "close_minute_et"):
            problem = rth_close_problem(expected, kind, minute)
            if problem:
                unverified.append(f"{ticker}: {problem}")
        if unverified:
            message = (
                "unverified daily close for "
                + ", ".join(sorted(unverified))
                + "; refusing to rebalance (fail closed)"
            )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": False,
                "message": message,
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
                "bar_provenance": "unverified",
            }

        # A bar that is present but cannot prove an RTH close is dropped by
        # ``load_bars``.  Inside the SMA200/vol20 window that silently shifts
        # every indicator, so a "ready" plan would size orders against a
        # different series than the audited one.  Refuse instead.
        unverified_window = []
        for ticker, day, kind, minute in (
            PriceData.objects.filter(
                stock__ticker__in=ASSET_TICKERS,
                date__lte=expected,
                date__gte=window_start,
            )
            .values_list(
                "stock__ticker", "date", "session_kind", "close_minute_et"
            )
            .order_by("date")
        ):
            # A weekend/holiday row is not a trading session and never formed
            # part of the 200-session window; dropping it shifts nothing.
            if not is_trading_day(day):
                continue
            if rth_close_problem(day, kind, minute):
                unverified_window.append(f"{ticker} {day}")
        if unverified_window:
            shown = ", ".join(unverified_window[:5])
            extra = (
                f" (+{len(unverified_window) - 5} more)"
                if len(unverified_window) > 5
                else ""
            )
            message = (
                "unverified daily close inside the indicator window for "
                + shown
                + extra
                + "; refusing to rebalance (fail closed)"
            )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": False,
                "message": message,
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
                "bar_provenance": "unverified",
            }

        gapped = sorted(
            set(
                PriceData.objects.filter(
                    stock__ticker__in=ASSET_TICKERS,
                    date__lte=expected,
                    date__gte=window_start,
                )
                .filter(
                    Q(adjusted_close__isnull=True)
                    | Q(adjusted_close__lte=0)
                )
                .values_list("stock__ticker", flat=True)
            )
        )
        if gapped:
            message = (
                "adjusted close missing or non-positive for "
                + ", ".join(gapped)
                + "; refusing to rebalance on a raw-only series"
            )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": False,
                "message": message,
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
            }

        decision, error = self.decision()
        if decision is None or not self.last_frame_ready:
            # An unevaluable session is not a sell signal. Falling back to the
            # strategy's own cash default here would liquidate the whole book
            # on a data outage, so the host refuses to act instead.
            message = error or (
                f"not enough {REGIME_TICKER} history for a V10.1 decision "
                f"({self.sessions_available} sessions; the 200-day SMA needs 200)"
            )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": decision is not None and self.last_frame_ready,
                "message": message,
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
            }

        # Freshness is part of "ready".  The strategy reads session-N close and
        # trades session-N+1, so the only valid decision at any time during a
        # session is the previous completed session's close.  A missing week of
        # bars, or a partial bar for today already ingested by the data feed,
        # must be a no-op -- never a rotation on stale/incomplete prices.
        if decision.as_of != expected:
            reason = (
                f"stale data: latest {REGIME_TICKER} session is "
                f"{decision.as_of}; expected the completed {expected} session; "
                "refusing to rebalance"
            )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": True,
                "message": reason,
                "strategy": STRATEGY_KEY,
                "regime": decision.regime,
                "holdings": ", ".join(
                    f"{target.ticker} {target.weight:.0%}"
                    for target in decision.targets
                ),
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": decision.as_of,
                "expected_session": expected.isoformat(),
                "notes": decision.notes,
            }

        equity = self.equity()
        quotes = self.latest_quotes()
        stocks = self.ensure_universe()
        existing_by_ticker = {}
        if self.portfolio is not None:
            for position in (
                self.portfolio.positions.exclude(quantity=0).select_related("stock")
            ):
                existing_by_ticker.setdefault(
                    position.stock.ticker.upper(), position.stock
                )
        budget = equity * CASH_CUSHION
        allocations: Dict[Stock, int] = {}
        sized: List[Dict[str, Any]] = []
        missing: List[str] = []
        stale: List[str] = []
        unaffordable: List[str] = []

        for target in sorted(decision.targets, key=lambda item: item.weight, reverse=True):
            if target.weight <= 0:
                continue
            stock = stocks.get(target.ticker)
            existing_stock = existing_by_ticker.get(target.ticker.upper())
            if existing_stock is not None:
                # Reuse the row that actually holds the shares.  Otherwise a
                # duplicate Stock row with the same ticker would be sold to
                # zero while the target row is bought in the same cycle.
                stock = existing_stock
            quote = quotes.get(target.ticker)
            if stock is None or quote is None or quote[1] <= 0:
                missing.append(target.ticker)
                continue
            price_day, price = quote
            if price_day != decision.as_of:
                # A quote from an older session cannot size an order against
                # today's decision: the whole cycle is refused below.
                stale.append(f"{target.ticker} ({price_day:%Y-%m-%d})")
                continue
            notional = min(budget, equity * Decimal(str(target.weight)))
            quantity = int(notional / price)
            if quantity <= 0:
                unaffordable.append(target.ticker)
                continue
            allocations[stock] = quantity
            budget -= Decimal(quantity) * price
            sized.append(
                {
                    "ticker": target.ticker,
                    "weight": round(target.weight, 4),
                    "quantity": quantity,
                    "price": float(price),
                }
            )

        # A target the book cannot be priced into is a data problem, not a
        # trade: refuse the whole cycle rather than half-executing a rotation.
        # A quote from an older session is the same category of problem.  A
        # target that cannot buy even one share is a sizing problem: selling
        # the existing book would leave the account in cash, so refuse too.
        if missing or stale or unaffordable:
            if missing:
                reason = (
                    "no usable price for target "
                    f"{', '.join(sorted(set(missing)))}; refusing to rebalance"
                )
            elif stale:
                reason = (
                    "stale price for target "
                    f"{', '.join(sorted(set(stale)))}; decision is "
                    f"{decision.as_of}; refusing to rebalance"
                )
            else:
                reason = (
                    "cannot afford one share of target "
                    f"{', '.join(sorted(set(unaffordable)))}; refusing to rebalance"
                )
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": True,
                "message": reason,
                "strategy": STRATEGY_KEY,
                "regime": decision.regime,
                "holdings": ", ".join(
                    f"{target.ticker} {target.weight:.0%}" for target in decision.targets
                ),
                "targets": [],
                "allocations": {},
                "equity": equity,
                "as_of": decision.as_of,
                "expected_session": expected.isoformat(),
                "notes": decision.notes,
            }

        # Anything the ladder no longer names is a sell to zero: the order
        # router only visits the tickers it is given.  Compare by ticker, not
        # stock id, so a duplicate row for a target symbol is not liquidated
        # alongside the target order.
        wanted = {stock.ticker.upper() for stock in allocations}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                if position.stock.ticker.upper() not in wanted:
                    allocations[position.stock] = 0

        holdings = ", ".join(
            f"{target.ticker} {target.weight:.0%}" for target in decision.targets
        )
        message = f"V10.1 {decision.regime}: target {holdings or 'cash'}"
        if missing:
            message += f" (no price for {', '.join(sorted(set(missing)))})"

        # A single missing session *inside* the recent SMA/vol window shifts
        # the indicators without changing first/last row.  Refuse to plan
        # rather than silently flip the leverage ladder on incomplete history.
        session_diag = history_diagnostics(
            tickers=ASSET_TICKERS, expected=expected
        )
        incomplete = sorted(
            ticker
            for ticker, row in session_diag.items()
            if int(row.get("missing_sessions") or 0) > 0
        )
        if incomplete:
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": False,
                "message": (
                    "missing trading session(s) inside the indicator window for "
                    + ", ".join(incomplete)
                    + "; refusing to rebalance on incomplete history"
                ),
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
            }

        # A zero/negative close is dropped by load_bars, leaving a hole in the
        # SMA200/vol20 series while the row count and dates still look complete.
        # Refuse to plan until the repair path replaces it.
        invalid_closes = sorted(
            ticker
            for ticker, row in session_diag.items()
            if int(row.get("invalid_close") or 0) > 0
        )
        if invalid_closes:
            return {
                "ready": False,
                "data_ready": False,
                "decision_ready": False,
                "message": (
                    "unusable (zero/negative) close inside the indicator window "
                    "for "
                    + ", ".join(invalid_closes)
                    + "; refusing to rebalance on corrupt history"
                ),
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "expected_session": expected.isoformat(),
                "notes": (),
            }

        return {
            "ready": True,
            "data_ready": True,
            "decision_ready": True,
            "message": message,
            "strategy": STRATEGY_KEY,
            "regime": decision.regime,
            "holdings": holdings,
            "targets": sized,
            "allocations": allocations,
            "equity": equity,
            "as_of": decision.as_of,
            "expected_session": expected.isoformat(),
            "notes": decision.notes,
            "weight_gross": round(sum(t.weight for t in decision.targets), 4),
            "qqq_close": decision.qqq_close,
            "qqq_sma50": decision.qqq_sma_fast,
            "qqq_sma200": decision.qqq_sma_slow,
            "qqq_vol20": decision.qqq_vol20,
            "ladder": decision.state.ladder,
            "ladder_name": {
                0: CALM,
                1: ELEVATED,
                2: CHOPPY,
            }.get(decision.state.ladder, decision.regime),
            "distance_to_sma200_pct": (
                round(
                    (decision.qqq_close / decision.qqq_sma_slow - 1) * 100, 4
                )
                if decision.qqq_sma_slow > 0
                else None
            ),
            "reentry_buffer_pct": round(
                float(self.config.get("reentry_buffer", 0.0)) * 100, 4
            ),
            "dual_sma_enabled": bool(self.config.get("use_dual_sma", False)),
            "fast_above_slow": (
                decision.qqq_sma_fast > decision.qqq_sma_slow
            ),
            "bar_provenance": "rth",
        }


def get_v10_engine(portfolio: Any = None, settings: Any = None) -> V10Engine:
    return V10Engine(portfolio=portfolio, settings=settings)


__all__ = [
    "ASSET_TICKERS",
    "BENCHMARK_TICKERS",
    "REGIME_TICKER",
    "STRATEGY_KEY",
    "STRATEGY_LABEL",
    "V10Engine",
    "V10LiveBar",
    "get_v10_engine",
]
