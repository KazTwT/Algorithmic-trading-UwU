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

import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from trading.models import PriceData, Stock
from trading.services.strategy_v10 import (
    DEFAULT_V10_CONFIG,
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
    ):
        self.portfolio = portfolio
        self.settings = settings
        self.config: Dict[str, Any] = dict(config or DEFAULT_V10_CONFIG)
        self.last_frame_ready = False
        self.sessions_available = 0

    # -- universe ----------------------------------------------------------

    @staticmethod
    def tickers() -> Tuple[str, ...]:
        ordered = (REGIME_TICKER,) + ASSET_TICKERS + BENCHMARK_TICKERS
        return tuple(dict.fromkeys(ordered))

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
        """Read the universe's daily bars; adjusted close drives the regime.

        The strategy was calibrated on split/dividend-adjusted closes, so the
        regime inputs use ``adjusted_close`` when the row carries one.  Sizing
        uses the raw close (see :meth:`sizing_prices`), because that is the
        price a share actually trades at.
        """

        tickers = self.tickers()
        rows = (
            PriceData.objects.filter(stock__ticker__in=tickers)
            .values_list(
                "stock__ticker",
                "date",
                "open_price",
                "high",
                "low",
                "close",
                "adjusted_close",
                "volume",
            )
            .order_by("date")
        )
        bars: Dict[str, List[V10LiveBar]] = {}
        for ticker, day, open_, high, low, close, adjusted, volume in rows:
            if close is None or float(close) <= 0:
                continue
            adjusted_close = float(adjusted) if adjusted is not None and float(adjusted) > 0 else float(close)
            bars.setdefault(ticker, []).append(
                V10LiveBar(
                    date=day,
                    open=float(open_ or close),
                    high=float(high or close),
                    low=float(low or close),
                    close=adjusted_close,
                    volume=int(volume or 0),
                )
            )
        return bars

    def sizing_prices(self) -> Dict[str, Decimal]:
        """Latest raw close per ticker — what a share is worth today."""

        prices: Dict[str, Decimal] = {}
        for ticker in self.tickers():
            latest = (
                PriceData.objects.filter(stock__ticker=ticker)
                .order_by("-date")
                .values_list("close", flat=True)
                .first()
            )
            if latest is not None and float(latest) > 0:
                prices[ticker] = Decimal(str(latest))
        return prices

    # -- decision ----------------------------------------------------------

    def decision(self) -> Tuple[Optional[V10Decision], str]:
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

        days = sorted({day for series in feed.series.values() for day in series.dates})
        if not days:
            return None, "no sessions available for the V10 universe"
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
                "message": message,
                "strategy": STRATEGY_KEY,
                "regime": "RISK_OFF",
                "holdings": "",
                "targets": [],
                "allocations": {},
                "equity": self.equity(),
                "as_of": None,
                "notes": (),
            }

        equity = self.equity()
        prices = self.sizing_prices()
        stocks = self.ensure_universe()
        budget = equity * CASH_CUSHION
        allocations: Dict[Stock, int] = {}
        sized: List[Dict[str, Any]] = []
        missing: List[str] = []

        for target in sorted(decision.targets, key=lambda item: item.weight, reverse=True):
            if target.weight <= 0:
                continue
            stock = stocks.get(target.ticker)
            price = prices.get(target.ticker)
            if stock is None or price is None or price <= 0:
                missing.append(target.ticker)
                continue
            notional = min(budget, equity * Decimal(str(target.weight)))
            quantity = int(notional / price)
            if quantity <= 0:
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
        if missing:
            return {
                "ready": False,
                "message": (
                    "no usable price for target "
                    f"{', '.join(sorted(set(missing)))}; refusing to rebalance"
                ),
                "strategy": STRATEGY_KEY,
                "regime": decision.regime,
                "holdings": ", ".join(
                    f"{target.ticker} {target.weight:.0%}" for target in decision.targets
                ),
                "targets": [],
                "allocations": {},
                "equity": equity,
                "as_of": decision.as_of,
                "notes": decision.notes,
            }

        # Anything the ladder no longer names is a sell to zero: the order
        # router only visits the tickers it is given.
        wanted = {stock.id for stock in allocations}
        if self.portfolio is not None:
            for position in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
                if position.stock_id not in wanted:
                    allocations[position.stock] = 0

        holdings = ", ".join(
            f"{target.ticker} {target.weight:.0%}" for target in decision.targets
        )
        message = f"V10.1 {decision.regime}: target {holdings or 'cash'}"
        if missing:
            message += f" (no price for {', '.join(sorted(set(missing)))})"
        return {
            "ready": True,
            "message": message,
            "strategy": STRATEGY_KEY,
            "regime": decision.regime,
            "holdings": holdings,
            "targets": sized,
            "allocations": allocations,
            "equity": equity,
            "as_of": decision.as_of,
            "notes": decision.notes,
            "weight_gross": round(sum(t.weight for t in decision.targets), 4),
            "qqq_close": decision.qqq_close,
            "qqq_sma200": decision.qqq_sma_slow,
            "qqq_vol20": decision.qqq_vol20,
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
