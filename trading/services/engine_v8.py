"""Live dispatch host for Strategy V8 — the cross-sectional momentum book.

V8 is the research book the audit published: TOP_N=4, a 60-session t-stat
signal, an 11-window SPY regime vote, a 0.99 vol target, four beta caps and a
3.50x gross ceiling.  ``trading/services/strategy_v8.py`` owns every number;
this module is only the bridge between that arithmetic and the database:

* **Price data** comes from ``trading_pricedata`` (``PriceData``).  This module
  only ever *reads* that table.
* **State** is not persisted.  The book is replayed over the stored panel on
  every cycle, so the outcome is a pure function of the bars: no stale counter
  can survive a restart.  The replay is cached by a data fingerprint because it
  only changes when a bar is added.
* **Sizing** converts target weights into whole-share allocations against the
  portfolio's own equity.  V8 is a *leveraged* book (gross up to 3.50x), so
  unlike V10.1 the notional can exceed equity; the cash cushion only reserves
  room for the open gap on the long side.
* **Execution** is left to ``AutoTraderService.rebalance()``; ``plan()`` is
  side-effect free so the same numbers can be inspected before anything trades.

The engine fails closed.  A universe too small to form a cross-section, a
session that cannot prove an RTH close, a missing adjusted close, a stale
decision session or a target that cannot buy one share all produce
``ready=False`` with a message, never a partial book.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Tuple

import numpy as np
import pandas as pd
from django.core.cache import cache
from django.db.models import Count, Max, Min, Q, Sum

from trading.models import PriceData, Stock
from trading.services.market_calendar import expected_decision_session, is_trading_day
from trading.services.overnight_policy import rth_close_problem
from trading.services.strategy_v8 import (
    DEFAULT_V8_CONFIG,
    REFERENCE_TICKERS,
    V8Config,
    V8Panel,
    V8Replay,
    V8Selection,
    replay,
    select,
    build_signals,
    sma_votes,
)

logger = logging.getLogger(__name__)

STRATEGY_KEY = "v8"
STRATEGY_LABEL = "Strategy V8 (Cross-Sectional Momentum)"
#: The regime vote and the first beta cap are measured against SPY.
REGIME_TICKER = "SPY"
#: Every reference the caps need, plus the regime ticker.
CAP_TICKERS: Tuple[str, ...] = REFERENCE_TICKERS
#: Fraction of equity that may be committed before leverage is applied.
CASH_CUSHION = Decimal("0.997")
FALLBACK_CAPITAL = Decimal("250000.00")
#: Sessions of panel the live engine replays.  The 300-session regime window
#: plus the 260-session warmup plus the 85-session beta lookback is 345; 420
#: leaves margin without replaying nine years on every cycle.
LIVE_LOOKBACK_SESSIONS = 420
#: Below this many eligible names the cross-section is not a cross-section.
MIN_UNIVERSE = 40
#: Sizing only needs the newest usable RTH close.
LATEST_QUOTE_LOOKBACK_BARS = 10
#: How long a replay stays cached.  It is keyed by the data fingerprint, so a
#: new bar invalidates it immediately; the TTL only bounds memory.
REPLAY_CACHE_SECONDS = 60 * 60 * 12


def _dec(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


class V8Engine:
    """Compute, size and describe one V8 target allocation."""

    def __init__(
        self,
        portfolio: Any = None,
        settings: Any = None,
        config: Optional[Mapping[str, Any]] = None,
        decision_date: Optional[date] = None,
    ):
        self.portfolio = portfolio
        self.settings = settings
        merged = DEFAULT_V8_CONFIG.as_dict()
        if config:
            merged.update(dict(config))
        self.config: V8Config = V8Config(
            top_n=int(merged["top_n"]),
            rank_buffer=int(merged["rank_buffer"]),
            rebal=int(merged["rebal"]),
            vol_look=int(merged["vol_look"]),
            target_vol=float(merged["target_vol"]),
            look=int(merged["look"]),
            min_dollar_vol=float(merged["min_dollar_vol"]),
            windows=tuple(merged["windows"]),
            gross_ceiling=float(merged["gross_ceiling"]),
            cap_reference_ceiling=float(merged["cap_reference_ceiling"]),
            signal_window=int(merged["signal_window"]),
            warmup=int(merged["warmup"]),
            cost_bps=float(merged["cost_bps"]),
            financing=float(merged["financing"]),
            caps=tuple(tuple(c) for c in merged["caps"]),
        )
        self.decision_date = decision_date
        self.last_error: Optional[str] = None
        self.last_selection: Optional[V8Selection] = None
        self.last_replay: Optional[V8Replay] = None
        self.universe_size = 0

    # -- clock -------------------------------------------------------------

    def _decision_cutoff(self) -> date:
        """Newest session whose close is final and usable by V8."""

        return self.decision_date or expected_decision_session()

    def _window_start(self, cutoff: date) -> date:
        # 420 sessions is ~600 calendar days; pad for holidays.
        return cutoff - timedelta(days=int(LIVE_LOOKBACK_SESSIONS * 1.55) + 30)

    # -- panel -------------------------------------------------------------

    def load_panel(self) -> V8Panel:
        """Read the stored universe as one adjusted OHLCV panel.

        Every price field is put on the adjusted scale (``open``/``high``/``low``
        multiplied by ``adjusted_close / close``, volume divided by the same
        factor) so a window that straddles a split is not marked at two
        different scales.  A row that cannot prove an RTH close, or that has no
        positive adjusted close, is dropped -- never substituted.
        """

        cutoff = self._decision_cutoff()
        start = self._window_start(cutoff)
        rows = (
            PriceData.objects.filter(date__lte=cutoff, date__gte=start)
            .values_list(
                "stock__ticker",
                "date",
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
        closes: Dict[str, Dict[date, float]] = {}
        highs: Dict[str, Dict[date, float]] = {}
        lows: Dict[str, Dict[date, float]] = {}
        vols: Dict[str, Dict[date, float]] = {}
        for ticker, day, high, low, close, adjusted, volume, kind, minute in rows:
            if close is None or float(close) <= 0:
                continue
            if adjusted is None or float(adjusted) <= 0:
                continue
            if rth_close_problem(day, kind, minute):
                continue
            raw = float(close)
            adj = float(adjusted)
            factor = adj / raw
            share_volume = float(volume or 0)
            if factor > 0 and share_volume:
                share_volume = share_volume / factor
            closes.setdefault(ticker, {})[day] = adj
            highs.setdefault(ticker, {})[day] = float(high or close) * factor
            lows.setdefault(ticker, {})[day] = float(low or close) * factor
            vols.setdefault(ticker, {})[day] = share_volume

        if not closes:
            return V8Panel(
                close=pd.DataFrame(),
                high=pd.DataFrame(),
                low=pd.DataFrame(),
                volume=pd.DataFrame(),
            )

        close = pd.DataFrame(closes).sort_index()
        index = close.index
        panel = V8Panel(
            close=close,
            high=pd.DataFrame(highs).reindex(index),
            low=pd.DataFrame(lows).reindex(index),
            volume=pd.DataFrame(vols).reindex(index),
        )
        self.universe_size = int(close.shape[1])
        return panel

    def load_references(self, index: pd.Index) -> Dict[str, pd.Series]:
        """The four cap/regime reference series, aligned to ``index``."""

        out: Dict[str, pd.Series] = {}
        for ticker in CAP_TICKERS:
            series = (
                PriceData.objects.filter(
                    stock__ticker=ticker,
                    date__lte=self._decision_cutoff(),
                )
                .exclude(adjusted_close__isnull=True)
                .order_by("date")
                .values_list("date", "adjusted_close")
            )
            values = {
                day: float(adj)
                for day, adj in series
                if adj is not None and float(adj) > 0
            }
            out[ticker] = pd.Series(values).reindex(index)
        return out

    # -- replay ------------------------------------------------------------

    def _fingerprint(self, panel: V8Panel) -> str:
        cutoff = self._decision_cutoff()
        stats = PriceData.objects.filter(date__lte=cutoff).aggregate(
            rows=Count("id"),
            max_id=Max("id"),
            last=Max("date"),
            first=Min("date"),
            close_sum=Sum("close"),
            adjusted_sum=Sum("adjusted_close"),
            volume_sum=Sum("volume"),
        )
        return "|".join(
            [
                str(cutoff),
                str(panel.close.shape),
                str(stats["rows"]),
                str(stats["max_id"]),
                str(stats["last"]),
                str(stats["first"]),
                str(stats["close_sum"]),
                str(stats["adjusted_sum"]),
                str(stats["volume_sum"]),
                str(self.config.as_dict()),
            ]
        )

    def replay(self, panel: Optional[V8Panel] = None) -> Optional[V8Replay]:
        """Replay the book over the stored panel, cached by data fingerprint.

        The replay exists for one reason: the four beta caps are measured
        against the *book's own* return series, which only exists after a pass
        over the panel.  Caching it by fingerprint means the daemon pays for it
        once per new bar, not once per cycle.
        """

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V8 universe"
            return None
        references = self.load_references(panel.dates)
        missing = [t for t, s in references.items() if not np.isfinite(s).all()]
        if missing:
            self.last_error = (
                "reference series incomplete for "
                + ", ".join(sorted(missing))
                + "; cannot compute the V8 regime vote or beta caps"
            )
            return None

        key = "v8_replay:" + self._fingerprint(panel)
        cached = cache.get(key)
        if cached is not None:
            self.last_replay = cached
            return cached
        try:
            result = replay(panel, references, self.config, strict=False)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("[V8Engine] replay failed: %s", exc)
            self.last_error = f"V8 replay failed: {exc}"
            return None
        cache.set(key, result, REPLAY_CACHE_SECONDS)
        self.last_replay = result
        return result

    # -- decision ----------------------------------------------------------

    def selection(self, panel: Optional[V8Panel] = None) -> Optional[V8Selection]:
        """Today's target book, or ``None`` with ``last_error`` set."""

        panel = panel if panel is not None else self.load_panel()
        if panel.close.empty:
            self.last_error = "no stored price panel for the V8 universe"
            return None
        if panel.close.shape[1] < MIN_UNIVERSE:
            self.last_error = (
                f"V8 needs at least {MIN_UNIVERSE} names to form a cross-section; "
                f"the stored panel has {panel.close.shape[1]}"
            )
            return None
        if len(panel.dates) < self.config.warmup + 2:
            self.last_error = (
                f"V8 needs {self.config.warmup + 2} sessions of history; the "
                f"stored panel has {len(panel.dates)}"
            )
            return None

        references = self.load_references(panel.dates)
        missing = [t for t, s in references.items() if not np.isfinite(s).all()]
        if missing:
            self.last_error = (
                "reference series incomplete for " + ", ".join(sorted(missing))
            )
            return None

        result = self.replay(panel)
        if result is None:
            return None

        signals = build_signals(panel, self.config)
        regime = sma_votes(references["SPY"], self.config.windows).fillna(0.0).clip(0.0, 1.0)
        j = len(panel.dates) - 1

        # The cap multiplier for the decision bar comes from the replay's own
        # return series, exactly as the backtest derives it.
        book_ret = result.returns()
        from trading.services.strategy_v8 import cap_paths

        paths = cap_paths(book_ret, references, panel.dates, self.config)
        cap_scale = float(np.prod([p[j] for p in paths]))

        held = []
        if self.portfolio is not None:
            held = [
                position.stock.ticker.upper()
                for position in self.portfolio.positions.exclude(quantity=0).select_related(
                    "stock"
                )
            ]
        selection = select(
            panel,
            signals,
            regime,
            j,
            held=held,
            config=self.config,
            cap_scale=cap_scale,
        )
        self.last_selection = selection
        if not selection.picks:
            self.last_error = (
                "no eligible name passed the V8 filter on "
                f"{panel.dates[j].date()}; refusing to rebalance"
            )
            return None
        return selection

    # -- sizing ------------------------------------------------------------

    def equity(self) -> Decimal:
        if self.portfolio is None:
            return Decimal("0.00")
        try:
            value = self.portfolio.calculate_total_value()
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("[V8Engine] calculate_total_value failed: %s", exc)
            value = getattr(self.portfolio, "total_value", None)
        equity = _dec(value) or Decimal("0.00")
        if equity <= 0:
            equity = _dec(getattr(self.portfolio, "current_cash", None)) or Decimal("0.00")
        return equity

    def latest_quotes(self) -> Dict[str, Tuple[date, Decimal]]:
        """Most recent raw close per ticker, with the date it was struck."""

        quotes: Dict[str, Tuple[date, Decimal]] = {}
        cutoff = self._decision_cutoff()
        for ticker in self.tickers():
            rows = (
                PriceData.objects.filter(stock__ticker=ticker, date__lte=cutoff)
                .exclude(close__isnull=True)
                .order_by("-date")
                .values_list("date", "close", "session_kind", "close_minute_et")[
                    :LATEST_QUOTE_LOOKBACK_BARS
                ]
            )
            for day, close, kind, minute in rows:
                if close is None or float(close) <= 0:
                    continue
                if rth_close_problem(day, kind, minute):
                    continue
                quotes[ticker] = (day, Decimal(str(close)))
                break
        return quotes

    def tickers(self) -> Tuple[str, ...]:
        """Every ticker the plan may need a price for."""

        selection = self.last_selection
        picks = tuple(selection.picks) if selection else ()
        return tuple(dict.fromkeys(CAP_TICKERS + picks))

    def ensure_universe(self, tickers: Optional[Tuple[str, ...]] = None) -> Dict[str, Stock]:
        stocks: Dict[str, Stock] = {}
        for ticker in tickers or self.tickers():
            stock, _ = Stock.objects.get_or_create(
                ticker=ticker,
                defaults={"name": ticker, "sector": "Equity"},
            )
            stocks[ticker] = stock
        return stocks

    # -- plan --------------------------------------------------------------

    def _refuse(self, message: str, **extra: Any) -> Dict[str, Any]:
        payload = {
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
            "expected_session": (self.decision_date or expected_decision_session()).isoformat(),
            "notes": (),
        }
        payload.update(extra)
        return payload

    def plan(self) -> Dict[str, Any]:
        """Target allocation for the next open, with no side effects."""

        expected = self.decision_date or expected_decision_session()

        # The decision session's reference bars must prove an RTH close.  A
        # 23/5 feed can overwrite the date with an aggregate that closes at
        # 20:00; refusing here is the difference between "no close yet" and
        # "a close we are not allowed to use".
        unverified = []
        for ticker, kind, minute in PriceData.objects.filter(
            stock__ticker__in=CAP_TICKERS, date=expected
        ).values_list("stock__ticker", "session_kind", "close_minute_et"):
            problem = rth_close_problem(expected, kind, minute)
            if problem:
                unverified.append(f"{ticker}: {problem}")
        if unverified:
            return self._refuse(
                "unverified daily close for "
                + ", ".join(sorted(unverified))
                + "; refusing to rebalance (fail closed)",
                bar_provenance="unverified",
            )

        panel = self.load_panel()
        if panel.close.empty:
            return self._refuse(
                "no stored price panel for the V8 universe; refusing to rebalance"
            )

        # Freshness is part of "ready".  V8 reads session-N close and trades
        # session-N+1, so the only valid decision during a session is the
        # previous completed session's close.
        latest = panel.dates[-1].date() if len(panel.dates) else None
        if latest != expected:
            return self._refuse(
                f"stale data: latest stored session is {latest}; expected the "
                f"completed {expected} session; refusing to rebalance"
            )

        selection = self.selection(panel)
        if selection is None:
            return self._refuse(self.last_error or "V8 produced no target book")

        equity = self.equity()
        quotes = self.latest_quotes()
        stocks = self.ensure_universe(tuple(selection.picks))
        existing_by_ticker = {}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                existing_by_ticker.setdefault(position.stock.ticker.upper(), position.stock)

        budget = equity * CASH_CUSHION
        allocations: Dict[Stock, int] = {}
        sized: List[Dict[str, Any]] = []
        missing: List[str] = []
        stale: List[str] = []
        unaffordable: List[str] = []

        for ticker in sorted(selection.weights, key=lambda t: selection.weights[t], reverse=True):
            weight = selection.weights[ticker]
            if weight <= 0:
                continue
            stock = stocks.get(ticker) or existing_by_ticker.get(ticker.upper())
            quote = quotes.get(ticker)
            if stock is None or quote is None or quote[1] <= 0:
                missing.append(ticker)
                continue
            price_day, price = quote
            if price_day != expected:
                stale.append(f"{ticker} ({price_day:%Y-%m-%d})")
                continue
            notional = min(budget, equity * Decimal(str(weight)))
            quantity = int(notional / price)
            if quantity <= 0:
                unaffordable.append(ticker)
                continue
            allocations[stock] = quantity
            budget -= Decimal(quantity) * price
            sized.append(
                {
                    "ticker": ticker,
                    "weight": round(weight, 4),
                    "quantity": quantity,
                    "price": float(price),
                }
            )

        if missing or stale or unaffordable:
            if missing:
                reason = (
                    "no usable price for target "
                    f"{', '.join(sorted(set(missing)))}; refusing to rebalance"
                )
            elif stale:
                reason = (
                    "stale price for target "
                    f"{', '.join(sorted(set(stale)))}; decision is {expected}; "
                    "refusing to rebalance"
                )
            else:
                reason = (
                    "cannot afford one share of target "
                    f"{', '.join(sorted(set(unaffordable)))}; refusing to rebalance"
                )
            return self._refuse(reason, decision_ready=True)

        # Anything the book no longer names is a sell to zero.
        wanted = {stock.ticker.upper() for stock in allocations}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                if position.stock.ticker.upper() not in wanted:
                    allocations[position.stock] = 0

        holdings = ", ".join(
            f"{ticker} {selection.weights[ticker]:.0%}" for ticker in selection.picks
        )
        return {
            "ready": True,
            "data_ready": True,
            "decision_ready": True,
            "message": (
                f"V8 regime {selection.regime:.0%}: target {holdings} "
                f"at {selection.gross_weight:.2f}x gross"
            ),
            "strategy": STRATEGY_KEY,
            "regime": "RISK_ON" if selection.regime >= 0.5 else "RISK_OFF",
            "holdings": holdings,
            "targets": sized,
            "allocations": allocations,
            "equity": equity,
            "as_of": expected,
            "expected_session": expected.isoformat(),
            "notes": (),
            "weight_gross": round(selection.gross_weight, 4),
            "regime_vote": round(selection.regime, 4),
            "vol_scale": round(selection.vol_scale, 4),
            "cap_scale": round(selection.cap_scale, 4),
            "realised_vol": (
                round(selection.realised_vol, 4) if selection.realised_vol else None
            ),
            "universe": self.universe_size,
            "ranked": selection.ranked[:10],
            "bar_provenance": "rth",
        }


def get_v8_engine(portfolio: Any = None, settings: Any = None) -> V8Engine:
    return V8Engine(portfolio=portfolio, settings=settings)


__all__ = [
    "CAP_TICKERS",
    "CASH_CUSHION",
    "FALLBACK_CAPITAL",
    "LIVE_LOOKBACK_SESSIONS",
    "MIN_UNIVERSE",
    "REGIME_TICKER",
    "STRATEGY_KEY",
    "STRATEGY_LABEL",
    "V8Engine",
    "get_v8_engine",
]
