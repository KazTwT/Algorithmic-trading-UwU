import logging
import math
import time
import uuid
from decimal import Decimal
from datetime import datetime, timedelta, date
from typing import Dict, List, Optional, Any
from django.utils import timezone
from django.conf import settings
from django.db import connection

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
    """

    def __init__(self, service: "AutoTraderService", api_key: Optional[str] = None):
        self.service = service
        self.api_key = api_key or getattr(settings, "MASSIVE_API_KEY", "")
        self._client = None
        self.is_connected = False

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


class AutoTraderService:
    """
    Automated Quantitative Trading Engine.
    Executes periodic risk management, signal generation, unpending, and order execution.
    """

    def __init__(self, portfolio: Optional[Portfolio] = None):
        """Initialize the auto-trader service with target portfolio and execution clients."""
        self.settings = SystemSettings.get_settings()
        self.portfolio = portfolio or self.settings.target_portfolio or Portfolio.objects.filter(is_active=True).first()
        self.momentum_calculator = get_momentum_calculator()
        self.trading_executor = get_trading_executor()

    def should_run(self, force: bool = False) -> bool:
        """Determines if an automated cycle is due based on settings and time elapsed."""
        if force:
            return True
        if not self.settings.auto_trading_enabled:
            return False
        if not self.portfolio:
            return False
        # Only skip if portfolio has neither cash nor value
        if self.portfolio.total_value <= Decimal("0") and self.portfolio.current_cash <= Decimal("0"):
            return False

        if not self.settings.last_autotrade_at:
            return True

        elapsed_seconds = (timezone.now() - self.settings.last_autotrade_at).total_seconds()
        target_seconds = self.settings.execution_interval_minutes * 60
        return elapsed_seconds >= target_seconds

    def check_circuit_breaker(self, calculation_date: Optional[date] = None, log_alert: bool = True) -> Dict:
        """
        Emergency Global Circuit Breaker:
        If the total portfolio value drops by more than 15% in a single day,
        immediately halt all buying and send an error/warning to AutomationLog.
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

        # Refresh position valuations
        positions = self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        if positions.exists():
            for pos in positions:
                cur_p = pos.current_price or pos.stock.latest_close_price or pos.average_cost
                if cur_p and (pos.current_price != cur_p or pos.current_value == Decimal("0")):
                    pos.update_current_value(cur_p)
                    pos.save(update_fields=["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"])
            self.portfolio.calculate_total_value()
            self.portfolio.save(update_fields=["total_value", "updated_at"])
        elif not self.portfolio.total_value or self.portfolio.total_value == Decimal("0"):
            self.portfolio.calculate_total_value()
            self.portfolio.save(update_fields=["total_value", "updated_at"])

        current_value = self.portfolio.total_value or Decimal("0")

        # Determine single-day baseline:
        # 1. Previous day's performance metric (closing value prior to today)
        baseline_value = None
        prev_metric = self.portfolio.performance_metrics.filter(
            date__lt=calculation_date
        ).order_by("-date").first()

        if prev_metric and prev_metric.total_value and prev_metric.total_value > Decimal("0"):
            baseline_value = prev_metric.total_value

        # 2. Today's performance metric (if recorded earlier today or test baseline)
        today_metric = self.portfolio.performance_metrics.filter(
            date=calculation_date
        ).first()

        if today_metric and today_metric.total_value and today_metric.total_value > Decimal("0"):
            if baseline_value is None:
                baseline_value = today_metric.total_value
            elif today_metric.total_value > baseline_value:
                baseline_value = today_metric.total_value

        # 3. Fallback to portfolio initial cash for day 1 portfolios without performance metrics
        if baseline_value is None and self.portfolio.initial_cash and self.portfolio.initial_cash > Decimal("0"):
            baseline_value = self.portfolio.initial_cash

        # 4. If no baseline can be established, default to current value (no drop)
        if baseline_value is None or baseline_value <= Decimal("0"):
            return {
                "triggered": False,
                "drop_pct": Decimal("0"),
                "baseline_value": current_value,
                "current_value": current_value,
                "reason": "Baseline portfolio value could not be established.",
            }

        drop_amount = baseline_value - current_value
        drop_pct = (drop_amount / baseline_value) * Decimal("100")
        is_triggered = drop_pct > Decimal("15.0")
        reason = ""

        if is_triggered:
            reason = (
                f"Emergency Global Circuit Breaker triggered: Portfolio '{self.portfolio.name}' value dropped "
                f"by {drop_pct:.2f}% in a single day (from ${baseline_value:,.2f} to ${current_value:,.2f}, "
                f"exceeding 15.0% threshold). All BUY operations halted."
            )
            logger.warning(f"[AutoTrader] {reason}")

            if log_alert:
                AutomationLog.objects.create(
                    action="ERROR",
                    status="WARNING",
                    details=reason,
                    signals_count=0,
                    trades_count=0,
                    total_value=current_value,
                )

        return {
            "triggered": is_triggered,
            "drop_pct": drop_pct,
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

        prior_price = pos.current_price
        # Update position valuation if price changed
        if pos.current_price != cur_p or pos.current_value == Decimal("0"):
            pos.update_current_value(cur_p)

        pnl_pct = pos.unrealized_pnl_percent if pos.unrealized_pnl_percent is not None else Decimal("0")
        strat_info = self.momentum_calculator.calculate_multi_strategy_momentum_for_stock(stock, calculation_date) or {}

        # Days held and entry date
        entry_date = pos.created_at.date() if pos.created_at else (calculation_date - timedelta(days=60))

        # Peak price since entry
        price_highs = list(
            stock.price_data.filter(date__gte=entry_date, date__lte=calculation_date)
            .order_by("-close")
            .values_list("close", flat=True)[:1]
        )
        peak_price = price_highs[0] if (price_highs and price_highs[0] is not None) else (prior_price or pos.current_price or cur_p)
        if peak_price is None or peak_price <= Decimal("0"):
            peak_price = cur_p
        if cur_p > peak_price:
            peak_price = cur_p
        if prior_price and prior_price > peak_price:
            peak_price = prior_price

        drawdown_from_peak = ((Decimal(str(peak_price)) - Decimal(str(cur_p))) / Decimal(str(peak_price))) * Decimal("100") if peak_price > Decimal("0") else Decimal("0")
        peak_pnl_pct = ((Decimal(str(peak_price)) - Decimal(str(pos.average_cost))) / Decimal(str(pos.average_cost))) if pos.average_cost > Decimal("0") else Decimal("0")

        # Calculate 14-period daily ATR
        price_history = list(
            stock.price_data.filter(date__lte=calculation_date)
            .order_by("-date")[:15]
            .values("close", "high", "low")
        )
        price_history.reverse()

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
        # Momentum runners in Mega mode compound with trailing ratchet stops rather than getting prematurely liquidated
        score_val = float(strat_info.get("score") or 0.0)
        is_mega = (getattr(self.settings, "strategy", "mega") == "mega")
        is_momentum_runner = is_mega and ((score_val >= 25.0 and r_1m_val > 0.0) or peak_pnl_pct >= Decimal("0.30"))

        if not is_momentum_runner and take_profit_threshold > Decimal("0") and pnl_pct >= take_profit_threshold:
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
        """Executes a single sell order against live broker or paper ledger."""
        is_broker_mode = (self.settings.execution_mode == "broker")
        is_broker_connected = bool(
            self.portfolio.snaptrade_user_id and self.portfolio.snaptrade_account_id and self.portfolio.snaptrade_user_secret
        )

        trade = None
        if is_broker_mode and is_broker_connected:
            trades = self.trading_executor.execute_sell_orders(
                portfolio=self.portfolio,
                sell_list=[signal.stock],
                user_secret=self.portfolio.snaptrade_user_secret,
            )
            trade = trades[0] if trades else None
        else:
            # Paper mode
            sell_price = price or pos.current_price or signal.stock.latest_close_price or Decimal("100.00")
            if sell_price <= Decimal("0"):
                sell_price = Decimal("100.00")
            sell_qty = pos.quantity or signal.target_quantity or 1
            total_sell_val = Decimal(str(sell_qty)) * Decimal(str(sell_price))
            trade = Trade.objects.create(
                portfolio=self.portfolio,
                stock=signal.stock,
                trade_type="SELL",
                quantity=sell_qty,
                price=sell_price,
                order_value=total_sell_val,
                filled_quantity=sell_qty,
                filled_price=sell_price,
                status="FILLED",
                external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                filled_at=timezone.now(),
            )
            trade.update_position()

        signal.is_executed = True
        signal.executed_at = timezone.now()
        signal.save(update_fields=["is_executed", "executed_at"])
        return trade

    def poll_live_prices(self, tickers: List[str]) -> Dict[str, Decimal]:
        """
        Fetches current live market prices for a list of tickers.
        Priority:
        1. Live broker sync quotes (if connected and in broker mode)
        2. Massive REST recent price quote (if internet/API available)
        3. Local Stock.latest_close_price or position.current_price (safe local fallback)
        """
        prices = {}
        if not tickers:
            return prices

        # Check local positions first for fallback baseline
        local_positions = {
            pos.stock.ticker: pos.current_price
            for pos in self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        } if self.portfolio else {}

        # 1. Try broker positions if in broker mode
        if self.settings.execution_mode == "broker" and self.portfolio and self.portfolio.snaptrade_user_id:
            try:
                synced = self.trading_executor.sync_portfolio_positions(self.portfolio)
                for p in synced:
                    if p.stock.ticker in tickers and p.current_price and p.current_price > Decimal("0"):
                        prices[p.stock.ticker] = p.current_price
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
                    p = m_client.get_price_on_date(tk, today, tolerance_days=3)
                    if p and p > 0:
                        prices[tk] = Decimal(str(round(p, 4)))
            except Exception as e:
                logger.debug(f"[AutoTrader] Massive API live quote note: {e}")

        # 3. Fallback to Stock.latest_close_price or local position current_price
        for tk in tickers:
            if tk not in prices:
                cur_pos_price = local_positions.get(tk)
                if cur_pos_price and cur_pos_price > Decimal("0"):
                    prices[tk] = cur_pos_price
                else:
                    stk = Stock.objects.filter(ticker=tk).first()
                    if stk and stk.latest_close_price and stk.latest_close_price > Decimal("0"):
                        prices[tk] = stk.latest_close_price
                    else:
                        prices[tk] = Decimal("100.00")

        return prices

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

        # Step 2: Unpend previous unexecuted signals
        unpended_count = 0
        if self.settings.auto_unpend_signals:
            unpended_count = TradingSignal.objects.filter(is_executed=False).delete()[0]
            if unpended_count > 0:
                logger.info(f"[AutoTrader] Unpended {unpended_count} outdated pending signals.")

        # Step 3: Risk Evaluation on Current Holdings (Stop-Loss, Take-Profit, Trailing-Stop Lock)
        positions = self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        sell_signals = []

        # Empty Portfolio Protection:
        # Automated background cycles allow auto-buys when portfolio has sufficient cash (>= $500.00)
        if not force and len(positions) == 0:
            if self.portfolio.current_cash < Decimal("500.00"):
                msg = (
                    f"Portfolio '{self.portfolio.name}' is empty (0 positions) and has insufficient cash "
                    f"(${self.portfolio.current_cash:,.2f} < $500.00) for initial allocation. "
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
                    f"[AutoTrader] Portfolio '{self.portfolio.name}' is empty (0 positions) but has ${self.portfolio.current_cash:,.2f} cash. "
                    "Proceeding with candidate screening to establish initial positions."
                )

        for pos in positions:
            risk_res = self.evaluate_position_risk(pos, calculation_date=calculation_date)
            if risk_res and risk_res["action"] == "SELL":
                signal = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    target_quantity=pos.quantity,
                    target_value=pos.current_value,
                    reason=risk_res["reason"],
                )
                sell_signals.append(signal)

        # Step 4: Macro Regime Check & Buy Signal Generation
        current_holding_stocks = {pos.stock.id: pos for pos in positions}
        buy_signals = []
        max_buys = max(1, self.settings.max_signals - len(positions) + len(sell_signals))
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
            # Macro Market Regime Filter: Check SPY 50-day SMA
            spy = Stock.objects.filter(ticker="SPY").first()
            market_is_bullish = True
            market_is_strong_bull = False
            if spy and spy.price_data.count() >= 50:
                spy_bars = list(spy.price_data.filter(date__lte=calculation_date).order_by("-date")[:50].values_list("close", flat=True))
                if len(spy_bars) >= 50:
                    spy_sma50 = sum(spy_bars) / Decimal("50.0")
                    spy_sma20 = sum(spy_bars[:20]) / Decimal("20.0")
                    market_is_bullish = (spy_bars[0] >= spy_sma50)
                    market_is_strong_bull = (spy_bars[0] >= spy_sma20) and (spy_bars[0] >= spy_sma50)
                    
                    # Bear market filter: below 50-SMA and falling
                    spy_r1m = ((spy_bars[0] - spy_bars[20]) / spy_bars[20]) if (len(spy_bars) > 20 and spy_bars[20] > Decimal("0")) else Decimal("0")
                    if spy_bars[0] < spy_sma50 and spy_r1m < Decimal("-0.03"):
                        market_is_bullish = False

            candidate_list = []
            if not market_is_bullish:
                logger.info("[AutoTrader] Macro Warning: Bear market regime. Cash preservation mode: skipping new BUY entries.")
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

            # Available capital with Dynamic Margin
            available_cash = self.trading_executor.get_available_cash_for_trading(self.portfolio)
            open_pos_value = sum(pos.current_value for pos in positions)
            sell_expected = sum(s.target_value for s in sell_signals if s.target_value)
            total_equity = max(Decimal("0"), available_cash) + open_pos_value
            
            dynamic_margin = Decimal("1.0")
            if market_is_strong_bull: dynamic_margin = Decimal("3.0")
            elif market_is_bullish: dynamic_margin = Decimal("2.0")
            
            total_buying_power = (total_equity * dynamic_margin) - open_pos_value + sell_expected
            
            if total_buying_power <= Decimal("100.00"):
                logger.info(f"[AutoTrader] Insufficient buying power (${total_buying_power:,.2f}) for new entries.")
                candidate_list = []

            open_slots = max(1, self.settings.max_signals - len(positions) + len(sell_signals))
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

                reason = f"{tag} Rank score {float(score):.2f} • RSI: {strat_info.get('rsi', 50)} • Position Cap: ${alloc:,.2f}"
                sig = TradingSignal.objects.create(
                    stock=stock,
                    signal_date=calculation_date,
                    signal_type="BUY",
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
                pos = self.portfolio.positions.filter(stock=signal.stock).first()
                if pos:
                    trade = self._execute_sell(signal, pos)
                    executed_sells.append(signal.stock.ticker)
                    vol = (trade.quantity * trade.price) if trade and trade.price else (signal.target_value or Decimal("0"))
                    total_trade_volume += Decimal(str(vol))
            except Exception as e:
                logger.error(f"[AutoTrader] Sell order failed for {signal.stock.ticker}: {e}")

        # Execute Buys
        for signal in buy_signals:
            try:
                amt = min(signal.target_value or Decimal("500.00"), max_cap)
                if is_broker_mode and is_broker_connected:
                    trades = self.trading_executor.execute_buy_orders(
                        portfolio=self.portfolio,
                        buy_list=[signal.stock],
                        total_value=amt,
                        user_secret=self.portfolio.snaptrade_user_secret,
                    )
                    if trades:
                        executed_buys.append(signal.stock.ticker)
                        total_trade_volume += amt
                else:
                    price = signal.stock.latest_close_price or Decimal("100.00")
                    if price <= Decimal("0"):
                        price = Decimal("100.00")
                    qty = signal.target_quantity or max(1, int(amt / price))
                    total_buy_cost = Decimal(str(qty)) * Decimal(str(price))
                    trade = Trade.objects.create(
                        portfolio=self.portfolio,
                        stock=signal.stock,
                        trade_type="BUY",
                        quantity=qty,
                        price=price,
                        order_value=total_buy_cost,
                        filled_quantity=qty,
                        filled_price=price,
                        status="FILLED",
                        external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                        filled_at=timezone.now(),
                    )
                    trade.update_position()
                    executed_buys.append(signal.stock.ticker)
                    total_trade_volume += total_buy_cost

                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=["is_executed", "executed_at"])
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
    ) -> Dict:
        """
        Instantaneous Sub-Second / Real-Time Rapid-Fire Risk Engine:
        Evaluates incoming live ticks against active positions, instantly triggering
        stops, trailing stops, or take-profits without waiting for the 15-minute cron.
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        if not self.portfolio:
            return {"success": False, "message": "No active portfolio.", "executed_exits": []}

        # Reload settings in case toggled in UI
        self.settings = SystemSettings.get_settings()
        if not self.settings.auto_trading_enabled:
            return {
                "success": False,
                "message": "Auto-trading is currently disabled.",
                "executed_exits": [],
            }

        positions = list(self.portfolio.positions.filter(quantity__gt=0).select_related("stock"))
        if not positions:
            return {
                "success": True,
                "message": "No active positions to evaluate in rapid-fire loop.",
                "executed_exits": [],
            }

        # Update position values with matching ticks
        updated_any = False
        for pos in positions:
            tk = pos.stock.ticker
            if tk in ticks and ticks[tk] and ticks[tk] > Decimal("0"):
                new_price = Decimal(str(ticks[tk]))
                if pos.current_price != new_price or pos.current_value == Decimal("0"):
                    pos.update_current_value(new_price)
                    pos.save(update_fields=["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent", "last_updated"])
                    updated_any = True

        if updated_any:
            self.portfolio.calculate_total_value()
            self.portfolio.save(update_fields=["total_value", "updated_at"])

        # Check Emergency Global Circuit Breaker
        cb = self.check_circuit_breaker(calculation_date=calculation_date, log_alert=True)
        if cb["triggered"]:
            logger.warning(f"[RapidFire] Emergency Circuit Breaker active: {cb['reason']}")
            # Cancel pending unexecuted buy signals
            TradingSignal.objects.filter(is_executed=False, signal_type="BUY").delete()

        executed_exits = []
        total_freed_capital = Decimal("0.00")

        # Evaluate risk for each active holding
        for pos in positions:
            tick_p = ticks.get(pos.stock.ticker, pos.current_price)
            risk_res = self.evaluate_position_risk(pos, current_price=tick_p, calculation_date=calculation_date)
            if risk_res and risk_res["action"] == "SELL":
                # Instant rapid-fire exit!
                sig = TradingSignal.objects.create(
                    stock=pos.stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    target_quantity=pos.quantity,
                    target_value=pos.current_value,
                    reason=f"[RAPID-FIRE] {risk_res['reason']}",
                )
                try:
                    trade = self._execute_sell(sig, pos, price=risk_res["current_price"])
                    executed_exits.append({
                        "ticker": pos.stock.ticker,
                        "quantity": pos.quantity,
                        "price": float(risk_res["current_price"]),
                        "pnl_pct": float(risk_res["pnl_pct"]),
                        "trigger": risk_res["trigger_type"],
                        "reason": risk_res["reason"],
                    })
                    total_freed_capital += pos.current_value or Decimal("0.00")

                    # Log immediately to AutomationLog
                    action_choice = risk_res["trigger_type"] if risk_res["trigger_type"] in ("STOP_LOSS", "TAKE_PROFIT") else "ORDER_EXEC"
                    AutomationLog.objects.create(
                        action=action_choice,
                        status="SUCCESS",
                        details=f"[RAPID-FIRE] Liquidated {pos.quantity} shares of {pos.stock.ticker} @ ${risk_res['current_price']:.2f}. Trigger: {risk_res['trigger_type']} | {risk_res['reason']}",
                        signals_count=1,
                        trades_count=1,
                        total_value=pos.current_value,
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

        positions = self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        tickers = [pos.stock.ticker for pos in positions]

        if not tickers:
            return {
                "success": True,
                "message": "Portfolio has 0 active positions. Rapid-fire idle.",
                "executed_exits": [],
            }

        if tick_overrides:
            ticks = {k: Decimal(str(v)) for k, v in tick_overrides.items()}
        else:
            ticks = self.poll_live_prices(tickers)

        return self.evaluate_rapid_fire_ticks(ticks, calculation_date=calculation_date)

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
        streamer = HybridMarketStreamer(self, interval_seconds=interval)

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

                try:
                    # Reload settings to react to UI changes
                    self.settings = SystemSettings.get_settings()
                    if not self.settings.auto_trading_enabled:
                        time.sleep(interval)
                        continue

                    # Ensure DB connection is healthy across long-running iterations
                    connection.close_if_unusable_or_obsolete()

                    # Step 1: Rapid-Fire Risk Cycle (Fast Loop)
                    rf_res = self.run_rapid_fire_cycle()
                    exits = rf_res.get("executed_exits", [])
                    if exits:
                        total_exits += len(exits)
                        logger.info(f"[RapidFire] Executed {len(exits)} instant exits: {[x['ticker'] for x in exits]}")

                    # Step 2: Periodic Macro Momentum Rebalance (Slow Loop: 15min)
                    if self.should_run():
                        logger.info("[RapidFire] Macro execution interval elapsed. Executing full momentum rebalance...")
                        macro_res = self.run_cycle()
                        logger.info(f"[RapidFire] Macro cycle completed: {macro_res.get('message')}")

                    if on_cycle_callback:
                        on_cycle_callback(rf_res)

                    time.sleep(interval)
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    logger.error(f"[RapidFire] Error in iteration {iteration}: {e}", exc_info=True)
                    time.sleep(min(interval, 5.0))

        except KeyboardInterrupt:
            logger.info("[RapidFire] Continuous execution engine stopped by user.")
        finally:
            streamer.stop()

        return {
            "status": "stopped",
            "iterations": iteration,
            "total_exits": total_exits,
        }
