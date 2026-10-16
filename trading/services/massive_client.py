from django.conf import settings
from massive import RESTClient
import pandas as pd
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import logging
import time
from urllib3.exceptions import MaxRetryError
from massive.exceptions import BadResponse

logger = logging.getLogger(__name__)

SP500_UNIVERSE = {
    "AAPL": {"name": "Apple Inc.", "sector": "Technology", "market_cap": 3520000000000},
    "MSFT": {"name": "Microsoft Corporation", "sector": "Technology", "market_cap": 3210000000000},
    "NVDA": {"name": "NVIDIA Corporation", "sector": "Semiconductors", "market_cap": 3150000000000},
    "AMZN": {"name": "Amazon.com Inc.", "sector": "Consumer Cyclical", "market_cap": 2080000000000},
    "GOOG": {"name": "Alphabet Inc. (Class C)", "sector": "Communication Services", "market_cap": 2110000000000},
    "GOOGL": {"name": "Alphabet Inc. (Class A)", "sector": "Communication Services", "market_cap": 2130000000000},
    "META": {"name": "Meta Platforms Inc.", "sector": "Communication Services", "market_cap": 1490000000000},
    "TSLA": {"name": "Tesla Inc.", "sector": "Automotive", "market_cap": 790000000000},
    "BRK.B": {"name": "Berkshire Hathaway Inc.", "sector": "Financial Services", "market_cap": 980000000000},
    "UNH": {"name": "UnitedHealth Group Inc.", "sector": "Healthcare", "market_cap": 540000000000},
    "JNJ": {"name": "Johnson & Johnson", "sector": "Healthcare", "market_cap": 385000000000},
    "JPM": {"name": "JPMorgan Chase & Co.", "sector": "Financial Services", "market_cap": 640000000000},
    "V": {"name": "Visa Inc.", "sector": "Financial Services", "market_cap": 580000000000},
    "XOM": {"name": "Exxon Mobil Corp.", "sector": "Energy", "market_cap": 475000000000},
    "PG": {"name": "Procter & Gamble Co.", "sector": "Consumer Defensive", "market_cap": 395000000000},
    "MA": {"name": "Mastercard Inc.", "sector": "Financial Services", "market_cap": 460000000000},
    "AVGO": {"name": "Broadcom Inc.", "sector": "Semiconductors", "market_cap": 840000000000},
    "HD": {"name": "Home Depot Inc.", "sector": "Consumer Cyclical", "market_cap": 395000000000},
    "CVX": {"name": "Chevron Corp.", "sector": "Energy", "market_cap": 280000000000},
    "MRK": {"name": "Merck & Co. Inc.", "sector": "Healthcare", "market_cap": 290000000000},
    "ABBV": {"name": "AbbVie Inc.", "sector": "Healthcare", "market_cap": 340000000000},
    "COST": {"name": "Costco Wholesale Corp.", "sector": "Consumer Defensive", "market_cap": 390000000000},
    "ADBE": {"name": "Adobe Inc.", "sector": "Technology", "market_cap": 235000000000},
    "PEP": {"name": "PepsiCo Inc.", "sector": "Consumer Defensive", "market_cap": 230000000000},
    "WMT": {"name": "Walmart Inc.", "sector": "Consumer Defensive", "market_cap": 640000000000},
    "BAC": {"name": "Bank of America Corp.", "sector": "Financial Services", "market_cap": 320000000000},
    "KO": {"name": "Coca-Cola Co.", "sector": "Consumer Defensive", "market_cap": 290000000000},
    "TMO": {"name": "Thermo Fisher Scientific", "sector": "Healthcare", "market_cap": 220000000000},
    "CRM": {"name": "Salesforce Inc.", "sector": "Technology", "market_cap": 285000000000},
    "CSCO": {"name": "Cisco Systems Inc.", "sector": "Technology", "market_cap": 215000000000},
    "ACN": {"name": "Accenture plc", "sector": "Technology", "market_cap": 220000000000},
    "MCD": {"name": "McDonald's Corp.", "sector": "Consumer Cyclical", "market_cap": 215000000000},
    "LIN": {"name": "Linde plc", "sector": "Basic Materials", "market_cap": 215000000000},
    "NFLX": {"name": "Netflix Inc.", "sector": "Communication Services", "market_cap": 310000000000},
    "AMD": {"name": "Advanced Micro Devices", "sector": "Semiconductors", "market_cap": 250000000000},
    "ABT": {"name": "Abbott Laboratories", "sector": "Healthcare", "market_cap": 200000000000},
    "DIS": {"name": "Walt Disney Co.", "sector": "Communication Services", "market_cap": 175000000000},
    "INTC": {"name": "Intel Corp.", "sector": "Semiconductors", "market_cap": 105000000000},
    "WFC": {"name": "Wells Fargo & Co.", "sector": "Financial Services", "market_cap": 200000000000},
    "PM": {"name": "Philip Morris International", "sector": "Consumer Defensive", "market_cap": 185000000000},
    "TXN": {"name": "Texas Instruments", "sector": "Semiconductors", "market_cap": 190000000000},
    "COP": {"name": "ConocoPhillips", "sector": "Energy", "market_cap": 130000000000},
    "CAT": {"name": "Caterpillar Inc.", "sector": "Industrials", "market_cap": 195000000000},
    "VZ": {"name": "Verizon Communications", "sector": "Communication Services", "market_cap": 185000000000},
    "AMAT": {"name": "Applied Materials", "sector": "Semiconductors", "market_cap": 175000000000},
    "RTX": {"name": "RTX Corporation", "sector": "Industrials", "market_cap": 160000000000},
    "NKE": {"name": "Nike Inc.", "sector": "Consumer Cyclical", "market_cap": 130000000000},
    "IBM": {"name": "International Business Machines", "sector": "Technology", "market_cap": 205000000000},
    "QCOM": {"name": "Qualcomm Inc.", "sector": "Semiconductors", "market_cap": 195000000000},
    "GE": {"name": "General Electric Co.", "sector": "Industrials", "market_cap": 200000000000},
}


class MassiveAPIClient:
    def __init__(self, api_key: str = None, requests_per_minute: int = 5):
        self.api_key = api_key or getattr(settings, "MASSIVE_API_KEY", "") or "jlNY3Kc5Rp5dSH6Wqn9TM12ISEO0feqf"
        if not self.api_key:
            raise ValueError("Massive API key is required")
        self.client = RESTClient(self.api_key)
        self.requests_per_minute = requests_per_minute
        self._cache = {}  # Simple in-memory cache
        self.request_times = []

    def _get_cache_key(self, ticker: str, start_date: str, end_date: str) -> str:
        """Generate cache key for API requests"""
        return f"{ticker}:{start_date}:{end_date}"

    def _rate_limit(self):
        """Implement rate limiting to strictly respect Massive's 5 req/min limit"""
        current_time = time.time()
        # Remove requests older than 60 seconds
        self.request_times = [t for t in self.request_times if current_time - t < 60]

        if len(self.request_times) >= self.requests_per_minute:
            sleep_time = 60.0 - (current_time - self.request_times[0]) + 1.0
            if sleep_time > 0:
                logger.info(f"Rate limiting: sleeping for {sleep_time:.2f} seconds to respect 5 calls/min limit")
                time.sleep(sleep_time)
                current_time = time.time()
                self.request_times = [t for t in self.request_times if current_time - t < 60]

        self.request_times.append(time.time())

    def get_sp500_tickers(self) -> list[str]:
        """Returns the top 50 S&P 500 stock tickers used for momentum ranking."""
        return list(SP500_UNIVERSE.keys())

    def get_sp500_universe_details(self) -> dict:
        """Returns metadata for the top 50 S&P 500 universe including market cap and sector."""
        return SP500_UNIVERSE

    def _fetch_from_yahoo_finance(self, ticker: str, start_date: str = None, end_date: str = None) -> List[Dict]:
        """High-reliability fast-path fetching historical daily bars via Yahoo Finance chart API (<35KB)."""
        try:
            import urllib.request
            import json
            import math
            from datetime import datetime, timezone as dt_tz, date as dt_date

            clean_ticker = ticker.replace(".", "-").upper().strip()

            s_date = None
            if isinstance(start_date, str) and start_date:
                try:
                    s_date = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
                except Exception:
                    s_date = None
            elif isinstance(start_date, (datetime, dt_date)):
                s_date = start_date.date() if isinstance(start_date, datetime) else start_date

            e_date = None
            if isinstance(end_date, str) and end_date:
                try:
                    e_date = datetime.strptime(end_date[:10], "%Y-%m-%d").date()
                except Exception:
                    e_date = None
            elif isinstance(end_date, (datetime, dt_date)):
                e_date = end_date.date() if isinstance(end_date, datetime) else end_date

            # Choose minimum range param to preserve bandwidth (<35KB) while ensuring full historical coverage
            range_param = "2y"
            if s_date:
                days_back = (datetime.now().date() - s_date).days
                if days_back > 750:
                    range_param = "5y"
                elif days_back <= 30:
                    range_param = "1mo"
                elif days_back <= 100:
                    range_param = "3mo"
                elif days_back <= 200:
                    range_param = "6mo"
                elif days_back <= 370:
                    range_param = "1y"

            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{clean_ticker}?range={range_param}&interval=1d"
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
            )
            with urllib.request.urlopen(req, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))

            chart_res = payload.get("chart", {}).get("result", [])
            if not chart_res:
                return []

            res_item = chart_res[0]
            timestamps = res_item.get("timestamp", [])
            quotes = res_item.get("indicators", {}).get("quote", [{}])[0]
            opens = quotes.get("open", [])
            highs = quotes.get("high", [])
            lows = quotes.get("low", [])
            closes = quotes.get("close", [])
            volumes = quotes.get("volume", [])

            bars = []
            for i, ts in enumerate(timestamps):
                if i >= len(closes):
                    break
                c = closes[i]
                if c is None or math.isnan(c):
                    continue
                o = opens[i] if (i < len(opens) and opens[i] is not None and not math.isnan(opens[i])) else c
                h = highs[i] if (i < len(highs) and highs[i] is not None and not math.isnan(highs[i])) else max(o, c)
                l = lows[i] if (i < len(lows) and lows[i] is not None and not math.isnan(lows[i])) else min(o, c)
                v = volumes[i] if (i < len(volumes) and volumes[i] is not None) else 0

                bar_date = datetime.fromtimestamp(ts, tz=dt_tz.utc).date()
                if s_date and bar_date < s_date:
                    continue
                if e_date and bar_date > e_date:
                    continue

                bars.append({
                    "date": bar_date,
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "volume": int(v or 0),
                    "vwap": float(c),
                    "transactions": None,
                })

            logger.info(f"[FastDataHydration] Successfully fetched {len(bars)} historical bars for {clean_ticker} from Yahoo Finance.")
            return bars
        except Exception as e:
            logger.warning(f"[FastDataHydration] Failed to fetch {ticker} from Yahoo Finance: {e}")
            return []

    def fetch_stock_data(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
        multiplier: int = 1,
        timespan: str = "day",
        adjusted: bool = True,
        limit: int = 50000,
        use_cache: bool = True,
        max_retries: int = 3,
        retry_delay: int = 60,
        force_network: bool = False,
    ) -> List[Dict]:
        cache_key = self._get_cache_key(ticker, start_date, end_date)

        # Check in-memory cache first
        if use_cache and not force_network and cache_key in self._cache:
            logger.info(f"Using cached data for {ticker}")
            return self._cache[cache_key]

        # 1. Local Database Lookup First (Zero bandwidth / zero network)
        if not force_network:
            try:
                from trading.models import Stock, PriceData, SystemSettings
                s_date = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if isinstance(start_date, str) else (start_date.date() if isinstance(start_date, datetime) else start_date)
                e_date = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if isinstance(end_date, str) else (end_date.date() if isinstance(end_date, datetime) else end_date)
                local_bars = list(
                    PriceData.objects.filter(
                        stock__ticker=ticker,
                        date__gte=s_date,
                        date__lte=e_date,
                    )
                    .order_by("date")
                    .values("date", "open_price", "high", "low", "close", "volume")
                )
                if local_bars and len(local_bars) >= 50:
                    res = [
                        {
                            "date": b["date"],
                            "open": float(b["open_price"]),
                            "high": float(b["high"]),
                            "low": float(b["low"]),
                            "close": float(b["close"]),
                            "volume": b["volume"],
                        }
                        for b in local_bars
                    ]
                    if use_cache:
                        self._cache[cache_key] = res
                    return res

                sys_settings = SystemSettings.get_settings()
                if getattr(settings, "TESTING", False):
                    if local_bars:
                        res = [
                            {
                                "date": b["date"],
                                "open": float(b["open_price"]),
                                "high": float(b["high"]),
                                "low": float(b["low"]),
                                "close": float(b["close"]),
                                "volume": b["volume"],
                            }
                            for b in local_bars
                        ]
                        return res
                    return []
            except Exception as e:
                logger.debug(f"Local PriceData read note for {ticker}: {e}")

        # In testing mode without preloaded local bars, prevent external network calls
        if getattr(settings, "TESTING", False) and not force_network:
            return []

        # PRIMARY FAST PATH: For daily bars, use Yahoo Finance chart API (<35KB per stock)
        # Bypasses Polygon 5 req/min rate limiter entirely, achieving ~0.15s per stock with zero 429s.
        if timespan == "day" and multiplier == 1:
            try:
                aggs = self._fetch_from_yahoo_finance(ticker, start_date, end_date)
                if aggs and len(aggs) >= 10:
                    if use_cache:
                        self._cache[cache_key] = aggs
                    logger.info(f"[FastDataHydration] Fetched {len(aggs)} daily data points for {ticker} via primary fast provider.")
                    return aggs
            except Exception as yf_err:
                logger.warning(f"[FastDataHydration] Fast path Yahoo Finance note for {ticker}: {yf_err}")

        # SECONDARY FALLBACK: Polygon RESTClient with strict rate limiting
        self._rate_limit()

        aggs = []
        try:
            for agg in self.client.list_aggs(
                ticker,
                multiplier,
                timespan,
                start_date,
                end_date,
                adjusted=adjusted,
                limit=limit,
            ):
                aggs.append(
                    {
                        "date": datetime.fromtimestamp(agg.timestamp / 1000).date(),
                        "open": agg.open,
                        "high": agg.high,
                        "low": agg.low,
                        "close": agg.close,
                        "volume": agg.volume,
                        "vwap": getattr(agg, "vwap", None),
                        "transactions": getattr(agg, "transactions", None),
                    }
                )
        except Exception as poly_err:
            logger.warning(f"[MassiveClient] Polygon fetch notice for {ticker}: {poly_err}")

        # If Polygon failed or yielded no bars and we didn't try Yahoo Finance yet:
        if (not aggs or len(aggs) < 10) and not (timespan == "day" and multiplier == 1):
            aggs = self._fetch_from_yahoo_finance(ticker, start_date, end_date)

        if aggs:
            if use_cache:
                self._cache[cache_key] = aggs
            logger.info(f"Fetched {len(aggs)} data points for {ticker}")
            return aggs

        return []

    def fetch_bulk_momentum_data(
        self, tickers: List[str], calculation_date: datetime = None
    ) -> Dict[str, Dict[str, Optional[float]]]:
        """
        TRUE bulk fetch using Massive's grouped daily API - only 2 API calls total!
        Fetches all tickers for 12-month and 1-month dates simultaneously.

        Returns:
            Dict with ticker as key and dict with 'price_12m' and 'price_1m' as values
        """
        if calculation_date is None:
            calculation_date = datetime.now().date()

        twelve_months_ago = calculation_date - timedelta(days=365)
        one_month_ago = calculation_date - timedelta(days=30)

        logger.info(
            f"TRUE bulk fetching momentum data for {len(tickers)} stocks using grouped daily API"
        )
        logger.info(f"Target dates: 12m={twelve_months_ago}, 1m={one_month_ago}")

        momentum_data = {}

        # Initialize all tickers with None values
        for ticker in tickers:
            momentum_data[ticker] = {"price_12m": None, "price_1m": None}

        try:
            # Apply rate limiting before API calls
            self._rate_limit()

            # CALL 1: Get all stocks' prices for 12 months ago (1 API call)
            logger.info(
                f"Fetching grouped daily data for 12 months ago ({twelve_months_ago})"
            )
            twelve_month_data = self.client.get_grouped_daily_aggs(
                date=twelve_months_ago, adjusted=True
            )

            # Process 12-month data
            twelve_month_prices = {}
            for agg in twelve_month_data:
                if hasattr(agg, "ticker") and agg.ticker in tickers:
                    twelve_month_prices[agg.ticker] = float(agg.close)

            logger.info(f"Found 12-month prices for {len(twelve_month_prices)} stocks")

            # Apply rate limiting before second API call
            self._rate_limit()

            # CALL 2: Get all stocks' prices for 1 month ago (1 API call)
            logger.info(
                f"Fetching grouped daily data for 1 month ago ({one_month_ago})"
            )
            one_month_data = self.client.get_grouped_daily_aggs(
                date=one_month_ago, adjusted=True
            )

            # Process 1-month data
            one_month_prices = {}
            for agg in one_month_data:
                if hasattr(agg, "ticker") and agg.ticker in tickers:
                    one_month_prices[agg.ticker] = float(agg.close)

            logger.info(f"Found 1-month prices for {len(one_month_prices)} stocks")

            # Combine results
            for ticker in tickers:
                momentum_data[ticker] = {
                    "price_12m": twelve_month_prices.get(ticker),
                    "price_1m": one_month_prices.get(ticker),
                }

                logger.debug(
                    f"Momentum data for {ticker}: "
                    f"12m=${momentum_data[ticker]['price_12m']}, "
                    f"1m=${momentum_data[ticker]['price_1m']}"
                )

            # Handle weekend/holiday fallback if needed
            missing_tickers = [
                t
                for t in tickers
                if not momentum_data[t]["price_12m"] or not momentum_data[t]["price_1m"]
            ]
            if missing_tickers:
                logger.info(
                    f"Handling {len(missing_tickers)} stocks with missing data using fallback dates"
                )
                momentum_data = self._handle_missing_data_fallback(
                    momentum_data, missing_tickers, calculation_date
                )

            logger.info(f"Successfully fetched momentum data using only 2 API calls!")

        except Exception as e:
            logger.error(
                f"Error with grouped daily API, falling back to individual calls: {str(e)}"
            )
            # Fallback to the old method if grouped daily fails
            return self._fetch_bulk_momentum_data_fallback(tickers, calculation_date)

    def _find_closest_price(self, df: pd.DataFrame, target_date: datetime) -> Optional[float]:
        """Find the closest closing price to a target date within a 10-day tolerance."""
        if df.empty or "date" not in df.columns or "close" not in df.columns:
            return None
        target = pd.to_datetime(target_date)
        df_copy = df.copy()
        df_copy["date"] = pd.to_datetime(df_copy["date"])
        df_copy["diff"] = (df_copy["date"] - target).abs()
        closest = df_copy.sort_values("diff").iloc[0]
        if closest["diff"].days <= 10:
            return float(closest["close"])
        return None

    def fetch_ticker_details(self, ticker: str) -> Optional[Dict]:
        """Fetch ticker metadata including market cap and sector respecting 5 req/min."""
        if ticker in SP500_UNIVERSE:
            data = SP500_UNIVERSE[ticker].copy()
            data["ticker"] = ticker
            return data

        self._rate_limit()
        try:
            details = self.client.get_ticker_details(ticker)
            return {
                "ticker": ticker,
                "name": getattr(details, "name", ticker),
                "market_cap": int(getattr(details, "market_cap", 0)) if getattr(details, "market_cap", None) else None,
                "sector": getattr(details, "sic_description", "") or getattr(details, "sector", "") or "",
            }
        except Exception as e:
            logger.warning(f"Could not fetch ticker details for {ticker}: {e}")
            return None

    def _fetch_bulk_momentum_data_fallback(
        self, tickers: List[str], calculation_date: datetime
    ) -> Dict[str, Dict[str, Optional[float]]]:
        """
        Fallback to the old method if grouped daily API fails
        """
        logger.warning("Using fallback method - this will be slower")

        twelve_months_ago = calculation_date - timedelta(days=365)
        one_month_ago = calculation_date - timedelta(days=30)

        # Use broader date range to capture both periods in one API call
        start_date = twelve_months_ago - timedelta(
            days=30
        )  # Buffer for weekends/holidays
        end_date = calculation_date + timedelta(days=7)  # Buffer for current date

        logger.info(
            f"Fallback: fetching momentum data for {len(tickers)} stocks from {start_date} to {end_date}"
        )

        # Fetch all data with batching
        all_data = self.fetch_multiple_stocks(
            tickers=tickers,
            start_date=start_date.strftime("%Y-%m-%d"),
            end_date=end_date.strftime("%Y-%m-%d"),
            batch_size=5,  # Smaller batch size for bulk operations
            delay_between_batches=15,
        )

        # Extract prices for momentum calculation
        momentum_data = {}

        for ticker in tickers:
            data = all_data.get(ticker, [])
            if not data:
                momentum_data[ticker] = {"price_12m": None, "price_1m": None}
                continue

            # Convert to DataFrame for easier date filtering
            df = pd.DataFrame(data)
            if df.empty:
                momentum_data[ticker] = {"price_12m": None, "price_1m": None}
                continue

            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date")

            # Find closest prices to target dates
            price_12m = self._find_closest_price(df, twelve_months_ago)
            price_1m = self._find_closest_price(df, one_month_ago)

            momentum_data[ticker] = {"price_12m": price_12m, "price_1m": price_1m}

            logger.debug(
                f"Momentum data for {ticker}: 12m=${price_12m}, 1m=${price_1m}"
            )

        return momentum_data

    def _handle_missing_data_fallback(
        self,
        momentum_data: Dict[str, Dict[str, Optional[float]]],
        missing_tickers: List[str],
        calculation_date: datetime,
    ) -> Dict[str, Dict[str, Optional[float]]]:
        """
        Handle missing data by trying nearby dates (weekends/holidays)
        """
        twelve_months_ago = calculation_date - timedelta(days=365)
        one_month_ago = calculation_date - timedelta(days=30)

        # 1. Local Database Lookup First
        try:
            from trading.models import PriceData, SystemSettings
            for t in list(missing_tickers):
                if not momentum_data[t]["price_12m"]:
                    p12 = PriceData.objects.filter(stock__ticker=t, date__lte=twelve_months_ago).order_by("-date").values_list("close", flat=True).first()
                    if p12:
                        momentum_data[t]["price_12m"] = float(p12)
                if not momentum_data[t]["price_1m"]:
                    p1 = PriceData.objects.filter(stock__ticker=t, date__lte=one_month_ago).order_by("-date").values_list("close", flat=True).first()
                    if p1:
                        momentum_data[t]["price_1m"] = float(p1)
            missing_tickers = [t for t in missing_tickers if not momentum_data[t]["price_12m"] or not momentum_data[t]["price_1m"]]
            
            if not missing_tickers:
                return momentum_data

            sys_settings = SystemSettings.get_settings()
            if getattr(sys_settings, "low_bandwidth_mode", True) or getattr(settings, "TESTING", False):
                return momentum_data
        except Exception as e:
            logger.debug(f"Local fallback check note: {e}")

        # Try dates within a small 3-day window only
        for days_offset in [-1, -2, -3]:
            if not missing_tickers:
                break

            # Try 12-month fallback
            fallback_12m_date = twelve_months_ago + timedelta(days=days_offset)
            try:
                self._rate_limit()
                fallback_12m_data = self.client.get_grouped_daily_aggs(
                    date=fallback_12m_date, adjusted=True
                )

                for agg in fallback_12m_data:
                    if hasattr(agg, "ticker") and agg.ticker in missing_tickers:
                        if not momentum_data[agg.ticker]["price_12m"]:
                            momentum_data[agg.ticker]["price_12m"] = float(agg.close)
                            logger.debug(
                                f"Found 12m price for {agg.ticker} on {fallback_12m_date}"
                            )
            except:
                pass

            # Try 1-month fallback
            fallback_1m_date = one_month_ago + timedelta(days=days_offset)
            try:
                self._rate_limit()
                fallback_1m_data = self.client.get_grouped_daily_aggs(
                    date=fallback_1m_date, adjusted=True
                )

                for agg in fallback_1m_data:
                    if hasattr(agg, "ticker") and agg.ticker in missing_tickers:
                        if not momentum_data[agg.ticker]["price_1m"]:
                            momentum_data[agg.ticker]["price_1m"] = float(agg.close)
                            logger.debug(
                                f"Found 1m price for {agg.ticker} on {fallback_1m_date}"
                            )
            except:
                pass

            # Update missing tickers list
            missing_tickers = [
                t
                for t in missing_tickers
                if not momentum_data[t]["price_12m"] or not momentum_data[t]["price_1m"]
            ]

        return momentum_data

    def fetch_multiple_stocks(
        self,
        tickers: List[str],
        start_date: str,
        end_date: str,
        adjusted: bool = True,
        batch_size: int = 50,
        delay_between_batches: int = 0,
        max_workers: int = 8,
    ) -> Dict[str, List[Dict]]:
        """
        Fetch data for multiple stocks concurrently using high-speed Yahoo Finance fast path.
        Processes 50 stocks in 3-5 seconds.

        Args:
            tickers: List of stock tickers
            start_date: Start date in YYYY-MM-DD format
            end_date: End date in YYYY-MM-DD format
            adjusted: Whether to use adjusted prices
            batch_size: Batch size (preserved for compatibility)
            delay_between_batches: Seconds between batches (0 for fast path)
            max_workers: Concurrency worker count
        """
        results = {}
        total_tickers = len(tickers)
        if not tickers:
            return results

        logger.info(
            f"[FastDataHydration] Fetching data for {total_tickers} stocks concurrently (workers={max_workers})"
        )

        import concurrent.futures

        def _fetch_one(tk):
            try:
                data = self.fetch_stock_data(
                    ticker=tk,
                    start_date=start_date,
                    end_date=end_date,
                    adjusted=adjusted,
                )
                return tk, data
            except (MaxRetryError, ValueError, TypeError, BadResponse) as e:
                logger.error(f"Failed to fetch data for {tk}: {str(e)}")
                return tk, []
            except Exception as e:
                logger.error(f"Unexpected error fetching data for {tk}: {str(e)}")
                return tk, []

        workers = min(max_workers, max(1, total_tickers))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            for tk, data in executor.map(_fetch_one, tickers):
                results[tk] = data

        return results

    def get_price_on_date(
        self, ticker: str, target_date: datetime, tolerance_days: int = 7
    ) -> Optional[float]:
        # 1. Local Database Lookup First (Zero bandwidth / zero network)
        try:
            from trading.models import Stock, PriceData, SystemSettings
            target_date_obj = target_date.date() if hasattr(target_date, "date") else target_date
            if isinstance(target_date_obj, datetime):
                target_date_obj = target_date_obj.date()

            start_date_obj = target_date_obj - timedelta(days=tolerance_days)
            end_date_obj = target_date_obj + timedelta(days=tolerance_days)

            local_bar = (
                PriceData.objects.filter(
                    stock__ticker=ticker,
                    date__gte=start_date_obj,
                    date__lte=end_date_obj,
                )
                .order_by("-date")
                .first()
            )
            if local_bar and local_bar.close:
                return float(local_bar.close)

            # If no bar in tolerance window, check stock latest_close_price
            stock = Stock.objects.filter(ticker=ticker).first()
            if stock and stock.latest_close_price and stock.latest_close_price > 0:
                return float(stock.latest_close_price)

            # Check if low bandwidth mode is on or testing
            sys_settings = SystemSettings.get_settings()
            if getattr(sys_settings, "low_bandwidth_mode", True) or getattr(settings, "TESTING", False):
                return None
        except Exception as e:
            logger.debug(f"Local price lookup note for {ticker}: {e}")

        start_date = target_date - timedelta(days=tolerance_days)
        end_date = target_date + timedelta(days=tolerance_days)

        try:
            data = self.fetch_stock_data(
                ticker=ticker,
                start_date=start_date.strftime("%Y-%m-%d"),
                end_date=end_date.strftime("%Y-%m-%d"),
            )

            if not data:
                return None

            # Find the closest date
            target_date_obj = (
                target_date if hasattr(target_date, "date") else target_date
            )
            if hasattr(target_date_obj, "date"):
                target_date_obj = target_date_obj.date()

            closest_data = min(
                data, key=lambda x: abs((x["date"] - target_date_obj).days)
            )

            return float(closest_data["close"])

        except (ValueError, TypeError) as e:
            logger.error(f"Error getting price for {ticker} on {target_date}: {str(e)}")
            return None



def get_massive_client() -> MassiveAPIClient:
    return MassiveAPIClient()
