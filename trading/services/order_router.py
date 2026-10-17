import logging
import time
import uuid
from decimal import Decimal
from typing import Dict, List, Optional, Tuple, Any
from django.utils import timezone
from django.db import transaction
from django.core.cache import cache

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
            try:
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
            except Exception as broker_exc:
                logger.error(
                    f"[OrderRouter] Broker API error placing {order_type} {action} {quantity} shs {stock.ticker}: {broker_exc}"
                )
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
                trade.status = "PENDING"
                trade.error_message = f"Broker order placement failed: {broker_exc}"
                trade.save(update_fields=["status", "error_message"])
                AutomationLog.objects.create(
                    action="BROKER_ORDER_ERROR",
                    status="FAILURE",
                    details=f"Broker error for {stock.ticker} ({order_type} {action} {quantity}): {broker_exc}",
                    signals_count=0,
                    trades_count=0,
                    total_value=portfolio.total_value,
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

                    # Attach Stop-Loss / Trailing-Stop order (Hard Stop takes priority for capital preservation)
                    if stop_loss_price and stop_loss_price > Decimal("0"):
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
                    elif trailing_stop_pct and trailing_stop_pct > Decimal("0"):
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
                else:
                    # Pending entry order: preserve bracket spec so it attaches immediately upon fill
                    bracket_meta = (
                        f"[ATTACH_BRACKET:tp={take_profit_price or ''};"
                        f"sl={stop_loss_price or ''};ts={trailing_stop_pct or ''}]"
                    )
                    trade.error_message = f"{trade.error_message} {bracket_meta}".strip()
                    trade.save(update_fields=["error_message"])

        if trade:
            try:
                from trading.services.notification_service import get_notification_publisher
                get_notification_publisher().publish_trade(trade)
            except Exception:
                pass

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
            # Check DB freshness to prevent evaluating orders cancelled by sibling OCO fills earlier in the loop
            trade_status = Trade.objects.filter(pk=trade.pk).values_list("status", flat=True).first()
            if not trade_status or trade_status not in ("PENDING", "SUBMITTED", "TRIGGERED"):
                continue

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
                    if trade_db.status in ("FILLED", "CANCELLED", "REJECTED") or trade_db.is_settled:
                        continue

                    # Carry over short authorization flag so update_position executes open_short
                    is_short_auth = getattr(trade, "is_short_authorized", False) or bool(trade_db.error_message and "[SHORT]" in trade_db.error_message)
                    if is_short_auth:
                        trade_db.is_short_authorized = True

                    # Pre-fill Naked Short / Position Guardrail:
                    # Verify portfolio actually owns sufficient shares to fill this sell order
                    if tt == "SELL" and not is_short_auth:
                        pos = Position.objects.filter(portfolio=p, stock=trade_db.stock).first()
                        owned_qty = pos.quantity if (pos and pos.quantity > 0) else 0
                        if owned_qty < trade_db.quantity:
                            logger.warning(
                                f"[OrderRouter] BLOCKED SELL Trade #{trade_db.id} ({ticker}): "
                                f"Owned {owned_qty} < order qty {trade_db.quantity}. Cancelling to prevent naked shorting."
                            )
                            trade_db.status = "CANCELLED"
                            trade_db.error_message = (
                                f"Cancelled by Risk Control: Insufficient shares owned ({owned_qty} < {trade_db.quantity}) "
                                f"to fill sell order."
                            )
                            trade_db.save(update_fields=["status", "error_message"])
                            continue

                    # If in live broker mode:
                    # 1) If order is internally managed (no external_order_id), dispatch market order to broker.
                    #    If broker order fails or returns no ID, NEVER mark trade as FILLED locally.
                    # 2) If order is already resting at broker (external_order_id exists), query broker matching engine.
                    #    NEVER mark trade as FILLED locally unless broker matching engine confirms fill.
                    sys_settings = SystemSettings.get_settings()
                    is_broker_mode = (sys_settings.execution_mode == "broker")
                    is_broker_connected = bool(
                        p.snaptrade_user_id and p.snaptrade_account_id and p.snaptrade_user_secret
                    )
                    if is_broker_mode and is_broker_connected:
                        if not trade_db.external_order_id or trade_db.external_order_id.startswith("ORD-"):
                            # If this order is part of an OCO bracket, cancel resting broker sibling orders first
                            # to release shares locked by the broker matching engine before submitting the market order
                            if trade_db.parent_trade_id:
                                sibs = Trade.objects.filter(
                                    parent_trade_id=trade_db.parent_trade_id,
                                    status__in=["PENDING", "SUBMITTED", "TRIGGERED"],
                                ).exclude(pk=trade_db.pk)
                                for sib in sibs:
                                    broker_oid = sib.external_order_id or sib.snaptrade_order_id
                                    if broker_oid and not broker_oid.startswith("ORD-"):
                                        try:
                                            from trading.services.snaptrade_client import get_trading_executor
                                            get_trading_executor().cancel_order(broker_oid, portfolio=p)
                                            logger.info(f"[OrderRouter] Pre-emptively cancelled resting broker sibling {broker_oid} for Trade #{sib.id}.")
                                        except Exception as sib_cx:
                                            logger.warning(f"[OrderRouter] Failed to cancel broker resting sibling {broker_oid}: {sib_cx}")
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
                                if (
                                    broker_trade
                                    and (broker_trade.external_order_id or broker_trade.snaptrade_order_id)
                                    and getattr(broker_trade, "status", "") != "REJECTED"
                                ):
                                    trade_db.external_order_id = broker_trade.external_order_id
                                    trade_db.snaptrade_order_id = broker_trade.snaptrade_order_id
                                else:
                                    logger.error(
                                        f"[OrderRouter] Broker fill order was rejected or returned no ID for Trade #{trade_db.id} ({ticker})"
                                    )
                                    trade_db.error_message = f"Broker fill order rejected or returned no ID: {getattr(broker_trade, 'error_message', '')}".strip()
                                    trade_db.save(update_fields=["error_message"])
                                    continue
                            except Exception as broker_err:
                                logger.error(
                                    f"[OrderRouter] Broker fill routing failed for Trade #{trade_db.id} ({ticker}): {broker_err}"
                                )
                                trade_db.error_message = f"Broker fill routing failed: {broker_err}"
                                trade_db.save(update_fields=["error_message"])
                                continue
                        else:
                            # Resting broker order: broker matching engine is the sole source of fill truth
                            try:
                                from trading.services.snaptrade_client import get_trading_executor
                                executor = get_trading_executor()
                                is_updated = executor.update_trade_status(trade_db)
                                trade_db.refresh_from_db()
                                if trade_db.status != "FILLED":
                                    # Never ghost-fill resting broker orders until broker confirms fill
                                    continue
                                else:
                                    fill_price = trade_db.filled_price or fill_price
                            except Exception as broker_sync_err:
                                logger.error(
                                    f"[OrderRouter] Broker status check failed for Trade #{trade_db.id} ({ticker}): {broker_sync_err}"
                                )
                                continue

                    trade_db.status = "FILLED"
                    trade_db.filled_at = timezone.now()
                    trade_db.filled_quantity = trade_db.quantity
                    trade_db.filled_price = fill_price
                    trade_db.order_value = Decimal(str(trade_db.quantity)) * Decimal(str(fill_price))
                    trade_db.save(update_fields=["status", "filled_at", "filled_quantity", "filled_price", "order_value", "external_order_id", "snaptrade_order_id"])

                    if not trade_db.is_settled:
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
                            if sib.external_order_id or sib.snaptrade_order_id:
                                try:
                                    from trading.services.snaptrade_client import get_trading_executor
                                    executor = get_trading_executor()
                                    if hasattr(executor, "cancel_order"):
                                        executor.cancel_order(sib.external_order_id or sib.snaptrade_order_id, portfolio=p)
                                except Exception as sib_cx:
                                    logger.warning(f"[OrderRouter] Failed to cancel broker order for OCO sibling Trade #{sib.id}: {sib_cx}")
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
        """Cancels an active pending or submitted order locally and at broker."""
        trade = Trade.objects.filter(pk=trade_id).first()
        if not trade:
            return False

        if trade.status in ("FILLED", "CANCELLED", "REJECTED"):
            return False

        # Cancel on live broker if order was dispatched externally
        if trade.external_order_id or trade.snaptrade_order_id:
            try:
                from trading.services.snaptrade_client import get_trading_executor
                executor = get_trading_executor()
                if hasattr(executor, "cancel_order"):
                    executor.cancel_order(trade.external_order_id or trade.snaptrade_order_id, portfolio=trade.portfolio)
            except Exception as b_cx_err:
                logger.warning(f"[OrderRouter] Broker cancellation warning for Trade #{trade.id}: {b_cx_err}")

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

    def panic_liquidate(
        self,
        stock: Stock,
        portfolio: Optional[Portfolio] = None,
        reason: str = "Panic liquidation",
    ) -> Optional[Trade]:
        """
        Executes an immediate market order liquidation for 100% of held shares of a stock.
        Handles both long positions (sells) and short positions (covers).
        """
        p = portfolio or self.portfolio
        if not p:
            return None

        pos = p.positions.filter(stock=stock).first()
        if not pos or pos.quantity == 0:
            return None

        action = "SELL" if pos.quantity > 0 else "BUY"
        qty = abs(pos.quantity)
        cur_p = pos.current_price or stock.latest_close_price or pos.average_cost or Decimal("100.00")

        logger.warning(f"[OrderRouter] Panic liquidation dispatched for {stock.ticker} ({qty} shares): {reason}")
        return self.route_order(
            portfolio=p,
            stock=stock,
            action=action,
            order_type="MARKET",
            quantity=qty,
            price=cur_p,
            time_in_force="DAY",
            is_short_authorized=(action == "BUY"),
        )

    def panic_liquidate_all(
        self,
        portfolio: Optional[Portfolio] = None,
        reason: str = "Emergency panic liquidation",
    ) -> List[Trade]:
        """
        Executes immediate market liquidation for 100% of all active positions across the portfolio,
        returning all capital to cash and cancelling any open pending BUY orders.
        """
        p = portfolio or self.portfolio
        if not p:
            return []

        # 1. Cancel in-flight pending buy orders to prevent new capital commitments
        open_buys = Trade.objects.filter(portfolio=p, trade_type="BUY", status__in=["PENDING", "SUBMITTED"])
        for ob in open_buys:
            ob.status = "CANCELLED"
            ob.error_message = f"Cancelled by panic liquidation: {reason}"
            ob.save(update_fields=["status", "error_message"])

        # 2. Liquidate all active positions
        positions = list(p.positions.exclude(quantity=0).select_related("stock"))
        liquidated_trades = []
        for pos in positions:
            trade = self.panic_liquidate(stock=pos.stock, portfolio=p, reason=reason)
            if trade:
                liquidated_trades.append(trade)

        AutomationLog.objects.create(
            action="ORDER_EXEC",
            status="WARNING",
            details=f"[PANIC LIQUIDATION] Closed {len(liquidated_trades)} positions. Reason: {reason}",
            trades_count=len(liquidated_trades),
            total_value=sum((t.order_value or Decimal("0.00")) for t in liquidated_trades),
        )
        return liquidated_trades

    def rebalance(
        self,
        target_allocations: Dict[Stock, int],
        portfolio: Optional[Portfolio] = None,
    ) -> Dict[str, List[Trade]]:
        """
        Executes portfolio rebalancing by calculating difference between target share counts
        and current holdings. Sells are executed first to release capital before buys.
        """
        p = portfolio or self.portfolio
        if not p:
            return {"sells": [], "buys": []}

        current_positions = {pos.stock_id: pos.quantity for pos in p.positions.all()}
        sell_trades = []
        buy_trades = []

        # 1. Execute required Sells first
        for stock, target_qty in target_allocations.items():
            current_qty = current_positions.get(stock.id, 0)
            if current_qty > target_qty:
                excess_qty = current_qty - target_qty
                cur_p = stock.latest_close_price or Decimal("100.00")
                trade = self.route_order(
                    portfolio=p,
                    stock=stock,
                    action="SELL",
                    order_type="MARKET",
                    quantity=excess_qty,
                    price=cur_p,
                )
                if trade:
                    sell_trades.append(trade)

        # 2. Execute required Buys second
        p.refresh_from_db()
        for stock, target_qty in target_allocations.items():
            current_qty = current_positions.get(stock.id, 0)
            if target_qty > current_qty:
                deficit_qty = target_qty - current_qty
                cur_p = stock.latest_close_price or Decimal("100.00")
                trade = self.route_order(
                    portfolio=p,
                    stock=stock,
                    action="BUY",
                    order_type="MARKET",
                    quantity=deficit_qty,
                    price=cur_p,
                )
                if trade:
                    buy_trades.append(trade)

        return {"sells": sell_trades, "buys": buy_trades}

    def submit_v5_oto_entry(
        self,
        stock: Stock,
        campaign_id: str,
        quantity: int,
        sl_price: Decimal,
        portfolio: Optional[Portfolio] = None,
        executor: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Convenience method on OrderRouterService for submitting advanced OTO bracket entries."""
        p = portfolio or self.portfolio
        if not p:
            raise ValueError("No active portfolio provided for OTO entry.")
        if executor is None:
            from trading.services.snaptrade_client import get_trading_executor
            executor = get_trading_executor()
        return submit_v5_oto_entry(
            executor=executor,
            portfolio=p,
            stock=stock,
            campaign_id=campaign_id,
            quantity=quantity,
            sl_price=sl_price,
        )


def get_order_router(portfolio: Optional[Portfolio] = None) -> OrderRouterService:
    return OrderRouterService(portfolio=portfolio)


def is_deterministic_rejection(error: Exception) -> bool:
    """
    Checks if an error represents a deterministic broker rejection (400, 403, 422, insufficient funds, etc.).
    Transient network errors, gateway 5xx timeouts, and connection drops return False.
    """
    if error is None:
        return False

    # Check status code on exception attributes
    status_code = getattr(error, "status_code", None)
    if status_code is None and hasattr(error, "response"):
        resp = getattr(error, "response", None)
        status_code = getattr(resp, "status_code", None)
    if status_code is None and hasattr(error, "code"):
        code_val = getattr(error, "code", None)
        if isinstance(code_val, int):
            status_code = code_val

    if status_code in (400, 403, 422):
        return True
    if status_code in (500, 502, 503, 504):
        return False

    err_str = str(error).lower()

    # Transient / 5xx / connection error keywords (definitely not deterministic)
    transient_keywords = [
        "500", "502", "503", "504", "gateway", "timeout", "timed out",
        "connection reset", "connection refused", "econnreset", "retry"
    ]
    if any(tk in err_str for tk in transient_keywords) and not any(f"{c}" in err_str for c in [400, 403, 422]):
        return False

    deterministic_keywords = [
        "400", "403", "422", "bad request", "forbidden", "unprocessable",
        "insufficient", "held shares", "not enough", "insufficient qty",
        "invalid", "rejected", "disallowed", "unauthorized",
        "buying power", "position closed", "closed position", "order not found"
    ]
    return any(k in err_str for k in deterministic_keywords)


def submit_v5_oto_entry(
    executor,
    portfolio: Portfolio,
    stock: Stock,
    campaign_id: str,
    quantity: int,
    sl_price: Decimal,
) -> Dict[str, Any]:
    """
    Submits an idempotent OTO entry with an explicit GTC hardware stop-loss leg,
    extracts the child stop order ID, and stores it in cache, on the position, and in the trade record.
    """
    client_order_id = f"v5_p{portfolio.id}_c{campaign_id}_{stock.ticker}_entry"
    oto_params = {
        "order_class": "oto",
        "time_in_force": "gtc",  # CRITICAL: Prevents stop-loss leg from expiring at 4:00 PM Day 1
        "stop_loss": {
            "stop_price": str(sl_price),
            "time_in_force": "gtc",
        },
    }
    try:
        broker_order = executor.place_advanced_order(
            portfolio=portfolio,
            stock=stock,
            action="BUY",
            order_type="MARKET",
            quantity=quantity,
            time_in_force="gtc",  # CRITICAL: Explicitly set GTC on entry order
            client_order_id=client_order_id,
            extra_params=oto_params,
        )

        # Extract child stop order ID from OTO legs (preferring STOP-type leg over LIMIT)
        child_stop_id = None
        legs = getattr(broker_order, "legs", None) or (broker_order.get("legs") if isinstance(broker_order, dict) else None)
        if legs:
            for leg in legs:
                leg_type = str(getattr(leg, "order_type", None) or (leg.get("order_type") if isinstance(leg, dict) else getattr(leg, "type", ""))).upper()
                leg_stop = getattr(leg, "stop_price", None) or (leg.get("stop_price") if isinstance(leg, dict) else None)
                if "STOP" in leg_type or leg_stop is not None:
                    child_stop_id = getattr(leg, "id", None) or (leg.get("id") if isinstance(leg, dict) else None)
                    break
            if not child_stop_id:
                first_leg = legs[0]
                child_stop_id = getattr(first_leg, "id", None) or (first_leg.get("id") if isinstance(first_leg, dict) else None)
        elif hasattr(broker_order, "child_stop_id") and broker_order.child_stop_id:
            child_stop_id = broker_order.child_stop_id
        elif isinstance(broker_order, dict) and broker_order.get("child_stop_id"):
            child_stop_id = broker_order["child_stop_id"]

        # Store child stop order ID and metadata
        if child_stop_id:
            child_stop_str = str(child_stop_id)
            cache.set(f"v5_active_stop_{portfolio.id}_{stock.ticker}", child_stop_str, timeout=86400 * 30)
            cache.set(f"v5_stop_price_{portfolio.id}_{stock.ticker}", str(sl_price), timeout=86400 * 30)
            cache.set(f"v5_campaign_{portfolio.id}_{stock.ticker}", campaign_id, timeout=86400 * 30)

            # Store on position if exists
            try:
                pos = Position.objects.filter(portfolio=portfolio, stock=stock).first()
                if pos:
                    pos.active_stop_order_id = child_stop_str
                    pos.current_stop_price = sl_price
                    pos.campaign_id = campaign_id
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            except Exception as pos_err:
                logger.debug(f"[OrderRouter] Could not link stop to position: {pos_err}")

        # If broker_order is a Trade instance, store metadata and child trade if in paper ledger
        if isinstance(broker_order, Trade):
            setattr(broker_order, "child_stop_id", child_stop_id)
            if not child_stop_id:
                child_trade = Trade.create_pending_order(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="SELL",
                    order_type="STOP",
                    quantity=quantity,
                    stop_price=sl_price,
                    time_in_force="GTC",
                    parent_trade=broker_order,
                )
                child_stop_id = str(child_trade.id)
                cache.set(f"v5_active_stop_{portfolio.id}_{stock.ticker}", str(child_stop_id), timeout=86400 * 30)

            broker_order.error_message = f"{broker_order.error_message} [CHILD_STOP:{child_stop_id}]".strip()
            broker_order.save(update_fields=["error_message"])

        return {"status": "SUBMITTED", "order": broker_order, "child_stop_id": child_stop_id}
    except Exception as e:
        logger.error(f"[OrderRouter] submit_v5_oto_entry error for {stock.ticker}: {e}")
        if is_deterministic_rejection(e):
            return {"status": "REJECTED", "error": str(e), "child_stop_id": None}
        return {"status": "PENDING_RECONCILIATION", "client_order_id": client_order_id, "error": str(e), "child_stop_id": None}


def execute_tranche_scale_out(
    executor,
    portfolio: Portfolio,
    pos: Any,
    tranche_shares: int,
    tranche_label: str,  # "t1" or "t2"
    new_ratchet_stop: Decimal,
    current_bid: Decimal,
) -> bool:
    """
    Executes a 2-step atomic tranche exit with small-lot (< 3 shares) ratchet support
    and idempotent fill verification before executing an emergency stop rollback.
    """
    original_qty = pos.quantity
    old_stop_id = getattr(pos, "active_stop_order_id", None)
    if not old_stop_id:
        old_stop_id = cache.get(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}")
    if not old_stop_id:
        stop_trade = Trade.objects.filter(
            portfolio=portfolio,
            stock=pos.stock,
            status__in=["PENDING", "SUBMITTED"],
            order_type="STOP",
        ).order_by("-created_at").first()
        if stop_trade and stop_trade.external_order_id:
            old_stop_id = stop_trade.external_order_id

    safe_stop_price = getattr(pos, "current_stop_price", Decimal("0.00")) or Decimal("0.00")
    if current_bid > (new_ratchet_stop * Decimal("1.0015")):
        safe_stop_price = max(safe_stop_price, new_ratchet_stop)

    # Small-Lot Path (< 3 shares where q1 == 0 or q2 == 0): Only ratchet the stop price, do NOT sell 0 shares!
    if tranche_shares <= 0:
        if safe_stop_price > (getattr(pos, "current_stop_price", Decimal("0.00")) or Decimal("0.00")):
            if hasattr(executor, "replace_broker_order") and old_stop_id:
                patch_resp = executor.replace_broker_order(
                    order_id=old_stop_id,
                    new_quantity=original_qty,
                    new_stop_price=safe_stop_price,
                )
                rep_id = getattr(patch_resp, "id", None) or (patch_resp.get("id") if isinstance(patch_resp, dict) else None)
                if patch_resp and rep_id:
                    pos.active_stop_order_id = str(rep_id)
                    pos.current_stop_price = safe_stop_price
                    cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(rep_id), timeout=86400 * 30)
                    cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            else:
                pos.current_stop_price = safe_stop_price
                cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)
                if hasattr(pos, "save"):
                    try:
                        pos.save(update_fields=["current_stop_price"])
                    except Exception:
                        try:
                            pos.save()
                        except Exception:
                            pass
        return True

    tranche_shares = min(tranche_shares, original_qty)
    remaining_shares = max(0, original_qty - tranche_shares)

    # Step 1: PATCH resting stop order quantity (and price if safe)
    # Prevents held-shares race conditions by shrinking resting stop BEFORE dispatching market sell
    new_stop_id = old_stop_id
    if hasattr(executor, "replace_broker_order") and old_stop_id:
        if remaining_shares > 0:
            patch_resp = executor.replace_broker_order(
                order_id=old_stop_id,
                new_quantity=remaining_shares,
                new_stop_price=safe_stop_price,
            )
            rep_id = getattr(patch_resp, "id", None) or (patch_resp.get("id") if isinstance(patch_resp, dict) else None)
            if not patch_resp or not rep_id:
                logger.error(f"[OMS] Stop PATCH failed for {old_stop_id}. Aborting {tranche_label} scale-out to prevent held-shares rejection.")
                return False

            new_stop_id = str(rep_id)
            pos.active_stop_order_id = new_stop_id
            pos.current_stop_price = safe_stop_price
            cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(new_stop_id), timeout=86400 * 30)
            cache.set(f"v5_stop_price_{portfolio.id}_{pos.stock.ticker}", str(safe_stop_price), timeout=86400 * 30)

            # Update Trade record with replacement order ID if mutated
            Trade.objects.filter(portfolio=portfolio, external_order_id=old_stop_id).update(external_order_id=new_stop_id)

            if hasattr(pos, "save"):
                try:
                    pos.save(update_fields=["active_stop_order_id", "current_stop_price"])
                except Exception:
                    try:
                        pos.save()
                    except Exception:
                        pass

            # Step 1B: Poll until matching engine transitions replacement stop to active state
            is_replacement_active = False
            for _ in range(20):
                order_state = executor.get_order_by_id(new_stop_id) if hasattr(executor, "get_order_by_id") else None
                if not order_state:
                    is_replacement_active = True
                    break
                status_val = (getattr(order_state, "status", None) or (order_state.get("status") if isinstance(order_state, dict) else "")).upper().strip()
                if status_val in ["NEW", "REPLACED", "ACCEPTED", "OPEN", "HELD"]:
                    is_replacement_active = True
                    break
                elif status_val in ["REJECTED", "CANCELED", "EXPIRED"]:
                    logger.error(f"[OMS] Replacement stop {new_stop_id} was {status_val}! Aborting {tranche_label} scale-out.")
                    return False
                time.sleep(0.05)

            # If replacement stop is still pending replace/new, abort market sell to avoid 422 held shares rejection
            if hasattr(executor, "get_order_by_id") and not is_replacement_active and order_state:
                status_val = (getattr(order_state, "status", None) or (order_state.get("status") if isinstance(order_state, dict) else "")).upper().strip()
                if "PENDING" in status_val:
                    logger.error(
                        f"[OMS] Replacement stop {new_stop_id} still {status_val} after polling deadline. "
                        f"Aborting {tranche_label} market sell to prevent 422 'held shares' rejection."
                    )
                    return False
        else:
            # 100% scale-out: cancel resting stop order completely
            if hasattr(executor, "cancel_order"):
                try:
                    executor.cancel_order(old_stop_id)
                except Exception as cx_err:
                    logger.warning(f"[OMS] Error cancelling resting stop {old_stop_id} on 100% exit: {cx_err}")

    # Step 2: Dispatch Market Sell for freed tranche shares
    campaign_id = getattr(pos, "campaign_id", f"{portfolio.id}_{pos.stock.ticker}")
    tranche_client_id = f"v5_p{portfolio.id}_c{campaign_id}_{pos.stock.ticker}_{tranche_label}_sell"
    try:
        sell_trade = executor.place_advanced_order(
            portfolio=portfolio,
            stock=pos.stock,
            action="SELL",
            order_type="MARKET",
            quantity=tranche_shares,
            client_order_id=tranche_client_id,
        )
        if not sell_trade:
            raise RuntimeError("Market sell returned None")
        pos.quantity = remaining_shares
        if hasattr(pos, "save"):
            try:
                pos.save(update_fields=["quantity"])
            except Exception:
                try:
                    pos.save()
                except Exception:
                    pass
        return True
    except Exception as sell_err:
        # Step 3: Verify whether the sell actually executed on the broker before rolling back!
        if not is_deterministic_rejection(sell_err):
            existing_sell = executor.get_order_by_client_order_id(tranche_client_id) if hasattr(executor, "get_order_by_client_order_id") else None
            existing_status = (getattr(existing_sell, "status", None) or (existing_sell.get("status") if isinstance(existing_sell, dict) else "")).upper().strip() if existing_sell else ""
            if existing_status in ["FILLED", "PARTIALLY_FILLED", "NEW", "ACCEPTED"]:
                logger.warning(
                    f"[OMS] {tranche_label} sell threw timeout ({sell_err}) but exists on broker ({existing_status}). Skipping rollback."
                )
                pos.quantity = remaining_shares
                if hasattr(pos, "save"):
                    try:
                        pos.save(update_fields=["quantity"])
                    except Exception:
                        try:
                            pos.save()
                        except Exception:
                            pass
                return True

        # Confirmed deterministic rejection: Roll back stop quantity to 100% (original_qty)
        logger.critical(
            f"[OMS] Confirmed {tranche_label} sell failure ({sell_err})! Rolling back stop {new_stop_id} to {original_qty} shares."
        )
        if hasattr(executor, "replace_broker_order") and new_stop_id:
            try:
                rollback_resp = executor.replace_broker_order(
                    order_id=new_stop_id,
                    new_quantity=original_qty,
                    new_stop_price=getattr(pos, "current_stop_price", safe_stop_price),
                )
                rb_id = getattr(rollback_resp, "id", None) or (rollback_resp.get("id") if isinstance(rollback_resp, dict) else None)
                if rollback_resp and rb_id:
                    pos.active_stop_order_id = str(rb_id)
                    cache.set(f"v5_active_stop_{portfolio.id}_{pos.stock.ticker}", str(rb_id), timeout=86400 * 30)
                    if hasattr(pos, "save"):
                        try:
                            pos.save(update_fields=["active_stop_order_id"])
                        except Exception:
                            try:
                                pos.save()
                            except Exception:
                                pass
            except Exception as rollback_err:
                logger.error(
                    f"[OMS] Network timeout or broker failure during emergency stop rollback for {new_stop_id}: {rollback_err}. "
                    "Position stop quantity may be desynchronized with broker."
                )
        return False
