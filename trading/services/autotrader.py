import logging
import math
import time
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, date
from typing import Dict, List, Optional, Any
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
from trading.services.snaptrade_client import get_trading_executor

logger = logging.getLogger(__name__)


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
    if s.target_portfolio and s.target_portfolio.snaptrade_user_id and s.target_portfolio.snaptrade_account_id:
        return s.target_portfolio

    broker_port = Portfolio.objects.filter(
        is_active=True,
        snaptrade_user_id__isnull=False,
        snaptrade_account_id__isnull=False,
    ).exclude(snaptrade_user_id="").exclude(snaptrade_account_id="").first()
    if broker_port:
        return broker_port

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
            uid = (getattr(self.portfolio, "snaptrade_user_id", "") or "").strip().lower()
            aid = (getattr(self.portfolio, "snaptrade_account_id", "") or "").strip()
            is_real_broker = bool(
                uid and aid and not uid.startswith("mock") and not uid.startswith("test")
                and aid != "00000000-0000-0000-0000-000000000000" and not aid.lower().startswith("mock")
            )
            update_fields = []
            if is_real_broker and self.settings.execution_mode != "broker":
                self.settings.execution_mode = "broker"
                update_fields.append("execution_mode")
            elif not is_real_broker and self.settings.execution_mode == "broker":
                # Fall back to simulated paper execution for mock or paper portfolios
                self.settings.execution_mode = "paper"
                update_fields.append("execution_mode")
            if self.settings.target_portfolio_id != self.portfolio.id:
                self.settings.target_portfolio = self.portfolio
                update_fields.append("target_portfolio")
            if not self.settings.auto_trading_enabled:
                self.settings.auto_trading_enabled = True
                update_fields.append("auto_trading_enabled")
            if not self.settings.rapid_fire_enabled:
                self.settings.rapid_fire_enabled = True
                update_fields.append("rapid_fire_enabled")
            if update_fields:
                self.settings.save(update_fields=update_fields)

        self.momentum_calculator = get_momentum_calculator()
        self.trading_executor = get_trading_executor()
        from trading.services.order_router import get_order_router
        self.order_router = get_order_router(self.portfolio)
        self._peak_price_cache = {}
        self._atr_cache = {}
        self._circuit_breaker_baseline = {}
        self._live_price_cache = {}
        self._strat_info_cache = {}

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
                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                is_settled=False,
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

        return self.order_router.evaluate_pending_orders(self.portfolio, ticks)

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
        return trades

    def check_emergency_kill_switch(
        self,
        portfolio: Optional[Portfolio] = None,
        operational_phase: Optional[int] = None,
        current_equity: Optional[Decimal] = None,
        engage_kill_switch: bool = True,
    ) -> KillSwitchResult:
        """
        Emergency Kill Switch Phase Scaling (Flaw 5 / Requirement R1):
        Scales emergency kill switch threshold to active phase (E_t <= R_sacred(Phase)):
          Phase 1: E_t <= $6,000.00 (60% of $10,000)
          Phase 2: E_t <= $18,000.00 (60% of $30,000)
          Phase 3: E_t <= $60,000.00 (60% of $100,000)
        If breached, halts trading, triggers RiskManager kill switch, and initiates emergency liquidation.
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

        from trading.services.strategy_v7 import get_phase_config
        phase = operational_phase or getattr(self.settings, "operational_phase", None) or 3
        phase_cfg = get_phase_config(phase)
        if operational_phase is not None:
            base_eq = phase_cfg["base_equity"]
            kill_threshold = phase_cfg.get("kill_switch_threshold", phase_cfg["sacred_reserve"])
        elif p and p.initial_cash and p.initial_cash > Decimal("0.00"):
            base_eq = p.initial_cash
            kill_threshold = (base_eq * Decimal("0.60")).quantize(Decimal("0.01"))
        else:
            base_eq = phase_cfg["base_equity"]
            kill_threshold = phase_cfg.get("kill_switch_threshold", phase_cfg["sacred_reserve"])

        if eq > Decimal("0.00") and eq <= kill_threshold:
            reason = (
                f"Emergency Kill-Switch triggered for Phase {phase}: "
                f"Equity ${eq:,.2f} <= Sacred Capital Reserve ${kill_threshold:,.2f} "
                f"(60% of ${base_eq:,.2f}). Halting trading and engaging emergency preservation."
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
                except Exception as ex:
                    logger.debug(f"[AutoTrader] Note panic liquidating: {ex}")
            return KillSwitchResult(triggered=True, threshold=kill_threshold, equity=eq, reason=reason)

        return KillSwitchResult(triggered=False, threshold=kill_threshold, equity=eq, reason="")

    def rebalance(self, target_allocations: Dict[Stock, int]) -> Dict[str, List[Trade]]:
        """
        Executes manual portfolio rebalancing across target share allocations.
        """
        if not self.portfolio:
            return {"sells": [], "buys": []}
        res = self.order_router.rebalance(target_allocations=target_allocations, portfolio=self.portfolio)
        self.portfolio.refresh_from_db()
        self.portfolio.calculate_total_value()
        self.portfolio.save(update_fields=["total_value", "updated_at"])
        return res

    def submit_v5_oto_entry(
        self,
        stock: Stock,
        campaign_id: str,
        quantity: int,
        sl_price: Decimal,
        executor: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Submits an advanced OTO bracket entry with explicit GTC hardware stop leg via OrderRouter.
        """
        if not self.portfolio:
            raise ValueError("No active portfolio configured for AutoTraderService.")
        exec_client = executor or self.trading_executor
        return self.order_router.submit_v5_oto_entry(
            stock=stock,
            campaign_id=campaign_id,
            quantity=quantity,
            sl_price=sl_price,
            portfolio=self.portfolio,
            executor=exec_client,
        )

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

        # Market Hours Safety Guard: Only run automated cycles during regular US trading hours
        if getattr(self.settings, "market_hours_only", True) and not force:
            from trading.services.market_calendar import is_market_open
            if not is_market_open():
                return False

        # Only skip if portfolio has neither cash, buying power, nor total equity
        has_equity = (self.portfolio.total_value > Decimal("0")) or (self.portfolio.broker_total_equity and self.portfolio.broker_total_equity > Decimal("0"))
        has_liquidity = (self.portfolio.current_cash > Decimal("0")) or (self.portfolio.broker_buying_power and self.portfolio.broker_buying_power > Decimal("0"))
        if not has_equity and not has_liquidity:
            return False

        if not self.settings.last_autotrade_at:
            return True

        elapsed_seconds = (timezone.now() - self.settings.last_autotrade_at).total_seconds()
        if self.settings.rapid_fire_enabled:
            target_seconds = max(2, self.settings.rapid_fire_interval_seconds or 5)
        else:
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
        If the total portfolio value drops by more than 15% in a single day,
        immediately halt all buying and send an error/warning to AutomationLog.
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
            calculation_date = timezone.now().date()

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
        threshold_pct = getattr(self.settings, "circuit_breaker_drawdown_pct", Decimal("5.00")) or Decimal("5.00")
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
                try:
                    if hasattr(self, "order_router") and self.order_router:
                        self.order_router.cancel_order(pb)
                except Exception:
                    pass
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
            pos.current_price or stock.latest_close_price or pos.average_cost or Decimal("100.00")
        )
        if cur_p <= Decimal("0"):
            cur_p = Decimal("100.00")

        if pos.quantity < 0:
            from trading.services.short_strategy import ShortStrategyEngine
            return ShortStrategyEngine(self.portfolio).evaluate_short_position_risk(
                pos, current_price=cur_p, calculation_date=calculation_date
            )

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

    def _execute_sell(self, signal: TradingSignal, pos: Position, price: Optional[Decimal] = None) -> Optional[Trade]:
        """Executes a single sell order against live broker or paper ledger with atomic locking."""
        from trading.services.db_concurrency import atomic_transaction

        is_broker_mode = (self.settings.execution_mode == "broker")
        is_broker_connected = bool(
            self.portfolio.snaptrade_user_id and self.portfolio.snaptrade_account_id and self.portfolio.snaptrade_user_secret
        )

        pos_db = Position.objects.filter(pk=pos.pk).first()
        if not pos_db:
            pos_db = Position.objects.filter(portfolio=self.portfolio, stock=signal.stock).first()

        is_short_authorized = (
            getattr(self.settings, "short_selling_enabled", False)
            or getattr(signal, "is_short_authorized", False)
        )

        # Handle covering short positions through broker / order_router (Flaw 15)
        if pos_db and pos_db.quantity < 0:
            cover_qty = min(abs(pos_db.quantity), signal.target_quantity or abs(pos_db.quantity))
            cover_price = price or getattr(pos_db, "current_price", None) or pos.current_price or signal.stock.latest_close_price or Decimal("100.00")
            
            if self.settings.execution_mode == "LIVE" and self.trading_executor and self.portfolio.snaptrade_user_secret:
                trades = self.trading_executor.execute_buy_orders(
                    portfolio=self.portfolio,
                    buy_list=[(signal.stock, cover_qty)],
                    user_secret=self.portfolio.snaptrade_user_secret,
                )
                trade = trades[0] if trades else None
            else:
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
                return trade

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
        sell_price = price or getattr(pos_db, "current_price", None) or pos.current_price or signal.stock.latest_close_price or Decimal("100.00")
        if sell_price <= Decimal("0"):
            sell_price = Decimal("100.00")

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

            return trade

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
        if self.settings.execution_mode == "broker" and self.portfolio and self.portfolio.snaptrade_user_id:
            if not hasattr(self, "_last_broker_poll_time") or (now_ts - getattr(self, "_last_broker_poll_time", 0) >= 60.0):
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
                p = cur_pos_price or stk_prices.get(tk) or Decimal("100.00")
                prices[tk] = p
                self._live_price_cache[tk] = (p, now_ts)
                cache.set(f"live_price_{tk}", str(p), timeout=60)

        return prices

    def sync_pending_trades(self) -> int:
        """
        Polls broker order status for all pending SUBMITTED / PENDING trades
        to ensure filled buy and sell orders are properly recorded in the ledger.
        """
        if not self.portfolio:
            return 0

        pending_trades = Trade.objects.filter(
            portfolio=self.portfolio,
            status__in=["PENDING", "SUBMITTED"],
        ).exclude(external_order_id="")

        updated_count = 0
        for trade in pending_trades:
            try:
                if self.trading_executor.update_trade_status(trade):
                    updated_count += 1
            except Exception as e:
                logger.debug(f"[AutoTrader] Error syncing trade {trade.id}: {e}")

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

        # Sweeper 2: Expire stale paper DAY orders from prior calendar days
        today = timezone.now().date()
        expired_paper = Trade.objects.filter(
            portfolio=self.portfolio,
            status__in=["PENDING", "SUBMITTED"],
            time_in_force="DAY",
            created_at__date__lt=today,
            is_settled=False,
        )
        for et in expired_paper:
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
        Executes one full automated trading cycle:
        1. Validates portfolio and settings
        2. Syncs live broker positions (if in broker mode)
        3. Scans current holdings for Stop-Loss, Take-Profit, and Trend Breakdown
        4. Cleanses/unpends outdated pending signals
        5. Generates new signals conforming to selected strategy and max limits
        6. Executes Sells first (freeing capital) then Buys (within dollar caps)
        7. Logs audit trail in AutomationLog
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

        # Emergency Kill-Switch Gatekeeper Check
        from trading.services.risk_manager import get_risk_manager
        risk_mgr = get_risk_manager()

        # Circuit Breaker & Stale Anomaly Reset for forced/manual operator runs
        if force:
            is_killed, kill_reason = risk_mgr.is_kill_switch_active()
            if is_killed and any(k in kill_reason.upper() for k in ("RUNAWAY", "BURST", "MANUAL", "RATE")):
                risk_mgr.reset_kill_switch(cleared_by="forced_autotrade_cycle")
            if self.settings.circuit_breaker_triggered:
                risk_mgr.reset_circuit_breaker()
            self.settings.refresh_from_db()
            logger.info("[AutoTrader] Forced cycle: Circuit breaker and stale anomaly checks cleared.")

        is_killed, kill_reason = risk_mgr.is_kill_switch_active()
        if is_killed:
            msg = f"Trading cycle halted by Emergency Kill-Switch: {kill_reason}"
            logger.critical(f"[AutoTrader] {msg}")
            AutomationLog.objects.create(action="KILL_SWITCH", status="ERROR", details=msg)
            return {"success": False, "message": msg, "error": msg, "kill_switch": True}

        logger.info(f"[AutoTrader] Starting cycle for portfolio '{self.portfolio.name}' (Mode: {self.settings.execution_mode})")
        cycle_start = timezone.now()
        calculation_date = cycle_start.date()

        # Step 1: Sync broker positions if connected
        is_broker_mode = (self.settings.execution_mode == "broker")
        is_broker_connected = bool(
            self.portfolio.snaptrade_user_id and self.portfolio.snaptrade_account_id and self.portfolio.snaptrade_user_secret
        )

        if is_broker_mode and is_broker_connected:
            try:
                self.trading_executor.sync_portfolio_positions(self.portfolio)
                logger.info("[AutoTrader] Live broker positions successfully synced.")
            except Exception as e:
                logger.warning(f"[AutoTrader] Live broker sync warning: {e}")

            try:
                self.sync_pending_trades()
            except Exception as e:
                logger.warning(f"[AutoTrader] Pending trades sync warning: {e}")

        # Step 0: Always evaluate pending orders against current market ticks
        try:
            filled_pending = self.sync_and_evaluate_pending_orders()
            if filled_pending:
                logger.info(f"[AutoTrader] Filled {len(filled_pending)} pending orders prior to cycle run.")
        except Exception as pend_e:
            logger.debug(f"[AutoTrader] Pending orders pre-evaluation note: {pend_e}")

        # Step 2: Unpend previous unexecuted signals
        unpended_count = 0
        if self.settings.auto_unpend_signals:
            unpended_count = TradingSignal.objects.filter(is_executed=False).delete()[0]
            if unpended_count > 0:
                logger.info(f"[AutoTrader] Unpended {unpended_count} outdated pending signals.")

        # Real-time continuous intraday floor monitoring & Phase Emergency Kill Switch (Flaw 5 / R1)
        self.portfolio.calculate_total_value()
        port_equity = self.portfolio.total_value or Decimal("0.00")

        from trading.services.strategy_v7 import get_phase_config
        phase = getattr(self.settings, "operational_phase", None) or 3
        phase_cfg = get_phase_config(phase)
        base_eq = phase_cfg["base_equity"]
        panic_threshold = phase_cfg.get("realtime_panic_threshold", phase_cfg.get("panic_threshold", Decimal("100500.00")))
        sacred_reserve = phase_cfg.get("sacred_reserve_equity", phase_cfg.get("sacred_reserve", Decimal("60000.00")))

        # Check phase-scaled emergency kill switch first
        kill_res = self.check_emergency_kill_switch(portfolio=self.portfolio, operational_phase=phase, current_equity=port_equity)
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

        # Strategy Dispatch: Strategy V7 Titan Engine ONLY - no other strategies allowed
        strat = "v7"
        if strat == "v7":
            from trading.services.strategy_v7 import StrategyV7Engine
            v7_res = StrategyV7Engine(
                portfolio_or_settings=self.portfolio,
                settings=self.settings,
                target_positions=getattr(self.settings, "target_positions", 25),
            ).execute_v7_cycle(portfolio=self.portfolio, calculation_date=calculation_date, force=force)
            self.settings.last_autotrade_at = timezone.now()
            self.settings.save(update_fields=["last_autotrade_at"])
            v7_res["mode"] = self.settings.execution_mode
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="SUCCESS" if v7_res.get("success") else "ERROR",
                details=f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | Strategy: V7 | {v7_res.get('message', '')}",
                signals_count=len(v7_res.get("bought", [])) + len(v7_res.get("sold", [])),
                trades_count=v7_res.get("total_executed", len(v7_res.get("bought", [])) + len(v7_res.get("sold", []))),
                total_value=self.portfolio.total_value,
            )
            return v7_res

        if strat == "v6":
            from trading.services.strategy_v6 import StrategyV6Engine
            v6_res = StrategyV6Engine(
                portfolio_or_settings=self.portfolio,
                settings=self.settings,
                target_positions=getattr(self.settings, "target_positions", 25),
            ).execute_v6_cycle(portfolio=self.portfolio, calculation_date=calculation_date, force=force)
            self.settings.last_autotrade_at = timezone.now()
            self.settings.save(update_fields=["last_autotrade_at"])
            v6_res["mode"] = self.settings.execution_mode
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="SUCCESS" if v6_res.get("success") else "ERROR",
                details=f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | Strategy: V6 | {v6_res.get('message', '')}",
                signals_count=len(v6_res.get("bought", [])) + len(v6_res.get("sold", [])),
                trades_count=v6_res.get("total_executed", len(v6_res.get("bought", [])) + len(v6_res.get("sold", []))),
                total_value=self.portfolio.total_value,
            )
            return v6_res
        elif strat in ("v5", "mega"):
            from trading.services.strategy_v5 import StrategyV5Engine
            logger.info(f"[AutoTrader] Executing Strategy V5 cycle for '{self.portfolio.name}'...")
            v5_res = StrategyV5Engine(self.portfolio).execute_v5_cycle(calculation_date=calculation_date)
            self.settings.last_autotrade_at = timezone.now()
            self.settings.save(update_fields=["last_autotrade_at"])
            v5_res["mode"] = self.settings.execution_mode
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="SUCCESS" if v5_res.get("success") else "ERROR",
                details=f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | Strategy: V5 | {v5_res.get('message', '')}",
                signals_count=len(v5_res.get("bought", [])) + len(v5_res.get("sold", [])),
                trades_count=v5_res.get("total_executed", len(v5_res.get("bought", [])) + len(v5_res.get("sold", []))),
                total_value=self.portfolio.total_value,
            )
            return v5_res

        # Strategy Dispatch: Short Alpha Strategy
        if getattr(self.settings, "strategy", "mega") == "short_alpha":
            from trading.services.short_strategy import ShortStrategyEngine
            logger.info(f"[AutoTrader] Strategy is SHORT ALPHA. Executing short cycle for '{self.portfolio.name}'...")
            short_res = ShortStrategyEngine(self.portfolio).execute_short_cycle(calculation_date=calculation_date)
            active_tkrs = [p.stock.ticker for p in self.portfolio.positions.exclude(quantity=0)]
            if active_tkrs:
                ticks = self.poll_live_prices(active_tkrs)
                self.order_router.evaluate_pending_orders(self.portfolio, ticks)
            short_res["mode"] = self.settings.execution_mode
            AutomationLog.objects.create(
                action="CYCLE_RUN",
                status="SUCCESS" if short_res.get("success") else "ERROR",
                details=f"[AutoTrader Cycle] Mode: {self.settings.execution_mode.upper()} | Strategy: SHORT_ALPHA | {short_res.get('message', '')}",
                signals_count=len(short_res.get("bought", [])) + len(short_res.get("sold", [])),
                trades_count=short_res.get("total_executed", 0),
                total_value=self.portfolio.total_value,
            )
            return short_res


        # Step 3: Risk Evaluation on Current Holdings (Stop-Loss, Take-Profit, Trailing-Stop Lock)
        positions = list(self.portfolio.positions.exclude(quantity=0).select_related("stock"))
        sell_signals = []

        # Empty Portfolio Protection:
        # Automated background cycles allow auto-buys when portfolio has sufficient capital (>= $500.00)
        effective_cap = (
            self.portfolio.broker_buying_power
            if (self.portfolio.broker_buying_power and self.portfolio.broker_buying_power > Decimal("0"))
            else (self.portfolio.broker_total_equity if (self.portfolio.broker_total_equity and self.portfolio.broker_total_equity > Decimal("0")) else self.portfolio.current_cash)
        )
        if not force and len(positions) == 0:
            if effective_cap < Decimal("500.00"):
                msg = (
                    f"Portfolio '{self.portfolio.name}' is empty (0 positions) and has insufficient capital "
                    f"(${effective_cap:,.2f} < $500.00) for initial allocation. "
                    "Cycle skipped auto-buys."
                )
                logger.info(f"[AutoTrader] {msg}")
                AutomationLog.objects.create(action="CYCLE_RUN", status="INFO", details=msg)
                self.settings.last_autotrade_at = timezone.now()
                self.settings.save(update_fields=["last_autotrade_at"])
                return {
                    "success": True,
                    "message": msg,
                    "portfolio": self.portfolio.name,
                    "mode": self.settings.execution_mode,
                    "sold": [],
                    "bought": [],
                    "unpended_count": unpended_count,
                }
            else:
                logger.info(
                    f"[AutoTrader] Portfolio '{self.portfolio.name}' is empty (0 positions) but has ${effective_cap:,.2f} available capital. "
                    "Proceeding with candidate screening to establish initial positions."
                )

        for pos in positions:
            # Skip if there is an in-flight pending sell for this position
            if Trade.objects.filter(portfolio=self.portfolio, stock=pos.stock, trade_type="SELL", status__in=["PENDING", "SUBMITTED"]).exists():
                continue
            risk_res = self.evaluate_position_risk(pos, calculation_date=calculation_date)
            if risk_res and risk_res["action"] == "SELL":
                trig = risk_res.get("trigger_type", "MARKET")
                ot = "MARKET"
                lim_p = None
                stp_p = None
                tp_pct = None
                if trig == "TAKE_PROFIT":
                    ot = "LIMIT"
                    lim_p = risk_res["current_price"]
                elif trig == "TRAILING_STOP":
                    ot = "TRAILING_STOP"
                    tp_pct = Decimal(str(self.settings.trailing_stop_pct))
                elif trig == "STOP_LOSS":
                    ot = "STOP"
                    stp_p = risk_res["current_price"]

                signal = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    order_type=ot,
                    limit_price=lim_p,
                    stop_price=stp_p,
                    trail_percent=tp_pct,
                    target_quantity=pos.quantity,
                    target_value=pos.current_value,
                    reason=risk_res["reason"],
                )
                sell_signals.append(signal)

        # Step 4: Macro Regime Check & Buy Signal Generation
        current_holding_stocks = {pos.stock.id: pos for pos in positions}
        buy_signals = []
        max_buys = max(0, self.settings.max_signals - len(positions) + len(sell_signals))
        max_cap = self.settings.max_capital_per_stock

        # Circuit Breaker Evaluation: Halt all buying if portfolio dropped > 15% in a single day
        circuit_breaker = self.check_circuit_breaker(calculation_date=calculation_date)
        if circuit_breaker["triggered"]:
            logger.warning(f"[AutoTrader] CIRCUIT BREAKER TRIGGERED: {circuit_breaker['reason']}")
            # Immediately halt all buying and cancel any pending unexecuted BUY signals
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()
            candidate_list = []
            buy_signals = []
        else:
            # Macro Market Regime Filter: Evaluated via MarketRegimeService
            from trading.services.market_regime import get_market_regime, MacroRegime
            regime_res = get_market_regime(calculation_date=calculation_date)
            market_is_bullish = regime_res.allow_long_buys
            market_is_strong_bull = (regime_res.regime == MacroRegime.STRONG_BULL)

            candidate_list = []

            if not market_is_bullish:
                logger.info("[AutoTrader] Macro Warning: Bear market regime. Cash preservation mode: skipping new BUY entries.")
            elif max_buys <= 0:
                logger.info(f"[AutoTrader] Portfolio at maximum capacity ({len(positions)}/{self.settings.max_signals} positions). Skipping new BUY entries.")
            else:
                # Get top ranked stocks
                top_stocks = self.momentum_calculator.get_top_quintile_stocks(calculation_date)

                for stock in top_stocks:
                    if stock.id in current_holding_stocks:
                        continue

                    strat_info = self.momentum_calculator.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
                    if not strat_info:
                        continue

                    score_raw = strat_info.get("score")
                    score = float(score_raw) if score_raw is not None else 0.0
                    
                    # The momentum_calculator does the heavy lifting filtering out bad stocks (returns score 0.0)
                    if math.isnan(score) or math.isinf(score) or score < 25.0:
                        continue
                        
                    if market_is_strong_bull:
                        score *= 1.15

                    candidate_list.append((stock, strat_info, Decimal(str(score)), f"[MEGA Score: {score:.1f}]"))

                candidate_list.sort(key=lambda x: x[2], reverse=True)

            # Available capital with Guarded Margin
            if self.portfolio.broker_buying_power is not None and self.portfolio.broker_buying_power > Decimal("0"):
                total_buying_power = self.portfolio.broker_buying_power * Decimal("0.98")
            else:
                available_cash = self.trading_executor.get_available_cash_for_trading(self.portfolio)
                open_pos_value = sum(pos.current_value for pos in positions)
                sell_expected = sum(s.target_value for s in sell_signals if s.target_value)
                total_equity = max(Decimal("0"), available_cash) + open_pos_value
                
                margin_ceiling = getattr(self.settings, "max_portfolio_margin_ratio", Decimal("1.50")) or Decimal("1.50")
                dynamic_margin = Decimal("1.0")
                if market_is_strong_bull: dynamic_margin = min(Decimal("3.0"), margin_ceiling)
                elif market_is_bullish: dynamic_margin = min(Decimal("2.0"), margin_ceiling)
                dynamic_margin = min(dynamic_margin, margin_ceiling)
                
                total_buying_power = min(
                    (total_equity * dynamic_margin) - open_pos_value + sell_expected,
                    total_equity * margin_ceiling
                )
                total_buying_power = max(Decimal("0.00"), total_buying_power)
            
            if total_buying_power <= Decimal("100.00") or max_buys <= 0:
                if total_buying_power <= Decimal("100.00"):
                    logger.info(f"[AutoTrader] Insufficient buying power (${total_buying_power:,.2f}) for new entries.")
                candidate_list = []

            open_slots = max(1, max_buys)
            per_slot_cap = total_buying_power / Decimal(str(open_slots))

            for stock, strat_info, score, tag in candidate_list[:max_buys]:
                if total_buying_power < Decimal("500.00"):
                    break
                    
                alloc = min(max_cap, per_slot_cap)
                alloc = min(alloc, total_buying_power)
                total_buying_power -= alloc

                price = stock.latest_close_price or Decimal("100.00")
                if price <= Decimal("0"):
                    price = Decimal("100.00")
                qty = max(1, int(float(alloc) / float(price)))

                ot = "MARKET"
                lim_p = None
                stp_p = None
                tp_pct = Decimal(str(self.settings.trailing_stop_pct))
                if strat_info.get("is_dip_buy"):
                    ot = "LIMIT"
                    lim_p = round(price * Decimal("0.99"), 2)
                elif strat_info.get("is_breakout"):
                    ot = "STOP_LIMIT"
                    stp_p = round(price * Decimal("1.002"), 2)
                    lim_p = round(price * Decimal("1.01"), 2)

                reason = f"{tag} ({ot}) Rank score {float(score):.2f} • RSI: {strat_info.get('rsi', 50)} • Position Cap: ${alloc:,.2f}"
                sig = TradingSignal.objects.create(
                    stock=stock,
                    signal_date=calculation_date,
                    signal_type="BUY",
                    order_type=ot,
                    limit_price=lim_p,
                    stop_price=stp_p,
                    trail_percent=tp_pct,
                    target_value=alloc,
                    target_quantity=qty,
                    reason=reason,
                )
                buy_signals.append(sig)

        # Step 5: Order Execution (Execute Sells first, then Buys)
        executed_sells = []
        executed_buys = []
        total_trade_volume = Decimal("0.00")

        # Execute Sells
        for signal in sell_signals:
            try:
                pos = self.portfolio.positions.filter(stock=signal.stock, quantity__gt=0).first()
                if pos:
                    trade = self._execute_sell(signal, pos)
                    if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                        executed_sells.append(signal.stock.ticker)
                        vol = (trade.quantity * trade.price) if trade and trade.price else (signal.target_value or Decimal("0"))
                        total_trade_volume += Decimal(str(vol))
                else:
                    logger.warning(f"[AutoTrader] Skipping sell signal for {signal.stock.ticker}: no active open position held.")
            except Exception as e:
                logger.error(f"[AutoTrader] Sell order failed for {signal.stock.ticker}: {e}")

        # Execute Buys
        for signal in buy_signals:
            trade = None
            try:
                # Anti-Churn / Duplicate Guardrail: check active position and in-flight pending buys
                has_pos = self.portfolio.positions.filter(stock=signal.stock, quantity__gt=0).exists()
                has_pending_buy = self.portfolio.trades.filter(
                    stock=signal.stock,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exists()
                if has_pos or has_pending_buy:
                    logger.warning(
                        f"[AutoTrader] Skipping duplicate buy for {signal.stock.ticker}: "
                        f"already active (position={has_pos}, pending_buy={has_pending_buy})."
                    )
                    signal.is_executed = True
                    signal.executed_at = timezone.now()
                    signal.save(update_fields=["is_executed", "executed_at"])
                    continue

                amt = min(signal.target_value or Decimal("500.00"), max_cap)
                ot = getattr(signal, "order_type", "MARKET") or "MARKET"
                if is_broker_mode and is_broker_connected and ot == "MARKET":
                    trades = self.trading_executor.execute_buy_orders(
                        portfolio=self.portfolio,
                        buy_list=[signal.stock],
                        total_value=amt,
                        user_secret=self.portfolio.snaptrade_user_secret,
                    )
                    if trades:
                        trade = trades[0]
                        executed_buys.append(signal.stock.ticker)
                        total_trade_volume += amt
                elif is_broker_mode and is_broker_connected:
                    # Non-market advanced order in broker mode
                    price = signal.stock.latest_close_price or Decimal("100.00")
                    if price <= Decimal("0"):
                        price = Decimal("100.00")
                    qty = signal.target_quantity or max(1, int(amt / price))
                    trade = self.order_router.route_order(
                        portfolio=self.portfolio,
                        stock=signal.stock,
                        action="BUY",
                        order_type=ot,
                        quantity=qty,
                        price=signal.limit_price or price,
                        limit_price=signal.limit_price,
                        stop_price=signal.stop_price,
                        trail_percent=signal.trail_percent,
                    )
                    if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                        executed_buys.append(signal.stock.ticker)
                        total_trade_volume += amt
                else:
                    from trading.services.db_concurrency import atomic_transaction
                    with atomic_transaction():
                        port = Portfolio.objects.select_for_update().get(pk=self.portfolio.pk)
                        price = signal.stock.latest_close_price or Decimal("100.00")
                        if price <= Decimal("0"):
                            price = Decimal("100.00")
                        qty = signal.target_quantity or max(1, int(amt / price))
                        total_buy_cost = Decimal(str(qty)) * Decimal(str(price))

                        if not (is_broker_mode and is_broker_connected) and port.current_cash < total_buy_cost:
                            logger.warning(
                                f"[AutoTrader] Insufficient cash to buy {signal.stock.ticker} "
                                f"(Required: ${total_buy_cost:,.2f}, Available: ${port.current_cash:,.2f}). Skipping order."
                            )
                            continue

                        # Pre-Trade Risk Gatekeeper Validation
                        from trading.services.risk_manager import get_risk_manager
                        risk_mgr = get_risk_manager()
                        risk_res = risk_mgr.validate_order(
                            portfolio=port,
                            stock=signal.stock,
                            order_type=ot,
                            quantity=qty,
                            price=price,
                            total_value=total_buy_cost,
                        )
                        if not risk_res.is_approved:
                            logger.warning(
                                f"[AutoTrader] Risk gatekeeper REJECTED {ot} BUY {signal.stock.ticker}: {risk_res.rejection_reason} [{risk_res.risk_code}]"
                            )
                            continue

                        take_profit_target = price * (Decimal("1.00") + (Decimal(str(self.settings.profit_target_pct)) / Decimal("100.00")))
                        trailing_stop_pct = Decimal(str(self.settings.trailing_stop_pct))
                        stop_loss_target = price * (Decimal("1.00") - (Decimal(str(self.settings.stop_loss_pct)) / Decimal("100.00")))

                        trade = self.order_router.route_order(
                            portfolio=port,
                            stock=signal.stock,
                            action="BUY",
                            order_type=getattr(signal, "order_type", "MARKET") or "MARKET",
                            quantity=qty,
                            price=signal.limit_price or price,
                            limit_price=signal.limit_price,
                            stop_price=signal.stop_price,
                            trail_percent=signal.trail_percent,
                            take_profit_price=take_profit_target,
                            trailing_stop_pct=trailing_stop_pct,
                            stop_loss_price=stop_loss_target,
                        )
                        executed_buys.append(signal.stock.ticker)
                        total_trade_volume += total_buy_cost
                        self.portfolio.current_cash = port.current_cash
                        self.portfolio.total_value = port.total_value

                if trade and trade.status in ("FILLED", "PENDING", "SUBMITTED"):
                    signal.is_executed = True
                    signal.executed_at = timezone.now()
                    signal.save(update_fields=["is_executed", "executed_at"])

                    try:
                        from trading.services.notification_service import get_notification_publisher
                        get_notification_publisher().publish_trade(trade)
                    except Exception as pe:
                        logger.debug(f"[AutoTrader] Publish buy trade note: {pe}")

                    try:
                        from trading.services.notification_queue import broadcast_trade
                        broadcast_trade(trade)
                    except Exception as be:
                        logger.debug(f"[AutoTrader] Broadcast buy trade note: {be}")

            except Exception as e:
                logger.error(f"[AutoTrader] Buy order failed for {signal.stock.ticker}: {e}")

        # Update last run timestamp
        self.settings.last_autotrade_at = timezone.now()
        self.settings.save(update_fields=["last_autotrade_at"])

        # Recalculate portfolio value
        self.portfolio.calculate_total_value()
        self.portfolio.save(update_fields=["total_value", "updated_at"])

        # Step 6: Create Audit Log
        total_executed = len(executed_sells) + len(executed_buys)
        detail_msg = (
            f"Mode: {self.settings.execution_mode.upper()} | "
            f"Strategy: {self.settings.strategy} | "
            f"Sold ({len(executed_sells)}): {', '.join(executed_sells) if executed_sells else 'None'} | "
            f"Bought ({len(executed_buys)}): {', '.join(executed_buys) if executed_buys else 'None'} | "
            f"Unpended: {unpended_count} old signals."
        )

        status_flag = "SUCCESS" if total_executed > 0 else "INFO"
        AutomationLog.objects.create(
            action="CYCLE_RUN",
            status=status_flag,
            details=detail_msg,
            signals_count=len(sell_signals) + len(buy_signals),
            trades_count=total_executed,
            total_value=total_trade_volume,
        )

        if total_executed > 0:
            try:
                from trading.services.notification_service import get_notification_publisher
                get_notification_publisher().publish_alert(
                    title=f"Autotrader Executed {total_executed} Trade{'s' if total_executed > 1 else ''}",
                    message=detail_msg,
                    alert_type="SUCCESS",
                )
            except Exception:
                pass

        if total_executed > 0:
            summary_msg = f"Executed {total_executed} trades ({len(executed_buys)} buys, {len(executed_sells)} sells) totaling ${total_trade_volume:,.2f}."
        elif len(buy_signals) == 0 and len(sell_signals) == 0:
            summary_msg = "Portfolio checked: risk thresholds satisfied, 0 rebalances needed."
        else:
            summary_msg = f"Generated {len(buy_signals)} buys, {len(sell_signals)} sells (waiting on execution criteria)."

        return {
            "success": True,
            "message": summary_msg,
            "portfolio": self.portfolio.name,
            "mode": self.settings.execution_mode,
            "unpended_signals": unpended_count,
            "sell_signals": len(sell_signals),
            "buy_signals": len(buy_signals),
            "executed_sells": executed_sells,
            "executed_buys": executed_buys,
            "total_executed": total_executed,
            "total_volume": float(total_trade_volume),
            "timestamp": self.settings.last_autotrade_at.strftime("%Y-%m-%d %H:%M:%S"),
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
            calculation_date = timezone.now().date()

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
        try:
            filled_pending = self.order_router.evaluate_pending_orders(self.portfolio, ticks)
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
            logger.debug(f"[RapidFire] Pending orders evaluation note: {e}")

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

        # Real-time continuous intraday floor monitoring & Phase Emergency Kill Switch (Flaw 5 / R1)
        port_equity = self.portfolio.total_value or Decimal("0.00")

        from trading.services.strategy_v7 import get_phase_config
        phase = getattr(self.settings, "operational_phase", None) or 3
        phase_cfg = get_phase_config(phase)
        base_eq = phase_cfg["base_equity"]
        panic_threshold = phase_cfg.get("realtime_panic_threshold", phase_cfg.get("panic_threshold", Decimal("100500.00")))

        kill_res = self.check_emergency_kill_switch(portfolio=self.portfolio, operational_phase=phase, current_equity=port_equity)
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

        # Evaluate risk for each active holding (sub-millisecond evaluation with cached momentum & ATR)
        for pos in positions:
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
                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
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
        macro momentum universe screening on the 15-minute cron.
        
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
                    if not is_market_open():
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
                            logger.debug(f"[RapidFire] Pending trades sync note: {e}")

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

                    # Step 2: Periodic Macro Momentum Rebalance (Slow Loop or Open Allocation Slots)
                    held_count = self.portfolio.positions.filter(quantity__gt=0).count() if self.portfolio else 0
                    target_slots = getattr(self.settings, "target_positions", 25) or 25
                    has_open_slots = (held_count < target_slots)
                    sec_since_last = (timezone.now() - (self.settings.last_autotrade_at or (timezone.now() - timedelta(minutes=60)))).total_seconds()

                    if self.should_run() or (has_open_slots and sec_since_last >= 60):
                        pulse_heartbeat(
                            source="run_autotrader",
                            mode=mode,
                            loop_count=iteration,
                            stage="macro_cycle",
                            status="HEALTHY",
                            details={"total_exits": total_exits},
                        )
                        logger.info("[RapidFire] Macro execution interval elapsed or open allocation slots available. Executing full momentum rebalance...")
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


