import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from decouple import config
from django.conf import settings
from django.utils import timezone
from django.core.cache import cache
from django.db.models import Q

from trading.models import AutomationLog, Stock, SystemSettings, TradingSignal
from portfolio.models import Portfolio, Position, Trade
from trading.services.market_calendar import (
    get_eastern_time,
    is_trading_day,
    session_close_passed,
)

logger = logging.getLogger(__name__)

# Standard Risk Codes
KILL_SWITCH_ACTIVE = "KILL_SWITCH_ACTIVE"
CIRCUIT_BREAKER_TRIGGERED = "CIRCUIT_BREAKER_TRIGGERED"
POSITION_LIMIT_EXCEEDED = "POSITION_LIMIT_EXCEEDED"
PORTFOLIO_CONCENTRATION_EXCEEDED = "PORTFOLIO_CONCENTRATION_EXCEEDED"
MARGIN_CEILING_EXCEEDED = "MARGIN_CEILING_EXCEEDED"
INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
NAKED_SHORT_PROHIBITED = "NAKED_SHORT_PROHIBITED"
SHORT_EXPOSURE_LIMIT_EXCEEDED = "SHORT_EXPOSURE_LIMIT_EXCEEDED"
ANOMALY_RUNAWAY_ORDERS = "ANOMALY_RUNAWAY_ORDERS"
ANOMALY_NEGATIVE_EQUITY = "ANOMALY_NEGATIVE_EQUITY"
INVALID_ORDER_PARAMS = "INVALID_ORDER_PARAMS"


def _v8_limits(strategy_context: Optional[str]) -> Optional[Tuple[Decimal, Decimal]]:
    """(gross ceiling, per-name weight) when the caller is the V8 engine.

    V8 is a leveraged 4-name book: the engine itself caps gross at 3.50x and
    each name at ``gross_ceiling / top_n`` (0.875x equity).  The generic 1.0x
    margin ceiling and 30% concentration rule would reject every audited
    target, so the gate defers to the engine's own caps -- but only when the
    caller says it is V8.  Manual orders pass no context and stay capped.
    """
    if str(strategy_context or "").strip().lower() != "v8":
        return None
    from trading.services.strategy_v8 import V8Config

    cfg = V8Config()
    ceiling = Decimal(str(cfg.gross_ceiling))
    return ceiling, ceiling / Decimal(cfg.top_n)


def _remaining_qty(trade) -> Decimal:
    """Quantity still working on an open order (a partial fill already settled)."""
    qty = Decimal(str(trade.quantity or 0))
    filled = Decimal(str(trade.filled_quantity or 0))
    return max(Decimal("0"), qty - filled)


def _remaining_notional(trade) -> Decimal:
    """Cash still committed by an open BUY order, pro-rated after a partial fill."""
    qty = Decimal(str(trade.quantity or 0))
    if qty <= 0:
        return Decimal("0")
    notional = trade.order_value or (qty * (trade.limit_price or trade.price or Decimal("0")))
    return Decimal(str(notional)) * _remaining_qty(trade) / qty


class RiskViolationError(Exception):
    """Exception raised when an order violates one or more risk guardrails."""

    def __init__(self, message: str, risk_code: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.risk_code = risk_code
        self.details = details or {}


@dataclass
class RiskValidationResult:
    """Detailed result of pre-dispatch risk evaluation."""

    is_approved: bool
    rejection_reason: Optional[str] = None
    risk_code: Optional[str] = None
    adjusted_value: Optional[Decimal] = None
    adjusted_quantity: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.is_approved


class RiskGuardrailService:
    """
    Comprehensive Pre-Trade Risk Management & Circuit Breaker Engine.
    All trading execution paths (broker API dispatch and local paper ledger)
    must pass through this gatekeeper prior to emitting orders.
    """

    KILL_SWITCH_FILENAME = "KILL_SWITCH"

    @classmethod
    def get_kill_switch_file_path(cls) -> Path:
        # Tests must never delete or create the real emergency flag.
        runtime_dir = getattr(
            settings, "RUNTIME_DIR", getattr(settings, "BASE_DIR", Path.cwd())
        )
        return Path(runtime_dir) / cls.KILL_SWITCH_FILENAME

    @classmethod
    def is_kill_switch_active(cls) -> Tuple[bool, str]:
        """
        Evaluates multi-source emergency kill switch:
        1. Environment variable: TRADING_KILL_SWITCH or EMERGENCY_HALT
        2. Persistent file flag: KILL_SWITCH in project root
        3. Database status: SystemSettings.kill_switch_active
        """
        # 1. Environment / .env variable check
        for env_var, raw in (
            ("TRADING_KILL_SWITCH", config("TRADING_KILL_SWITCH", default="")),
            ("EMERGENCY_HALT", config("EMERGENCY_HALT", default="")),
        ):
            val = raw.strip().lower()
            if val in ("1", "true", "yes", "on"):
                return True, f"Kill-Switch active via environment variable [{env_var}={val}]."

        # 2. File-based flag check
        file_path = cls.get_kill_switch_file_path()
        if file_path.exists():
            try:
                content = file_path.read_text(encoding="utf-8").strip()
                reason = content or "Kill-Switch file flag present on filesystem."
            except Exception:
                reason = "Kill-Switch file flag present on filesystem."
            return True, f"Kill-Switch active via filesystem flag: {reason}"

        # 3. Database status check
        try:
            sys_settings = SystemSettings.get_settings()
            if sys_settings.kill_switch_active:
                reason = sys_settings.kill_switch_reason or "Emergency kill switch engaged by system or operator."
                return True, f"Kill-Switch active via database configuration: {reason}"
        except Exception as e:
            # A database read failure must not be interpreted as "kill switch off".
            # Failing closed prevents trading from silently resuming when the
            # authoritative switch state cannot be verified.
            logger.error(
                "[RiskManager] Unable to read DB kill-switch state; failing closed: %s", e
            )
            return True, (
                "Kill-Switch state could not be verified from the database "
                f"({type(e).__name__}); failing closed and blocking orders."
            )

        return False, ""

    @classmethod
    def trigger_kill_switch(
        cls,
        reason: str,
        anomaly_type: str = "MANUAL",
        create_file: bool = True,
    ) -> None:
        """
        Engages the emergency kill switch across DB and filesystem flags,
        instantly halting order emission and writing an audit trail.
        """
        logger.critical(f"[RiskManager] ENGAGING EMERGENCY KILL-SWITCH: {reason} (Type: {anomaly_type})")

        # 1. Update database status
        try:
            sys_settings = SystemSettings.get_settings()
            sys_settings.kill_switch_active = True
            sys_settings.kill_switch_reason = f"[{anomaly_type}] {reason}"
            sys_settings.kill_switch_activated_at = timezone.now()
            sys_settings.save(update_fields=["kill_switch_active", "kill_switch_reason", "kill_switch_activated_at", "updated_at"])
        except Exception as e:
            logger.error(f"[RiskManager] Failed to persist kill-switch to DB: {e}")

        # 2. Create filesystem flag
        if create_file:
            try:
                file_path = cls.get_kill_switch_file_path()
                file_path.write_text(
                    f"KILL_SWITCH_ACTIVE=TRUE\nTIMESTAMP={timezone.now().isoformat()}\nTYPE={anomaly_type}\nREASON={reason}\n",
                    encoding="utf-8",
                )
            except Exception as e:
                logger.error(f"[RiskManager] Failed to create kill-switch file flag: {e}")

        # 3. Record in AutomationLog
        try:
            AutomationLog.objects.create(
                action="KILL_SWITCH",
                status="ERROR",
                details=f"[EMERGENCY KILL-SWITCH ENGAGED] Type: {anomaly_type} | Reason: {reason}",
            )
        except Exception as e:
            logger.error(f"[RiskManager] Failed to write kill-switch to AutomationLog: {e}")

    @classmethod
    def reset_kill_switch(cls, cleared_by: str = "operator") -> None:
        """Resets the kill-switch and resumes normal operating state."""
        logger.info(f"[RiskManager] Resetting emergency kill-switch (cleared by: {cleared_by})")

        # 1. Reset database flag
        try:
            sys_settings = SystemSettings.get_settings()
            sys_settings.kill_switch_active = False
            sys_settings.kill_switch_reason = ""
            sys_settings.kill_switch_activated_at = None
            sys_settings.save(update_fields=["kill_switch_active", "kill_switch_reason", "kill_switch_activated_at", "updated_at"])
        except Exception as e:
            logger.error(f"[RiskManager] Failed to reset kill-switch in DB: {e}")

        # 2. Remove filesystem flag
        try:
            file_path = cls.get_kill_switch_file_path()
            if file_path.exists():
                file_path.unlink()
        except Exception as e:
            logger.error(f"[RiskManager] Failed to delete kill-switch file: {e}")

        # 3. Record in AutomationLog
        try:
            AutomationLog.objects.create(
                action="KILL_SWITCH",
                status="SUCCESS",
                details=f"[KILL-SWITCH RESET] Normal trading authorized by {cleared_by}.",
            )
        except Exception as e:
            logger.error(f"[RiskManager] Failed to write kill-switch reset log: {e}")

    @classmethod
    def check_circuit_breaker(
        cls,
        portfolio: Optional[Portfolio],
        calculation_date: Optional[date] = None,
        log_alert: bool = True,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """
        Hard Circuit Breaker:
        Monitors portfolio value against the single-day baseline.
        If daily drawdown breaches the configurable threshold (default 5.0%),
        immediately triggers the circuit breaker, halts all BUY operations,
        and unpends/cancels unexecuted buy signals.
        """
        if not portfolio:
            return {
                "triggered": False,
                "drop_pct": Decimal("0.00"),
                "threshold_pct": Decimal("5.00"),
                "baseline_value": Decimal("0.00"),
                "current_value": Decimal("0.00"),
                "reason": "No active portfolio provided.",
            }

        sys_settings = SystemSettings.get_settings()
        threshold_pct = sys_settings.circuit_breaker_drawdown_pct or Decimal("10.00")

        if calculation_date is None:
            calculation_date = get_eastern_time().date()

        # Refresh positions valuation if requested
        if force_refresh:
            positions = portfolio.positions.filter(quantity__gt=0).select_related("stock")
            for pos in positions:
                cur_p = pos.current_price or pos.stock.latest_close_price or pos.average_cost
                if cur_p and (pos.current_price != cur_p or pos.current_value == Decimal("0")):
                    pos.update_current_value(cur_p)
                    pos.save(update_fields=["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"])
            portfolio.calculate_total_value()
            portfolio.save(update_fields=["total_value", "updated_at"])

        current_value = portfolio.total_value or Decimal("0.00")
        if getattr(portfolio, "broker_total_equity", None) and portfolio.broker_total_equity > Decimal("0"):
            current_value = portfolio.broker_total_equity
        elif current_value <= Decimal("0.00"):
            current_value = portfolio.calculate_total_value()

        # If portfolio has non-positive valuation (e.g. unpriced sync or uninitialized), do not trigger circuit breaker
        if current_value <= Decimal("0.00"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0.00"),
                "threshold_pct": threshold_pct,
                "baseline_value": Decimal("0.00"),
                "current_value": current_value,
                "reason": f"Portfolio '{portfolio.name}' valuation is uninitialized or non-positive. Circuit breaker inactive.",
            }

        # Ensure the daily baseline table exists even if the autotrader cycle
        # has not run yet (orders can be placed from the UI / API).  This only
        # creates today's row; the previous session's row remains the baseline.
        try:
            from portfolio.models import PerformanceMetric

            if (
                portfolio.snaptrade_account_id
                and is_trading_day(calculation_date)
                and not session_close_passed(calculation_date)
                and not PerformanceMetric.objects.filter(
                    portfolio=portfolio, date=calculation_date
                ).exists()
            ):
                PerformanceMetric.record_daily(portfolio, calculation_date)
        except Exception as metric_err:
            logger.debug("[RiskManager] Daily baseline note: %s", metric_err)

        # If portfolio is 100% in cash (0 open positions), do not trigger circuit breaker on cash-only balance changes
        has_positions = portfolio.positions.filter(quantity__gt=0).exists()
        if not has_positions and current_value > Decimal("0"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0.00"),
                "threshold_pct": threshold_pct,
                "baseline_value": current_value,
                "current_value": current_value,
                "reason": f"Portfolio '{portfolio.name}' is 100% cash with 0 open positions. Circuit breaker not active.",
            }

        # Baseline determination:
        # 1. Previous day's closing metric (date < calculation_date)
        baseline_value = None
        prev_metric = portfolio.performance_metrics.filter(
            date__lt=calculation_date
        ).order_by("-date").first()
        if prev_metric and prev_metric.total_value and prev_metric.total_value > Decimal("0"):
            baseline_value = prev_metric.total_value

        # 2. Today's recorded metric / intraday high
        today_metric = portfolio.performance_metrics.filter(
            date=calculation_date
        ).first()
        if today_metric and today_metric.total_value and today_metric.total_value > Decimal("0"):
            if baseline_value is None or today_metric.total_value > baseline_value:
                baseline_value = today_metric.total_value

        # 3. Fallback to portfolio initial cash ONLY for local paper portfolios (never for live broker accounts)
        if baseline_value is None and not portfolio.snaptrade_account_id and portfolio.initial_cash and portfolio.initial_cash > Decimal("0"):
            baseline_value = portfolio.initial_cash

        # 4. Fallback to current value if no historical baseline exists
        if baseline_value is None or baseline_value <= Decimal("0"):
            baseline_value = current_value

        if baseline_value <= Decimal("0"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0.00"),
                "threshold_pct": threshold_pct,
                "baseline_value": Decimal("0.00"),
                "current_value": current_value,
                "reason": "Baseline value is non-positive.",
            }

        drop_amount = baseline_value - current_value
        drop_pct = (drop_amount / baseline_value) * Decimal("100")
        is_triggered = drop_pct >= threshold_pct
        reason = ""

        if is_triggered:
            reason = (
                f"Emergency Hard Circuit Breaker triggered: Portfolio '{portfolio.name}' value dropped "
                f"by {drop_pct:.2f}% in a single day (from ${baseline_value:,.2f} to ${current_value:,.2f}, "
                f"breaching {threshold_pct:.2f}% limit). All BUY operations halted."
            )
            logger.warning(f"[RiskManager] {reason}")

            # Persist circuit breaker triggered state
            if not sys_settings.circuit_breaker_triggered:
                sys_settings.circuit_breaker_triggered = True
                sys_settings.circuit_breaker_triggered_at = timezone.now()
                sys_settings.save(update_fields=["circuit_breaker_triggered", "circuit_breaker_triggered_at", "updated_at"])

            # Purge pending unexecuted BUY signals
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()

            # Cancel BUY orders already working at the broker/book too.  The
            # AutoTrader copy did this; the shared risk gate did not, so an
            # in-flight buy could still fill after the breaker tripped.
            try:
                from trading.services.order_router import (
                    OPEN_ORDER_STATUSES,
                    get_order_router,
                )

                router = get_order_router(portfolio)
                pending_buys = Trade.objects.filter(
                    portfolio=portfolio,
                    trade_type="BUY",
                    status__in=OPEN_ORDER_STATUSES,
                    is_settled=False,
                )
                for pending_buy in pending_buys:
                    try:
                        router.cancel_order(
                            pending_buy.id,
                            reason="Cancelled by emergency circuit breaker",
                        )
                    except Exception as cancel_err:
                        logger.warning(
                            "[RiskManager] Could not cancel in-flight BUY #%s (%s): %s",
                            pending_buy.id,
                            pending_buy.stock.ticker,
                            cancel_err,
                        )
            except Exception as cancel_err:
                logger.warning(
                    "[RiskManager] In-flight BUY cancellation pass failed: %s",
                    cancel_err,
                )

            if log_alert:
                AutomationLog.objects.create(
                    action="CIRCUIT_BREAKER",
                    status="WARNING",
                    details=reason,
                    signals_count=0,
                    trades_count=0,
                    total_value=current_value,
                )
        else:
            # If circuit breaker was previously triggered but drawdown is now cleared or it's a new day, auto-clear
            if sys_settings.circuit_breaker_triggered:
                cb_time = sys_settings.circuit_breaker_triggered_at
                is_prior_day = bool(cb_time and cb_time.date() < calculation_date)
                is_recovered = bool(drop_pct < (threshold_pct * Decimal("0.80")))
                if is_prior_day or is_recovered:
                    cls.reset_circuit_breaker()
                    sys_settings.refresh_from_db()
                    logger.info(
                        f"[RiskManager] Circuit breaker auto-cleared for '{portfolio.name}' "
                        f"(current drawdown: {drop_pct:.2f}% vs threshold {threshold_pct:.2f}%)."
                    )

        return {
            "triggered": is_triggered,
            "drop_pct": drop_pct,
            "threshold_pct": threshold_pct,
            "baseline_value": baseline_value,
            "current_value": current_value,
            "reason": reason,
        }

    @classmethod
    def reset_circuit_breaker(cls) -> None:
        """Manually resets the circuit breaker flag in system settings."""
        sys_settings = SystemSettings.get_settings()
        sys_settings.circuit_breaker_triggered = False
        sys_settings.circuit_breaker_triggered_at = None
        sys_settings.save(update_fields=["circuit_breaker_triggered", "circuit_breaker_triggered_at", "updated_at"])

        AutomationLog.objects.create(
            action="CIRCUIT_BREAKER",
            status="SUCCESS",
            details="Circuit breaker cleared. Normal trading operations restored.",
        )
        logger.info("[RiskManager] Circuit breaker state reset.")

    @classmethod
    def detect_anomalies(
        cls,
        portfolio: Portfolio,
        order_type: str,
        quantity: int,
        price: Decimal,
    ) -> Tuple[bool, str]:
        """
        Anomaly Detection:
        1. Runaway order burst: > 15 orders emitted in the last 60 seconds
        2. Severe balance inversion: negative cash exceeding 50% of portfolio equity or equity < $0
        """
        sys_settings = SystemSettings.get_settings()
        if not getattr(sys_settings, "auto_kill_switch_on_anomaly", True):
            return False, ""

        now = timezone.now()
        sixty_secs_ago = now - timedelta(seconds=60)

        # Anomaly 1: Runaway Order Rate (counts primary orders, excluding attached bracket safeguards)
        order_rate_ceiling = 150 if getattr(sys_settings, "rapid_fire_enabled", False) else 35
        recent_trade_count = Trade.objects.filter(
            portfolio=portfolio,
            created_at__gte=sixty_secs_ago,
            parent_trade__isnull=True,
        ).count()
        if recent_trade_count >= order_rate_ceiling:
            reason = (
                f"Runaway order rate detected: {recent_trade_count} primary orders generated in last 60 seconds. "
                "Halting trading instantly to prevent infinite loop or rapid liquidation desync."
            )
            cls.trigger_kill_switch(reason, anomaly_type=ANOMALY_RUNAWAY_ORDERS)
            return True, reason

        # Anomaly 2: Equity Collapse / Inverted Negative Cash
        if portfolio.total_value <= Decimal("0.00") and portfolio.current_cash < Decimal("-500.00"):
            reason = (
                f"Negative equity anomaly: Portfolio '{portfolio.name}' total value is ${portfolio.total_value:,.2f} "
                f"with negative cash ${portfolio.current_cash:,.2f}. Halting trading."
            )
            cls.trigger_kill_switch(reason, anomaly_type=ANOMALY_NEGATIVE_EQUITY)
            return True, reason

        return False, ""

    @classmethod
    def validate_order(
        cls,
        portfolio: Portfolio,
        stock: Stock,
        order_type: str,
        quantity: int,
        price: Decimal,
        total_value: Optional[Decimal] = None,
        bypass_circuit_breaker: bool = False,
        strict_cash_check: bool = True,
        action: Optional[str] = None,
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        is_short_authorized: bool = False,
        parent_trade: Optional[Any] = None,
        strategy_context: Optional[str] = None,
        is_liquidation: bool = False,
    ) -> RiskValidationResult:
        """
        Unified Pre-Dispatch Gatekeeper for all trading orders.
        Validates against:
        1. Emergency Kill-Switch
        2. Anomaly Detection
        3. Hard Circuit Breaker (daily drawdown)
        4. Purchasing Power & Available Cash
        5. Position Sizing Limits (Per Symbol Dollar Cap & % Concentration)
        6. Portfolio Margin Ceiling & Maximum Leverage
        7. Short Exposure Limits & Naked Shorting Guardrails
        8. Advanced Order Parameter Validation (Limit, Stop, Trailing Stop)
        """
        # Resolve trade action (BUY / SELL) and execution type (MARKET, LIMIT, STOP, STOP_LIMIT, TRAILING_STOP)
        raw_input = str(order_type).upper().strip()
        if raw_input in ("BUY", "SELL"):
            trade_action = raw_input
            execution_type = str(action).upper().strip() if action else "MARKET"
        else:
            execution_type = raw_input
            trade_action = str(action).upper().strip() if action else "BUY"

        if trade_action not in ("BUY", "SELL"):
            return RiskValidationResult(
                is_approved=False,
                rejection_reason=f"Invalid trade action '{trade_action}'. Must be BUY or SELL.",
                risk_code=INVALID_ORDER_PARAMS,
            )

        valid_order_types = ("MARKET", "LIMIT", "STOP", "STOP_LIMIT", "TRAILING_STOP")
        if execution_type not in valid_order_types:
            return RiskValidationResult(
                is_approved=False,
                rejection_reason=f"Invalid order type '{execution_type}'. Must be one of {valid_order_types}.",
                risk_code=INVALID_ORDER_PARAMS,
            )

        if quantity <= 0:
            return RiskValidationResult(
                is_approved=False,
                rejection_reason=f"Order quantity must be positive (received {quantity}).",
                risk_code=INVALID_ORDER_PARAMS,
            )

        price = Decimal(str(price))
        if price <= Decimal("0.00"):
            return RiskValidationResult(
                is_approved=False,
                rejection_reason="Order price must be greater than 0; refresh the quote and retry.",
                risk_code=INVALID_ORDER_PARAMS,
            )

        # Specific order type parameter checks
        if execution_type in ("LIMIT", "STOP_LIMIT"):
            lim = limit_price if limit_price is not None else price
            if lim is None or lim <= Decimal("0.00"):
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=f"Limit price must be greater than 0 for {execution_type} orders.",
                    risk_code=INVALID_ORDER_PARAMS,
                )

        if execution_type in ("STOP", "STOP_LIMIT"):
            stp = stop_price
            if not stp or stp <= Decimal("0.00"):
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=f"Stop price must be specified and > 0 for {execution_type} orders.",
                    risk_code=INVALID_ORDER_PARAMS,
                )

        if execution_type == "TRAILING_STOP":
            tp = trail_percent
            if tp is not None and (tp <= Decimal("0.00") or tp > Decimal("50.00")):
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=f"Trailing stop percent must be between 0.01% and 50.00% (received {tp}%).",
                    risk_code=INVALID_ORDER_PARAMS,
                )

        effective_price = (limit_price or price) if execution_type in ("LIMIT", "STOP_LIMIT") else price
        order_val = Decimal(str(total_value)) if total_value is not None else (Decimal(str(quantity)) * effective_price)
        sys_settings = SystemSettings.get_settings()
        order_type = trade_action

        # =====================================================================
        # CHECK 1: EMERGENCY KILL-SWITCH
        # =====================================================================
        is_killed, kill_reason = cls.is_kill_switch_active()
        # The emergency liquidation path must be able to close positions while
        # the kill switch is engaged; otherwise the switch protects nothing.
        if is_killed and not is_liquidation:
            logger.warning(f"[RiskGatekeeper] BLOCKED {order_type} {stock.ticker}: {kill_reason}")
            return RiskValidationResult(
                is_approved=False,
                rejection_reason=kill_reason,
                risk_code=KILL_SWITCH_ACTIVE,
            )

        # =====================================================================
        # CHECK 2: ANOMALY DETECTION (RUNAWAY LOOPS / NEGATIVE BALANCES)
        # =====================================================================
        is_anomaly, anomaly_msg = cls.detect_anomalies(portfolio, order_type, quantity, price)
        if is_anomaly:
            return RiskValidationResult(
                is_approved=False,
                rejection_reason=anomaly_msg,
                risk_code=ANOMALY_RUNAWAY_ORDERS,
            )

        # =====================================================================
        # CHECK 3: HARD CIRCUIT BREAKER (DAILY DRAWDOWN)
        # Halts all BUY orders immediately if triggered. (SELLs allowed for liquidation)
        # =====================================================================
        if order_type == "BUY" and not (bypass_circuit_breaker or is_liquidation):
            cb_result = cls.check_circuit_breaker(portfolio, log_alert=True)
            if cb_result["triggered"]:
                reason = cb_result.get("reason") or (
                    f"Circuit Breaker active for portfolio '{portfolio.name}'. "
                    f"Daily loss exceeded {sys_settings.circuit_breaker_drawdown_pct}%. All BUY orders halted."
                )
                logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=reason,
                    risk_code=CIRCUIT_BREAKER_TRIGGERED,
                    metadata=cb_result,
                )

        # =====================================================================
        # CHECK 4: SHORT EXPOSURE & NAKED SHORTING GUARDRAILS (FOR SELL ORDERS)
        # =====================================================================
        if order_type == "SELL":
            pos = portfolio.positions.filter(stock=stock).first()
            owned_qty = pos.quantity if (pos and pos.quantity > 0) else 0

            # Calculate in-flight pending sells to prevent rapid-fire double liquidations.
            # PARTIALLY_FILLED rows still hold the unfilled remainder at the
            # broker, and the position is not reduced until the remainder
            # fills, so they must count at their remaining quantity.
            in_flight_sells = Trade.objects.filter(
                portfolio=portfolio,
                stock=stock,
                trade_type="SELL",
                status__in=[
                    "PENDING",
                    "SUBMITTED",
                    "TRIGGERED",
                    "ACCEPTED",
                    "NEW",
                    "HELD",
                    "PARTIALLY_FILLED",
                ],
            )

            # Exclude sibling OCO bracket orders sharing the same parent trade
            if parent_trade:
                parent_id = parent_trade.id if hasattr(parent_trade, "id") else parent_trade
                in_flight_sells = in_flight_sells.exclude(parent_trade_id=parent_id)

            # Group in-flight sells: independent orders are summed, but OCO sibling orders
            # under the same parent_trade share execution capacity (only max(qty) can execute)
            independent_sells = in_flight_sells.filter(parent_trade__isnull=True)
            parented_sells = in_flight_sells.filter(parent_trade__isnull=False)

            in_flight_qty = sum(_remaining_qty(t) for t in independent_sells)
            parent_ids = set(parented_sells.values_list("parent_trade_id", flat=True))
            for pid in parent_ids:
                max_child_qty = max(
                    _remaining_qty(t) for t in parented_sells if t.parent_trade_id == pid
                )
                in_flight_qty += max_child_qty

            available_to_sell = max(0, owned_qty - in_flight_qty)

            if quantity > available_to_sell:
                excess_qty = quantity - available_to_sell

                # Rule 4A: Naked Short Prohibition
                if not getattr(sys_settings, "short_selling_enabled", False) and not is_short_authorized:
                    reason = (
                        f"Naked Shorting Prohibited: Requested to SELL {quantity} shares of {stock.ticker}, "
                        f"but portfolio '{portfolio.name}' only owns {owned_qty} shares (with {in_flight_qty} in-flight). "
                        f"Unhedged/naked short positions are disabled."
                    )
                    logger.warning(f"[RiskGatekeeper] BLOCKED SELL {stock.ticker}: {reason}")
                    AutomationLog.objects.create(
                        action="RISK_REJECTION",
                        status="WARNING",
                        details=reason,
                    )
                    return RiskValidationResult(
                        is_approved=False,
                        rejection_reason=reason,
                        risk_code=NAKED_SHORT_PROHIBITED,
                        metadata={"owned": owned_qty, "in_flight": in_flight_qty, "requested": quantity},
                    )

                # Rule 4B: Authorized Short Selling Exposure Ceiling
                else:
                    # Check short-specific circuit breaker
                    if getattr(sys_settings, "short_circuit_breaker_active", False):
                        reason = f"Short Strategy Circuit Breaker Active: Short selling is halted due to strategy drawdown breach."
                        logger.warning(f"[RiskGatekeeper] BLOCKED SHORT {stock.ticker}: {reason}")
                        return RiskValidationResult(is_approved=False, rejection_reason=reason, risk_code="SHORT_CIRCUIT_BREAKER_ACTIVE")

                    short_order_value = Decimal(str(excess_qty)) * price
                    total_equity = portfolio.total_value or portfolio.current_cash
                    if total_equity <= Decimal("0.00"):
                        return RiskValidationResult(
                            is_approved=False,
                            rejection_reason=f"Cannot open short position: Portfolio equity is non-positive (${total_equity:,.2f}).",
                            risk_code=SHORT_EXPOSURE_LIMIT_EXCEEDED,
                        )

                    # Check max concurrent open short positions
                    max_shorts = getattr(sys_settings, "max_concurrent_shorts", 3)
                    open_short_count = portfolio.positions.filter(quantity__lt=0).count()
                    if open_short_count >= max_shorts and not (pos and pos.quantity < 0):
                        reason = (
                            f"Max Concurrent Shorts Limit: Portfolio already has {open_short_count} open short "
                            f"positions (maximum allowed: {max_shorts})."
                        )
                        logger.warning(f"[RiskGatekeeper] BLOCKED SHORT {stock.ticker}: {reason}")
                        return RiskValidationResult(
                            is_approved=False,
                            rejection_reason=reason,
                            risk_code="MAX_CONCURRENT_SHORTS_EXCEEDED",
                        )

                    # Check dollar cap per single short position
                    max_short_cap = getattr(sys_settings, "max_short_capital_per_stock", Decimal("15000.00"))
                    existing_single_short = abs(pos.current_value) if (pos and pos.quantity < 0) else Decimal("0.00")
                    if (existing_single_short + short_order_value) > max_short_cap:
                        reason = (
                            f"Short Capital Limit Exceeded: Short position in {stock.ticker} would reach "
                            f"${existing_single_short + short_order_value:,.2f}, exceeding max short cap of ${max_short_cap:,.2f}."
                        )
                        logger.warning(f"[RiskGatekeeper] BLOCKED SHORT {stock.ticker}: {reason}")
                        return RiskValidationResult(
                            is_approved=False,
                            rejection_reason=reason,
                            risk_code=POSITION_LIMIT_EXCEEDED,
                        )

                    max_short_pct = getattr(sys_settings, "max_short_exposure_pct", Decimal("20.00"))
                    max_short_dollars = total_equity * (max_short_pct / Decimal("100.00"))

                    # Aggregate existing short positions across portfolio
                    existing_short_val = sum(
                        abs(p.current_value) for p in portfolio.positions.filter(quantity__lt=0)
                    )
                    projected_short_val = existing_short_val + short_order_value

                    if projected_short_val > max_short_dollars:
                        reason = (
                            f"Short Exposure Limit Exceeded: Projected short exposure ${projected_short_val:,.2f} "
                            f"exceeds maximum allowed {max_short_pct:.1f}% of equity (${max_short_dollars:,.2f})."
                        )
                        logger.warning(f"[RiskGatekeeper] BLOCKED SHORT {stock.ticker}: {reason}")
                        return RiskValidationResult(
                            is_approved=False,
                            rejection_reason=reason,
                            risk_code=SHORT_EXPOSURE_LIMIT_EXCEEDED,
                            metadata={"projected_short": projected_short_val, "max_short": max_short_dollars},
                        )

        # =====================================================================
        # CHECK 4B: DUPLICATE BUY ORDERS & 60-SECOND IN-FLIGHT DEDUPLICATION
        # =====================================================================
        if order_type == "BUY":
            # Exclude sibling OCO bracket orders sharing the same parent trade (e.g. short cover brackets)
            if parent_trade:
                parent_id = parent_trade.id if hasattr(parent_trade, "id") else parent_trade
                in_flight_buys = Trade.objects.filter(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="BUY",
                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                ).exclude(parent_trade_id=parent_id)
                if in_flight_buys.exists():
                    reason = (
                        f"Duplicate Order Prohibited: A pending BUY order already exists for {stock.ticker} "
                        f"(Trade #{in_flight_buys.first().id}). Additional buy blocked to prevent order accumulation."
                    )
                    logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                    return RiskValidationResult(
                        is_approved=False,
                        rejection_reason=reason,
                        risk_code="DUPLICATE_ORDER",
                    )
            else:
                recent_buys = Trade.objects.filter(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="BUY",
                    parent_trade__isnull=True,
                    status__in=[
                        "PENDING",
                        "SUBMITTED",
                        "TRIGGERED",
                        "ACCEPTED",
                        "NEW",
                        "HELD",
                        "PARTIALLY_FILLED",
                    ],
                    is_settled=False,
                )

                if recent_buys.exists():
                    recent_t = recent_buys.first()
                    trade_ref = f"(Trade #{recent_t.id})"
                    reason = (
                        f"Duplicate Order Prohibited: A BUY order for {stock.ticker} {trade_ref} was already "
                        f"submitted within the 60-second window. Additional buy blocked to prevent order accumulation."
                    )
                    logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                    return RiskValidationResult(
                        is_approved=False,
                        rejection_reason=reason,
                        risk_code="DUPLICATE_ORDER",
                    )

        # =====================================================================
        # CHECK 5: PURCHASING POWER & AVAILABLE CASH (FOR BUY ORDERS)
        # =====================================================================
        if order_type == "BUY" and strict_cash_check:
            # Check if execution mode is paper or cash account without margin
            margin_ceiling = getattr(sys_settings, "max_portfolio_margin_ratio", Decimal("1.00"))
            if str(getattr(sys_settings, "strategy", "v10")).lower() == "v10":
                # V10.1 is a 1.0x cash strategy; never let a stale settings row
                # re-enable margin.
                margin_ceiling = min(margin_ceiling, Decimal("1.00"))
            v8_limits = _v8_limits(strategy_context)
            if v8_limits is not None:
                margin_ceiling = max(margin_ceiling, v8_limits[0])
            available_cash = portfolio.current_cash
            committed_cash = sum(
                _remaining_notional(t)
                for t in portfolio.trades.filter(
                    trade_type="BUY",
                    status__in=[
                        "PENDING",
                        "SUBMITTED",
                        "TRIGGERED",
                        "PARTIALLY_FILLED",
                    ],
                )
            )
            effective_cash = max(Decimal("0.00"), available_cash - committed_cash)

            if margin_ceiling <= Decimal("1.00") and order_val > effective_cash:
                reason = (
                    f"Insufficient Cash: Order requires ${order_val:,.2f}, but portfolio '{portfolio.name}' "
                    f"only has ${effective_cash:,.2f} available after committed pending orders (${committed_cash:,.2f}) "
                    f"(margin leverage disabled, 1.0x cash account)."
                )
                logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=reason,
                    risk_code=INSUFFICIENT_CASH,
                )

        # =====================================================================
        # CHECK 6: POSITION SIZING & CONCENTRATION LIMITS (FOR BUY ORDERS)
        # =====================================================================
        if order_type == "BUY":
            max_capital_per_stock = sys_settings.max_capital_per_stock or Decimal("300000.00")
            max_position_pct = getattr(sys_settings, "max_position_pct_portfolio", Decimal("30.00"))

            # V10.1 is deliberately a one-ETF strategy: the ladder can target
            # 100 % TQQQ/QLD/QQQ or the BIL cash proxy.  The 30 % single-stock
            # concentration rule must not reject the audited strategy's own
            # allocation, but it must continue to apply to ordinary equities.
            #
            # The caller's context is authoritative here, not just the stored
            # settings row: a deployment can hold a stale/legacy strategy value
            # (or no row at all) while the only strategy the process runs is
            # V10.1.  Manual/API orders do not pass a context, so a user buying
            # BIL by hand is still capped at the configured 30 %.  This is an
            # explicit strategy-asset carve-out, not a blanket bypass.
            try:
                from trading.services.engine_v10 import ASSET_TICKERS as V10_ASSETS

                context_key = str(strategy_context or "").strip().lower()
                settings_key = str(getattr(sys_settings, "strategy", "") or "").strip().lower()
                is_v10_rotation_asset = (
                    (context_key == "v10" or settings_key == "v10")
                    and stock.ticker.upper() in V10_ASSETS
                )
            except Exception:
                is_v10_rotation_asset = False

            if is_v10_rotation_asset:
                max_position_pct = Decimal("100.00")
                max_capital_per_stock = max(
                    max_capital_per_stock, portfolio.total_value or Decimal("0.00")
                )

            v8_limits = _v8_limits(strategy_context)
            if v8_limits is not None:
                # V8's own per-name cap is gross_ceiling / top_n of equity.
                max_position_pct = max(max_position_pct, v8_limits[1] * Decimal("100"))
                max_capital_per_stock = max(
                    max_capital_per_stock,
                    (portfolio.total_value or Decimal("0.00")) * v8_limits[1],
                )

            existing_pos = portfolio.positions.filter(stock=stock, quantity__gt=0).first()
            existing_pos_val = existing_pos.current_value if existing_pos else Decimal("0.00")
            projected_pos_val = existing_pos_val + order_val

            # Dollar Cap Check
            if projected_pos_val > max_capital_per_stock:
                reason = (
                    f"Position Sizing Limit Exceeded: Order of ${order_val:,.2f} for {stock.ticker} "
                    f"would bring total holding to ${projected_pos_val:,.2f}, exceeding the maximum "
                    f"capital cap of ${max_capital_per_stock:,.2f}."
                )
                logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=reason,
                    risk_code=POSITION_LIMIT_EXCEEDED,
                    metadata={"current": existing_pos_val, "projected": projected_pos_val, "max_cap": max_capital_per_stock},
                )

            # Portfolio Concentration % Check
            if portfolio.total_value > Decimal("0.00"):
                concentration_pct = (projected_pos_val / portfolio.total_value) * Decimal("100.00")
                if concentration_pct > max_position_pct:
                    reason = (
                        f"Concentration Limit Exceeded: Order for {stock.ticker} would represent "
                        f"{concentration_pct:.1f}% of total portfolio value (maximum allowed: {max_position_pct:.1f}%)."
                    )
                    logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                    return RiskValidationResult(
                        is_approved=False,
                        rejection_reason=reason,
                        risk_code=PORTFOLIO_CONCENTRATION_EXCEEDED,
                        metadata={"concentration_pct": concentration_pct, "max_pct": max_position_pct},
                    )

        # =====================================================================
        # CHECK 7: OVERALL PORTFOLIO MARGIN CEILING & LEVERAGE RATIO (FOR BUY ORDERS)
        # =====================================================================
        if order_type == "BUY":
            max_margin_ratio = getattr(sys_settings, "max_portfolio_margin_ratio", Decimal("1.00"))
            if str(getattr(sys_settings, "strategy", "v10")).lower() == "v10":
                max_margin_ratio = min(max_margin_ratio, Decimal("1.00"))
            v8_limits = _v8_limits(strategy_context)
            if v8_limits is not None:
                max_margin_ratio = max(max_margin_ratio, v8_limits[0])
            open_positions_val = sum(
                p.current_value for p in portfolio.positions.filter(quantity__gt=0)
            )
            total_equity = portfolio.total_value or (portfolio.current_cash + open_positions_val)

            if total_equity <= Decimal("0.00"):
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=f"Margin Ceiling Exceeded: Portfolio equity is non-positive (${total_equity:,.2f}).",
                    risk_code=MARGIN_CEILING_EXCEEDED,
                )

            projected_positions_val = open_positions_val + order_val
            projected_margin_ratio = projected_positions_val / total_equity

            if projected_margin_ratio > max_margin_ratio:
                reason = (
                    f"Portfolio Margin Ceiling Exceeded: Total positions would reach ${projected_positions_val:,.2f} "
                    f"({projected_margin_ratio:.2f}x leverage against ${total_equity:,.2f} equity), "
                    f"exceeding the configured margin ceiling of {max_margin_ratio:.2f}x."
                )
                logger.warning(f"[RiskGatekeeper] BLOCKED BUY {stock.ticker}: {reason}")
                return RiskValidationResult(
                    is_approved=False,
                    rejection_reason=reason,
                    risk_code=MARGIN_CEILING_EXCEEDED,
                    metadata={"projected_ratio": projected_margin_ratio, "max_ratio": max_margin_ratio},
                )

        # All checks passed!
        return RiskValidationResult(
            is_approved=True,
            adjusted_value=order_val,
            adjusted_quantity=quantity,
            metadata={"status": "APPROVED"},
        )


def get_risk_manager() -> RiskGuardrailService:
    """Factory helper returning RiskGuardrailService singleton."""
    return RiskGuardrailService()
