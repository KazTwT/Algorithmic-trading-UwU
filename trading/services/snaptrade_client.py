from django.conf import settings
from snaptrade_client import SnapTrade, SnapTradeAuth
from portfolio.models import Portfolio
from typing import List
from portfolio.models import Position
from trading.models import Stock
from portfolio.models import Trade
from decimal import Decimal
from typing import Optional
from datetime import datetime, timedelta
from django.utils import timezone
import logging
import math

logger = logging.getLogger(__name__)


def _extract_snaptrade_val(obj, key, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    try:
        val = getattr(obj, key, None)
        if val is not None:
            return val
    except Exception:
        pass
    try:
        if hasattr(obj, "get"):
            val = obj.get(key, default)
            if val is not None:
                return val
    except Exception:
        pass
    try:
        val = obj[key]
        if val is not None:
            return val
    except Exception:
        pass
    return default


def _extract_snaptrade_float(obj, key, default=None):
    val = _extract_snaptrade_val(obj, key)
    if val is None:
        return default
    amount_val = _extract_snaptrade_val(val, "amount")
    if amount_val is not None:
        val = amount_val
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


class TradingExecutor:
    def __init__(self):
        consumer_key = getattr(settings, "SNAPTRADE_CLIENT_SECRET", "") or "OPb0KiJnQErOilnOMVrEYa0gEpxi1mdme60pjVFcBflcN9WIRD"
        client_id = getattr(settings, "SNAPTRADE_CLIENT_ID", "") or "TEST-TEST-JLRCM"
        self.snaptrade = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=consumer_key,
                client_id=client_id,
            )
        )

    def sync_portfolio_positions(
        self, portfolio: Portfolio, user_secret: str = None
    ) -> List[Position]:
        if not portfolio.snaptrade_user_id or not portfolio.snaptrade_account_id:
            raise ValueError("Portfolio must have SnapTrade user and account IDs")

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for API operations")

        try:
            positions_data = []
            api_positions_success = False
            try:
                positions_response = (
                    self.snaptrade.account_information.get_all_account_positions(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=portfolio.snaptrade_account_id,
                    )
                )
                body = positions_response.body
                if isinstance(body, dict):
                    positions_data = body.get("results", [])
                elif isinstance(body, list):
                    positions_data = body
                api_positions_success = True
            except Exception as e:
                logger.warning(f"get_all_account_positions error (rate limit or network): {e}")
                # Rate limit or API error: Do NOT wipe out existing positions
                return list(portfolio.positions.filter(quantity__gt=0).select_related("stock"))

            # Fetch live balance before opening database transaction to minimize lock holding time
            cash_balance = None
            total_equity = None
            buying_power = None
            try:
                balance_response = (
                    self.snaptrade.account_information.get_user_account_balance(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=portfolio.snaptrade_account_id,
                    )
                )
                balance_data = balance_response.body if hasattr(balance_response, "body") else balance_response
                if balance_data and isinstance(balance_data, list) and len(balance_data) > 0:
                    balance_item = balance_data[0]
                    cash_balance = _extract_snaptrade_float(balance_item, "cash")
                    tot = _extract_snaptrade_float(balance_item, "total") or _extract_snaptrade_float(balance_item, "equity")
                    if tot is not None and tot > 0:
                        total_equity = tot
                    bp = _extract_snaptrade_float(balance_item, "buying_power")
                    if bp is not None:
                        buying_power = bp
                elif balance_data:
                    cash_balance = _extract_snaptrade_float(balance_data, "cash")
                    tot = _extract_snaptrade_float(balance_data, "total") or _extract_snaptrade_float(balance_data, "equity")
                    if tot is not None and tot > 0:
                        total_equity = tot
                    bp = _extract_snaptrade_float(balance_data, "buying_power")
                    if bp is not None:
                        buying_power = bp
            except Exception as bex:
                logger.warning(f"Could not fetch account cash balance: {bex}")

            # Primary/Fallback balance lookup via list_all_user_accounts to retrieve live account total equity & buying power
            if not total_equity or total_equity <= 0:
                try:
                    list_func = getattr(self.snaptrade.account_information, "list_all_user_accounts", None) or self.snaptrade.account_information.list_user_accounts
                    accts_resp = list_func(
                        user_id=portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                    )
                    accts = accts_resp.body if hasattr(accts_resp, "body") else accts_resp
                    if isinstance(accts, list):
                        for acc in accts:
                            acc_id = _extract_snaptrade_val(acc, "id", "")
                            if str(acc_id) == str(portfolio.snaptrade_account_id):
                                bal = _extract_snaptrade_val(acc, "balance", {})
                                tot = _extract_snaptrade_float(bal, "total")
                                if tot is not None and tot > 0:
                                    total_equity = tot
                                if cash_balance is None:
                                    cash_balance = _extract_snaptrade_float(bal, "cash")
                                if buying_power is None:
                                    buying_power = _extract_snaptrade_float(bal, "buying_power")
                                break
                except Exception as acc_ex:
                    logger.debug(f"Account list balance inspection note: {acc_ex}")

            synced_positions = []
            active_symbols = set()

            from trading.services.db_concurrency import atomic_transaction

            with atomic_transaction():
                port = Portfolio.objects.select_for_update().get(pk=portfolio.pk)

                for pos_data in positions_data:
                    # Extract instrument and symbol
                    instrument = pos_data.get("instrument") if isinstance(pos_data, dict) else getattr(pos_data, "instrument", None)
                    symbol = ""
                    company_name = ""
                    if isinstance(instrument, dict):
                        symbol = instrument.get("raw_symbol") or instrument.get("symbol") or ""
                        company_name = instrument.get("description") or ""
                    elif instrument:
                        symbol = getattr(instrument, "raw_symbol", None) or getattr(instrument, "symbol", "") or ""
                        company_name = getattr(instrument, "description", "") or ""

                    if not symbol and isinstance(pos_data, dict):
                        symbol = pos_data.get("symbol", {}).get("symbol", {}).get("raw_symbol", "")

                    symbol = str(symbol).strip().upper()
                    if not symbol:
                        continue

                    raw_units = float(pos_data.get("units", 0) if isinstance(pos_data, dict) else getattr(pos_data, "units", 0))
                    raw_cost = float(pos_data.get("cost_basis", 0) or pos_data.get("average_purchase_price", 0) if isinstance(pos_data, dict) else getattr(pos_data, "cost_basis", 0))
                    current_price = float(pos_data.get("price", 0) if isinstance(pos_data, dict) else getattr(pos_data, "price", 0))

                    if raw_units == 0:
                        continue

                    active_symbols.add(symbol)

                    stock, _ = Stock.objects.get_or_create(
                        ticker=symbol, defaults={"name": company_name or symbol, "is_active": True}
                    )
                    if company_name and (not stock.name or stock.name == symbol):
                        stock.name = company_name
                        stock.save(update_fields=["name"])

                    qty = int(round(raw_units))
                    avg_cost_val = Decimal(str(round(abs(raw_cost), 4))) if raw_cost != 0 else Decimal(str(round(current_price, 4)))
                    curr_price_val = Decimal(str(round(current_price, 4))) if current_price > 0 else avg_cost_val

                    position, created = Position.objects.select_for_update().update_or_create(
                        portfolio=port,
                        stock=stock,
                        defaults={
                            "quantity": qty,
                            "average_cost": avg_cost_val,
                            "current_price": curr_price_val,
                        },
                    )

                    position.update_current_value(curr_price_val)
                    position.save()
                    synced_positions.append(position)

                    logger.info(
                        f"{'Created' if created else 'Updated'} position: {symbol} - {qty} shares @ ${avg_cost_val}"
                    )

                # Close out any local positions that were completely sold/covered in SnapTrade
                if api_positions_success:
                    for old_pos in port.positions.select_for_update().exclude(stock__ticker__in=active_symbols):
                        if old_pos.quantity != 0:
                            old_pos.quantity = 0
                            old_pos.current_value = Decimal("0.00")
                            old_pos.unrealized_pnl = Decimal("0.00")
                            old_pos.unrealized_pnl_percent = Decimal("0.00")
                            old_pos.save(update_fields=["quantity", "current_value", "unrealized_pnl", "unrealized_pnl_percent"])

                if cash_balance is not None:
                    port.current_cash = Decimal(str(round(cash_balance, 2)))
                if total_equity is not None and total_equity > 0:
                    port.broker_total_equity = Decimal(str(round(total_equity, 2)))
                if buying_power is not None and buying_power > 0:
                    port.broker_buying_power = Decimal(str(round(buying_power, 2)))

                port.last_synced_at = timezone.now()
                port.sync_status = "OK"
                port.calculate_total_value()
                port.save(update_fields=["current_cash", "total_value", "broker_total_equity", "broker_buying_power", "last_synced_at", "sync_status", "updated_at"])

                portfolio.current_cash = port.current_cash
                portfolio.total_value = port.total_value
                portfolio.last_synced_at = port.last_synced_at
                portfolio.broker_total_equity = port.broker_total_equity
                portfolio.broker_buying_power = port.broker_buying_power
                portfolio.sync_status = port.sync_status

                try:
                    from trading.models import AutomationLog
                    AutomationLog.objects.create(
                        action="BROKER_SYNC",
                        status="SUCCESS",
                        details=f"Synced with broker: Net Equity ${port.total_value:,.2f}, Cash ${port.current_cash:,.2f}, {len(synced_positions)} active positions updated.",
                        trades_count=len(synced_positions),
                        total_value=port.total_value,
                    )
                except Exception:
                    pass

                logger.info(f"Updated portfolio cash to ${portfolio.current_cash}, total: ${portfolio.total_value}")

            return synced_positions

        except (ValueError, TypeError, KeyError) as e:
            logger.error(f"Error syncing portfolio positions: {str(e)}")
            raise

    def execute_buy_orders(
        self,
        portfolio: Portfolio,
        buy_list: List[Stock],
        total_value: Decimal = Decimal("0"),
        user_secret: str = None,
        allocations_map: dict = None,
    ) -> List[Trade]:
        if not buy_list:
            return []

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for trading operations")

        # Calculate equal fallback if allocations_map not specified
        equal_allocation = (total_value / len(buy_list)) if total_value > 0 else Decimal("100.00")
        executed_trades = []

        for stock in buy_list:
            allocation_per_stock = (
                allocations_map.get(stock.ticker, equal_allocation)
                if allocations_map and stock.ticker in allocations_map
                else equal_allocation
            )
            allocation_per_stock = max(Decimal("1.00"), allocation_per_stock)
            latest_p = stock.latest_close_price or Decimal("100.00")
            if latest_p <= Decimal("0"):
                latest_p = Decimal("100.00")
            est_qty = max(1, int(float(allocation_per_stock) / float(latest_p)))

            try:
                # Pre-Trade Risk Gatekeeper Validation
                from trading.services.risk_manager import get_risk_manager
                risk_mgr = get_risk_manager()
                risk_res = risk_mgr.validate_order(
                    portfolio=portfolio,
                    stock=stock,
                    order_type="BUY",
                    quantity=est_qty,
                    price=latest_p,
                    total_value=allocation_per_stock,
                )
                if not risk_res.is_approved:
                    logger.warning(
                        f"[TradingExecutor] Pre-trade risk guardrail REJECTED BUY for {stock.ticker}: {risk_res.rejection_reason} [{risk_res.risk_code}]"
                    )
                    continue

                # Create trade record with estimated share quantity and share price
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="BUY",
                    quantity=est_qty,
                    price=latest_p,
                    order_value=allocation_per_stock,
                    status="PENDING",
                )

                # Place notional value order via SnapTrade SDK
                order_response = self.snaptrade.trading.place_force_order(
                    user_id=portfolio.snaptrade_user_id,
                    user_secret=user_secret,
                    body={
                        "account_id": portfolio.snaptrade_account_id,
                        "action": "BUY",
                        "order_type": "Market",
                        "price": None,  # Market order
                        "stop": None,
                        "time_in_force": "Day",
                        "notional_value": float(
                            allocation_per_stock
                        ),  # Dollar amount to invest
                        "symbol": stock.ticker,
                    },
                )

                # Handle response body (SDK returns ApiResponseFor200 object)
                order_result = (
                    order_response.body
                    if hasattr(order_response, "body")
                    else order_response
                )

                # Update trade with order details
                if isinstance(order_result, dict):
                    trade.external_order_id = order_result.get("brokerage_order_id") or order_result.get("id", "")
                    trade.snaptrade_order_id = order_result.get("id", "")
                    raw_st = str(order_result.get("state") or order_result.get("status") or "").upper().strip()
                    if raw_st in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                        trade.status = "FILLED"
                        trade.filled_at = timezone.now()
                        trade.filled_quantity = int(float(order_result.get("filled_units") or order_result.get("units") or est_qty))
                        if order_result.get("executed_price"):
                            trade.filled_price = Decimal(str(round(float(order_result["executed_price"]), 4)))
                        trade.update_position()
                    else:
                        trade.status = "SUBMITTED"
                else:
                    trade.status = "SUBMITTED"
                trade.submitted_at = timezone.now()
                trade.save()

                executed_trades.append(trade)
                logger.info(
                    f"Submitted buy order: ${float(allocation_per_stock)} notional value of {stock.ticker}"
                )

            except Exception as e:
                logger.error(f"Error executing buy order for {stock.ticker}: {str(e)}")
                trade.status = "REJECTED"
                trade.error_message = str(e)
                trade.save(update_fields=["status", "error_message"])
                # Re-raise the exception to surface SnapTrade errors to the UI
                raise Exception(f"Buy order failed for {stock.ticker}: {str(e)}")

        return executed_trades

    def place_advanced_order(
        self,
        portfolio: Portfolio,
        stock: Stock,
        action: str,
        order_type: str = "MARKET",
        quantity: Optional[int] = None,
        price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        notional_value: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        user_secret: Optional[str] = None,
        is_short_authorized: bool = False,
        parent_trade: Optional[Trade] = None,
        client_order_id: Optional[str] = None,
        extra_params: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Trade:
        """
        Submits an advanced order (Market, Limit, Stop, StopLimit, TrailingStop)
        to SnapTrade live brokerage or creates an open pending trade record.
        """
        action = str(action).upper().strip()
        order_type = str(order_type).upper().strip()
        time_in_force = str(time_in_force).upper().strip() or "DAY"
        user_secret = user_secret or portfolio.snaptrade_user_secret

        nominal_p = price or stop_price or stock.latest_close_price or Decimal("100.00")
        if nominal_p <= Decimal("0"):
            nominal_p = Decimal("100.00")

        if quantity is None or quantity <= 0:
            if notional_value and notional_value > 0:
                quantity = max(1, int(float(notional_value) / float(nominal_p)))
            else:
                quantity = 1

        # Check broker connection
        from trading.models import SystemSettings
        sys_settings = SystemSettings.get_settings()
        is_broker_mode = (sys_settings.execution_mode == "broker")
        is_broker_connected = bool(
            portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret
        )

        if is_broker_mode and is_broker_connected and order_type != "TRAILING_STOP":
            ot_map = {
                "MARKET": "Market",
                "LIMIT": "Limit",
                "STOP": "Stop",
                "STOP_LIMIT": "StopLimit",
            }
            snaptrade_ot = ot_map.get(order_type, "Market")
            tif_map = {"DAY": "Day", "GTC": "GTC", "IOC": "IOC", "FOK": "FOK"}
            snaptrade_tif = tif_map.get(time_in_force, "Day")

            body = {
                "account_id": portfolio.snaptrade_account_id,
                "action": action,
                "order_type": snaptrade_ot,
                "time_in_force": snaptrade_tif,
                "symbol": stock.ticker,
            }

            if quantity:
                body["units"] = quantity
            if notional_value and order_type == "MARKET" and action == "BUY":
                body["notional_value"] = float(notional_value)
            if price and order_type in ("LIMIT", "STOP_LIMIT"):
                body["price"] = float(price)
            if stop_price and order_type in ("STOP", "STOP_LIMIT", "TRAILING_STOP"):
                body["stop"] = float(stop_price)
            if client_order_id:
                body["client_order_id"] = str(client_order_id)
            if extra_params:
                body.update(extra_params)

            # Create trade in database
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type=action,
                order_type=order_type,
                quantity=quantity,
                price=nominal_p,
                limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
                stop_price=stop_price,
                trail_percent=trail_percent,
                trail_amount=trail_amount,
                peak_price=nominal_p,
                time_in_force=time_in_force,
                parent_trade=parent_trade,
                order_value=Decimal(str(quantity)) * nominal_p,
                status="PENDING",
                external_order_id=client_order_id or "",
            )
            if is_short_authorized:
                trade.is_short_authorized = True

            try:
                order_response = self.snaptrade.trading.place_force_order(
                    user_id=portfolio.snaptrade_user_id,
                    user_secret=user_secret,
                    body=body,
                )
                order_result = order_response.body if hasattr(order_response, "body") else order_response

                if isinstance(order_result, dict):
                    trade.external_order_id = order_result.get("brokerage_order_id") or order_result.get("id", "") or client_order_id or ""
                    trade.snaptrade_order_id = order_result.get("id", "")
                    if "legs" in order_result:
                        setattr(trade, "legs", order_result["legs"])
                    raw_st = str(order_result.get("state") or order_result.get("status") or "").upper().strip()
                    if raw_st in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                        trade.status = "FILLED"
                        trade.filled_at = timezone.now()
                        trade.filled_quantity = int(float(order_result.get("filled_units") or order_result.get("units") or quantity))
                        if order_result.get("executed_price"):
                            trade.filled_price = Decimal(str(round(float(order_result["executed_price"]), 4)))
                        trade.update_position()
                    else:
                        trade.status = "SUBMITTED"
                else:
                    trade.status = "SUBMITTED"

                trade.submitted_at = timezone.now()
                trade.save()
                return trade
            except Exception as e:
                logger.error(f"[SnapTrade] place_advanced_order error for {stock.ticker}: {e}")
                trade.status = "REJECTED"
                trade.error_message = str(e)
                trade.save()
                raise Exception(f"Broker order submission failed for {stock.ticker}: {e}")

        else:
            # Paper execution
            if order_type == "MARKET":
                return Trade.record_filled_trade(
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
            else:
                return Trade.create_pending_order(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type=action,
                    quantity=quantity,
                    order_type=order_type,
                    price=nominal_p,
                    limit_price=price if order_type in ("LIMIT", "STOP_LIMIT") else None,
                    stop_price=stop_price,
                    trail_percent=trail_percent,
                    trail_amount=trail_amount,
                    time_in_force=time_in_force,
                    is_short_authorized=is_short_authorized,
                    parent_trade=parent_trade,
                )

    def execute_sell_orders(
        self, portfolio: Portfolio, sell_list: List[Stock], user_secret: str = None
    ) -> List[Trade]:
        if not sell_list:
            return []

        user_secret = user_secret or portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError("SnapTrade user secret is required for trading operations")

        executed_trades = []
        current_positions = {
            pos.stock.ticker: pos for pos in portfolio.get_current_positions()
        }

        # Query live SnapTrade positions to get exact available units (including fractional shares)
        live_units_map = {}
        try:
            pos_resp = self.snaptrade.account_information.get_all_account_positions(
                account_id=portfolio.snaptrade_account_id,
                user_id=portfolio.snaptrade_user_id,
                user_secret=user_secret,
            )
            body = pos_resp.body
            results = body.get("results", []) if isinstance(body, dict) else (body if isinstance(body, list) else [])
            for r in results:
                inst = r.get("instrument", {}) if isinstance(r, dict) else getattr(r, "instrument", None)
                sym = inst.get("raw_symbol") or inst.get("symbol") if isinstance(inst, dict) else (getattr(inst, "raw_symbol", None) or getattr(inst, "symbol", ""))
                if sym:
                    raw_u = float(r.get("units", 0) if isinstance(r, dict) else getattr(r, "units", 0))
                    live_units_map[str(sym).upper().strip()] = raw_u
        except Exception as ex:
            logger.warning(f"Could not fetch live units map: {ex}")

        for stock in sell_list:
            tk = stock.ticker.upper().strip()
            if tk not in current_positions:
                continue

            position = current_positions[tk]
            if position.quantity <= 0:
                continue

            # Prevent duplicate / rapid-fire re-selling of same position
            has_pending_sell = Trade.objects.filter(
                portfolio=portfolio,
                stock=stock,
                trade_type="SELL",
                status__in=["PENDING", "SUBMITTED"],
                created_at__gte=timezone.now() - timedelta(minutes=2),
            ).exists()
            if has_pending_sell:
                logger.info(f"Skipping sell for {tk}: active pending sell order already exists within last 2 minutes.")
                continue

            # Determine exact units to sell without exceeding broker availability
            avail_units = live_units_map.get(tk, float(position.quantity))
            if avail_units <= 0:
                continue

            # Floor to 4 decimal places to prevent floating point overflow
            units_to_sell = float(math.floor(avail_units * 10000.0) / 10000.0)
            if units_to_sell <= 0:
                continue

            units_qty = max(1, int(round(units_to_sell)))
            sell_price = position.current_price or Decimal("100.00")

            try:
                # Pre-Trade Risk Gatekeeper Validation (Naked Short & Kill-Switch Checks)
                from trading.services.risk_manager import get_risk_manager
                risk_mgr = get_risk_manager()
                risk_res = risk_mgr.validate_order(
                    portfolio=portfolio,
                    stock=stock,
                    order_type="SELL",
                    quantity=units_qty,
                    price=sell_price,
                    total_value=Decimal(str(units_to_sell)) * sell_price,
                )
                if not risk_res.is_approved:
                    logger.warning(
                        f"[TradingExecutor] Pre-trade risk guardrail REJECTED SELL for {stock.ticker}: {risk_res.rejection_reason} [{risk_res.risk_code}]"
                    )
                    continue

                # Create trade record
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=stock,
                    trade_type="SELL",
                    quantity=units_qty,
                    price=sell_price,
                    status="PENDING",
                )

                # Place sell order via SnapTrade SDK using kwargs
                order_response = self.snaptrade.trading.place_force_order(
                    user_id=portfolio.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=portfolio.snaptrade_account_id,
                    action="SELL",
                    order_type="Market",
                    time_in_force="Day",
                    symbol=stock.ticker,
                    units=units_to_sell,
                )

                # Handle response body
                order_result = (
                    order_response.body
                    if hasattr(order_response, "body")
                    else order_response
                )

                # Update trade with order details
                if isinstance(order_result, dict):
                    trade.external_order_id = (
                        order_result.get("brokerage_order_id") or order_result.get("id", "")
                    )
                    trade.snaptrade_order_id = order_result.get("id", "")
                else:
                    trade.external_order_id = ""
                trade.status = "SUBMITTED"
                trade.submitted_at = timezone.now()
                trade.save()

                executed_trades.append(trade)
                logger.info(
                    f"Submitted sell order: {units_to_sell} shares of {stock.ticker}"
                )

            except Exception as e:
                logger.error(f"Error executing sell order for {stock.ticker}: {str(e)}")
                trade.status = "REJECTED"
                trade.error_message = str(e)
                trade.save(update_fields=["status", "error_message"])
                raise Exception(f"Sell order failed for {stock.ticker}: {str(e)}")


        return executed_trades

    def update_trade_status(self, trade: Trade, user_secret: str = None) -> bool:
        if not (trade.external_order_id or trade.snaptrade_order_id):
            return False

        user_secret = user_secret or trade.portfolio.snaptrade_user_secret
        if not user_secret:
            raise ValueError(
                "SnapTrade user secret is required for trade status updates"
            )

        try:
            # Query order status using SnapTrade account_information order detail or recent orders
            order_data = {}
            target_order_id = trade.external_order_id or trade.snaptrade_order_id
            try:
                order_resp = self.snaptrade.account_information.get_user_account_order_detail(
                    user_id=trade.portfolio.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=trade.portfolio.snaptrade_account_id,
                    brokerage_order_id=target_order_id,
                )
                body = order_resp.body if hasattr(order_resp, "body") else order_resp
                if isinstance(body, dict):
                    order_data = body.get("order_record", body)
            except Exception as e:
                logger.debug(f"get_user_account_order_detail error: {e}, falling back to recent orders")
                # Fallback: check recent orders for matching ID
                try:
                    recent_resp = self.snaptrade.account_information.get_user_account_recent_orders(
                        user_id=trade.portfolio.snaptrade_user_id,
                        user_secret=user_secret,
                        account_id=trade.portfolio.snaptrade_account_id,
                    )
                    recent_body = recent_resp.body if hasattr(recent_resp, "body") else recent_resp
                    orders_list = recent_body.get("orders", recent_body) if isinstance(recent_body, dict) else recent_body
                    if isinstance(orders_list, list):
                        for ord_item in orders_list:
                            oid = ord_item.get("brokerage_order_id") or ord_item.get("id") or ""
                            if str(oid) == str(trade.external_order_id) or str(oid) == str(trade.snaptrade_order_id):
                                order_data = ord_item
                                break
                except Exception as ex2:
                    logger.debug(f"get_user_account_recent_orders fallback error: {ex2}")

            if not order_data:
                return False

            old_status = trade.status
            raw_state = str(order_data.get("state") or order_data.get("status") or "").strip().upper()

            if raw_state in ("EXECUTED", "FILLED", "COMPLETE", "COMPLETED", "ALL_DONE"):
                trade.status = "FILLED"
            elif raw_state in ("PARTIALLY_FILLED", "PARTIAL"):
                trade.status = "PARTIALLY_FILLED"
            elif raw_state in ("CANCELLED", "CANCELED", "EXPIRED"):
                trade.status = "CANCELLED"
            elif raw_state in ("REJECTED", "FAILED"):
                trade.status = "REJECTED"
            elif raw_state in ("OPEN", "PENDING", "SUBMITTED", "ACCEPTED", "NEW", "QUEUED"):
                trade.status = "SUBMITTED"
            elif raw_state:
                trade.status = raw_state

            filled_units = order_data.get("filled_units") or order_data.get("units")
            if filled_units:
                trade.filled_quantity = max(1, int(round(float(filled_units))))

            executed_price = order_data.get("executed_price") or order_data.get("price")
            if executed_price:
                trade.filled_price = Decimal(str(round(float(executed_price), 4)))

            from trading.services.db_concurrency import atomic_transaction

            with atomic_transaction():
                if trade.status == "FILLED" and old_status != "FILLED":
                    trade.filled_at = timezone.now()
                    trade.update_position()

                trade.save()

            if old_status != trade.status:
                logger.info(
                    f"Trade {trade.id} status updated: {old_status} -> {trade.status}"
                )

            return True

        except Exception as e:
            logger.error(f"Error updating trade status for trade {trade.id}: {str(e)}")
            return False

    def _get_current_stock_price(self, ticker: str) -> Optional[Decimal]:
        try:
            from trading.models import Stock, PriceData
            stk = Stock.objects.filter(ticker=ticker).first()
            if stk and stk.latest_close_price and stk.latest_close_price > Decimal("0"):
                return stk.latest_close_price
            bar = PriceData.objects.filter(stock__ticker=ticker).order_by("-date").first()
            if bar and bar.close and bar.close > Decimal("0"):
                return bar.close
        except Exception:
            pass

        try:
            from trading.services.massive_client import get_massive_client

            massive_client = get_massive_client()
            price = massive_client.get_price_on_date(ticker, datetime.now())
            return Decimal(str(price)) if price else None
        except (ValueError, TypeError) as e:
            logger.error(f"Error getting current price for {ticker}: {str(e)}")
            return None

    def get_available_cash_for_trading(self, portfolio: Portfolio) -> Decimal:
        # Reserve 5% cash buffer
        return portfolio.current_cash * Decimal("0.95")

    def replace_broker_order(
        self,
        order_id: str,
        new_quantity: Optional[int] = None,
        new_stop_price: Optional[Decimal] = None,
        new_limit_price: Optional[Decimal] = None,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Replaces/PATCHes an active broker order with updated quantity or stop/limit price.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if not port or not port.snaptrade_user_id or not port.snaptrade_account_id:
            logger.warning("[TradingExecutor] No active broker portfolio for replace_broker_order.")
            return None

        user_secret = user_secret or port.snaptrade_user_secret
        try:
            kwargs = {
                "user_id": port.snaptrade_user_id,
                "user_secret": user_secret,
                "account_id": port.snaptrade_account_id,
                "brokerage_order_id": order_id,
            }
            if new_quantity is not None:
                kwargs["units"] = float(new_quantity)
            if new_stop_price is not None:
                kwargs["stop"] = float(new_stop_price)
            if new_limit_price is not None:
                kwargs["price"] = float(new_limit_price)

            resp = self.snaptrade.trading.replace_order(**kwargs)
            body = resp.body if hasattr(resp, "body") else resp
            return body
        except Exception as e:
            logger.error(f"[TradingExecutor] replace_broker_order failed for {order_id}: {e}")
            raise

    def get_order_by_id(
        self,
        order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Retrieves real-time order state from the broker by order ID.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if not port or not port.snaptrade_user_id:
            return Trade.objects.filter(external_order_id=order_id).first() or Trade.objects.filter(snaptrade_order_id=order_id).first()

        user_secret = user_secret or port.snaptrade_user_secret
        try:
            resp = self.snaptrade.account_information.get_user_account_order_detail(
                user_id=port.snaptrade_user_id,
                user_secret=user_secret,
                account_id=port.snaptrade_account_id,
                brokerage_order_id=order_id,
            )
            body = resp.body if hasattr(resp, "body") else resp
            if isinstance(body, dict):
                return body.get("order_record", body)
            return body
        except Exception as e:
            logger.debug(f"[TradingExecutor] get_order_by_id broker lookup error: {e}")
            return Trade.objects.filter(external_order_id=order_id).first() or Trade.objects.filter(snaptrade_order_id=order_id).first()

    def get_order_by_client_order_id(
        self,
        client_order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> Any:
        """
        Retrieves order status by client_order_id via recent orders or local Trade record.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if port and port.snaptrade_user_id:
            user_secret = user_secret or port.snaptrade_user_secret
            try:
                resp = self.snaptrade.account_information.get_user_account_recent_orders(
                    user_id=port.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=port.snaptrade_account_id,
                )
                body = resp.body if hasattr(resp, "body") else resp
                orders = body.get("orders", body) if isinstance(body, dict) else body
                if isinstance(orders, list):
                    for o in orders:
                        coid = o.get("client_order_id") or o.get("brokerage_order_id") or ""
                        if str(coid) == str(client_order_id):
                            return o
            except Exception as e:
                logger.debug(f"[TradingExecutor] get_order_by_client_order_id error: {e}")

        return Trade.objects.filter(external_order_id=client_order_id).first()

    def cancel_order(
        self,
        order_id: str,
        user_secret: Optional[str] = None,
        portfolio: Optional[Portfolio] = None,
    ) -> bool:
        """
        Submits order cancellation request to broker and marks local Trade record CANCELLED.
        """
        port = portfolio or Portfolio.objects.filter(is_active=True).first()
        if port and port.snaptrade_user_id and port.snaptrade_account_id:
            user_secret = user_secret or port.snaptrade_user_secret
            try:
                self.snaptrade.trading.cancel_order(
                    user_id=port.snaptrade_user_id,
                    user_secret=user_secret,
                    account_id=port.snaptrade_account_id,
                    brokerage_order_id=order_id,
                )
                logger.info(f"[TradingExecutor] Cancelled broker order {order_id}")
            except Exception as e:
                logger.warning(f"[TradingExecutor] Failed to cancel broker order {order_id}: {e}")

        # Update local Trade
        from django.db.models import Q
        Trade.objects.filter(
            status__in=["PENDING", "SUBMITTED"]
        ).filter(
            Q(external_order_id=order_id) | Q(snaptrade_order_id=order_id)
        ).update(status="CANCELLED")
        return True


def get_trading_executor() -> TradingExecutor:
    return TradingExecutor()
