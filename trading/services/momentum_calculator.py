from django.conf import settings
from django.utils import timezone
from datetime import datetime, timedelta
from decimal import Decimal
from typing import List, Dict, Optional, Tuple
import pandas as pd
import numpy as np
import logging
import time

from trading.models import Stock, PriceData, MomentumScore
from trading.services.massive_client import get_massive_client

logger = logging.getLogger(__name__)


class MomentumCalculator:
    def __init__(self):
        self.massive_client = get_massive_client()
        self.lookback_months = getattr(settings, "MOMENTUM_LOOKBACK_MONTHS", 12)
        self.skip_months = getattr(settings, "MOMENTUM_SKIP_MONTHS", 1)
        self._spy_r3m_cache = {}
        self._spy_multi_cache = {}
        self._multi_strategy_cache = {}

    def clear_cache(self):
        """Clears all in-memory calculation caches."""
        self._spy_r3m_cache.clear()
        self._spy_multi_cache.clear()
        self._multi_strategy_cache.clear()

    def _get_spy_returns(self, calculation_date: datetime) -> Tuple[float, float, float]:
        """Fetch and cache multi-horizon SPY returns (3m, 6m, 1m) for relative strength."""
        if not hasattr(self, "_spy_multi_cache"):
            self._spy_multi_cache = {}
        if calculation_date in self._spy_multi_cache:
            return self._spy_multi_cache[calculation_date]

        spy_stock = Stock.objects.filter(ticker="SPY").first()
        spy_r3m = 0.0
        spy_r6m = 0.0
        spy_r1m = 0.0
        if spy_stock:
            spy_p = list(
                spy_stock.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values_list("close", flat=True)
            )
            if len(spy_p) >= 63 and float(spy_p[-63]) > 0:
                spy_r3m = (float(spy_p[-1]) - float(spy_p[-63])) / float(spy_p[-63])
            if len(spy_p) >= 126 and float(spy_p[-126]) > 0:
                spy_r6m = (float(spy_p[-1]) - float(spy_p[-126])) / float(spy_p[-126])
            if len(spy_p) >= 21 and float(spy_p[-21]) > 0:
                spy_r1m = (float(spy_p[-1]) - float(spy_p[-21])) / float(spy_p[-21])

        self._spy_multi_cache[calculation_date] = (spy_r3m, spy_r6m, spy_r1m)
        return spy_r3m, spy_r6m, spy_r1m

    def _calculate_basic_12_1_momentum(
        self, stock: Stock, calculation_date: datetime = None
    ) -> Optional[Decimal]:
        """Private non-recursive fallback calculation for stocks with sparse or missing bars."""
        if calculation_date is None:
            calculation_date = timezone.now().date()

        twelve_months_ago = calculation_date - timedelta(days=365)
        one_month_ago = calculation_date - timedelta(days=30)

        try:
            price_12m = self._get_price_from_db(
                stock, twelve_months_ago, tolerance_days=7
            )
            price_1m = self._get_price_from_db(stock, one_month_ago, tolerance_days=7)

            if not price_12m:
                price_12m = self._get_price_from_api(stock.ticker, twelve_months_ago)

            if not price_1m:
                price_1m = self._get_price_from_api(stock.ticker, one_month_ago)

            if price_12m and price_1m and price_12m > 0:
                momentum = (price_1m - price_12m) / price_12m
                return Decimal(str(momentum))

            logger.warning(
                f"Could not calculate basic momentum for {stock.ticker}: "
                f"price_12m={price_12m}, price_1m={price_1m}"
            )
            return None

        except (ValueError, TypeError, ZeroDivisionError) as e:
            logger.error(
                f"Error calculating basic momentum for {stock.ticker}: {e}"
            )
            return None

    def calculate_multi_strategy_momentum_for_stock(
        self, stock: Stock, calculation_date: datetime = None
    ) -> Optional[Dict]:
        """
        Calculates institutional-grade quantitative Mega V4 momentum incorporating:
        1. Multi-horizon momentum (12M, 6M, 3M, 1M weighted returns)
        2. Volatility normalization (Trend Sharpe-adjusted momentum) & Exponential Linearity R^2
        3. Wilder's ADX(14) Trend Regime filter
        4. Continuous multi-horizon Relative Strength vs SPY
        5. RVOL (5d / 20d) and directional volume accumulation
        6. Volatility Contraction Pattern (VCP) and breakout detection using true Highs
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()
        elif hasattr(calculation_date, "date") and callable(getattr(calculation_date, "date")):
            calculation_date = calculation_date.date()

        cache_key = (stock.id, calculation_date)
        if cache_key in self._multi_strategy_cache:
            return self._multi_strategy_cache[cache_key]

        prices_qs = (
            stock.price_data.filter(date__lte=calculation_date)
            .order_by("date")
            .values("date", "open_price", "high", "low", "close", "volume")
        )
        price_list = list(prices_qs)
        if len(price_list) < 40:
            basic_mom = self._calculate_basic_12_1_momentum(stock, calculation_date)
            if basic_mom is not None:
                score_val = max(Decimal("0.0"), min(Decimal("100.0"), Decimal(str(round(float(basic_mom) * 100.0, 2)))))
                res = {
                    "score": score_val,
                    "composite_return": basic_mom,
                    "volatility": Decimal("0.25"),
                    "trend_bullish": False,
                    "sma_20": Decimal("0.00"),
                    "sma_50": Decimal("0.00"),
                    "sma_200": Decimal("0.00"),
                    "rsi": Decimal("50.0"),
                    "is_rolling_over": False,
                    "is_trend_leader": False,
                    "is_dip_buy": False,
                    "is_breakout": False,
                    "volume_accumulating": False,
                    "r_12m": basic_mom,
                    "r_6m": Decimal("0.00"),
                    "r_3m": Decimal("0.00"),
                    "r_1m": Decimal("0.00"),
                    "adx": 0.0,
                    "linearity_r2": 0.0,
                    "rvol": 1.0,
                    "trend_score": 0.0,
                    "rs_score": 0.0,
                }
                self._multi_strategy_cache[cache_key] = res
                return res
            return None

        import pandas as pd
        import numpy as np

        df = pd.DataFrame(price_list)
        df["close"] = df["close"].astype(float)
        df["volume"] = df["volume"].astype(float)
        df["open"] = df["open_price"].astype(float) if "open_price" in df.columns else df["close"]
        df["high"] = df["high"].astype(float) if "high" in df.columns else df["close"]
        df["low"] = df["low"].astype(float) if "low" in df.columns else df["close"]
        df["return"] = df["close"].pct_change()
        n = len(df)

        c_latest = df["close"].iloc[-1]
        c_1m = df["close"].iloc[-21] if n >= 21 else df["close"].iloc[0]
        c_3m = df["close"].iloc[-63] if n >= 63 else df["close"].iloc[0]
        c_6m = df["close"].iloc[-126] if n >= 126 else df["close"].iloc[0]
        c_12m = df["close"].iloc[-252] if n >= 252 else df["close"].iloc[0]

        # Standard quantitative multi-horizon returns
        r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0
        r_6_1m = (c_1m - c_6m) / c_6m if c_6m > 0 else 0.0
        r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
        r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
        r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
        r_12m = (c_latest - c_12m) / c_12m if c_12m > 0 else 0.0

        # Weighted composite return: 40% 12-1M, 30% 6-1M, 20% 3M, 10% 12M full
        composite_ret = 0.40 * r_12_1m + 0.30 * r_6_1m + 0.20 * r_3m + 0.10 * r_12m
        if r_1m > 0.25:
            composite_ret *= 0.85

        # Volatility normalization: 6-month annualized return standard deviation
        vol_window = min(n, 126)
        ann_vol = float(df["return"].tail(vol_window).std() * np.sqrt(252))
        if np.isnan(ann_vol) or ann_vol <= 0:
            ann_vol = 0.25

        # Exponential Linearity R^2 over 63 days (log-price linear regression)
        lin_window = min(n, 63)
        linearity_r2 = 0.5
        if lin_window >= 20:
            y = np.log(np.maximum(df["close"].tail(lin_window).values, 1e-4))
            x = np.arange(lin_window)
            x_mean = np.mean(x)
            y_mean = np.mean(y)
            ss_tot = np.sum((y - y_mean) ** 2)
            if ss_tot > 1e-9:
                slope = float(np.sum((x - x_mean) * (y - y_mean)) / np.sum((x - x_mean) ** 2))
                intercept = y_mean - slope * x_mean
                y_pred = slope * x + intercept
                ss_res = np.sum((y - y_pred) ** 2)
                linearity_r2 = float(max(0.0, min(1.0, 1.0 - (ss_res / ss_tot))))
            else:
                linearity_r2 = 0.0

        # Moving Averages: 20-day, 50-day, 200-day
        sma_20 = float(df["close"].tail(20).mean()) if n >= 20 else float(c_latest)
        sma_50 = float(df["close"].tail(50).mean()) if n >= 50 else float(c_latest)
        sma_50_prev = float(df["close"].iloc[-70:-20].mean()) if n >= 70 else sma_50
        sma_200 = float(df["close"].tail(200).mean()) if n >= 200 else float(df["close"].mean())

        # RSI(14) Calculation
        delta = df["close"].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = float(gain.tail(14).mean()) if n >= 15 else 0.0
        avg_loss = float(loss.tail(14).mean()) if n >= 15 else 0.0
        if avg_loss == 0:
            rsi = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi = round(100.0 - (100.0 / (1.0 + rs)), 1)

        # Wilder's ADX(14) and Directional Movement (+DI, -DI)
        adx = 25.0
        plus_di = 25.0
        minus_di = 20.0
        if n >= 28:
            h = df["high"].values
            l = df["low"].values
            c = df["close"].values
            tr_list = []
            plus_dm_list = []
            minus_dm_list = []
            for i in range(1, n):
                tr = max(h[i] - l[i], abs(h[i] - c[i-1]), abs(l[i] - c[i-1]))
                up_move = h[i] - h[i-1]
                down_move = l[i-1] - l[i]
                plus_dm = up_move if (up_move > down_move and up_move > 0) else 0.0
                minus_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
                tr_list.append(tr)
                plus_dm_list.append(plus_dm)
                minus_dm_list.append(minus_dm)
            if len(tr_list) >= 28:
                smooth_tr = sum(tr_list[:14])
                smooth_plus_dm = sum(plus_dm_list[:14])
                smooth_minus_dm = sum(minus_dm_list[:14])
                dx_list = []
                for i in range(14, len(tr_list)):
                    smooth_tr = smooth_tr - (smooth_tr / 14.0) + tr_list[i]
                    smooth_plus_dm = smooth_plus_dm - (smooth_plus_dm / 14.0) + plus_dm_list[i]
                    smooth_minus_dm = smooth_minus_dm - (smooth_minus_dm / 14.0) + minus_dm_list[i]
                    p_di = (100.0 * smooth_plus_dm / smooth_tr) if smooth_tr > 0 else 0.0
                    m_di = (100.0 * smooth_minus_dm / smooth_tr) if smooth_tr > 0 else 0.0
                    di_sum = p_di + m_di
                    dx = (100.0 * abs(p_di - m_di) / di_sum) if di_sum > 0 else 0.0
                    dx_list.append((dx, p_di, m_di))
                if len(dx_list) >= 14:
                    smooth_adx = sum(d[0] for d in dx_list[:14]) / 14.0
                    for i in range(14, len(dx_list)):
                        smooth_adx = (smooth_adx * 13.0 + dx_list[i][0]) / 14.0
                    adx = float(smooth_adx)
                    plus_di = float(dx_list[-1][1])
                    minus_di = float(dx_list[-1][2])

        # Volatility Contraction Pattern (VCP): ATR(5) / ATR(20)
        trs = []
        for i in range(max(1, n - 25), n):
            trs.append(max(df["high"].iloc[i] - df["low"].iloc[i],
                           abs(df["high"].iloc[i] - df["close"].iloc[i-1]),
                           abs(df["low"].iloc[i] - df["close"].iloc[i-1])))
        atr_5 = float(np.mean(trs[-5:])) if len(trs) >= 5 else (c_latest * 0.05)
        atr_20 = float(np.mean(trs[-20:])) if len(trs) >= 20 else atr_5
        vcp_ratio = (atr_5 / atr_20) if atr_20 > 0 else 1.0
        is_vcp = vcp_ratio <= 0.85

        # Volume Surge & RVOL Calculation
        vol_now = float(df["volume"].iloc[-1]) if n > 0 else 0.0
        vol_5d = float(df["volume"].tail(5).mean()) if n >= 5 else vol_now
        vol_20d = float(df["volume"].tail(20).mean()) if n >= 20 else 1.0
        vol_50d = float(df["volume"].tail(50).mean()) if n >= 50 else 1.0
        rvol_5d = (vol_5d / vol_20d) if vol_20d > 0 else 1.0
        vol_ratio = (vol_now / vol_20d) if vol_20d > 0 else 1.0
        volume_accumulating = vol_20d >= vol_50d

        # Trend & Breakout Diagnostics using actual high prices
        trend_bullish = c_latest >= sma_200
        is_rolling_over = (c_latest < sma_20) and (r_1m < -0.02)
        high_20d = float(df["high"].tail(20).max()) if n >= 20 else float(df["close"].tail(20).max())
        is_breakout = (c_latest >= high_20d * 0.985) and (c_latest >= sma_20)
        is_near_breakout = (c_latest >= high_20d * 0.98) and (c_latest >= sma_20)

        # MEGA SCORING SYSTEM V4
        final_score = 0.0
        mom_score = 0.0
        rs_score = 0.0
        trend_score = 0.0
        vol_score = 0.0
        timing_score = 0.0

        # Hard Filters:
        # 1. ADX >= 22 and +DI > -DI for strong trending regime
        trend_regime_valid = (adx >= 22.0 and plus_di > minus_di)
        # 2. Dynamic RSI extension (RSI <= 86, or <= 89 if extension <= 3.0 ATR from 20-SMA)
        atr_val = atr_20 if atr_20 > 0 else (c_latest * 0.05)
        extension_atr = (c_latest - sma_20) / atr_val if atr_val > 0 else 0.0
        rsi_valid = (rsi <= 86.0 or (rsi <= 89.0 and extension_atr <= 3.0))
        declining_sma50 = (sma_50 < sma_50_prev * 0.97) and (r_6m < -0.05)

        if (
            not is_rolling_over
            and not declining_sma50
            and c_latest >= sma_50
            and rsi_valid
            and r_1m >= -0.15
            and c_latest >= 1.0
            and trend_regime_valid
        ):
            # 1. MOMENTUM SCORE (35% weight) - Trend Sharpe Volatility-Adjusted Momentum with Linearity R^2
            vol_floor = max(ann_vol, 0.15)
            sharpe_6m = r_6m / vol_floor
            sharpe_12_1m = r_12_1m / vol_floor
            sharpe_3m = r_3m / vol_floor
            sharpe_1m = r_1m / vol_floor

            linearity_factor = float(np.clip(0.6 + linearity_r2 * 0.8, 0.5, 1.4))

            m_6m = min(40.0, max(-10.0, (sharpe_6m * 0.25) * 50.0))
            m_12_1m = min(30.0, max(-10.0, (sharpe_12_1m * 0.25) * 30.0))
            m_3m = min(20.0, max(-10.0, (sharpe_3m * 0.25) * 40.0))
            m_1m = min(10.0, max(-10.0, (sharpe_1m * 0.25) * 30.0))
            raw_mom = max(0.0, m_6m + m_12_1m + m_3m + m_1m)
            mom_score = min(100.0, raw_mom * linearity_factor)

            # 2. RELATIVE STRENGTH VS SPY (15% weight) - Continuous multi-horizon
            spy_r3m, spy_r6m, spy_r1m = self._get_spy_returns(calculation_date)
            rs_composite = 0.50 * (r_3m - spy_r3m) + 0.35 * (r_6m - spy_r6m) + 0.15 * (r_1m - spy_r1m)
            rs_score = float(np.clip(50.0 + (rs_composite * 125.0), 0.0, 100.0))

            # 3. TREND ALIGNMENT SCORE (20% weight)
            trend_score = 0.0
            if c_latest > sma_20: trend_score += 35
            if sma_20 > sma_50: trend_score += 35
            if sma_50 >= sma_50_prev: trend_score += 15
            r_5d = (c_latest - df["close"].iloc[-5]) / df["close"].iloc[-5] if n >= 5 and df["close"].iloc[-5] != 0 else 0.0
            if r_5d > 0: trend_score += 15

            # 4. VOLUME CONFIRMATION SCORE (15% weight) - RVOL & sliced 20-day accumulation
            if n >= 20:
                df_tail20 = df.tail(20)
                up_mask = df_tail20["close"] > df_tail20["close"].shift(1)
                dn_mask = df_tail20["close"] < df_tail20["close"].shift(1)
                v_up = float(df_tail20.loc[up_mask, "volume"].sum())
                v_dn = float(df_tail20.loc[dn_mask, "volume"].sum())
                v_ratio = v_up / (v_dn + 1e-6)
                vol_score = 50.0 * min(1.0, rvol_5d / 1.20) + 50.0 * min(1.0, v_ratio)
            else:
                vol_score = 50.0
            vol_score = float(np.clip(vol_score, 0.0, 100.0))

            # 5. ENTRY TIMING SCORE (15% weight) - Decoupled Breakout vs Pullback with VCP bonus
            if is_breakout:
                s_breakout = 95.0 if vol_ratio > 1.2 else (75.0 if vol_ratio >= 1.0 else 35.0)
                if is_vcp:
                    s_breakout = min(100.0, s_breakout + 10.0)
            elif is_near_breakout:
                s_breakout = 60.0 if vol_ratio >= 1.0 else 25.0
                if is_vcp:
                    s_breakout = min(100.0, s_breakout + 10.0)
            else:
                s_breakout = 0.0

            pct_sma20 = (c_latest - sma_20) / sma_20 if sma_20 > 0 else 0.0
            s_pullback = 75.0 if (-0.04 <= pct_sma20 <= 0.03 and r_3m > 0.15) else 0.0
            if s_pullback > 0 and 40 <= rsi <= 65: s_pullback += 20.0

            timing_score = max(s_breakout, s_pullback)
            if r_1m > 0 and r_1m > r_3m / 3: timing_score = min(100.0, timing_score + 10.0)

            # Final composite score
            final_score = (0.35 * mom_score) + (0.15 * rs_score) + (0.20 * trend_score) + (0.15 * vol_score) + (0.15 * timing_score)

            if final_score < 25:
                final_score = 0.0

        pct_sma20 = (c_latest - sma_20) / sma_20 if sma_20 > 0 else 0.0
        is_dip_buy = (-0.04 <= pct_sma20 <= 0.03 and r_3m > 0.15 and 40 <= rsi <= 65)
        is_trend_leader = (c_latest > sma_20 > sma_50 and rs_score >= 70.0 and adx >= 25.0)

        result = {
            "score": Decimal(str(round(final_score, 6))),
            "composite_return": Decimal(str(round(composite_ret, 6))),
            "volatility": Decimal(str(round(ann_vol, 4))),
            "trend_bullish": trend_bullish,
            "sma_20": Decimal(str(round(sma_20, 2))),
            "sma_50": Decimal(str(round(sma_50, 2))),
            "sma_200": Decimal(str(round(sma_200, 2))),
            "rsi": Decimal(str(round(rsi, 1))),
            "is_rolling_over": is_rolling_over,
            "is_trend_leader": is_trend_leader,
            "is_dip_buy": is_dip_buy,
            "is_breakout": is_breakout,
            "volume_accumulating": volume_accumulating,
            "r_12m": Decimal(str(round(r_12m, 4))),
            "r_6m": Decimal(str(round(r_6m, 4))),
            "r_3m": Decimal(str(round(r_3m, 4))),
            "r_1m": Decimal(str(round(r_1m, 4))),
            "adx": round(adx, 2),
            "linearity_r2": round(linearity_r2, 4),
            "rvol": round(rvol_5d, 2),
            "trend_score": round(trend_score, 2),
            "rs_score": round(rs_score, 2),
        }
        self._multi_strategy_cache[cache_key] = result
        return result

    def calculate_momentum_for_stock(
        self, stock: Stock, calculation_date: datetime = None
    ) -> Optional[Decimal]:
        if calculation_date is None:
            calculation_date = timezone.now().date()

        # Check if multi-strategy momentum is available
        multi = self.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
        if multi:
            return multi["score"]

        # Fallback to basic 12m - 1m price calculation
        return self._calculate_basic_12_1_momentum(stock, calculation_date)

    def _get_price_from_db(
        self, stock: Stock, target_date: datetime, tolerance_days: int = 7
    ) -> Optional[Decimal]:
        start_date = target_date - timedelta(days=tolerance_days)
        end_date = target_date + timedelta(days=tolerance_days)

        price_data = (
            stock.price_data.filter(date__gte=start_date, date__lte=end_date)
            .order_by("date")
            .first()
        )

        return price_data.close if price_data else None

    def _get_price_from_api(
        self, ticker: str, target_date: datetime
    ) -> Optional[Decimal]:
        try:
            price = self.massive_client.get_price_on_date(ticker, target_date)
            return Decimal(str(price)) if price else None
        except Exception as e:
            logger.debug(
                f"Error fetching price from API for {ticker}: {e}"
            )
            return None

    def calculate_momentum_scores_bulk(
        self, stock_list: List[Stock] = None, calculation_date: datetime = None
    ) -> List[MomentumScore]:
        """
        Optimized bulk momentum calculation using batch queries and batch API calls
        """
        if calculation_date is None:
            calculation_date = timezone.now().date()

        if stock_list is None:
            stock_list = list(Stock.objects.filter(is_active=True))
        else:
            stock_list = list(stock_list)

        momentum_scores = []
        tickers = [stock.ticker for stock in stock_list]

        logger.info(
            f"Calculating momentum scores for {len(stock_list)} stocks using bulk API fetch"
        )

        # Batch count price records for all stocks in 1 query (replaces N count queries)
        stock_ids = [s.id for s in stock_list]
        from django.db.models import Count
        stock_counts = dict(
            PriceData.objects.filter(
                stock_id__in=stock_ids,
                date__lte=calculation_date
            ).values("stock_id").annotate(cnt=Count("id")).values_list("stock_id", "cnt")
        )

        # Batch load existing scores for this date (replaces N update_or_create queries)
        existing_scores = {
            ms.stock_id: ms
            for ms in MomentumScore.objects.filter(
                stock_id__in=stock_ids,
                calculation_date=calculation_date
            )
        }

        # First, process stocks that have rich local historical price data (ultra-fast, 0 API calls)
        stocks_needing_api = []
        scores_to_create = []
        scores_to_update = []
        period_start = calculation_date - timedelta(days=365)
        period_end = calculation_date - timedelta(days=30)

        for stock in stock_list:
            if stock_counts.get(stock.id, 0) >= 40:
                try:
                    multi = self.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
                    if multi and multi.get("score") is not None:
                        score_val = multi["score"]
                        if stock.id in existing_scores:
                            ms = existing_scores[stock.id]
                            ms.momentum_score = score_val
                            ms.period_start = period_start
                            ms.period_end = period_end
                            scores_to_update.append(ms)
                            momentum_scores.append(ms)
                        else:
                            ms = MomentumScore(
                                stock=stock,
                                calculation_date=calculation_date,
                                momentum_score=score_val,
                                period_start=period_start,
                                period_end=period_end,
                            )
                            scores_to_create.append(ms)
                            momentum_scores.append(ms)
                        continue
                except Exception as e:
                    logger.warning(f"Error computing local multi-strategy momentum for {stock.ticker}: {e}")
            stocks_needing_api.append(stock)

        # For any stocks lacking sufficient local data, fetch via bulk aggregates API
        if stocks_needing_api:
            api_tickers = [s.ticker for s in stocks_needing_api]
            try:
                bulk_momentum_data = self.massive_client.fetch_bulk_momentum_data(
                    tickers=api_tickers, calculation_date=calculation_date
                )
                for stock in stocks_needing_api:
                    ticker_data = bulk_momentum_data.get(stock.ticker, {})
                    price_12m = ticker_data.get("price_12m")
                    price_1m = ticker_data.get("price_1m")
                    if price_12m and price_1m and price_12m > 0:
                        momentum = Decimal(str((price_1m - price_12m) / price_12m))
                        if stock.id in existing_scores:
                            ms = existing_scores[stock.id]
                            ms.momentum_score = momentum
                            ms.period_start = period_start
                            ms.period_end = period_end
                            scores_to_update.append(ms)
                            momentum_scores.append(ms)
                        else:
                            ms = MomentumScore(
                                stock=stock,
                                calculation_date=calculation_date,
                                momentum_score=momentum,
                                period_start=period_start,
                                period_end=period_end,
                            )
                            scores_to_create.append(ms)
                            momentum_scores.append(ms)
            except Exception as e:
                logger.error(f"Error fetching remaining stocks via API: {e}")

        # Batch write scores to database (2 queries instead of 50-100!)
        if scores_to_create:
            MomentumScore.objects.bulk_create(scores_to_create)
        if scores_to_update:
            MomentumScore.objects.bulk_update(scores_to_update, ["momentum_score", "period_start", "period_end"])

        # Update quintiles and rankings immediately
        MomentumScore.calculate_quintiles_for_date(calculation_date)
        logger.info(f"Successfully calculated and ranked {len(momentum_scores)} momentum scores for {calculation_date}")

        return momentum_scores

    def _calculate_momentum_scores_individual(
        self, stock_list: List[Stock], calculation_date: datetime
    ) -> List[MomentumScore]:
        """
        Fallback method using individual API calls with enhanced rate limiting
        """
        momentum_scores = []

        logger.info(
            f"Using individual API calls for {len(stock_list)} stocks with rate limiting"
        )

        for i, stock in enumerate(stock_list):
            try:
                momentum = self.calculate_momentum_for_stock(stock, calculation_date)

                if momentum is not None:
                    # Create or update momentum score
                    momentum_score, created = MomentumScore.objects.update_or_create(
                        stock=stock,
                        calculation_date=calculation_date,
                        defaults={
                            "momentum_score": momentum,
                            "period_start": calculation_date - timedelta(days=365),
                            "period_end": calculation_date - timedelta(days=30),
                        },
                    )
                    momentum_scores.append(momentum_score)

                    if created:
                        logger.info(
                            f"Created momentum score for {stock.ticker}: {momentum}"
                        )
                    else:
                        logger.info(
                            f"Updated momentum score for {stock.ticker}: {momentum}"
                        )

                # Log progress every 5 stocks (more frequent for individual calls)
                if (i + 1) % 5 == 0:
                    logger.info(f"Processed {i + 1}/{len(stock_list)} stocks")

                # Add delay every 3 stocks to avoid rate limits
                if (i + 1) % 3 == 0 and i + 1 < len(stock_list):
                    time.sleep(2)

            except Exception as e:
                logger.error(f"Error processing {stock.ticker}: {str(e)}")

        return momentum_scores

    def rank_stocks_by_momentum(
        self, calculation_date: datetime = None
    ) -> List[MomentumScore]:
        if calculation_date is None or not MomentumScore.objects.filter(calculation_date=calculation_date).exists():
            latest_date = MomentumScore.objects.order_by("-calculation_date").values_list("calculation_date", flat=True).first()
            if latest_date:
                calculation_date = latest_date
            elif calculation_date is None:
                calculation_date = timezone.now().date()

        # Calculate quintiles for the date
        MomentumScore.calculate_quintiles_for_date(calculation_date)

        # Return ranked scores
        return MomentumScore.objects.filter(calculation_date=calculation_date).select_related("stock").order_by(
            "-momentum_score"
        )

    def get_top_quintile_stocks(self, calculation_date: datetime = None) -> List[Stock]:
        if calculation_date is None or not MomentumScore.objects.filter(calculation_date=calculation_date, is_top_quintile=True).exists():
            latest_date = MomentumScore.objects.filter(is_top_quintile=True).order_by("-calculation_date").values_list("calculation_date", flat=True).first()
            if latest_date:
                calculation_date = latest_date
            elif calculation_date is None:
                calculation_date = timezone.now().date()

        momentum_scores = (
            MomentumScore.objects.filter(
                calculation_date=calculation_date, is_top_quintile=True
            )
            .select_related("stock")
            .order_by("-momentum_score")
        )

        return [score.stock for score in momentum_scores]

    def get_bottom_quintile_stocks(
        self, calculation_date: datetime = None
    ) -> List[Stock]:
        if calculation_date is None or not MomentumScore.objects.filter(calculation_date=calculation_date, quintile=5).exists():
            latest_date = MomentumScore.objects.filter(quintile=5).order_by("-calculation_date").values_list("calculation_date", flat=True).first()
            if latest_date:
                calculation_date = latest_date
            elif calculation_date is None:
                calculation_date = timezone.now().date()

        momentum_scores = (
            MomentumScore.objects.filter(calculation_date=calculation_date, quintile=5)
            .select_related("stock")
            .order_by("momentum_score")
        )

        return [score.stock for score in momentum_scores]

    def update_stock_universe(self, tickers: List[str] = None) -> List[Stock]:
        if tickers is None:
            tickers = self.massive_client.get_sp500_tickers()

        universe_details = self.massive_client.get_sp500_universe_details()
        stocks = []
        for ticker in tickers:
            info = universe_details.get(ticker, {})
            name = info.get("name", ticker)
            sector = info.get("sector", "")
            market_cap = info.get("market_cap")

            stock, created = Stock.objects.get_or_create(
                ticker=ticker,
                defaults={"name": name, "sector": sector, "market_cap": market_cap, "is_active": True}
            )

            # Update existing stocks if they lack market cap or company name
            if not created:
                updated = False
                if not stock.market_cap and market_cap:
                    stock.market_cap = market_cap
                    updated = True
                if (not stock.name or stock.name == ticker) and name:
                    stock.name = name
                    updated = True
                if not stock.sector and sector:
                    stock.sector = sector
                    updated = True
                if updated:
                    stock.save(update_fields=["name", "sector", "market_cap"])

            stocks.append(stock)

            if created:
                logger.info(f"Added new stock: {ticker}")

        return stocks

    def backfill_price_data(self, stock: Stock, days_back: int = 420) -> int:
        end_date = timezone.now().date()
        start_date = end_date - timedelta(days=days_back)

        try:
            # Existing dates must be updated too, not skipped: a raw-only row
            # (NULL adjusted_close) is repaired by re-ingesting adjusted data.
            existing = {
                day: (pk, adjusted)
                for day, pk, adjusted in stock.price_data.filter(
                    date__gte=start_date
                ).values_list("date", "id", "adjusted_close")
            }

            # Fetch data from API
            api_data = self.massive_client.fetch_stock_data(
                ticker=stock.ticker,
                start_date=start_date.strftime("%Y-%m-%d"),
                end_date=end_date.strftime("%Y-%m-%d"),
            )

            # A provider response can repeat a date (pagination/overlap).  A
            # duplicate insert aborts the whole backfill; keep the last value.
            from trading.services.v10_history import provider_daily_bar_fields

            by_date = {}
            for data_point in api_data:
                day = data_point["date"]
                adjusted = data_point.get("adjusted_close")
                existing_adjusted = existing.get(day, (None, None))[1]
                # A provider response without adjclose must not wipe the valid
                # adjusted close already stored for this session.
                if adjusted is None and existing_adjusted is not None:
                    adjusted = existing_adjusted
                by_date[day] = dict(
                    open_price=Decimal(str(data_point["open"])),
                    high=Decimal(str(data_point["high"])),
                    low=Decimal(str(data_point["low"])),
                    close=Decimal(str(data_point["close"])),
                    volume=data_point["volume"],
                    adjusted_close=(
                        Decimal(str(adjusted)) if adjusted is not None else None
                    ),
                    **provider_daily_bar_fields(day),
                )

            new_objs = []
            update_objs = []
            for day, values in by_date.items():
                existing_id = existing.get(day, (None, None))[0]
                if existing_id is not None:
                    update_objs.append(
                        PriceData(
                            id=existing_id,
                            stock=stock,
                            date=day,
                            **values,
                        )
                    )
                else:
                    new_objs.append(
                        PriceData(
                            stock=stock,
                            date=day,
                            **values,
                        )
                    )

            if new_objs:
                PriceData.objects.bulk_create(new_objs)
            if update_objs:
                PriceData.objects.bulk_update(
                    update_objs,
                    [
                        "open_price",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "adjusted_close",
                        "session_kind",
                        "close_minute_et",
                    ],
                )
            written = len(new_objs) + len(update_objs)
            if written:
                from trading.services.price_cache import invalidate_latest_close_cache

                invalidate_latest_close_cache(stock_ids=[stock.id])

            logger.info(f"Backfilled {written} price records for {stock.ticker}")
            return written

        except (ValueError, TypeError):
            logger.error(
                f"Error backfilling data for {stock.ticker}: Invalid price data format"
            )
            return 0

    def get_momentum_statistics(self, calculation_date: datetime = None) -> Dict:
        if calculation_date is None:
            calculation_date = timezone.now().date()

        scores_qs = MomentumScore.objects.filter(calculation_date=calculation_date).values_list("momentum_score", flat=True)
        momentum_values = [float(v) for v in scores_qs]

        if not momentum_values:
            return {}

        return {
            "total_stocks": len(momentum_values),
            "mean_momentum": np.mean(momentum_values),
            "median_momentum": np.median(momentum_values),
            "std_momentum": np.std(momentum_values),
            "min_momentum": min(momentum_values),
            "max_momentum": max(momentum_values),
            "top_quintile_threshold": np.percentile(momentum_values, 80),
            "bottom_quintile_threshold": np.percentile(momentum_values, 20),
        }

    def validate_momentum_calculation(
        self, stock: Stock, calculation_date: datetime = None
    ) -> Dict:
        if calculation_date is None:
            calculation_date = timezone.now().date()

        twelve_months_ago = calculation_date - timedelta(days=365)
        one_month_ago = calculation_date - timedelta(days=30)

        validation_result = {
            "stock": stock.ticker,
            "calculation_date": calculation_date,
            "has_sufficient_data": False,
            "price_12m": None,
            "price_1m": None,
            "momentum_score": None,
            "data_points_available": 0,
        }

        # Check data availability
        data_count = stock.price_data.filter(
            date__gte=twelve_months_ago, date__lte=calculation_date
        ).count()

        validation_result["data_points_available"] = data_count
        validation_result["has_sufficient_data"] = data_count >= 200

        # Get prices and calculate momentum
        try:
            validation_result["momentum_score"] = self.calculate_momentum_for_stock(
                stock, calculation_date
            )
        except (ValueError, TypeError) as e:
            validation_result["error"] = str(e)

        return validation_result


_calculator_instance: Optional[MomentumCalculator] = None


def get_momentum_calculator() -> MomentumCalculator:
    global _calculator_instance
    if _calculator_instance is None:
        _calculator_instance = MomentumCalculator()
    return _calculator_instance

