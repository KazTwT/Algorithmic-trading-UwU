import logging
import uuid
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any
from django.utils import timezone
from django.db import transaction

from portfolio.models import Portfolio, Position, Trade
from trading.models import Stock, SystemSettings, AutomationLog
from trading.services.risk_manager import get_risk_manager, RiskViolationError

logger = logging.getLogger(__name__)


class OrderRouterService:
    """
    Omnichannel Order Management System (OMS) and Order Router.
    Routes advanced order types across Live Broker (SnapTrade/Alpaca) and
    Local High-Precision Paper Ledger.

    Supported Order Types:
    - MARKET: Immediate execution at prevailing market price.
    - LIMIT: Fills at specified limit price or better (BUY <= limit, SELL >= limit).
    - STOP: Stop-loss order triggering market execution when stop threshold is breached.
    - STOP_LIMIT: Triggers when stop price breached; executes only at limit price or better.
    - TRAILING_STOP: Ratchets dynamic stop price relative to peak high (or trough for shorts).
    - BRACKET / OCO: Entry order with linked Take-Profit (Limit) and Stop-Loss (Stop/Trailing Stop).
    """

    def __init__(self, portfolio: Optional[Portfolio] = None):
        self.portfolio = portfolio or Portfolio.objects.filter(is_active=True).first()

    def route_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        action: str,  # "BUY" or "SELL"
        order_type: str = "MARKET",  # "MARKET", "LIMIT", "STOP", "STOP_LIMIT", "TRAILING_STOP"
        quantity: Optional[int] = None,
        price: Optional[Decimal] = None,  # Limit price
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        notional_value: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        is_short_authorized: bool = False,
        parent_trade: Optional[Trade] = None,
        take_profit_price: Optional[Decimal] = None,
        stop_loss_price: Optional[Decimal] = None,
        trailing_stop_pct: Optional[Decimal] = None,
    ) -> Trade:
        """
        Validates, sizes, and routes an order to the active broker or paper ledger.
        Optionally attaches bracket orders (Take-Profit & Stop-Loss).
        """
        action = str(action).upper().strip()
        order_type = str(order_type).upper().strip()
        time_in_force = str(time_in_force).upper().strip() or "DAY"
        lim_p = limit_price if limit_price is not None else (price if order_type in ("LIMIT", "STOP_LIMIT") else None)
        stp_p = stop_price
        tp_pct = trail_percent if trail_percent is not None else (trailing_stop_pct if order_type == "TRAILING_STOP" else None)

        nominal_p = (
            (lim_p if (lim_p is not None and lim_p > Decimal("0")) else None)
            or (stp_p if (stp_p is not None and stp_p > Decimal("0")) else None)
            or (price if (price is not None and price > Decimal("0")) else None)
            or stock.latest_close_price
            or Decimal("100.00")
        )
        if nominal_p <= Decimal("0"):
            nominal_p = Decimal("100.00")

        if quantity is None:
            if notional_value and notional_value > 0:
                quantity = max(1, int(float(notional_value) / float(nominal_p)))
            else:
                quantity = 1

        # 1. Pre-Trade Risk Gatekeeper Validation
        risk_mgr = get_risk_manager()
        risk_res = risk_mgr.validate_order(
            portfolio=portfolio,
            stock=stock,
            order_type=order_type,
            quantity=quantity,
            price=nominal_p,
            total_value=notional_value,
            action=action,
            limit_price=lim_p,
            stop_price=stp_p,
            trail_percent=tp_pct,
            is_short_authorized=is_short_authorized,
            parent_trade=parent_trade,
        )
        if not risk_res.is_approved:
            logger.warning(
                f"[OrderRouter] Risk Guardrail BLOCKED {action} {order_type} for {stock.ticker}: "
                f"{risk_res.rejection_reason} [{risk_res.risk_code}]"
            )
            raise RiskViolationError(risk_res.rejection_reason or "Risk check failed", risk_res.risk_code or "RISK_REJECTED")

        # 2. Check Execution Mode (Broker vs Paper Ledger)
        sys_settings = SystemSettings.get_settings()
        is_broker_mode = (sys_settings.execution_mode == "broker")
        is_broker_connected = bool(
            portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and portfolio.snaptrade_user_secret
        )

        trade = None
        if is_broker_mode and is_broker_connected:
            from trading.services.snaptrade_client import get_trading_executor
            executor = get_trading_executor()
            trade = executor.place_advanced_order(
                portfolio=portfolio,
                stock=stock,
                action=action,
                order_type=order_type,
                quantity=quantity,
                price=lim_p or nominal_p,
                stop_price=stp_p,
                trail_percent=tp_pct,
                trail_amount=trail_amount,
                notional_value=notional_value,
                time_in_force=time_in_force,
                is_short_authorized=is_short_authorized,
                parent_trade=parent_trade,
            )
        else:
            # Paper Ledger Execution
            if order_type == "MARKET":
                # Market order fills immediately
                trade = Trade.record_filled_trade(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type=action,
                    quantity=quantity,
                    price=nominal_p,
                    order_type="MARKET",
                    time_in_force=time_in_force,
                    is_short_authorized=is_short_authorized,
                    parent_trade=parent_trade,
                )
                logger.info(
                    f"[OrderRouter] Filled PAPER MARKET {action} {quantity} shs {stock.ticker} @ ${nominal_p:.2f} (Trade #{trade.id})"
                )
            else:
                # Advanced order: open pending order in the order book
                trade = Trade.create_pending_order(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type=action,
                    quantity=quantity,
                    order_type=order_type,
                    price=nominal_p,
                    limit_price=lim_p,
                    stop_price=stp_p,
                    trail_percent=tp_pct,
                    trail_amount=trail_amount,
                    time_in_force=time_in_force,
                    is_short_authorized=is_short_authorized,
                    parent_trade=parent_trade,
                )
                logger.info(
                    f"[OrderRouter] Created PENDING {order_type} {action} {quantity} shs {stock.ticker} (Trade #{trade.id}) "
                    f"Limit: {lim_p}, Stop: {stp_p}, Trail: {tp_pct}%"
                )

        # 3. Handle Attached Bracket Orders (Take-Profit & Stop-Loss)
        has_bracket_params = bool(
            (take_profit_price and take_profit_price > Decimal("0"))
            or (trailing_stop_pct and trailing_stop_pct > Decimal("0"))
            or (stop_loss_price and stop_loss_price > Decimal("0"))
        )

        if trade:
            is_filled = (trade.status == "FILLED")
            is_valid_entry = (action == "BUY") or (action == "SELL" and is_short_authorized)

            if is_valid_entry and has_bracket_params:
                bracket_opposite_action = "BUY" if (action == "SELL" and is_short_authorized) else "SELL"

                if is_filled:
                    # Attach Take-Profit Limit order
                    if take_profit_price and take_profit_price > Decimal("0"):
                        self.route_order(
                            portfolio=portfolio,
                            stock=stock,
                            action=bracket_opposite_action,
                            order_type="LIMIT",
                            quantity=quantity,
                            price=take_profit_price,
                            limit_price=take_profit_price,
                            time_in_force="GTC",
                            parent_trade=trade,
                            is_short_authorized=False,
                        )

                    # Attach Stop-Loss / Trailing-Stop order
                    if trailing_stop_pct and trailing_stop_pct > Decimal("0"):
                        self.route_order(
                            portfolio=portfolio,
                            stock=stock,
                            action=bracket_opposite_action,
                            order_type="TRAILING_STOP",
                            quantity=quantity,
                            trail_percent=trailing_stop_pct,
                            price=nominal_p,
                            time_in_force="GTC",
                            parent_trade=trade,
                            is_short_authorized=False,
                        )
                    elif stop_loss_price and stop_loss_price > Decimal("0"):
                        self.route_order(
                            portfolio=portfolio,
                            stock=stock,
                            action=bracket_opposite_action,
                            order_type="STOP",
                            quantity=quantity,
                            stop_price=stop_loss_price,
                            price=nominal_p,
                            time_in_force="GTC",
                            parent_trade=trade,
                            is_short_authorized=False,
                        )
                else:
                    # Pending entry order: preserve bracket spec so it attaches immediately upon fill
                    bracket_meta = (
                        f"[ATTACH_BRACKET:tp={take_profit_price or ''};"
                        f"sl={stop_loss_price or ''};ts={trailing_stop_pct or ''}]"
                    )
                    trade.error_message = f"{trade.error_message} {bracket_meta}".strip()
                    trade.save(update_fields=["error_message"])

        return trade

    def evaluate_pending_orders(
        self,
        portfolio: Optional[Portfolio] = None,
        ticks: Optional[Dict[str, Decimal]] = None,
    ) -> List[Trade]:
        """
        High-Frequency Engine evaluating all open PENDING / SUBMITTED / TRIGGERED orders
        against live market ticks.
        Executes fills atomically with guaranteed position and cash synchronization.
        """
        p = portfolio or self.portfolio
        if not p:
            return []

        if ticks is None:
            ticks = {}

        pending_orders = list(
            Trade.objects.filter(
                portfolio=p,
                status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                is_settled=False,
            ).select_related("stock", "portfolio", "parent_trade")
        )

        if not pending_orders:
            return []

        from trading.services.db_concurrency import atomic_transaction

        filled_trades = []

        for trade in pending_orders:
            ticker = trade.stock.ticker
            cur_price = ticks.get(ticker)
            if cur_price is None or cur_price <= Decimal("0"):
                cur_price = trade.stock.latest_close_price or trade.price or Decimal("100.00")

            cur_p = Decimal(str(cur_price))
            ot = (trade.order_type or "MARKET").upper().strip()
            tt = (trade.trade_type or "BUY").upper().strip()
            should_fill = False
            fill_price = cur_p
            triggered_now = False

            # -----------------------------------------------------------------
            # 1. LIMIT ORDER EVALUATION
            # -----------------------------------------------------------------
            if ot == "LIMIT":
                limit_p = trade.limit_price or trade.price
                if limit_p:
                    if tt == "BUY" and cur_p <= limit_p:
                        should_fill = True
                        fill_price = min(cur_p, limit_p)
                    elif tt == "SELL" and cur_p >= limit_p:
                        should_fill = True
                        fill_price = max(cur_p, limit_p)

            # -----------------------------------------------------------------
            # 2. STOP ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "STOP":
                stop_p = trade.stop_price or trade.price
                if stop_p:
                    if tt == "SELL" and cur_p <= stop_p:
                        # Stop-loss triggered on downside breach
                        should_fill = True
                        fill_price = cur_p
                    elif tt == "BUY" and cur_p >= stop_p:
                        # Breakout or short-squeeze cover stop triggered on upside breach
                        should_fill = True
                        fill_price = cur_p

            # -----------------------------------------------------------------
            # 3. STOP_LIMIT ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "STOP_LIMIT":
                stop_p = trade.stop_price
                limit_p = trade.limit_price or trade.price

                if trade.status == "TRIGGERED":
                    # Already triggered; check limit condition
                    if tt == "SELL" and cur_p >= limit_p:
                        should_fill = True
                        fill_price = max(cur_p, limit_p)
                    elif tt == "BUY" and cur_p <= limit_p:
                        should_fill = True
                        fill_price = min(cur_p, limit_p)
                else:
                    # Check stop trigger
                    if (tt == "SELL" and stop_p and cur_p <= stop_p) or (tt == "BUY" and stop_p and cur_p >= stop_p):
                        trade.status = "TRIGGERED"
                        trade.save(update_fields=["status"])
                        triggered_now = True
                        # Immediately check limit condition if price satisfied
                        if tt == "SELL" and limit_p and cur_p >= limit_p:
                            should_fill = True
                            fill_price = max(cur_p, limit_p)
                        elif tt == "BUY" and limit_p and cur_p <= limit_p:
                            should_fill = True
                            fill_price = min(cur_p, limit_p)

            # -----------------------------------------------------------------
            # 4. TRAILING_STOP ORDER EVALUATION
            # -----------------------------------------------------------------
            elif ot == "TRAILING_STOP":
                if tt == "SELL":
                    # Long position trailing stop: ratchets UP with new peak price
                    watermark = max(trade.peak_price or cur_p, cur_p)
                    needs_save = False
                    if watermark != trade.peak_price:
                        trade.peak_price = watermark
                        needs_save = True

                    if trade.trail_percent and trade.trail_percent > Decimal("0"):
                        dynamic_stop = watermark * (Decimal("1.00") - (trade.trail_percent / Decimal("100.00")))
                    elif trade.trail_amount and trade.trail_amount > Decimal("0"):
                        dynamic_stop = watermark - trade.trail_amount
                    else:
                        dynamic_stop = trade.stop_price or (watermark * Decimal("0.95"))

                    if trade.stop_price != dynamic_stop:
                        trade.stop_price = dynamic_stop
                        needs_save = True

                    if needs_save:
                        trade.save(update_fields=["peak_price", "stop_price"])

                    if cur_p <= dynamic_stop:
                        should_fill = True
                        fill_price = cur_p

                elif tt == "BUY":
                    # Short position trailing stop: ratchets DOWN with new lowest trough
                    watermark = min(trade.peak_price or cur_p, cur_p)
                    needs_save = False
                    if watermark != trade.peak_price:
                        trade.peak_price = watermark
                        needs_save = True

                    if trade.trail_percent and trade.trail_percent > Decimal("0"):
                        dynamic_stop = watermark * (Decimal("1.00") + (trade.trail_percent / Decimal("100.00")))
                    elif trade.trail_amount and trade.trail_amount > Decimal("0"):
                        dynamic_stop = watermark + trade.trail_amount
                    else:
                        dynamic_stop = trade.stop_price or (watermark * Decimal("1.05"))

                    if trade.stop_price != dynamic_stop:
                        trade.stop_price = dynamic_stop
                        needs_save = True

                    if needs_save:
                        trade.save(update_fields=["peak_price", "stop_price"])

                    if cur_p >= dynamic_stop:
                        should_fill = True
                        fill_price = cur_p

            # -----------------------------------------------------------------
            # 5. MARKET ORDER (FALLBACK / SUBMITTED)
            # -----------------------------------------------------------------
            elif ot == "MARKET":
                should_fill = True
                fill_price = cur_p

            # -----------------------------------------------------------------
            # ATOMIC EXECUTION & FILL
            # -----------------------------------------------------------------
            if should_fill:
                with atomic_transaction():
                    trade_db = Trade.objects.select_for_update().get(pk=trade.pk)
                    if trade_db.status == "FILLED" or trade_db.is_settled:
                        continue

                    # Carry over short authorization flag so update_position executes open_short
                    is_short_auth = getattr(trade, "is_short_authorized", False) or bool(trade_db.error_message and "[SHORT]" in trade_db.error_message)
                    if is_short_auth:
                        trade_db.is_short_authorized = True

                    # If in live broker mode and this order was an internally managed trigger (no external_order_id),
                    # submit the execution to the broker so Alpaca executes the fill
                    sys_settings = SystemSettings.get_settings()
                    is_broker_mode = (sys_settings.execution_mode == "broker")
                    is_broker_connected = bool(
                        p.snaptrade_user_id and p.snaptrade_account_id and p.snaptrade_user_secret
                    )
                    if is_broker_mode and is_broker_connected and not trade_db.external_order_id:
                        try:
                            from trading.services.snaptrade_client import get_trading_executor
                            executor = get_trading_executor()
                            broker_trade = executor.place_advanced_order(
                                portfolio=p,
                                stock=trade_db.stock,
                                action=tt,
                                order_type="MARKET",
                                quantity=trade_db.quantity,
                                price=fill_price,
                                is_short_authorized=is_short_auth,
                            )
                            if broker_trade and (broker_trade.external_order_id or broker_trade.snaptrade_order_id):
                                trade_db.external_order_id = broker_trade.external_order_id
                                trade_db.snaptrade_order_id = broker_trade.snaptrade_order_id
                        except Exception as broker_err:
                            logger.error(f"[OrderRouter] Broker fill routing failed for Trade #{trade_db.id} ({ticker}): {broker_err}")

                    trade_db.status = "FILLED"
                    trade_db.filled_at = timezone.now()
                    trade_db.filled_quantity = trade_db.quantity
                    trade_db.filled_price = fill_price
                    trade_db.order_value = Decimal(str(trade_db.quantity)) * Decimal(str(fill_price))
                    trade_db.save(update_fields=["status", "filled_at", "filled_quantity", "filled_price", "order_value", "external_order_id", "snaptrade_order_id"])

                    trade_db.update_position()
                    filled_trades.append(trade_db)

                    # Handle attached bracket orders for pending entries that just filled
                    if trade_db.error_message and "[ATTACH_BRACKET:" in trade_db.error_message:
                        try:
                            bracket_str = trade_db.error_message.split("[ATTACH_BRACKET:")[1].split("]")[0]
                            parts = dict(kv.split("=") for kv in bracket_str.split(";") if "=" in kv)
                            b_tp = Decimal(parts["tp"]) if parts.get("tp") else None
                            b_sl = Decimal(parts["sl"]) if parts.get("sl") else None
                            b_ts = Decimal(parts["ts"]) if parts.get("ts") else None

                            opp_action = "BUY" if is_short_auth else "SELL"
                            if b_tp and b_tp > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="LIMIT",
                                    quantity=trade_db.quantity,
                                    price=b_tp,
                                    limit_price=b_tp,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                            if b_ts and b_ts > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="TRAILING_STOP",
                                    quantity=trade_db.quantity,
                                    trail_percent=b_ts,
                                    price=fill_price,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                            elif b_sl and b_sl > Decimal("0"):
                                self.route_order(
                                    portfolio=p,
                                    stock=trade_db.stock,
                                    action=opp_action,
                                    order_type="STOP",
                                    quantity=trade_db.quantity,
                                    stop_price=b_sl,
                                    price=fill_price,
                                    time_in_force="GTC",
                                    parent_trade=trade_db,
                                    is_short_authorized=False,
                                )
                        except Exception as b_err:
                            logger.error(f"[OrderRouter] Error attaching child bracket orders: {b_err}")

                    # Handle OCO (One-Cancels-the-Other) Bracket Cancellation:
                    # If this trade has sibling child trades under the same parent trade,
                    # cancel the opposite sibling (e.g. profit target hit cancels stop loss)
                    if trade_db.parent_trade_id:
                        sibling_orders = Trade.objects.filter(
                            parent_trade_id=trade_db.parent_trade_id,
                            status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                        ).exclude(pk=trade_db.pk)
                        for sib in sibling_orders:
                            sib.status = "CANCELLED"
                            sib.error_message = f"Cancelled by OCO bracket completion: Trade #{trade_db.id} filled."
                            sib.save(update_fields=["status", "error_message"])
                            logger.info(f"[OrderRouter] OCO Bracket Cancelled Trade #{sib.id} due to Trade #{trade_db.id} fill.")

                    # Broadcast trade execution
                    try:
                        from trading.services.notification_queue import broadcast_trade
                        broadcast_trade(trade_db)
                    except Exception as be:
                        logger.debug(f"[OrderRouter] Broadcast note: {be}")

                    # Log to AutomationLog
                    action_tag = "ORDER_EXEC"
                    if ot in ("STOP", "TRAILING_STOP"):
                        action_tag = "STOP_LOSS"
                    elif ot == "LIMIT" and tt == "SELL":
                        action_tag = "TAKE_PROFIT"

                    AutomationLog.objects.create(
                        action=action_tag,
                        status="SUCCESS",
                        details=(
                            f"[ORDER ROUTER] Filled {ot} {tt} {trade_db.quantity} shs {ticker} @ ${fill_price:.2f}. "
                            f"Total Value: ${trade_db.order_value:,.2f}."
                        ),
                        signals_count=1,
                        trades_count=1,
                        total_value=trade_db.order_value,
                    )

        return filled_trades

    def cancel_order(self, trade_id: int, reason: str = "") -> bool:
        """Cancels an active pending or submitted order."""
        trade = Trade.objects.filter(pk=trade_id).first()
        if not trade:
            return False

        if trade.status in ("FILLED", "CANCELLED", "REJECTED"):
            return False

        trade.status = "CANCELLED"
        trade.error_message = reason or "Cancelled by user or strategy supervisor."
        trade.save(update_fields=["status", "error_message"])
        logger.info(f"[OrderRouter] Cancelled Trade #{trade.id} for {trade.stock.ticker}. Reason: {reason}")
        return True

    def get_open_orders(self, portfolio: Optional[Portfolio] = None):
        """Returns all open orders for a portfolio."""
        p = portfolio or self.portfolio
        if not p:
            return Trade.objects.none()
        return Trade.objects.filter(
            portfolio=p,
            status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
            is_settled=False,
        ).order_by("-created_at")


def get_order_router(portfolio: Optional[Portfolio] = None) -> OrderRouterService:
    return OrderRouterService(portfolio=portfolio)
