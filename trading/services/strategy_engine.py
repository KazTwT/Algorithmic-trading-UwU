from django.conf import settings
from django.utils import timezone
from datetime import datetime, timedelta
from typing import List, Dict, Tuple
import logging
import math
from decimal import Decimal

from trading.models import Stock, TradingSignal, RebalanceEvent, MomentumScore
from trading.services.momentum_calculator import get_momentum_calculator
from trading.services.snaptrade_client import get_trading_executor
from portfolio.models import Portfolio, Position

logger = logging.getLogger(__name__)


class MomentumTradingStrategy:
    def __init__(self, portfolio: Portfolio):
        self.portfolio = portfolio
        self.momentum_calculator = get_momentum_calculator()
        self.trading_executor = get_trading_executor()
        self.rebalance_frequency = getattr(settings, "REBALANCE_FREQUENCY", "weekly")

    def should_rebalance(self) -> bool:
        last_rebalance = (
            RebalanceEvent.objects.filter(execution_status="COMPLETED")
            .order_by("-date")
            .first()
        )

        if not last_rebalance:
            return True

        days_since_rebalance = (timezone.now().date() - last_rebalance.date).days

        if self.rebalance_frequency == "weekly":
            return days_since_rebalance >= 7
        elif self.rebalance_frequency == "monthly":
            return days_since_rebalance >= 30
        else:
            return False

    def execute_rebalance(self, calculation_date: datetime = None) -> RebalanceEvent:
        if calculation_date is None:
            calculation_date = timezone.now().date()

        logger.info(f"Starting rebalance for {calculation_date}")

        # Create rebalance event
        rebalance_event = RebalanceEvent.objects.create(
            date=calculation_date,
            total_stocks_analyzed=0,
            buy_signals_generated=0,
            sell_signals_generated=0,
            execution_status="IN_PROGRESS",
        )

        # Step 1: Update stock universe and calculate momentum scores
        stocks = self.momentum_calculator.update_stock_universe()
        momentum_scores = self.momentum_calculator.calculate_momentum_scores_bulk(
            stocks, calculation_date
        )

        rebalance_event.total_stocks_analyzed = len(momentum_scores)

        # Step 2: Rank stocks and determine quintiles
        ranked_scores = self.momentum_calculator.rank_stocks_by_momentum(
            calculation_date
        )

        # Step 3: Generate trading signals
        buy_signals, sell_signals = self.generate_trading_signals(calculation_date)

        rebalance_event.buy_signals_generated = len(buy_signals)
        rebalance_event.sell_signals_generated = len(sell_signals)
        rebalance_event.save()

        # Step 4: Execute trades
        self.execute_trading_signals(buy_signals, sell_signals, rebalance_event)

        # Step 5: Update portfolio value
        self.portfolio.calculate_total_value()
        self.portfolio.save()

        rebalance_event.total_portfolio_value = self.portfolio.total_value
        rebalance_event.execution_status = "COMPLETED"
        rebalance_event.completed_at = timezone.now()
        rebalance_event.save()

        logger.info(f"Rebalance completed successfully for {calculation_date}")

        return rebalance_event

    def generate_trading_signals(
        self, calculation_date: datetime = None
    ) -> Tuple[List[TradingSignal], List[TradingSignal]]:
        if calculation_date is None or not MomentumScore.objects.filter(calculation_date=calculation_date).exists():
            latest_date = MomentumScore.objects.order_by("-calculation_date").values_list("calculation_date", flat=True).first()
            if latest_date:
                calculation_date = latest_date
            elif calculation_date is None:
                calculation_date = timezone.now().date()

        # Get current portfolio positions
        current_positions = {
            pos.stock: pos for pos in self.portfolio.get_current_positions()
        }

        # Get top quintile stocks (buy candidates)
        top_quintile_stocks = self.momentum_calculator.get_top_quintile_stocks(
            calculation_date
        )

        buy_signals = []
        sell_signals = []

        # Generate sell signals for existing positions based on active risk management
        for stock, position in current_positions.items():
            if position.quantity <= 0:
                continue

            momentum_score = stock.momentum_scores.filter(
                calculation_date=calculation_date
            ).first()

            strat_info = self.momentum_calculator.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
            pnl_pct = position.unrealized_pnl_percent or Decimal("0")

            sell_reason = None
            from trading.models import SystemSettings
            sys_settings = SystemSettings.get_settings()
            stop_loss_threshold = -abs(Decimal(str(sys_settings.stop_loss_pct)))
            take_profit_threshold = abs(Decimal(str(sys_settings.profit_target_pct)))

            # 1. Hard Stop-Loss (Dynamic threshold from SystemSettings, default -4.5%)
            if pnl_pct <= stop_loss_threshold:
                sell_reason = f"[Stop-Loss] Hit risk threshold ({pnl_pct:.2f}% vs stop {stop_loss_threshold:.2f}%). Liquidate position."

            # 2. 200-SMA Macro Trend Breakdown
            elif strat_info and not strat_info.get("trend_bullish", True) and pnl_pct < Decimal("-1.5"):
                sell_reason = f"[Macro Trend Broken] Price broke below 200-day Simple Moving Average."

            # 3. Momentum Laggard Exit (Dropped to Quintile 5 and negative returns)
            elif momentum_score and momentum_score.quintile == 5 and pnl_pct < Decimal("-2.0"):
                sell_reason = f"[Momentum Exhaustion] Dropped to Quintile Q5 (Rank #{momentum_score.rank}). Exit laggard."

            # 4. Profit Target (Dynamic threshold from SystemSettings, default +12.0%)
            elif pnl_pct >= take_profit_threshold:
                sell_reason = f"[Take Profit] Hit target ({pnl_pct:+.1f}% vs target {take_profit_threshold:+.1f}%). Lock in gains."

            if sell_reason:
                sell_signal = TradingSignal.objects.create(
                    stock=stock,
                    signal_date=calculation_date,
                    signal_type="SELL",
                    momentum_score=momentum_score,
                    target_quantity=position.quantity,
                    target_value=position.current_value,
                    reason=sell_reason,
                )
                sell_signals.append(sell_signal)

        # Calculate total capital available for buying:
        projected_sell_proceeds = sum(
            signal.target_value for signal in sell_signals if signal.target_value
        )
        available_cash = self.trading_executor.get_available_cash_for_trading(self.portfolio)
        available_capital = max(Decimal("0"), available_cash) + projected_sell_proceeds

        # Determine available buying capital
        from trading.models import SystemSettings
        sys_settings = SystemSettings.get_settings()
        MAX_PER_STOCK = sys_settings.max_capital_per_stock
        if available_capital <= 0:
            if self.portfolio.total_value > 0:
                available_capital = self.portfolio.total_value * Decimal("0.25")
            else:
                available_capital = MAX_PER_STOCK * Decimal("5")  # Default simulated pool


        # Macro Market Regime Filter: Check SPY 50-day SMA
        spy = Stock.objects.filter(ticker="SPY").first()
        market_is_bullish = True
        if spy and spy.price_data.count() >= 50:
            spy_bars = list(spy.price_data.filter(date__lte=calculation_date).order_by("-date")[:50].values_list("close", flat=True))
            if len(spy_bars) >= 50:
                spy_sma50 = sum(spy_bars) / Decimal("50.0")
                market_is_bullish = spy_bars[0] >= spy_sma50

        if not market_is_bullish:
            logger.info("Macro Regime Warning: S&P 500 (SPY) is below its 50-day moving average. Defensively preserving cash by suppressing new BUY entries.")
            return buy_signals, sell_signals

        # Filter out stocks already in portfolio AND exclude falling knives & overbought tops
        candidate_pool = []
        for stock in top_quintile_stocks:
            if stock in current_positions:
                continue
            strat_info = self.momentum_calculator.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
            # Falling knife protection: Never buy a stock that is actively rolling over / collapsing
            if strat_info and strat_info.get("is_rolling_over"):
                logger.info(f"Disqualifying {stock.ticker} from buys: rolling over (1M return: {strat_info.get('r_1m')})")
                continue

            # Anti-chasing filter: Do not buy overbought stocks (RSI > 68)
            rsi_val = float(strat_info.get("rsi", 50)) if strat_info else 50.0
            if rsi_val > 68.0:
                logger.info(f"Disqualifying {stock.ticker} from buys: overbought (RSI {rsi_val:.1f} > 68)")
                continue

            # Medium-term trend confirmation: price >= 50-day SMA
            price_closes = list(stock.price_data.filter(date__lte=calculation_date).order_by("-date")[:50].values_list("close", flat=True))
            if len(price_closes) >= 50:
                sma50 = sum(price_closes) / Decimal("50.0")
                if price_closes[0] < sma50:
                    continue

            candidate_pool.append((stock, strat_info))

        if candidate_pool and available_capital > 0:
            from trading.services.signal_generator import get_rank_weight

            # Order candidates by momentum score descending
            candidate_stocks = [c[0] for c in candidate_pool]
            candidate_scores = (
                MomentumScore.objects.filter(
                    calculation_date=calculation_date,
                    stock__in=candidate_stocks
                ).select_related("stock").order_by("-momentum_score")
            )
            score_dict = {ms.stock_id: ms for ms in candidate_scores}
            info_dict = {c[0].id: c[1] for c in candidate_pool}

            sorted_candidates = sorted(
                candidate_stocks,
                key=lambda s: score_dict[s.id].momentum_score if s.id in score_dict else Decimal("-999"),
                reverse=True
            )
            n_candidates = len(sorted_candidates)

            for idx, stock in enumerate(sorted_candidates):
                momentum_score = score_dict.get(stock.id)
                strat_info = info_dict.get(stock.id)
                rank = momentum_score.rank if momentum_score else (idx + 1)
                score_val = momentum_score.momentum_score if momentum_score else Decimal("0")

                weight = get_rank_weight(idx, n_candidates)
                target_value = min(round(available_capital * weight, 2), MAX_PER_STOCK)
                weight_pct = round((target_value / available_capital) * Decimal("100"), 1) if available_capital > 0 else Decimal("0")

                latest_price = stock.latest_close_price or Decimal("100.00")
                target_quantity = int(math.floor(float(target_value) / float(latest_price))) if latest_price > 0 else 1

                # Multi-Strategy tagging
                strat_tag = "[Trend Leader]"
                if strat_info:
                    if strat_info.get("is_breakout"):
                        strat_tag = "[Volume Breakout]"
                    elif strat_info.get("is_dip_buy"):
                        strat_tag = "[Dip Buyer]"
                    elif strat_info.get("is_trend_leader"):
                        strat_tag = "[Trend Leader]"
                    else:
                        strat_tag = "[Quant Momentum]"

                    trend_label = "Above 200-SMA" if strat_info.get("trend_bullish") else "Discounted (<200 SMA)"
                    comp_ret = strat_info.get("composite_return", score_val)
                    vol = strat_info.get("volatility", Decimal("0.25"))
                    rsi_val = strat_info.get("rsi", Decimal("50"))
                    reason_text = f"{strat_tag} Rank #{rank} (Q1) • Return: {float(comp_ret):+.1%} • RSI: {rsi_val} • Trend: {trend_label} • Sizing: ${target_value:,.2f} ({max(1, target_quantity)} shs)"
                else:
                    reason_text = f"{strat_tag} Rank #{rank} (Q1) • Score: {float(score_val):.2f} • Sizing: ${target_value:,.2f} ({max(1, target_quantity)} shs)"

                buy_signal = TradingSignal.objects.create(
                    stock=stock,
                    signal_date=calculation_date,
                    signal_type="BUY",
                    momentum_score=momentum_score,
                    target_value=target_value,
                    target_quantity=max(1, target_quantity),
                    reason=reason_text,
                )
                buy_signals.append(buy_signal)


        logger.info(
            f"Generated {len(buy_signals)} buy signals and {len(sell_signals)} sell signals"
        )

        return buy_signals, sell_signals

    def execute_trading_signals(
        self,
        buy_signals: List[TradingSignal],
        sell_signals: List[TradingSignal],
        rebalance_event: RebalanceEvent,
    ):
        user_secret = self.portfolio.snaptrade_user_secret

        # Execute sell orders first to free up cash
        sell_stocks = [signal.stock for signal in sell_signals]
        sell_trades = self.trading_executor.execute_sell_orders(
            self.portfolio, sell_stocks, user_secret=user_secret
        )

        # Mark sell signals as executed
        for signal in sell_signals:
            signal.is_executed = True
            signal.executed_at = timezone.now()
            signal.save()

        # Calculate total value available for buying
        # This includes current cash plus proceeds from sells
        total_sell_value = sum(
            signal.target_value for signal in sell_signals if signal.target_value
        )
        available_for_buying = self.portfolio.current_cash + total_sell_value

        # Execute buy orders with rank-weighted target values
        buy_stocks = [signal.stock for signal in buy_signals]
        buy_trades = []
        if buy_stocks and available_for_buying > 0:
            allocations_map = {
                signal.stock.ticker: signal.target_value
                for signal in buy_signals
                if signal.target_value
            }
            buy_trades = self.trading_executor.execute_buy_orders(
                self.portfolio,
                buy_stocks,
                total_value=available_for_buying,
                user_secret=user_secret,
                allocations_map=allocations_map,
            )

            # Mark buy signals as executed
            for signal in buy_signals:
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save()

        logger.info(
            f"Executed {len(sell_trades)} sell orders and {len(buy_trades)} buy orders"
        )

    def get_strategy_performance(self, days_back: int = 30) -> Dict:
        start_date = timezone.now().date() - timedelta(days=days_back)

        # Get recent rebalance events
        recent_rebalances = RebalanceEvent.objects.filter(
            date__gte=start_date, execution_status="COMPLETED"
        ).order_by("-date")

        # Get recent trading signals
        recent_signals = TradingSignal.objects.filter(
            signal_date__gte=start_date, is_executed=True
        )

        # Get portfolio performance
        performance_metrics = self.portfolio.performance_metrics.filter(
            date__gte=start_date
        ).order_by("-date")

        buy_signals_count = recent_signals.filter(signal_type="BUY").count()
        sell_signals_count = recent_signals.filter(signal_type="SELL").count()

        # Calculate returns if we have performance data
        returns_data = None
        if performance_metrics.count() >= 2:
            latest = performance_metrics.first()
            earliest = performance_metrics.last()

            if earliest.total_value > 0:
                period_return = (
                    (latest.total_value - earliest.total_value) / earliest.total_value
                ) * 100

                returns_data = {
                    "period_return_percent": float(period_return),
                    "start_value": float(earliest.total_value),
                    "end_value": float(latest.total_value),
                    "start_date": earliest.date,
                    "end_date": latest.date,
                }

        return {
            "rebalance_events": recent_rebalances.count(),
            "buy_signals": buy_signals_count,
            "sell_signals": sell_signals_count,
            "current_portfolio_value": float(self.portfolio.total_value),
            "current_cash": float(self.portfolio.current_cash),
            "active_positions": self.portfolio.positions.filter(quantity__gt=0).count(),
            "returns": returns_data,
        }

    def validate_strategy_setup(self) -> Dict:
        validation_result = {"is_valid": True, "issues": [], "warnings": []}

        # Check portfolio setup
        if not self.portfolio.snaptrade_user_id:
            validation_result["issues"].append("Portfolio missing SnapTrade user ID")
            validation_result["is_valid"] = False

        if not self.portfolio.snaptrade_account_id:
            validation_result["issues"].append("Portfolio missing SnapTrade account ID")
            validation_result["is_valid"] = False

        # Check API keys
        if not settings.MASSIVE_API_KEY:
            validation_result["issues"].append("Massive API key not configured")
            validation_result["is_valid"] = False

        if not settings.SNAPTRADE_CLIENT_ID or not settings.SNAPTRADE_CLIENT_SECRET:
            validation_result["issues"].append(
                "SnapTrade API credentials not configured"
            )
            validation_result["is_valid"] = False

        # Check data availability
        active_stocks = Stock.objects.filter(is_active=True).count()
        if active_stocks == 0:
            validation_result["warnings"].append("No active stocks in database")

        # Check recent momentum calculations
        recent_scores = self.momentum_calculator.get_momentum_statistics()
        if not recent_scores:
            validation_result["warnings"].append("No recent momentum scores calculated")

        return validation_result

    def run_backtest(
        self,
        start_date: datetime,
        end_date: datetime,
        initial_capital: Decimal = Decimal("100000"),
    ) -> Dict:
        """Run backtest using the proven institutional HistoricalSimulator."""
        logger.info(f"Running backtest from {start_date} to {end_date}")
        from trading.services.historical_simulator import HistoricalSimulator
        from trading.models import SystemSettings
        sys_settings = SystemSettings.get_settings()

        duration_days = max(1, (end_date - start_date).days)
        sim = HistoricalSimulator(
            initial_capital=float(initial_capital),
            max_capital_per_stock=float(sys_settings.max_capital_per_stock),
            stop_loss_pct=float(sys_settings.stop_loss_pct),
            profit_target_pct=float(sys_settings.profit_target_pct),
            trailing_stop_pct=float(sys_settings.trailing_stop_pct),
            strategy_type=sys_settings.strategy,
        )
        return sim.run_simulation(start_date=start_date, duration_days=duration_days)


def get_strategy_engine(portfolio: Portfolio) -> MomentumTradingStrategy:
    return MomentumTradingStrategy(portfolio)
