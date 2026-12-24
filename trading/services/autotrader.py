import logging
import math
import re
import time
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, date
from typing import Any, Dict, List, Optional, Tuple
import concurrent.futures
import threading
from django.utils import timezone
from django.conf import settings
from django.core.cache import cache
from django.db import connection, connections
from trading.services.watchdog import (
    pulse_heartbeat,
    record_watchdog_error,
    record_watchdog_stop,
    get_watchdog,
)

from trading.models import (
    Stock,
    TradingSignal,
    SystemSettings,
    AutomationLog,
)
from portfolio.models import Portfolio, Position, Trade, PerformanceMetric
from trading.services.momentum_calculator import get_momentum_calculator
from trading.services.market_calendar import (
    get_eastern_time,
    is_trading_day,
    session_close_passed,
    to_eastern_time,
)

logger = logging.getLogger(__name__)

_SECRET_QUERY_RE = re.compile(r"(userSecret|user_secret|secret)=([^&\s]+)", re.IGNORECASE)


def _redact_broker_error(text: str) -> str:
    """Remove query-string secrets from a broker error before it is persisted."""
    return _SECRET_QUERY_RE.sub(r"\1=<redacted>", str(text or ""))

# V10.1 starts from a fixed capital base and has no capital phases, so the
# portfolio guard rails scale off starting capital instead of a phase table.
FALLBACK_CAPITAL = Decimal("250000.00")
MANUAL_LIQUIDATION_COOLDOWN_MINUTES = 30


def capital_guard(portfolio: Optional[Portfolio] = None) -> Tuple[Decimal, Decimal, Decimal]:
    """Return ``(base_equity, waterline, protected_floor)`` for the book.

    ``base_equity`` is the portfolio's own starting capital (V10.1's backtest
    used $250,000 when a portfolio carries no starting balance), ``waterline``
    is that same number -- the level a graduated account must not fall back
    through -- and ``protected_floor`` is 60 % of it, the emergency kill line.
    """

    base = Decimal("0.00")
    initial = getattr(portfolio, "initial_cash", None) if portfolio is not None else None
    if initial is not None:
        try:
            base = Decimal(str(initial))
        except Exception:
            base = Decimal("0.00")
    if base <= Decimal("0.00"):
        base = FALLBACK_CAPITAL
    floor = (base * Decimal("0.60")).quantize(Decimal("0.01"))
    return base, base, floor


def _trade_ticker(trade: Any) -> str:
    """Ticker of an executed ``Trade`` for cycle reporting."""

    stock = getattr(trade, "stock", None)
    ticker = getattr(stock, "ticker", None)
    if ticker:
        return str(ticker)
    return str(getattr(trade, "id", "?"))


class MarketDataStreamer:
    """Base class for market data streaming and polling providers."""

    def start(self, tickers: List[str], on_tick_callback):
        raise NotImplementedError

    def stop(self):
        pass


class KillSwitchResult(dict):
    """Result object for check_emergency_kill_switch supporting both dict access and tuple unpacking."""
    def __iter__(self):
        return iter((self.get("triggered", False), self.get("reason", "")))


class AsyncPollingMarketStreamer(MarketDataStreamer):
    """
    High-Frequency Async/Polling Streamer:
    Polls active portfolio positions at high frequency (1-5s),
    delivering live tick updates to the rapid-fire risk engine.
    """

    def __init__(self, service: "AutoTraderService", interval_seconds: float = 3.0):
        self.service = service
        self.interval_seconds = interval_seconds
        self._running = False

    def fetch_live_ticks(self, tickers: List[str]) -> Dict[str, Decimal]:
        return self.service.poll_live_prices(tickers)

    def poll_once(self, tickers: List[str]) -> Dict[str, Decimal]:
        return self.fetch_live_ticks(tickers)


class WebSocketMarketStreamer(MarketDataStreamer):
    """
    Event-Driven WebSocket Streamer:
    Streams live second/minute aggregates and trades from Polygon/Massive WebSocketClient.
    Provides sub-100ms latency for rapid stop-loss / trailing-stop execution.
    Decoupled via ThreadPoolExecutor so synchronous I/O / DB updates never block the async event loop.
    """

    def __init__(self, service: "AutoTraderService", api_key: Optional[str] = None):
        self.service = service
        self.api_key = api_key or getattr(settings, "MASSIVE_API_KEY", "")
        self._client = None
        self.is_connected = False
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="WSStreamWorker")

    def dispatch_tick(self, tick_data: Dict[str, Decimal], on_tick_callback=None):
        """Dispatches tick processing to worker thread pool so async event loop remains non-blocking."""
        if on_tick_callback:
            try:
                self._executor.submit(on_tick_callback, tick_data)
            except Exception as e:
                logger.error(f"[WebSocketStreamer] Failed to dispatch tick callback: {e}")

    def connect(self, tickers: List[str], on_tick_callback=None) -> bool:
        """
        Attempts to establish a live WebSocket session.
        Returns True if connected successfully, False otherwise.
        """
        try:
            from massive import WebSocketClient
            if not self.api_key or self.api_key.startswith("mock") or self.api_key.startswith("test"):
                logger.debug("[WebSocketStreamer] No live API key configured for WebSocket streaming.")
                return False

            self._client = WebSocketClient(api_key=self.api_key)
            self.is_connected = True
            logger.info(f"[WebSocketStreamer] Subscribed to WebSocket stream for tickers: {tickers}")
            return True
        except Exception as e:
            logger.debug(f"[WebSocketStreamer] Live WebSocket connection unavailable: {e}")
            self.is_connected = False
            return False

    def stop(self):
        self.is_connected = False
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
        try:
            self._executor.shutdown(wait=False)
        except Exception:
            pass



class HybridMarketStreamer(MarketDataStreamer):
    """
    Adaptive Hybrid Streamer (Recommended Architecture):
    Attempts WebSocket connection for sub-100ms reactions;
    smoothly falls back to Async Polling if WebSockets are unavailable,
    unsupported on the tier, or disconnected.
    """

    def __init__(self, service: "AutoTraderService", interval_seconds: float = 3.0):
        self.service = service
        self.interval_seconds = interval_seconds
        self.polling_streamer = AsyncPollingMarketStreamer(service, interval_seconds=interval_seconds)
        self.ws_streamer = WebSocketMarketStreamer(service)
        self.active_mode = "polling"

    def initialize(self, tickers: List[str], on_tick_callback=None):
        ws_success = self.ws_streamer.connect(tickers, on_tick_callback)
        if ws_success:
            self.active_mode = "websocket"
            logger.info("[HybridStreamer] Activated WEBSOCKET streaming.")
        else:
            self.active_mode = "polling"
            logger.info("[HybridStreamer] Activated ASYNC POLLING (fallback).")

    def poll_ticks(self, tickers: List[str]) -> Dict[str, Decimal]:
        return self.polling_streamer.poll_once(tickers)

    def stop(self):
        self.ws_streamer.stop()


def resolve_target_portfolio(
    settings: Optional[SystemSettings] = None,
    requested_portfolio: Optional[Portfolio] = None,
) -> Optional[Portfolio]:
    """
    Intelligently resolves the target portfolio:
    1. If an explicit requested portfolio is provided, use it.
    2. If settings.target_portfolio is already set and has live broker credentials, use it.
    3. Look for ANY active portfolio with live broker credentials (snaptrade_user_id & snaptrade_account_id).
       If found, prioritize it over local paper simulation portfolios.
    4. Otherwise fallback to settings.target_portfolio or first active portfolio.
    """
    if requested_portfolio:
        return requested_portfolio

    s = settings or SystemSettings.get_settings()
    from trading.services.order_router import _is_broker_connected

    # The explicitly configured target is authoritative when its backend is
    # connected — including an Alpaca-direct desk that has no SnapTrade ids.
    if s.target_portfolio and _is_broker_connected(s.target_portfolio):
        return s.target_portfolio

    # Otherwise prefer any live broker book (backend-aware), instead of
    # hard-coding SnapTrade ids.
    for candidate in Portfolio.objects.filter(is_active=True).order_by("pk"):
        if _is_broker_connected(candidate):
            return candidate

    if s.target_portfolio:
        return s.target_portfolio

    return Portfolio.objects.filter(is_active=True).first()


class AutoTraderService:
    """
    Automated Quantitative Trading Engine.
    Executes periodic risk management, signal generation, unpending, and order execution.
    """

    def __init__(self, portfolio: Optional[Portfolio] = None):
        """Initialize the auto-trader service with target portfolio and execution clients."""
        self.settings = SystemSettings.get_settings()
        self.portfolio = resolve_target_portfolio(self.settings, portfolio)

        # Auto-switch execution mode and target portfolio only if genuine live broker credentials exist
        if self.portfolio:
            from trading.services.order_router import _is_broker_connected

            is_real_broker = _is_broker_connected(self.portfolio)
            update_fields = []
            if not is_real_broker and self.settings.execution_mode == "broker":
                # Never route a mock or paper portfolio to a live broker.
                self.settings.execution_mode = "paper"
                update_fields.append("execution_mode")
            if self.settings.target_portfolio_id != self.portfolio.id:
                self.settings.target_portfolio = self.portfolio
                update_fields.append("target_portfolio")
            if update_fields:
                self.settings.save(update_fields=update_fields)

        self.momentum_calculator = get_momentum_calculator()
        # Paper mode must not require broker credentials.  Broker methods
        # already guard on execution_mode / is_broker_connected, so the live
        # executor is only constructed when the system is actually in broker
        # mode.  Use the configured backend (SnapTrade or Alpaca direct).
        self.trading_executor = None
        self._refresh_execution_context()
        from trading.services.order_router import get_order_router
        self.order_router = get_order_router(self.portfolio)
        self._peak_price_cache = {}
        self._atr_cache = {}
        self._circuit_breaker_baseline = {}
        self._live_price_cache = {}
        self._strat_info_cache = {}

    def _refresh_execution_context(self) -> None:
        """Re-bind the broker executor after settings/portfolio may have changed.

        The rapid-fire loop reloads ``SystemSettings`` and re-resolves the
        target portfolio on every iteration.  Before this helper existed the
        executor captured at construction time survived those reloads: a
        paper-mode process that switched to broker mode kept ``None`` (so
        position/order sync silently failed), and a retargeted portfolio kept
        executing against the previous account's credentials.  Rebuilding only
        in broker mode also guarantees paper mode never holds a live executor.
        """
        if self.settings.execution_mode == "broker" and self.portfolio is not None:
            from trading.services.order_router import _get_broker_executor

            self.trading_executor = _get_broker_executor(self.portfolio)
        else:
            self.trading_executor = None

    def sync_and_evaluate_pending_orders(
        self, ticks: Optional[Dict[str, Decimal]] = None
    ) -> List[Trade]:
        """
        Polls prices for all open pending orders and active holdings,
        evaluating LIMIT, STOP, STOP_LIMIT, and TRAILING_STOP executions.
        Fills orders whose conditions are satisfied, synchronously updating positions and cash.
        """
        if not self.portfolio:
            return []

        pending_trades = list(
            Trade.objects.filter(
                portfolio=self.portfolio,
                status__in=[
                    "PENDING",
                    "SUBMITTED",
                    "TRIGGERED",
                    "PARTIALLY_FILLED",
                ],
                is_settled=False,
                # Night orders are reconciled by the broker sync, not by the
                # local tick evaluator (which only knows regular-session prices).
                is_overnight=False,
            ).select_related("stock")
        )

        active_positions = list(self.portfolio.positions.exclude(quantity=0).select_related("stock"))
        if not pending_trades and not active_positions:
            return []

        if ticks is None:
            relevant_tickers = set(t.stock.ticker for t in pending_trades)
            for pos in active_positions:
                relevant_tickers.add(pos.stock.ticker)

            ticks = self.poll_live_prices(list(relevant_tickers)) if relevant_tickers else {}

        return self.order_router.evaluate_pending_orders(
            self.portfolio, ticks, session_guard=True
        )

    def panic_liquidate_all(self, reason: str = "Emergency panic liquidation") -> List[Trade]:
        """
        Executes an immediate full-portfolio panic liquidation, selling 100% of all holdings
        via market orders and cancelling all open pending buys.
        """
        if not self.portfolio:
            return []
        trades = self.order_router.panic_liquidate_all(portfolio=self.portfolio, reason=reason)
        self.portfolio.refresh_from_db()
        self.portfolio.calculate_total_value()
        self.portfolio.save(update_fields=["total_value", "updated_at"])

        if trades:
            # Manual/internal panic liquidation is an override: pause
            # automated re-entry briefly, then let the daemon resume.
            self.settings = SystemSettings.get_settings()
            self.settings.manual_liquidation_at = timezone.now()
            self.settings.save(update_fields=["manual_liquidation_at", "updated_at"])
            AutomationLog.objects.create(
                action="ORDER_EXEC",
                status="WARNING",
                details=(
                    "[MANUAL OVERRIDE] Panic liquidation completed. "
                    "Automated V10.1 re-entry paused briefly; the next cycle resumes after the cooldown."
                ),
                trades_count=len(trades),
                total_value=self.portfolio.total_value,
            )
        return trades

    def check_emergency_kill_switch(
        self,
        portfolio: Optional[Portfolio] = None,
        current_equity: Optional[Decimal] = None,
        engage_kill_switch: bool = True,
    ) -> KillSwitchResult:
        """
        Emergency Kill Switch:
        Halts trading when equity falls to 60 % of the account's starting
        capital (E_t <= 0.60 * E_base), then triggers the RiskManager kill switch
        and liquidates. V10.1 has no capital phases, so the threshold is derived
        from the portfolio's own starting balance.
        """
        p = portfolio or self.portfolio
        if not p:
            return KillSwitchResult(triggered=False, threshold=Decimal("0.00"), equity=Decimal("0.00"), reason="No active portfolio")

        eq = current_equity
        if eq is None:
            p.calculate_total_value()
            eq = p.total_value or Decimal("0.00")
        else:
            eq = Decimal(str(eq))

        base_eq, _waterline, kill_threshold = capital_guard(p)

        if eq > Decimal("0.00") and eq <= kill_threshold:
            reason = (
                "Emergency Kill-Switch triggered: "
                f"equity ${eq:,.2f} <= protected floor ${kill_threshold:,.2f} "
                f"(60% of starting capital ${base_eq:,.2f}). "
                "Halting trading and engaging emergency preservation."
            )
            logger.critical(f"[AutoTrader] {reason}")
            if engage_kill_switch:
                try:
                    from trading.services.risk_manager import get_risk_manager
                    get_risk_manager().trigger_kill_switch(reason=reason, anomaly_type="SACRED_RESERVE_BREACH", create_file=False)
                except Exception as ex:
                    logger.debug(f"[AutoTrader] Note triggering kill switch: {ex}")
                try:
                    TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()
                except Exception as ex:
                    logger.debug(f"[AutoTrader] Note deleting unexecuted buys: {ex}")
                try:
                    self.panic_liquidate_all(reason=reason)
                except Exception:
                    # A failed emergency liquidation must be loud: the kill
                    # switch is engaged but positions may still be open.
                    logger.exception(
                        "[AutoTrader] Emergency liquidation failed after the kill switch"
                    )
            return KillSwitchResult(triggered=True, threshold=kill_threshold, equity=eq, reason=reason)

        return KillSwitchResult(triggered=False, threshold=kill_threshold, equity=eq, reason="")

    def rebalance(
        self,
        target_allocations: Dict[Stock, int],
        strategy_context: Optional[str] = None,
        decision_references: Optional[Dict[str, Decimal]] = None,
    ) -> Dict[str, List[Trade]]:
        """
        Executes manual portfolio rebalancing across target share allocations.

        ``strategy_context`` identifies which strategy produced the target
        (``"v10"`` live; ``"multi_slot"`` is retained only for research
        attribution).  It is forwarded to the risk gate so V10.1's audited
        100 % single-ETF allocation is distinguishable from a manual order for
        the same ticker.

        ``decision_references`` carries the verified RTH close the signal used,
        keyed by ticker, so realized slippage is measured against the decision
        price rather than only the submit price.
        """
        if not self.portfolio:
            return {"sells": [], "buys": []}
        lock_key = f"autotrader_rebalance_lock_{getattr(self.portfolio, 'pk', 'none')}"
        if not cache.add(lock_key, True, timeout=120):
            logger.warning(
                "[AutoTrader] Rebalance already in progress for portfolio %s; skipping overlapping cycle.",
                getattr(self.portfolio, "name", "?"),
            )
            return {"sells": [], "buys": []}
        try:
            # The cache lock only excludes threads in this process.  A web
            # "Run Cycle" request and the autotrader daemon are separate
            # processes with separate LocMem caches; without the OS file lock
            # both could read the same pre-trade book and submit opposite
            # BIL orders.  Skip (never queue) the overlapping cycle.
            from trading.services.process_lock import portfolio_locked

            with portfolio_locked(self.portfolio) as acquired:
                if not acquired:
                    logger.warning(
                        "[AutoTrader] Cross-process rebalance lock is held for portfolio %s; skipping overlapping cycle.",
                        getattr(self.portfolio, "name", "?"),
                    )
                    return {"sells": [], "buys": []}
                res = self.order_router.rebalance(
                    target_allocations=target_allocations,
                    portfolio=self.portfolio,
                    strategy_context=strategy_context,
                    decision_references=decision_references,
                )
                # V10.1 and V8 are the two live engines; a context-less manual
                # rebalance is a V10-cycle order, and the retired multi-slot
                # allocator must never tag or drive live trades.
                context_key = str(strategy_context or "").strip().lower()
                if context_key == "multi_slot":
                    auto_source = "multi_slot"
                elif context_key == "v8":
                    auto_source = "v8"
                else:
                    auto_source = "v10"
                for trade in list(res.get("sells", [])) + list(res.get("buys", [])):
                    if getattr(trade, "source", "manual") == "manual":
                        trade.source = auto_source
                        trade.save(update_fields=["source"])
                self.portfolio.refresh_from_db()
                self.portfolio.calculate_total_value()
                self.portfolio.save(update_fields=["total_value", "updated_at"])
                return res
        finally:
            cache.delete(lock_key)

    def manual_liquidation_cooldown(self) -> Tuple[bool, str]:
        """Return whether a recent manual liquidation should block re-entry."""

        timestamp = getattr(self.settings, "manual_liquidation_at", None)
        if not timestamp:
            return False, ""
        elapsed = (timezone.now() - timestamp).total_seconds()
        cooldown = MANUAL_LIQUIDATION_COOLDOWN_MINUTES * 60
        if elapsed < cooldown:
            remaining = max(1, int((cooldown - elapsed) / 60))
            return True, f"manual liquidation cooldown active ({remaining}m remaining)"
        self.settings.manual_liquidation_at = None
        self.settings.save(update_fields=["manual_liquidation_at"])
        return False, ""

    def overnight_window(self):
        """Current guarded 23/5 window state for this settings row."""

        from trading.services.overnight_policy import overnight_window_state

        return overnight_window_state(settings_obj=self.settings)

    def overnight_window_active(self) -> bool:
        """True only while the guarded night session may submit orders."""

        return self.overnight_window().phase == "entry"

    def overnight_maintenance_due(self) -> bool:
        """True in the 20:30-21:00 ET cleanup window after the night cutoff."""

        return self.overnight_window().maintenance_due

    def maintain_overnight_window(self) -> Dict:
        """Cancel night orders outside 20:00-20:30 ET (idempotent)."""

        if not self.portfolio:
            return {"cancelled": 0, "reason": "no portfolio"}
        from trading.services.overnight_execution import OvernightExecutionService

        return OvernightExecutionService(
            self.portfolio, settings=self.settings
        ).maintain()

    def should_run(self, force: bool = False) -> bool:

        """Determines if an automated cycle is due based on settings and time elapsed."""
        if force:
            return True
        # Emergency Kill-Switch Gatekeeper
        from trading.services.risk_manager import get_risk_manager
        is_killed, _ = get_risk_manager().is_kill_switch_active()
        if is_killed:
            return False
        if not self.settings.auto_trading_enabled:
            return False

        # Market Hours Safety Guard: the default is regular US equity hours;
        # deployments that explicitly configure an extended/23-hour test
        # session can opt in without changing V10.1's default.  The one
        # deliberate exception is the guarded 23/5 window (issue #38): when the
        # operator enables it, the daemon must be awake at 20:00-20:30 ET to
        # cancel night orders even though the regular session is closed.
        if getattr(self.settings, "market_hours_only", True) and not force:
            from trading.services.market_calendar import is_market_open

            session_mode = getattr(settings, "TRADING_SESSION_MODE", "regular")
            if (
                not is_market_open(session=session_mode)
                and not self.overnight_window_active()
                and not self.overnight_maintenance_due()
            ):
                return False

        # Only skip if portfolio has neither cash, buying power, nor total equity
        has_equity = (self.portfolio.total_value > Decimal("0")) or (self.portfolio.broker_total_equity and self.portfolio.broker_total_equity > Decimal("0"))
        has_liquidity = (self.portfolio.current_cash > Decimal("0")) or (self.portfolio.broker_buying_power and self.portfolio.broker_buying_power > Decimal("0"))
        if not has_equity and not has_liquidity:
            return False

        # The 20:30-21:00 cleanup is a safety action, not a trading interval.
        # It must run even when the normal execution interval has not elapsed.
        if self.overnight_maintenance_due():
            return True

        if not self.settings.last_autotrade_at:
            return True

        elapsed_seconds = (timezone.now() - self.settings.last_autotrade_at).total_seconds()
        # The macro (universe screen + full rebalance) cadence is always the
        # operator's execution interval.  Rapid-fire only accelerates the
        # stop/tick loop; using its 3-5s interval here re-ran the whole V10.1
        # macro on every tick (and every 30s in the polling daemon).
        target_seconds = max(60, self.settings.execution_interval_minutes * 60)
        return elapsed_seconds >= target_seconds

    def check_circuit_breaker(
        self,
        calculation_date: Optional[date] = None,
        log_alert: bool = True,
        positions: Optional[List[Position]] = None,
        current_value: Optional[Decimal] = None,
    ) -> Dict:
        """
        Emergency Global Circuit Breaker:
        If the total portfolio value drops by more than the configured
        single-day threshold (default 10%), immediately halt all buying and
        send an error/warning to AutomationLog.
        Accepts optional pre-evaluated positions and current_value to eliminate redundant DB roundtrips.
        """
        if not self.portfolio:
            return {
                "triggered": False,
                "drop_pct": Decimal("0"),
                "baseline_value": Decimal("0"),
                "current_value": Decimal("0"),
                "reason": "No active portfolio available.",
            }

        if calculation_date is None:
            calculation_date = get_eastern_time().date()

        # Refresh position valuations only if not passed from caller
        if positions is None:
            positions = list(self.portfolio.positions.filter(quantity__gt=0).select_related("stock"))
            changed = []
            for pos in positions:
                cur_p = pos.current_price or pos.stock.latest_close_price or pos.average_cost
                if cur_p and (pos.current_price != cur_p or pos.current_value == Decimal("0")):
                    pos.update_current_value(cur_p)
                    changed.append(pos)
            if changed:
                Position.objects.bulk_update(
                    changed,
                    ["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"],
                )
                self.portfolio.calculate_total_value(positions)
                self.portfolio.save(update_fields=["total_value", "updated_at"])
            elif not self.portfolio.total_value or self.portfolio.total_value == Decimal("0"):
                self.portfolio.calculate_total_value(positions)
                self.portfolio.save(update_fields=["total_value", "updated_at"])

        if current_value is None:
            current_value = self.portfolio.total_value or Decimal("0")
        if getattr(self.portfolio, "broker_total_equity", None) and self.portfolio.broker_total_equity > Decimal("0"):
            current_value = self.portfolio.broker_total_equity
        elif current_value <= Decimal("0.00"):
            current_value = self.portfolio.calculate_total_value()

        # If portfolio has non-positive valuation (e.g. unpriced sync or uninitialized), do not trigger circuit breaker
        if current_value <= Decimal("0.00"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0"),
                "baseline_value": Decimal("0"),
                "current_value": current_value,
                "reason": f"Portfolio '{self.portfolio.name}' valuation is uninitialized or non-positive. Circuit breaker inactive.",
            }

        # Determine single-day baseline:
        # If portfolio is 100% in cash (0 open positions), do not trigger circuit breaker on cash-only balance changes
        has_positions = any(p.quantity > 0 for p in positions) if positions else False
        if not has_positions and current_value > Decimal("0"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0"),
                "baseline_value": current_value,
                "current_value": current_value,
                "reason": f"Portfolio '{self.portfolio.name}' is 100% cash with 0 open positions. Circuit breaker not active.",
            }

        # Cached single-day baseline:
        baseline_value = self._circuit_breaker_baseline.get(calculation_date)
        if baseline_value is None:
            # 1. Previous day's performance metric (closing value prior to today, within last 4 calendar days)
            min_recent_date = calculation_date - timedelta(days=4)
            prev_metric = self.portfolio.performance_metrics.filter(
                date__lt=calculation_date,
                date__gte=min_recent_date,
            ).order_by("-date").first()

            if prev_metric and prev_metric.total_value and prev_metric.total_value > Decimal("0"):
                baseline_value = prev_metric.total_value

            # 2. Today's performance metric (if recorded earlier today or test baseline)
            today_metric = self.portfolio.performance_metrics.filter(
                date=calculation_date
            ).first()

            if today_metric and today_metric.total_value and today_metric.total_value > Decimal("0"):
                if baseline_value is None or today_metric.total_value > baseline_value:
                    baseline_value = today_metric.total_value

            # 3. Fallback to portfolio initial cash ONLY for local paper portfolios (never for live broker accounts)
            if baseline_value is None and not self.portfolio.snaptrade_account_id and self.portfolio.initial_cash and self.portfolio.initial_cash > Decimal("0"):
                baseline_value = self.portfolio.initial_cash

            if baseline_value is not None:
                self._circuit_breaker_baseline[calculation_date] = baseline_value

        # 4. If no baseline can be established, default to current value (no drop)
        if baseline_value is None or baseline_value <= Decimal("0"):
            baseline_value = current_value

        drop_amount = baseline_value - current_value
        drop_pct = (drop_amount / baseline_value) * Decimal("100")
        threshold_pct = getattr(self.settings, "circuit_breaker_drawdown_pct", Decimal("10.00")) or Decimal("10.00")
        is_triggered = drop_pct >= threshold_pct
        reason = ""

        if is_triggered:
            reason = (
                f"Emergency Global Circuit Breaker triggered: Portfolio '{self.portfolio.name}' value dropped "
                f"by {drop_pct:.2f}% in a single day (from ${baseline_value:,.2f} to ${current_value:,.2f}, "
                f"exceeding {threshold_pct:.2f}% threshold). All BUY operations halted."
            )
            logger.warning(f"[AutoTrader] {reason}")

            self.settings.circuit_breaker_triggered = True
            self.settings.circuit_breaker_triggered_at = timezone.now()
            self.settings.save(update_fields=["circuit_breaker_triggered", "circuit_breaker_triggered_at", "updated_at"])

            # Purge pending unexecuted BUY signals and cancel in-flight BUY trades (Resolves AUT-03)
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()
            pending_buys = Trade.objects.filter(portfolio=self.portfolio, status__in=["PENDING", "SUBMITTED"], trade_type="BUY")
            for pb in pending_buys:
                cancelled = False
                try:
                    if hasattr(self, "order_router") and self.order_router:
                        # cancel_order takes the local Trade primary key and
                        # returns True only after the broker confirms.  Never
                        # force CANCELLED locally while the broker works it.
                        cancelled = bool(
                            self.order_router.cancel_order(
                                pb.id,
                                reason="Cancelled by emergency circuit breaker",
                            )
                        )
                except Exception as cancel_err:
                    logger.warning(
                        "[AutoTrader] Breaker cancel failed for Trade #%s: %s",
                        pb.id,
                        cancel_err,
                    )
                if cancelled:
                    pb.refresh_from_db()
                    if pb.status != "CANCELLED":
                        pb.status = "CANCELLED"
                    pb.error_message = "[CIRCUIT_BREAKER] Cancelled in-flight buy order due to emergency circuit breaker."
                    pb.save(update_fields=["status", "error_message"])

            if log_alert:
                AutomationLog.objects.create(
                    action="CIRCUIT_BREAKER",
                    status="WARNING",
                    details=reason,
                    signals_count=0,
                    trades_count=0,
                    total_value=current_value,
                )
                try:
                    from trading.services.notification_service import get_notification_publisher
                    get_notification_publisher().publish_alert(
                        title="Emergency Global Circuit Breaker Triggered",
                        message=reason,
                        alert_type="DANGER",
                    )
                except Exception:
                    pass
        else:
            if self.settings.circuit_breaker_triggered:
                from trading.services.risk_manager import get_risk_manager
                get_risk_manager().reset_circuit_breaker()
                self.settings.refresh_from_db()
                logger.info(
                    f"[AutoTrader] Circuit breaker auto-cleared for '{self.portfolio.name}' "
                    f"(current drop: {drop_pct:.2f}% vs threshold {threshold_pct:.2f}%)."
                )

        return {
            "triggered": is_triggered,
            "drop_pct": drop_pct,
            "threshold_pct": threshold_pct,
            "baseline_value": baseline_value,
            "current_value": current_value,
            "reason": reason,
        }

    def evaluate_position_risk(
        self,
        pos: Position,
        current_price: Optional[Decimal] = None,
        calculation_date: Optional[date] = None,
    ) -> Optional[Dict]:
        """
        Unified risk evaluation rule engine for a single portfolio position:
        Evaluates:
        - Take-Profit target (+profit_target_pct)
        - Dynamic ATR Chandelier Trailing Stop
        - Hard Stop-Loss (-stop_loss_pct or 2*ATR)
        - Bear Market Panic Breakdown
        - Momentum Death (break below 20-day SMA while losing money)

        Returns a dictionary with exit signal details if an exit is triggered, or None.
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        stock = pos.stock
        cur_p = Decimal(str(current_price)) if current_price is not None else (
            pos.current_price or stock.latest_close_price or pos.average_cost
        )
        if not cur_p or cur_p <= Decimal("0"):
            logger.warning(
                "[AutoTrader] Cannot evaluate risk for %s: no usable price.",
                stock.ticker,
            )
            return None

        if pos.quantity < 0:
            # V10.1 never opens a short. A legacy short left in the book is not
            # something this strategy will manage, so it is reported for the
            # operator to cover rather than guessed at by the risk loop.
            logger.warning(
                "[AutoTrader] Short position %s is outside Strategy V10.1; cover it manually.",
                stock.ticker,
            )
            return None

        prior_price = pos.current_price
        # Update position valuation if price changed
        if pos.current_price != cur_p or pos.current_value == Decimal("0"):
            pos.update_current_value(cur_p)

        pnl_pct = pos.unrealized_pnl_percent if pos.unrealized_pnl_percent is not None else Decimal("0")
        
        strat_key = (stock.id, calculation_date)
        if hasattr(self, "_strat_info_cache") and strat_key in self._strat_info_cache:
            strat_info = self._strat_info_cache[strat_key]
        else:
            strat_info = self.momentum_calculator.calculate_multi_strategy_momentum_for_stock(stock, calculation_date) or {}
            if hasattr(self, "_strat_info_cache"):
                self._strat_info_cache[strat_key] = strat_info

        # Days held and entry date
        entry_date = pos.created_at.date() if pos.created_at else (calculation_date - timedelta(days=60))

        # Peak price since entry (cached per position/date to eliminate repeated DB scans)
        peak_cache_key = (stock.id, entry_date, calculation_date)
        if not hasattr(self, "_peak_price_cache"):
            self._peak_price_cache = {}

        if peak_cache_key in self._peak_price_cache:
            hist_peak = self._peak_price_cache[peak_cache_key]
        else:
            price_highs = list(
                stock.price_data.filter(date__gte=entry_date, date__lte=calculation_date)
                .order_by("-close")
                .values_list("close", flat=True)[:1]
            )
            hist_peak = price_highs[0] if (price_highs and price_highs[0] is not None) else None
            self._peak_price_cache[peak_cache_key] = hist_peak

        peak_price = hist_peak or prior_price or pos.current_price or cur_p
        if peak_price is None or peak_price <= Decimal("0"):
            peak_price = cur_p
        if cur_p > peak_price:
            peak_price = cur_p
        if prior_price and prior_price > peak_price:
            peak_price = prior_price

        drawdown_from_peak = ((Decimal(str(peak_price)) - Decimal(str(cur_p))) / Decimal(str(peak_price))) * Decimal("100") if peak_price > Decimal("0") else Decimal("0")
        peak_pnl_pct = ((Decimal(str(peak_price)) - Decimal(str(pos.average_cost))) / Decimal(str(pos.average_cost))) if pos.average_cost > Decimal("0") else Decimal("0")

        # Calculate 14-period daily ATR (cached per stock/date)
        atr_cache_key = (stock.id, calculation_date)
        if not hasattr(self, "_atr_cache"):
            self._atr_cache = {}

        if atr_cache_key in self._atr_cache:
            price_history = self._atr_cache[atr_cache_key]
        else:
            price_history = list(
                stock.price_data.filter(date__lte=calculation_date)
                .order_by("-date")[:15]
                .values("close", "high", "low")
            )
            price_history.reverse()
            self._atr_cache[atr_cache_key] = price_history

        cur_p_float = float(cur_p)
        atr_14 = cur_p_float * 0.05
        if len(price_history) >= 15:
            trs = []
            for i in range(1, 15):
                h_val = price_history[i]["high"] or price_history[i]["close"] or cur_p
                l_val = price_history[i]["low"] or price_history[i]["close"] or cur_p
                pc_val = price_history[i-1]["close"] or cur_p
                h = float(h_val)
                l = float(l_val)
                pc = float(pc_val)
                trs.append(max(h - l, abs(h - pc), abs(l - pc)))
            if trs:
                atr_14 = sum(trs) / float(len(trs))

        atr_pct = Decimal(str(atr_14 / cur_p_float)) if cur_p_float > 0 else Decimal("0.05")

        # Thresholds
        stop_loss_threshold = -abs(Decimal(str(self.settings.stop_loss_pct)))
        take_profit_threshold = abs(Decimal(str(self.settings.profit_target_pct)))
        trailing_stop_threshold = abs(Decimal(str(self.settings.trailing_stop_pct)))

        # Dynamic Asymmetric Chandelier Ratchet Trailing Stop
        # Multi-bagger runners ratchet stops strictly tighter to lock in compounding gains
        if peak_pnl_pct >= Decimal("3.00"):
            dynamic_trail_pct = min(Decimal("20.0"), max(Decimal("6.0"), atr_pct * Decimal("1.8") * Decimal("100")))
        elif peak_pnl_pct >= Decimal("1.00"):
            dynamic_trail_pct = min(Decimal("25.0"), max(Decimal("6.0"), atr_pct * Decimal("2.2") * Decimal("100")))
        elif peak_pnl_pct >= Decimal("0.30"):
            dynamic_trail_pct = min(Decimal("30.0"), max(Decimal("5.0"), atr_pct * Decimal("2.8") * Decimal("100")))
        else:
            dynamic_trail_pct = min(Decimal("32.0"), max(Decimal("4.0"), atr_pct * Decimal("3.0") * Decimal("100")))

        r_1m_val = float(strat_info.get("r_1m") or 0.0)
        sma_20_val = Decimal(str(strat_info.get("sma_20") or "0.0"))
        trend_bullish_val = bool(strat_info.get("trend_bullish", True))

        sell_reason = None
        trigger_type = "HOLD"

        # EXIT 1: Take Profit Target (Optional / Conditional)
        # Momentum runners compound with trailing ratchet stops rather than getting prematurely liquidated
        score_val = float(strat_info.get("score") or 0.0)
        strat = getattr(self.settings, "strategy", "v5")
        is_momentum_runner = (strat != "short_alpha") and ((score_val >= 25.0 and r_1m_val > 0.0) or peak_pnl_pct >= Decimal("0.30"))

        # Position Hardware / Software Shadow-Stop Check (e.g. from OTO/Bracket, Ratchet, or current_stop_price)
        pos_stop = getattr(pos, "current_stop_price", None)
        if not pos_stop and self.portfolio:
            cached_s = cache.get(f"v5_stop_price_{self.portfolio.id}_{stock.ticker}")
            if cached_s:
                try:
                    pos_stop = Decimal(str(cached_s))
                except Exception:
                    pass

        port_val = getattr(self.portfolio, "total_value", None)

        # EXIT 1: Hardware / Software Shadow Stop-Loss (Specific Stop Breach)
        if pos_stop and pos_stop > Decimal("0") and cur_p <= pos_stop:
            sell_reason = f"[Shadow Stop Loss] Price ${cur_p:.2f} breached position stop price ${pos_stop:.2f}. Liquidating."
            trigger_type = "STOP_LOSS"

        # EXIT 0: Waterline Floor Defense ($100,500.00 real-time panic threshold)
        elif port_val and port_val <= Decimal("100500.00") and pnl_pct < Decimal("0.0"):
            is_noise_grace = False
            if pos.created_at:
                sec_held = (timezone.now() - pos.created_at).total_seconds()
                if sec_held <= 120 * 60:
                    noise_pct = max(Decimal("1.2"), atr_pct * Decimal("100.0"))
                    if pnl_pct > -noise_pct:
                        is_noise_grace = True
            if not is_noise_grace:
                sell_reason = f"[Waterline Floor Defense] Strictly protecting $100k floor (Equity ${port_val:.2f} <= $100,500.00). Pruning losing position ({pnl_pct:.2f}%)."
                trigger_type = "CAPITAL_FLOOR_DEFENSE"

        elif not is_momentum_runner and take_profit_threshold > Decimal("0") and pnl_pct >= take_profit_threshold:
            sell_reason = f"[Take Profit Target] Locked {pnl_pct:.2f}% gain (reached {take_profit_threshold:.2f}% profit target). Liquidating."
            trigger_type = "TAKE_PROFIT"

        # EXIT 2: Chandelier Trailing Stop
        elif drawdown_from_peak >= dynamic_trail_pct:
            sell_reason = f"[ATR Trailing Stop] Locked {pnl_pct:.2f}% gain (trailed {drawdown_from_peak:.1f}% > ATR trail {dynamic_trail_pct:.1f}%)."
            trigger_type = "TRAILING_STOP"

        # EXIT 3: Hard Stop-Loss (Dynamic ATR limit or user threshold)
        elif pnl_pct <= -max(Decimal("5.0"), atr_pct * Decimal("2.0") * Decimal("100")):
            sell_reason = f"[ATR Hard Stop] Position down {pnl_pct:.2f}% (exceeds ATR limit). Liquidating."
            trigger_type = "STOP_LOSS"
        elif pnl_pct <= stop_loss_threshold:
            sell_reason = f"[Stop Loss] Position down {pnl_pct:.2f}% (breached {stop_loss_threshold:.2f}% threshold). Liquidating."
            trigger_type = "STOP_LOSS"

        # EXIT 4: Bear market panic
        elif not trend_bullish_val and pnl_pct < Decimal("-1.0") and r_1m_val < -0.05:
            sell_reason = f"[Bear Market Panic] S&P 500 downtrend & stock crashing. Exiting early."
            trigger_type = "BEAR_PANIC"

        # EXIT 5: Momentum death
        elif pnl_pct < Decimal("0") and sma_20_val > Decimal("0") and cur_p < sma_20_val * Decimal("0.97") and r_1m_val < -0.03:
            sell_reason = f"[Momentum Death] Stock broke below 20-SMA while losing money. Cutting."
            trigger_type = "MOMENTUM_DEATH"

        if sell_reason:
            return {
                "action": "SELL",
                "stock": stock,
                "position": pos,
                "quantity": pos.quantity,
                "current_price": cur_p,
                "current_value": pos.current_value,
                "pnl_pct": pnl_pct,
                "reason": sell_reason,
                "trigger_type": trigger_type,
            }

        return None

    def _mark_trade_source(self, trade, source: str):
        """Tag automatically generated trades so history never calls them manual."""
        if trade is not None and getattr(trade, "source", "manual") == "manual":
            trade.source = source
            trade.save(update_fields=["source"])
        return trade

    def _execute_sell(self, signal: TradingSignal, pos: Position, price: Optional[Decimal] = None) -> Optional[Trade]:
        """Executes a single sell order against live broker or paper ledger with atomic locking."""
        from trading.services.db_concurrency import atomic_transaction

        is_broker_mode = (self.settings.execution_mode == "broker")
        from trading.services.order_router import _is_broker_connected

        is_broker_connected = _is_broker_connected(self.portfolio)

        pos_db = Position.objects.filter(pk=pos.pk).first()
        if not pos_db:
            pos_db = Position.objects.filter(portfolio=self.portfolio, stock=signal.stock).first()

        is_short_authorized = (
            getattr(self.settings, "short_selling_enabled", False)
            or getattr(signal, "is_short_authorized", False)
        )

        # Handle covering short positions through order_router so the broker and
        # paper paths share the same duplicate/risk/short-cover guards.
        if pos_db and pos_db.quantity < 0:
            cover_qty = min(abs(pos_db.quantity), signal.target_quantity or abs(pos_db.quantity))
            cover_price = (
                price
                or getattr(pos_db, "current_price", None)
                or getattr(pos, "current_price", None)
                or signal.stock.latest_close_price
            )
            trade = self.order_router.route_order(
                portfolio=self.portfolio,
                stock=signal.stock,
                action="BUY",
                order_type="MARKET",
                quantity=cover_qty,
                price=cover_price,
                is_short_cover=True,
                allow_duplicate=True,
            )

            if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                with atomic_transaction():
                    signal.is_executed = True
                    signal.executed_at = timezone.now()
                    signal.save(update_fields=["is_executed", "executed_at"])
                return self._mark_trade_source(trade, "risk")

        # Prevent liquidating positions that have already been closed
        if not pos_db or pos_db.quantity <= 0:
            is_explicit_short_entry = bool(signal.reason and ("[SHORT]" in signal.reason or "[SHORT-ENTRY]" in signal.reason))
            if not is_short_authorized or not is_explicit_short_entry:
                logger.warning(
                    f"[AutoTrader] Cannot execute sell for {signal.stock.ticker}: held shares is "
                    f"{getattr(pos_db, 'quantity', 0)} (long liquidation aborted; position already closed)."
                )
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.reason = f"[REJECTED - ZERO POSITION] {signal.reason}"
                signal.save(update_fields=["is_executed", "executed_at", "reason"])
                return None

        avail_qty = pos_db.quantity if pos_db else 0
        if avail_qty > 0 and not is_short_authorized:
            sell_qty = min(avail_qty, signal.target_quantity or avail_qty)
        else:
            sell_qty = signal.target_quantity or max(1, pos.quantity if pos.quantity > 0 else 1)

        ot = getattr(signal, "order_type", "MARKET") or "MARKET"
        sell_price = price or getattr(pos_db, "current_price", None) or pos.current_price or signal.stock.latest_close_price

        # Network broker HTTP calls executed OUTSIDE database transaction lock (Resolves AUT-01)
        trade = None
        if is_broker_mode and is_broker_connected and ot == "MARKET":
            trades = self.trading_executor.execute_sell_orders(
                portfolio=self.portfolio,
                sell_list=[signal.stock],
                user_secret=self.portfolio.snaptrade_user_secret,
            )
            trade = trades[0] if trades else None
        else:
            trade = self.order_router.route_order(
                portfolio=self.portfolio,
                stock=signal.stock,
                action="SELL",
                order_type=ot,
                quantity=sell_qty,
                price=signal.limit_price or sell_price,
                limit_price=signal.limit_price,
                stop_price=signal.stop_price,
                trail_percent=signal.trail_percent,
                time_in_force=getattr(signal, "time_in_force", "DAY") or "DAY",
                is_short_authorized=is_short_authorized,
            )

        if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
            with atomic_transaction():
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=["is_executed", "executed_at"])

                try:
                    from trading.services.notification_service import get_notification_publisher
                    get_notification_publisher().publish_trade(trade)
                except Exception as pe:
                    logger.debug(f"[AutoTrader] Publish sell trade note: {pe}")

                try:
                    from trading.services.notification_queue import broadcast_trade
                    broadcast_trade(trade)
                except Exception as e:
                    logger.debug(f"[AutoTrader] Broadcast sell trade note: {e}")

            return self._mark_trade_source(trade, "risk")

    def poll_live_prices(self, tickers: List[str]) -> Dict[str, Decimal]:
        """
        Fetches current live market prices for a list of tickers.
        Priority:
        1. Fast shared Django cache (60.0s TTL)
        2. Fast in-memory live price cache (60.0s TTL)
        3. Live broker sync quotes (if connected and in broker mode, throttled to 60s)
        4. Massive REST recent price quote (if internet/API available and not rate limited)
        5. Local Stock.latest_close_price or position.current_price (safe local fallback)
        """
        prices = {}
        if not tickers:
            return prices

        now_ts = time.time()
        uncached_tickers = []
        for tk in tickers:
            cached_val = cache.get(f"live_price_{tk}")
            if cached_val is not None:
                dec_p = Decimal(str(cached_val))
                prices[tk] = dec_p
                self._live_price_cache[tk] = (dec_p, now_ts)
                continue

            if tk in self._live_price_cache:
                cached_p, cache_t = self._live_price_cache[tk]
                if now_ts - cache_t < 60.0:
                    prices[tk] = cached_p
                    cache.set(f"live_price_{tk}", str(cached_p), timeout=60)
                    continue
            uncached_tickers.append(tk)

        if not uncached_tickers:
            return prices

        # Check local positions for fallback baseline
        local_positions = {
            pos.stock.ticker: pos.current_price
            for pos in self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        } if self.portfolio else {}

        # 1. Try broker positions if in broker mode (throttled to respect rate limit)
        if self.settings.execution_mode == "broker" and self.portfolio:
            from trading.services.order_router import _is_broker_connected

            if _is_broker_connected(self.portfolio) and (
                not hasattr(self, "_last_broker_poll_time")
                or (now_ts - getattr(self, "_last_broker_poll_time", 0) >= 60.0)
            ):
                self._last_broker_poll_time = now_ts
                try:
                    synced = self.trading_executor.sync_portfolio_positions(self.portfolio)
                    for p in synced:
                        if p.stock.ticker in tickers and p.current_price and p.current_price > Decimal("0"):
                            prices[p.stock.ticker] = p.current_price
                            self._live_price_cache[p.stock.ticker] = (p.current_price, now_ts)
                            cache.set(f"live_price_{p.stock.ticker}", str(p.current_price), timeout=60)
                except Exception as e:
                    logger.debug(f"[AutoTrader] Broker quote fetch note: {e}")

        # 2. For any remaining tickers, check Massive client if in broker mode and low_bandwidth_mode is False
        remaining = [t for t in tickers if t not in prices]
        if remaining and self.settings.execution_mode == "broker" and not getattr(self.settings, "low_bandwidth_mode", True):
            try:
                from trading.services.massive_client import get_massive_client
                m_client = get_massive_client()
                today = timezone.now().date()
                for tk in remaining:
                    # Non-blocking rate-limit safe fetch
                    p = m_client.get_price_on_date(tk, today, tolerance_days=3)
                    if p and p > 0:
                        dec_p = Decimal(str(round(p, 4)))
                        prices[tk] = dec_p
                        self._live_price_cache[tk] = (dec_p, now_ts)
                        cache.set(f"live_price_{tk}", str(dec_p), timeout=60)
            except Exception as e:
                logger.debug(f"[AutoTrader] Massive API live quote note: {e}")

        # 3. Fallback to Stock.latest_close_price or local position current_price (batch queried)
        still_remaining = [t for t in tickers if t not in prices]
        if still_remaining:
            stk_prices = {
                s.ticker: s.latest_close_price
                for s in Stock.objects.filter(ticker__in=still_remaining)
            }
            for tk in still_remaining:
                cur_pos_price = local_positions.get(tk)
                p = cur_pos_price or stk_prices.get(tk)
                if not p or p <= Decimal("0"):
                    continue
                prices[tk] = p
                self._live_price_cache[tk] = (p, now_ts)
                cache.set(f"live_price_{tk}", str(p), timeout=60)

        return prices

    def sync_pending_trades(self, already_locked: bool = False) -> int:
        """Reconcile broker fills under the shared per-portfolio cycle lock."""
        if not self.portfolio:
            return 0
        if already_locked:
            return self._sync_pending_trades_locked()
        from trading.services.process_lock import (
            InterProcessLock,
            portfolio_rebalance_lock_name,
        )

        lock = InterProcessLock(
            portfolio_rebalance_lock_name(self.portfolio.pk)
        )
        if not lock.acquire():
            logger.warning(
                "[AutoTrader] Skipping fill sync for %s: a rebalance/order "
                "cycle holds the portfolio lock.",
                self.portfolio.pk,
            )
            return 0
        try:
            return self._sync_pending_trades_locked()
        finally:
            lock.release()

    def _sync_pending_trades_locked(self) -> int:
        """
        Polls broker order status for all pending SUBMITTED / PENDING trades
        to ensure filled buy and sell orders are properly recorded in the ledger.
        """
        if not self.portfolio:
            return 0

        pending_trades = Trade.objects.filter(
            portfolio=self.portfolio,
            status__in=["PENDING", "SUBMITTED", "PARTIALLY_FILLED"],
            is_settled=False,
        ).exclude(external_order_id="")

        updated_count = 0
        sync_errors = []
        sync_attempted = (
            self.trading_executor is not None
            and self.settings.execution_mode == "broker"
        )
        pending_count = 0
        confirmed_count = 0
        if sync_attempted:
            for trade in pending_trades:
                pending_count += 1
                try:
                    if self.trading_executor.update_trade_status(trade):
                        confirmed_count += 1
                        updated_count += 1
                        trade.refresh_from_db()
                        if (
                            trade.status in ("CANCELLED", "EXPIRED", "REJECTED")
                            and trade.filled_quantity
                            and trade.filled_quantity > 0
                            and not trade.is_settled
                        ):
                            # A partial fill that ended in a cancel/expiry still
                            # moved shares and cash; apply it once.
                            trade.update_position()
                except Exception as e:
                    sync_errors.append(str(e))
                    logger.warning(
                        "[AutoTrader] Broker settlement failed for trade "
                        "#%s: %s. The ledger may be stale until the next sync.",
                        trade.id,
                        e,
                    )

        if sync_attempted:
            if sync_errors:
                from trading.services.trade_sync_status import record_failure

                record_failure(sync_errors[-1])
            elif pending_count == 0 or confirmed_count > 0:
                # Nothing was pending, so there was nothing to reconcile; or at
                # least one pending row was actually confirmed by the broker.
                # An unchanged row alone must not clear real failures (#290).
                from trading.services.trade_sync_status import record_success

                record_success()

        # Sweeper 1: Reconcile orphaned pending trades (no broker ID, older than 5 minutes)
        orphaned_cutoff = timezone.now() - timedelta(minutes=5)
        orphaned_trades = Trade.objects.filter(
            portfolio=self.portfolio,
            status__in=["PENDING", "SUBMITTED"],
            external_order_id="",
            snaptrade_order_id="",
            created_at__lte=orphaned_cutoff,
        )
        for ot in orphaned_trades:
            ot.status = "REJECTED"
            ot.error_message = (ot.error_message + " [ORPHANED_TIMEOUT] Order unconfirmed after 5 minutes.").strip()
            ot.save(update_fields=["status", "error_message"])
            updated_count += 1
            logger.warning(f"[AutoTrader] Swept orphaned pending trade #{ot.id} ({ot.stock.ticker}) -> REJECTED.")

        # Sweeper 2: Expire stale *paper* DAY orders past their session close
        # (16:00/13:00 ET), not at ET midnight: the evening evaluator must not
        # keep working an order after the session it belongs to has closed.
        # Broker orders are expired by the broker and reconciled through
        # update_trade_status; flipping them locally would release the symbol
        # while the broker still works the order.  The session comparison also
        # keeps an after-hours order queued for the next session.
        from trading.services.market_calendar import (
            day_order_session,
            session_close_passed,
        )

        expired_paper = Trade.objects.filter(
            portfolio=self.portfolio,
            status__in=["PENDING", "SUBMITTED"],
            time_in_force="DAY",
            external_order_id="",
            snaptrade_order_id="",
            is_settled=False,
        )
        for et in expired_paper:
            if not session_close_passed(day_order_session(et.created_at)):
                continue
            et.status = "EXPIRED"
            et.error_message = (et.error_message + " [EXPIRED] Paper DAY order expired at end of session.").strip()
            et.save(update_fields=["status", "error_message"])
            updated_count += 1
            logger.info(f"[AutoTrader] Expired stale paper DAY order #{et.id} ({et.stock.ticker}).")

        if updated_count > 0:
            self.portfolio.calculate_total_value()
            self.portfolio.save(update_fields=["total_value", "updated_at"])
            logger.info(f"[AutoTrader] Successfully updated {updated_count} pending trades to filled/closed.")

        return updated_count

    def execute_trading_cycle(self, force: bool = False) -> Dict:
        """Alias for run_cycle."""
        return self.run_cycle(force=force)

    def run_cycle(self, force: bool = False) -> Dict:
        """
        Executes one full Strategy V10.1 cycle:
        1. Validates portfolio, settings and the kill-switch state
        2. Syncs live broker positions (if in broker mode) and pending orders
        3. Replays the V10.1 state machine over stored bars for today's regime
        4. Sizes that target against portfolio equity (gross <= 1.0x, no margin)
        5. Reconciles the book to it: sells first, then buys
        6. Logs the audit trail in AutomationLog
        """
        if not self.should_run(force=force):
            return {
                "success": False,
                "message": "Automation interval not reached or auto-trading is disabled.",
                "reason": "Automation interval not reached or auto-trading is disabled.",
                "last_run": self.settings.last_autotrade_at,
            }

        if not self.portfolio:
            msg = "No active portfolio available for auto-trading."
            AutomationLog.objects.create(action="ERROR", status="ERROR", details=msg)
            return {"success": False, "message": msg, "error": msg}

        # 23/5 maintenance: outside 20:00-20:30 ET, cancel any remaining night
        # order so it cannot sit blind through the 21:00 exchange reopen.
        maintenance_error = None
        maintenance_result = {"cancelled": 0, "failed": 0}
        try:
            maintenance_result = self.maintain_overnight_window() or {}
        except Exception as overnight_maint_err:
            maintenance_error = str(overnight_maint_err)
            logger.error(
                "[AutoTrader] Overnight maintenance failed: %s", overnight_maint_err
            )

        # After the 20:30 ET cutoff the only thing this wake-up is allowed to do
        # is cancel remaining night orders.  Returning here prevents the normal
        # market-order rebalance from leaking into the closed regular session.
        from trading.services.market_calendar import is_market_open

        session_mode = getattr(settings, "TRADING_SESSION_MODE", "regular")
        if not is_market_open(session=session_mode) and self.overnight_maintenance_due():
            failed_count = int(maintenance_result.get("failed", 0) or 0)
            cancelled_count = int(maintenance_result.get("cancelled", 0) or 0)
            failed_ids = maintenance_result.get("failed_ids") or []
            if maintenance_error or failed_count:
                if maintenance_error:
                    failure_detail = maintenance_error
                else:
                    failure_detail = (
                        f"{failed_count} night order(s) could not be cancelled"
                    )
                    if failed_ids:
                        failure_detail += ": " + ", ".join(
                            f"#{trade_id}" for trade_id in failed_ids
                        )
                msg = (
                    "20:30 ET overnight cutoff FAILED: "
                    + failure_detail
                    + "; night orders may still be open."
                )
                AutomationLog.objects.create(
                    action="CYCLE_RUN",
                    status="ERROR",
                    details=(
                        f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                        f"Strategy: V10.1 | {msg}"
                    ),
                    signals_count=0,
                    trades_count=0,
                    total_value=self.portfolio.total_value,
                )
                self.settings.last_autotrade_at = timezone.now()
                self.settings.save(update_fields=["last_autotrade_at"])
                return {
                    "success": False,
                    "message": msg,
                    "error": msg,
                    "strategy": "V10.1",
                    "regime": "OVERNIGHT_CUTOFF_FAILED",
                    "bought": [],
                    "sold": [],
                    "total_executed": 0,
                }

            msg = (
                "20:30 ET overnight cutoff: "
                + (
                    f"{cancelled_count} night order(s) cancelled"
                    if cancelled_count
                    else "no night orders remained open"
                )
                + "; V10.1 re-armed for the 09:30 ET regular session"
            )
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="INFO",
                details=(
                    f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                    f"Strategy: V10.1 | {msg}"
                ),
                signals_count=0,
                trades_count=cancelled_count,
                total_value=self.portfolio.total_value,
            )
            self.settings.last_autotrade_at = timezone.now()
            self.settings.save(update_fields=["last_autotrade_at"])
            return {
                "success": True,
                "message": msg,
                "strategy": "V10.1",
                "regime": "OVERNIGHT_CUTOFF",
                "bought": [],
                "sold": [],
                "total_executed": 0,
            }

        # Emergency Kill-Switch Gatekeeper Check
        from trading.services.risk_manager import get_risk_manager
        risk_mgr = get_risk_manager()

        # A forced/manual run must never clear an operator safety control.  The
        # kill switch and circuit breaker have explicit reset endpoints; this
        # cycle simply refuses while either is active.
        if force:
            is_killed, kill_reason = risk_mgr.is_kill_switch_active()
            if is_killed:
                msg = (
                    "Forced cycle refused: emergency kill switch is active "
                    f"({kill_reason}); reset it explicitly after review."
                )
                logger.critical("[AutoTrader] %s", msg)
                AutomationLog.objects.create(
                    action="KILL_SWITCH", status="ERROR", details=msg
                )
                return {
                    "success": False,
                    "message": msg,
                    "error": msg,
                    "kill_switch": True,
                }
            if self.settings.circuit_breaker_triggered:
                msg = (
                    "Forced cycle refused: the circuit breaker is tripped; "
                    "review and reset it explicitly."
                )
                logger.critical("[AutoTrader] %s", msg)
                AutomationLog.objects.create(
                    action="CIRCUIT_BREAKER", status="ERROR", details=msg
                )
                return {
                    "success": False,
                    "message": msg,
                    "error": msg,
                    "circuit_breaker": True,
                }
            self.settings.refresh_from_db()

        is_killed, kill_reason = risk_mgr.is_kill_switch_active()
        if is_killed:
            msg = f"Trading cycle halted by Emergency Kill-Switch: {kill_reason}"
            logger.critical(f"[AutoTrader] {msg}")
            AutomationLog.objects.create(action="KILL_SWITCH", status="ERROR", details=msg)
            return {"success": False, "message": msg, "error": msg, "kill_switch": True}

        logger.info(f"[AutoTrader] Starting cycle for portfolio '{self.portfolio.name}' (Mode: {self.settings.execution_mode})")
        cycle_start = timezone.now()
        calculation_date = to_eastern_time(cycle_start).date()

        # Step 1: Sync broker positions if connected
        from trading.services.order_router import _is_broker_connected

        is_broker_mode = (self.settings.execution_mode == "broker")
        is_broker_connected = _is_broker_connected(self.portfolio)
        # Settings/target may have changed since construction; rebind before sync.
        self._refresh_execution_context()

        if is_broker_mode and is_broker_connected:
            sync_ok = False
            sync_failure_reason = ""
            try:
                self.trading_executor.sync_portfolio_positions(self.portfolio)
                sync_ok = bool(getattr(self.portfolio, "_broker_sync_ok", True))
                if sync_ok:
                    logger.info("[AutoTrader] Live broker positions successfully synced.")
                else:
                    sync_failure_reason = str(
                        getattr(self.portfolio, "_broker_sync_error", "") or "unknown"
                    )
                    logger.warning(
                        "[AutoTrader] Broker positions were not confirmed (%s); "
                        "refusing to calculate a target from stale state.",
                        sync_failure_reason,
                    )
            except Exception as e:
                sync_failure_reason = f"{type(e).__name__}: {e}"
                logger.warning(f"[AutoTrader] Live broker sync failed: {e}")

            if not sync_ok:
                msg = (
                    "Broker position sync failed or was not confirmed; "
                    "skipping the V10.1 cycle rather than trading on stale state."
                )
                if sync_failure_reason:
                    msg = f"{msg} Reason: {_redact_broker_error(sync_failure_reason)}"
                AutomationLog.objects.create(
                    action="CYCLE_RUN",
                    status="ERROR",
                    details=f"[AutoTrader Cycle] Mode: BROKER | Strategy: V10.1 | {msg}",
                    signals_count=0,
                    trades_count=0,
                    total_value=self.portfolio.total_value,
                )
                return {"success": False, "message": msg, "error": msg}

            try:
                self.sync_pending_trades()
            except Exception as e:
                logger.warning(f"[AutoTrader] Pending trades sync warning: {e}")

        # Persist the daily baseline the circuit breaker compares against on
        # the next session.  Previously this table was never written.
        try:
            # Only a session row is a valid next-session baseline.  Skip
            # post-close/overnight and non-session cycles so an after-hours
            # mark cannot overwrite the official close row or create a
            # weekend/holiday point (#297).
            if is_trading_day(calculation_date) and not session_close_passed(
                calculation_date, now=cycle_start
            ):
                PerformanceMetric.record_daily(self.portfolio, calculation_date)
            else:
                logger.info(
                    "[AutoTrader] Skipping daily metric for %s: regular "
                    "session is closed or the day is not a trading session.",
                    calculation_date,
                )
        except Exception as metric_err:
            logger.warning(f"[AutoTrader] Daily performance metric note: {metric_err}")

        # Step 0: Always evaluate pending orders against current market ticks
        try:
            filled_pending = self.sync_and_evaluate_pending_orders()
            if filled_pending:
                logger.info(f"[AutoTrader] Filled {len(filled_pending)} pending orders prior to cycle run.")
        except Exception as pend_e:
            logger.warning(
                "[AutoTrader] Pending-order evaluation failed: %s", pend_e
            )

        # Step 2: Unpend previous unexecuted signals
        unpended_count = 0
        # V10.1 is the sole strategy.  Any pending signal for an individual
        # equity is a stale row from a retired scanner and must never be
        # executed, even when auto-unpend is disabled.
        from trading.services.engine_v10 import ASSET_TICKERS as _V10_ASSETS

        legacy_purged = TradingSignal.objects.filter(is_executed=False).exclude(
            stock__ticker__in=_V10_ASSETS
        ).delete()[0]
        if legacy_purged:
            unpended_count += legacy_purged
            logger.info(
                "[AutoTrader] Purged %s legacy non-V10 signal(s) from the queue.",
                legacy_purged,
            )
        if self.settings.auto_unpend_signals:
            unpended_count += TradingSignal.objects.filter(is_executed=False).delete()[0]
            if unpended_count > 0:
                logger.info(f"[AutoTrader] Unpended {unpended_count} outdated pending signals.")

        # Real-time continuous intraday floor monitoring & emergency kill switch
        self.portfolio.calculate_total_value()
        port_equity = self.portfolio.total_value or Decimal("0.00")
        base_eq, panic_threshold, _protected_floor = capital_guard(self.portfolio)

        kill_res = self.check_emergency_kill_switch(portfolio=self.portfolio, current_equity=port_equity)
        if kill_res["triggered"]:
            msg = f"Trading cycle halted by Emergency Kill-Switch: {kill_res['reason']}"
            logger.critical(f"[AutoTrader] {msg}")
            AutomationLog.objects.create(action="KILL_SWITCH", status="ERROR", details=msg)
            return {"success": False, "message": msg, "error": msg, "kill_switch": True}

        # Intraday panic floor check:
        # Check whether the account is in post-growth mode vs active Phase 1 / startup mode.
        # In startup mode (E_t > R_sacred and not yet graduated into post-growth above panic_threshold),
        # seed risk permits trading, preventing false order deletions on startup.
        if port_equity <= panic_threshold:
            has_graduated = bool(self.portfolio.pk and self.portfolio.performance_metrics.filter(total_value__gt=panic_threshold).exists())
            if has_graduated and port_equity < base_eq:
                logger.warning(
                    f"[AutoTrader] Real-time Intraday Waterline Floor breached (${port_equity:.2f} <= ${panic_threshold:.2f}). "
                    f"Halting new BUY submissions and enforcing immediate defense."
                )
                TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()

        # Manual liquidation override: pause re-entry for a short cooldown, then
        # resume automatically.  The daemon stays enabled (unlike the previous
        # permanent disable) so the book does not go dormant forever.
        cooldown_active, cooldown_msg = self.manual_liquidation_cooldown()
        if cooldown_active:
            logger.info("[AutoTrader] %s; skipping automated re-entry.", cooldown_msg)
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="INFO",
                details=(
                    f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                    f"Strategy: V10.1 | {cooldown_msg}"
                ),
                signals_count=0,
                trades_count=0,
                total_value=self.portfolio.total_value,
            )
            return {
                "success": True,
                "message": cooldown_msg,
                "strategy": "V10.1",
                "regime": "COOLDOWN",
                "bought": [],
                "sold": [],
                "total_executed": 0,
            }

        # Strategy Dispatch: both engines run in the in-app daemon; only one
        # is selected at a time and the other stays idle.
        selected_strategy = str(getattr(self.settings, "strategy", "v10")).strip().lower()
        if selected_strategy == "v8":
            return self._run_v8_cycle(unpended_count)

        from trading.services.engine_v10 import STRATEGY_KEY, V10Engine
        from trading.services.multi_slot import is_multi_slot_enabled

        if is_multi_slot_enabled(self.settings):
            logger.error(
                "[AutoTrader] slot_mode=multi_slot is research-only and cannot "
                "trade live; resetting it to v10_single and running V10.1."
            )
            self.settings.slot_mode = "v10_single"
            self.settings.save(update_fields=["slot_mode"])

        engine = V10Engine(portfolio=self.portfolio, settings=self.settings)
        plan = engine.plan()
        strategy_label = "V10.1"
        self.settings.last_autotrade_at = timezone.now()
        self.settings.save(update_fields=["last_autotrade_at"])

        # A live broker deployment can start before the ETF history has been
        # seeded. Try one on-demand backfill, then re-plan. The health check is
        # ticker-agnostic: a missing TQQQ/QLD/BIL quote is just as fatal as a
        # missing QQQ history, and the old message-prefix check silently
        # skipped the fetch for those targets.
        if not plan["ready"]:
            try:
                from trading.services.v10_history import (
                    history_is_stale,
                    refresh_v10_history_if_stale,
                )

                if history_is_stale():
                    sync_result = refresh_v10_history_if_stale()
                    if sync_result.get("attempted"):
                        logger.info(
                            "[AutoTrader] V10.1 history sync attempted: missing=%s fetched=%s",
                            sync_result.get("missing"),
                            sync_result.get("fetched"),
                        )
                        plan = engine.plan()
            except Exception as history_exc:
                logger.warning("[AutoTrader] V10.1 history sync failed: %s", history_exc)

        if not plan["ready"]:
            msg = plan["message"]
            try:
                from trading.services.v10_history import history_diagnostics

                diagnostics = history_diagnostics()
                msg = f"{msg} | history={diagnostics}"
            except Exception:
                pass
            logger.warning(f"[AutoTrader] {strategy_label} cycle skipped: {msg}")
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="ERROR",
                details=(
                    f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                    f"Strategy: {strategy_label} | {msg}"
                ),
                signals_count=0,
                trades_count=0,
                total_value=self.portfolio.total_value,
            )
            return {
                "success": False,
                "message": msg,
                "error": msg,
                "strategy": plan.get("strategy", STRATEGY_KEY),
                "regime": plan["regime"],
            }

        # Belt-and-braces: even a future engine change must never route a live
        # buy outside the audited V10.1 ETF basket.
        from trading.services.engine_v10 import ASSET_TICKERS as _V10_ASSETS

        bad_targets = [
            stock.ticker
            for stock, qty in plan["allocations"].items()
            if qty > 0 and stock.ticker.upper() not in _V10_ASSETS
        ]
        if bad_targets:
            msg = (
                "refusing to buy non-V10 target(s): "
                + ", ".join(sorted(set(bad_targets)))
            )
            logger.error("[AutoTrader] V10.1 cycle blocked: %s", msg)
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="ERROR",
                details=(
                    f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                    f"Strategy: V10.1 | {msg}"
                ),
                signals_count=0,
                trades_count=0,
                total_value=self.portfolio.total_value,
            )
            return {
                "success": False,
                "message": msg,
                "error": msg,
                "strategy": STRATEGY_KEY,
                "regime": plan["regime"],
            }

        # 23/5 branch: during 20:00-20:30 ET the only permitted execution is the
        # guarded limit-only night book.  The regular market-order rebalance
        # must never run in this window.
        from trading.services.overnight_policy import resolve_config

        overnight_config = resolve_config(self.settings)
        if overnight_config.enabled and self.overnight_window().entry_open:
            return self._execute_guarded_overnight(plan, engine)

        return self._execute_plan(plan, engine, strategy_label, unpended_count)

    def _run_v8_cycle(self, unpended_count: int = 0) -> Dict:
        """Run one V8 (cross-sectional momentum) cycle.

        V8 is a leveraged 4-name book: the engine owns the gross ceiling and
        the per-name caps, and the risk gate defers to them when the context
        is ``v8``.  There is no overnight book and no V10 history backfill.
        """
        from trading.services.engine_v8 import STRATEGY_KEY, V8Engine

        engine = V8Engine(portfolio=self.portfolio, settings=self.settings)
        plan = engine.plan()
        strategy_label = "V8"
        self.settings.last_autotrade_at = timezone.now()
        self.settings.save(update_fields=["last_autotrade_at"])

        if not plan["ready"]:
            msg = plan["message"]
            logger.warning("[AutoTrader] %s cycle skipped: %s", strategy_label, msg)
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="ERROR",
                details=(
                    f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                    f"Strategy: {strategy_label} | {msg}"
                ),
                signals_count=0,
                trades_count=0,
                total_value=self.portfolio.total_value,
            )
            return {
                "success": False,
                "message": msg,
                "error": msg,
                "strategy": plan.get("strategy", STRATEGY_KEY),
                "regime": plan["regime"],
            }

        return self._execute_plan(plan, engine, strategy_label, unpended_count)

    def _execute_plan(
        self,
        plan: Dict,
        engine: Any,
        strategy_label: str,
        unpended_count: int = 0,
    ) -> Dict:
        """Shared execution tail: rebalance to a ready plan and log the cycle."""
        logger.info(
            "[AutoTrader] %s target=%s equity=$%s cash=$%s buying_power=$%s mode=%s",
            strategy_label,
            plan["holdings"],
            plan["equity"],
            self.portfolio.current_cash,
            self.portfolio.broker_buying_power,
            self.settings.execution_mode,
        )

        decision_references: Dict[str, Decimal] = {}
        # The plan was sized against these verified RTH closes.  Ask the engine
        # for the whole map (not only the targets) so a leg that sells an old
        # holding is measured against the same session close the signal used.
        try:
            for ticker, (_session, price) in engine.latest_quotes().items():
                decision_references[str(ticker).upper()] = Decimal(str(price))
        except Exception:
            decision_references = {}
        for target in plan.get("targets") or []:
            price = target.get("price")
            ticker = str(target.get("ticker") or "").strip().upper()
            if ticker and price is not None:
                try:
                    decision_references[ticker] = Decimal(str(price))
                except Exception:
                    continue

        executed = (
            self.rebalance(
                plan["allocations"],
                strategy_context=plan.get("strategy", "v10"),
                decision_references=decision_references,
            )
            if plan["allocations"]
            else {"sells": [], "buys": []}
        )
        bought = [_trade_ticker(trade) for trade in executed.get("buys", [])]
        sold = [_trade_ticker(trade) for trade in executed.get("sells", [])]
        for trade in executed.get("buys", []):
            logger.info(
                "[AutoTrader] BUY %s qty=%s notional=$%s equity=$%s cash=$%s mode=%s",
                _trade_ticker(trade),
                trade.quantity,
                trade.order_value or (Decimal(str(trade.quantity)) * (trade.price or Decimal("0"))),
                plan["equity"],
                self.portfolio.current_cash,
                self.settings.execution_mode,
            )

        message = plan["message"]
        message += (
            f"; rebalanced {len(bought)} buys / {len(sold)} sells"
            if (bought or sold)
            else "; already at target"
        )
        AutomationLog.objects.create(
            action="CYCLE_RUN",
            status="SUCCESS",
            details=(
                f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | "
                f"Strategy: {strategy_label} | {message}"
            ),
            signals_count=len(bought) + len(sold),
            trades_count=len(bought) + len(sold),
            total_value=self.portfolio.total_value,
        )
        return {
            "success": True,
            "message": message,
            "portfolio": self.portfolio.name,
            "mode": self.settings.execution_mode,
            "strategy": plan.get("strategy", "v10"),
            "regime": plan["regime"],
            "holding": plan["holdings"],
            "targets": plan["targets"],
            "equity": float(plan["equity"]),
            "decision_date": str(plan["as_of"]),
            "notes": list(plan["notes"]),
            "bought": bought,
            "sold": sold,
            "total_executed": len(bought) + len(sold),
            "unpended_signals": unpended_count,
            "timestamp": self.settings.last_autotrade_at.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def _execute_guarded_overnight(self, plan: Dict, engine: Any) -> Dict:
        """Run the guarded 23/5 path instead of the market-order rebalance."""

        from trading.services.overnight_execution import OvernightExecutionService
        from trading.services.overnight_policy import describe_policy, resolve_config
        from trading.services.process_lock import (
            interprocess_lock,
            portfolio_rebalance_lock_name,
        )

        policy = describe_policy(resolve_config(self.settings))
        lock_name = portfolio_rebalance_lock_name(
            getattr(self.portfolio, "pk", "none")
        )
        with interprocess_lock(lock_name) as acquired:
            if not acquired:
                # The regular rebalance runs under this lock; the night book
                # must too, otherwise the daemon and a manual cycle can both
                # submit limit orders for the same allocation.
                msg = (
                    "guarded overnight execution skipped: another portfolio "
                    "cycle holds the rebalance lock."
                )
                logger.warning(
                    "[AutoTrader] %s Portfolio=%s", msg, self.portfolio.name
                )
                AutomationLog.objects.create(
                    action="CYCLE_RUN",
                    status="WARNING",
                    details=(
                        f"[AutoTrader Cycle] Mode: "
                        f"{self.settings.execution_mode.upper()} | "
                        f"Strategy: V10.1 | {msg}"
                    ),
                    signals_count=0,
                    trades_count=0,
                    total_value=self.portfolio.total_value,
                )
                return {
                    "success": False,
                    "message": msg,
                    "portfolio": self.portfolio.name,
                    "mode": self.settings.execution_mode,
                    "strategy": plan.get("strategy", "v10"),
                    "regime": plan.get("regime", "RISK_OFF"),
                    "holding": plan.get("holdings", ""),
                    "targets": plan.get("targets", []),
                    "equity": float(plan.get("equity", 0)),
                    "decision_date": str(plan.get("as_of")),
                    "notes": list(plan.get("notes", ())),
                    "bought": [],
                    "sold": [],
                    "total_executed": 0,
                    "overnight": {
                        "phase": "LOCK_HELD",
                        "mode": "overnight",
                        "code": "REBALANCE_LOCK_HELD",
                        "executed": [],
                        "skipped": [],
                        "policy": policy,
                    },
                }

            service = OvernightExecutionService(
                self.portfolio, settings=self.settings
            )
            result = service.execute(plan, prices=engine.latest_quotes())
        bought = [
            leg["ticker"] for leg in result.get("executed", []) if leg["action"] == "BUY"
        ]
        sold = [
            leg["ticker"] for leg in result.get("executed", []) if leg["action"] == "SELL"
        ]
        skipped = result.get("skipped", [])
        message = result.get("message", "guarded overnight window processed")
        return {
            "success": bool(result.get("success")),
            "message": message,
            "portfolio": self.portfolio.name,
            "mode": self.settings.execution_mode,
            "strategy": plan.get("strategy", "v10"),
            "regime": plan.get("regime", "RISK_OFF"),
            "holding": plan.get("holdings", ""),
            "targets": plan.get("targets", []),
            "equity": float(plan.get("equity", 0)),
            "decision_date": str(plan.get("as_of")),
            "notes": list(plan.get("notes", ())),
            "bought": bought,
            "sold": sold,
            "total_executed": len(bought) + len(sold),
            "overnight": {
                "phase": result.get("phase"),
                "mode": result.get("mode"),
                "code": result.get("code"),
                "executed": result.get("executed", []),
                "skipped": skipped,
                "policy": policy,
            },
            "timestamp": (
                self.settings.last_autotrade_at.strftime("%Y-%m-%d %H:%M:%S")
                if self.settings.last_autotrade_at
                else None
            ),
        }

    def evaluate_rapid_fire_ticks(
        self,
        ticks: Dict[str, Decimal],
        calculation_date: Optional[date] = None,
        positions: Optional[List[Position]] = None,
    ) -> Dict:
        """
        Instantaneous Sub-Second / Real-Time Rapid-Fire Risk Engine:
        Evaluates incoming live ticks against active positions, instantly triggering
        stops, trailing stops, or take-profits without waiting for the 15-minute cron.
        Optimized for sub-20ms signal ingestion-to-execution latency target.
        """
        if calculation_date is None:
            calculation_date = get_eastern_time().date()

        if not self.portfolio:
            return {"success": False, "message": "No active portfolio.", "executed_exits": []}

        # Reload settings in case toggled in UI
        self.settings = SystemSettings.get_settings()

        # Emergency Kill-Switch Gatekeeper Check
        from trading.services.risk_manager import get_risk_manager
        is_killed, kill_reason = get_risk_manager().is_kill_switch_active()
        if is_killed:
            return {
                "success": False,
                "message": f"Rapid-Fire halted by Emergency Kill-Switch: {kill_reason}",
                "executed_exits": [],
            }

        if not self.settings.auto_trading_enabled:
            return {
                "success": False,
                "message": "Auto-trading is currently disabled.",
                "executed_exits": [],
            }

        executed_exits = []
        total_freed_capital = Decimal("0.00")

        # Step 0: Evaluate pending Limit, Stop, StopLimit, TrailingStop orders via OrderRouter
        filled_pending = []
        try:
            filled_pending = self.order_router.evaluate_pending_orders(
                self.portfolio, ticks, session_guard=True
            )
            for f_trade in filled_pending:
                if (f_trade.trade_type or "BUY").upper() == "SELL":
                    executed_exits.append({
                        "ticker": f_trade.stock.ticker,
                        "quantity": f_trade.filled_quantity or f_trade.quantity,
                        "price": float(f_trade.filled_price or f_trade.price or 0),
                        "pnl_pct": 0.0,
                        "trigger": f_trade.order_type,
                        "reason": f"Pending {f_trade.order_type} sell order filled at ${f_trade.filled_price or f_trade.price}",
                    })
                    total_freed_capital += (f_trade.order_value or Decimal("0"))
        except Exception as e:
            logger.warning("[RapidFire] Pending-order evaluation failed: %s", e)

        # If any pending orders were filled in Step 0, reload positions from DB to prevent double liquidation
        if filled_pending or positions is None:
            positions = list(self.portfolio.positions.exclude(quantity=0).select_related("stock"))

        if not positions and not executed_exits:
            return {
                "success": True,
                "message": "No active positions to evaluate in rapid-fire loop.",
                "executed_exits": [],
            }

        # Update position values with matching ticks (in-memory first, batch DB update)
        changed_positions = []
        for pos in positions:
            tk = pos.stock.ticker
            if tk in ticks and ticks[tk] and ticks[tk] > Decimal("0"):
                new_price = Decimal(str(ticks[tk]))
                if pos.current_price != new_price or pos.current_value == Decimal("0"):
                    pos.update_current_value(new_price)
                    changed_positions.append(pos)

        if changed_positions:
            Position.objects.bulk_update(
                changed_positions,
                ["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"],
            )
            self.portfolio.calculate_total_value(positions)
            self.portfolio.save(update_fields=["total_value", "updated_at"])

        # Check Emergency Global Circuit Breaker (reusing in-memory positions & total_value)
        cb = self.check_circuit_breaker(
            calculation_date=calculation_date,
            log_alert=True,
            positions=positions,
            current_value=self.portfolio.total_value,
        )
        if cb["triggered"]:
            logger.warning(f"[RapidFire] Emergency Circuit Breaker active: {cb['reason']}")
            # Cancel pending unexecuted buy signals
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()

        # Real-time continuous intraday floor monitoring & emergency kill switch
        port_equity = self.portfolio.total_value or Decimal("0.00")
        base_eq, panic_threshold, _protected_floor = capital_guard(self.portfolio)

        kill_res = self.check_emergency_kill_switch(portfolio=self.portfolio, current_equity=port_equity)
        if kill_res["triggered"]:
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()
            return {"success": False, "message": kill_res["reason"], "kill_switch": True}

        if port_equity <= panic_threshold:
            has_graduated = bool(self.portfolio.pk and self.portfolio.performance_metrics.filter(total_value__gt=panic_threshold).exists())
            if has_graduated and port_equity < base_eq:
                logger.warning(
                    f"[RapidFire] Real-time Intraday Waterline Floor breached (${port_equity:.2f} <= ${panic_threshold:.2f}). "
                    f"Halting all new BUY submissions."
                )
                TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()

        # Both live engines own their exits: V10.1 exits on the target computed
        # from session-N close and executed at session-N+1 open, V8 on its
        # rebalance grid.  The per-position ATR, trailing, take-profit and
        # momentum-death rules belong to the retired V5 engine; running them
        # intraday liquidates a holding against its own signal.
        strategy = str(getattr(self.settings, "strategy", "v10")).strip().lower()
        risk_positions = [] if strategy in ("v10", "v8") else positions
        if strategy in ("v10", "v8") and positions:
            logger.debug(
                "[RapidFire] %s: skipping retired per-position ATR/take-profit exits.",
                strategy.upper(),
            )

        # Evaluate risk for each active holding (sub-millisecond evaluation with cached momentum & ATR)
        for pos in risk_positions:
            # Skip if there is an in-flight pending sell for this position
            if Trade.objects.filter(
                portfolio=self.portfolio,
                stock=pos.stock,
                trade_type="SELL",
                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
            ).exists():
                continue
            tick_p = ticks.get(pos.stock.ticker, pos.current_price)
            risk_res = self.evaluate_position_risk(pos, current_price=tick_p, calculation_date=calculation_date)
            if risk_res and risk_res["action"] == "SELL":
                # Instant rapid-fire market liquidation triggered by risk rule
                trig = risk_res.get("trigger_type", "MARKET")
                sig = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    order_type="MARKET",
                    stop_price=risk_res["current_price"] if trig in ("STOP_LOSS", "TRAILING_STOP") else None,
                    limit_price=risk_res["current_price"] if trig == "TAKE_PROFIT" else None,
                    trail_percent=Decimal(str(self.settings.trailing_stop_pct)) if trig == "TRAILING_STOP" else None,
                    target_quantity=pos.quantity,
                    target_value=pos.current_value,
                    reason=f"[RAPID-FIRE: {trig}] {risk_res['reason']}",
                )
                try:
                    trade = self._execute_sell(sig, pos, price=risk_res["current_price"])
                    if trade and trade.status in ("FILLED", "SUBMITTED", "PENDING"):
                        fill_qty = trade.filled_quantity or pos.quantity
                        fill_prc = float(trade.filled_price or risk_res["current_price"])
                        trade_freed = Decimal(str(fill_qty)) * Decimal(str(fill_prc))
                        executed_exits.append({
                            "ticker": pos.stock.ticker,
                            "quantity": fill_qty,
                            "price": fill_prc,
                            "pnl_pct": float(risk_res["pnl_pct"]),
                            "trigger": risk_res["trigger_type"],
                            "reason": risk_res["reason"],
                        })
                        total_freed_capital += trade_freed

                        # Publish immediately to NotificationPublisher for zero-drop streaming
                        try:
                            from trading.services.notification_service import get_notification_publisher
                            get_notification_publisher().publish_trade(trade)
                        except Exception as ne:
                            logger.debug(f"[RapidFire] Notification publish note: {ne}")

                        # Log immediately to AutomationLog
                        action_choice = risk_res["trigger_type"] if risk_res["trigger_type"] in ("STOP_LOSS", "TAKE_PROFIT") else "ORDER_EXEC"
                        AutomationLog.objects.create(
                            action=action_choice,
                            status="SUCCESS",
                            details=f"[RAPID-FIRE] Liquidated {fill_qty} shares of {pos.stock.ticker} @ ${fill_prc:.2f}. Trigger: {risk_res['trigger_type']} | {risk_res['reason']}",
                            signals_count=1,
                            trades_count=1,
                            total_value=trade_freed,
                        )
                except Exception as e:
                    logger.error(f"[RapidFire] Order execution failed for {pos.stock.ticker}: {e}")

        # If any exits occurred, refresh portfolio total
        if executed_exits:
            self.portfolio.calculate_total_value()
            self.portfolio.save(update_fields=["total_value", "updated_at"])

        return {
            "success": True,
            "portfolio": self.portfolio.name,
            "circuit_breaker": cb,
            "positions_count": len(positions),
            "executed_exits": executed_exits,
            "freed_capital": float(total_freed_capital),
            "timestamp": timezone.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def run_rapid_fire_cycle(
        self,
        tick_overrides: Optional[Dict[str, Decimal]] = None,
        calculation_date: Optional[date] = None,
    ) -> Dict:
        """
        Executes one rapid-fire risk evaluation cycle:
        1. Checks held positions
        2. Ingests tick prices (from overrides or poll_live_prices)
        3. Evaluates stops and executes immediate order fills
        """
        if not self.portfolio:
            return {"success": False, "message": "No active portfolio."}

        positions = list(self.portfolio.positions.exclude(quantity=0).select_related("stock"))
        tickers = [pos.stock.ticker for pos in positions]

        # Also poll tickers with open pending orders (Limit, Stop, Trailing Stop)
        pending_tickers = list(
            Trade.objects.filter(
                portfolio=self.portfolio,
                status__in=[
                    "PENDING",
                    "SUBMITTED",
                    "TRIGGERED",
                    "PARTIALLY_FILLED",
                ],
                is_settled=False,
            ).values_list("stock__ticker", flat=True).distinct()
        )
        for pt in pending_tickers:
            if pt not in tickers:
                tickers.append(pt)

        if not tickers:
            return {
                "success": True,
                "message": "Portfolio has 0 active positions and 0 pending orders. Rapid-fire idle.",
                "executed_exits": [],
            }

        if tick_overrides:
            ticks = {k: Decimal(str(v)) for k, v in tick_overrides.items()}
        else:
            ticks = self.poll_live_prices(tickers)

        return self.evaluate_rapid_fire_ticks(ticks, calculation_date=calculation_date, positions=positions)


    def run_rapid_fire(
        self,
        poll_interval: Optional[float] = None,
        max_iterations: Optional[int] = None,
        stop_event = None,
        stream_mode: Optional[str] = None,
        on_cycle_callback = None,
    ) -> Dict:
        """
        Rapid-Fire Continuous Execution Loop:
        Continuously executes instant risk evaluation (every 1-5s) while scheduling
        the full macro momentum rebalance on ``execution_interval_minutes``.
        
        Args:
            poll_interval: Seconds between rapid-fire risk ticks (default: settings.rapid_fire_interval_seconds or 3.0s).
            max_iterations: Maximum loop iterations before exiting (None for infinite).
            stop_event: Threading event to signal graceful termination.
            stream_mode: 'hybrid', 'polling', or 'websocket'.
            on_cycle_callback: Optional callable receiving cycle result dict.
        """
        self.settings = SystemSettings.get_settings()
        interval = poll_interval or float(getattr(self.settings, "rapid_fire_interval_seconds", 3)) or 3.0
        mode = stream_mode or getattr(self.settings, "rapid_fire_mode", "hybrid")

        logger.info(
            f"[RapidFire] Starting continuous execution engine (Interval: {interval}s, Mode: {mode.upper()})."
        )

        iteration = 0
        total_exits = 0
        consecutive_errors = 0
        streamer = HybridMarketStreamer(self, interval_seconds=interval)

        # Initialize in-process watchdog monitor for deadlocks and thread hangs
        watchdog = get_watchdog(
            hang_threshold_seconds=90.0,
            check_interval_seconds=10.0,
            target_thread=threading.current_thread(),
        )
        if not watchdog.is_alive():
            try:
                watchdog.start()
            except RuntimeError:
                pass

        try:
            while True:
                iteration += 1

                # Check termination triggers
                if stop_event and stop_event.is_set():
                    logger.info("[RapidFire] Stop event received. Exiting loop.")
                    break
                if max_iterations and iteration > max_iterations:
                    logger.info(f"[RapidFire] Max iterations ({max_iterations}) reached. Exiting loop.")
                    break

                # Market Hours Safety Guard: In continuous daemon mode, sleep cleanly until open rather than killing thread
                if max_iterations is None and getattr(self.settings, "market_hours_only", True):
                    from trading.services.market_calendar import is_market_open

                    session_mode = getattr(settings, "TRADING_SESSION_MODE", "regular")
                    if not is_market_open(session=session_mode):
                        # The guarded 23/5 path owns the daemon outside the
                        # regular session.  Returning lets the supervisor run
                        # the 20:00-20:30 entry cycle or the 20:30 cutoff;
                        # sleeping here made those branches unreachable.
                        if self.overnight_window_active() or self.overnight_maintenance_due():
                            logger.info(
                                "[RapidFire] Regular session closed; yielding to "
                                "the guarded 23/5 window/cutoff."
                            )
                            break
                        pulse_heartbeat(
                            source="run_autotrader",
                            mode=mode,
                            loop_count=iteration,
                            stage="market_closed_sleep",
                            status="HEALTHY",
                            details={"total_exits": total_exits, "note": "Market closed; sleeping 30s"},
                        )
                        time.sleep(30.0)
                        continue

                try:
                    # Pulse watchdog heartbeat at start of iteration
                    pulse_heartbeat(
                        source="run_autotrader",
                        mode=mode,
                        loop_count=iteration,
                        stage="cycle_start",
                        status="HEALTHY",
                        details={"total_exits": total_exits, "interval": interval},
                        consecutive_errors=consecutive_errors,
                    )

                    # Reload settings & dynamic target portfolio to react to UI changes
                    self.settings = SystemSettings.get_settings()
                    self.portfolio = resolve_target_portfolio(self.settings)
                    from trading.services.order_router import get_order_router
                    self.order_router = get_order_router(self.portfolio)
                    # A UI mode/portfolio change must rebind the executor, not
                    # leave the one captured at process start in place.
                    self._refresh_execution_context()

                    # Bound routine BROKER_SYNC/CYCLE_RUN rows even in the
                    # rapid-fire path (the macro loop used to be the only one
                    # that pruned).
                    if iteration % 200 == 0:
                        try:
                            AutomationLog.prune()
                        except Exception as prune_err:
                            logger.debug("[RapidFire] Log prune note: %s", prune_err)

                    if not self.settings.auto_trading_enabled:
                        pulse_heartbeat(
                            source="run_autotrader",
                            mode=mode,
                            loop_count=iteration,
                            stage="idle_disabled",
                            status="IDLE",
                            details={"total_exits": total_exits},
                        )
                        time.sleep(interval)
                        continue

                    # Ensure DB connection is healthy across long-running iterations
                    if not connection.in_atomic_block:
                        connection.close_if_unusable_or_obsolete()

                    # Periodically sync pending broker trades (every 10 iterations ~ 30s)
                    if iteration % 10 == 0:
                        try:
                            self.sync_pending_trades()
                        except Exception as e:
                            logger.warning(
                                "[RapidFire] Pending-trade sync failed: %s", e
                            )

                    # Step 1: Rapid-Fire Risk Cycle (Fast Loop)
                    pulse_heartbeat(
                        source="run_autotrader",
                        mode=mode,
                        loop_count=iteration,
                        stage="evaluating_stops",
                        status="HEALTHY",
                        details={"total_exits": total_exits},
                    )
                    rf_res = self.run_rapid_fire_cycle()
                    exits = rf_res.get("executed_exits", [])
                    if exits:
                        total_exits += len(exits)
                        logger.info(f"[RapidFire] Executed {len(exits)} instant exits: {[x['ticker'] for x in exits]}")

                    # Step 2: Periodic Macro Momentum Rebalance (slow loop).
                    # Rapid-fire accelerates stops/tick evaluation only; the
                    # full V10.1 rebalance stays on the configured execution
                    # interval.  The retired 25-slot allocator's "open slots"
                    # gate forced a macro run every 60s for a single-position
                    # strategy and is gone.
                    if self.should_run():
                        pulse_heartbeat(
                            source="run_autotrader",
                            mode=mode,
                            loop_count=iteration,
                            stage="macro_cycle",
                            status="HEALTHY",
                            details={"total_exits": total_exits},
                        )
                        logger.info("[RapidFire] Macro execution interval elapsed. Executing full V10.1 rebalance...")
                        macro_res = self.run_cycle()
                        logger.info(f"[RapidFire] Macro cycle completed: {macro_res.get('message')}")

                    if on_cycle_callback:
                        on_cycle_callback(rf_res)

                    # Successfully finished cycle step; reset error counter and update heartbeat
                    consecutive_errors = 0
                    pulse_heartbeat(
                        source="run_autotrader",
                        mode=mode,
                        loop_count=iteration,
                        stage="sleeping",
                        status="HEALTHY",
                        details={"total_exits": total_exits, "last_exits": len(exits)},
                        consecutive_errors=0,
                    )

                    # Close thread-local DB connections between cycles to prevent SQLite handle leaks
                    try:
                        connections.close_all()
                    except Exception:
                        pass

                    time.sleep(interval)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    consecutive_errors += 1
                    record_watchdog_error(error=str(e), loop_count=iteration)
                    logger.error(
                        f"[RapidFire] Error in iteration {iteration} (consecutive: {consecutive_errors}): {e}",
                        exc_info=True,
                    )
                    # Auto-recovery: force full connection reset
                    try:
                        connections.close_all()
                    except Exception:
                        pass
                    time.sleep(min(interval, 5.0))

        except KeyboardInterrupt:
            logger.info("[RapidFire] Continuous execution engine stopped by user.")
        finally:
            record_watchdog_stop(reason="loop_terminated")
            try:
                from trading.services.watchdog import stop_watchdog
                stop_watchdog(timeout=2.0)
            except Exception:
                pass
            streamer.stop()
            try:
                connections.close_all()
            except Exception:
                pass

        return {
            "status": "stopped",
            "iterations": max_iterations if (max_iterations and iteration > max_iterations) else iteration,
            "total_exits": total_exits,
        }


# Canonical alias for backward compatibility and clean importing
AutoTrader = AutoTraderService


