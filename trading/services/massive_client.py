from django.conf import settings
from massive import RESTClient
import pandas as pd
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Optional
import logging
import threading
import time
from urllib3.exceptions import MaxRetryError
from massive.exceptions import BadResponse

logger = logging.getLogger(__name__)

from trading.services.sp500_constituents import SP500_CONSTITUENTS

# Full S&P 500 universe (ticker -> {"name", "sector"}) used for screening and seeding.
SP500_UNIVERSE = {
    ticker: dict(details) for ticker, details in SP500_CONSTITUENTS.items()
}

# A local series is only reusable without a network call when it reaches the
# requested end date.  The window absorbs weekends and exchange holidays, so a
# Friday close still serves a Monday request (Three-day holiday weekend: four
# calendar days).
LOCAL_HISTORY_STALE_DAYS = 7


class MassiveAPIClient:
    def __init__(self, api_key: str = None, requests_per_minute: int = 5):
        self.api_key = (
            api_key or getattr(settings, "MASSIVE_API_KEY", "") or ""
        ).strip()
        # The key is optional: the daily-bar path uses Yahoo first and local
        # PriceData before that.  Raising here crashed dashboard/autotrader
        # startup for a deployment that never configured the paid provider.
        # Never fall back to a committed key; simply leave the Polygon client
        # unbound when no key is configured.
        self.client = RESTClient(self.api_key) if self.api_key else None
        self.requests_per_minute = requests_per_minute
        self._cache = {}  # Simple in-memory cache
        self.request_times = []
        # Prefetch runs in worker threads; an unsynchronised read/append let
        # every worker see an empty window and exceed the provider's limit.
        self._rate_lock = threading.Lock()

    def _get_cache_key(self, ticker: str, start_date: str, end_date: str) -> str:
        """Generate cache key for API requests"""
        return f"{ticker}:{start_date}:{end_date}"

    def _rate_limit(self):
        """Implement rate limiting to strictly respect Massive's req/min limit."""
        with self._rate_lock:
            current_time = time.time()
            # Remove requests older than 60 seconds
            self.request_times = [
                t for t in self.request_times if current_time - t < 60
            ]

            if len(self.request_times) >= self.requests_per_minute:
                sleep_time = 60.0 - (current_time - self.request_times[0]) + 1.0
                if sleep_time > 0:
                    logger.info(
                        "Rate limiting: sleeping for %.2f seconds to respect "
                        "%s calls/min limit",
                        sleep_time,
                        self.requests_per_minute,
                    )
                    time.sleep(sleep_time)
                    current_time = time.time()
                    self.request_times = [
                        t for t in self.request_times if current_time - t < 60
                    ]

            self.request_times.append(time.time())

    def get_sp500_tickers(self) -> list[str]:
        """Returns every S&P 500 ticker in the bundled universe."""
        return list(SP500_UNIVERSE.keys())

    def get_sp500_universe_details(self) -> dict:
        """Returns metadata for the full S&P 500 universe including name and sector."""
        return SP500_UNIVERSE

    def _fetch_from_yahoo_finance(self, ticker: str, start_date: str = None, end_date: str = None) -> List[Dict]:
        """High-reliability fast-path fetching historical daily bars via Yahoo Finance chart API (<35KB)."""
        try:
            import urllib.request
            import json
            import math
            from datetime import datetime, timezone as dt_tz, date as dt_date
            from zoneinfo import ZoneInfo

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
            indicators = res_item.get("indicators", {})
            quotes = (indicators.get("quote") or [{}])[0]
            opens = quotes.get("open", [])
            highs = quotes.get("high", [])
            lows = quotes.get("low", [])
            closes = quotes.get("close", [])
            volumes = quotes.get("volume", [])
            # The chart API returns split/dividend-adjusted closes alongside
            # the raw OHLC arrays.  Persisting the raw close as adjusted (the
            # old fallback) makes a split look like a real crash to the V10
            # adjustment reader.
            adjcloses = (indicators.get("adjclose") or [{}])[0].get("adjclose") or []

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

                # A daily bar belongs to its New York session date.  Using the
                # UTC date lets an overnight timestamp surface as the next
                # day's phantom session.
                bar_date = datetime.fromtimestamp(
                    ts, tz=ZoneInfo("America/New_York")
                ).date()
                if s_date and bar_date < s_date:
                    continue
                if e_date and bar_date > e_date:
                    continue

                has_adjusted = (
                    i < len(adjcloses)
                    and adjcloses[i] is not None
                    and not math.isnan(adjcloses[i])
                    and adjcloses[i] > 0
                )
                # Never substitute the raw close for a missing adjusted close.
                # That marks the row as adjusted and hides a split from the V10
                # reader; leaving it NULL lets missing_adjusted force a re-fetch.
                adj = float(adjcloses[i]) if has_adjusted else None

                bars.append({
                    "date": bar_date,
                    "open": float(o),
                    "high": float(h),
                    "low": float(l),
                    "close": float(c),
                    "adjusted_close": adj,
                    "volume": int(v or 0),
                    "vwap": float(c),
                    "transactions": None,
                })

            # Never hand today's unfinished bar to a writer: persisting it as a
            # close makes the V10 host believe the completed session moved to a
            # date that has not closed yet.
            from trading.services.v10_history import completed_sessions_only

            bars = completed_sessions_only(bars)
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
                from trading.models import PriceData
                from trading.services.market_calendar import is_trading_day
                s_date = datetime.strptime(start_date[:10], "%Y-%m-%d").date() if isinstance(start_date, str) else (start_date.date() if isinstance(start_date, datetime) else start_date)
                e_date = datetime.strptime(end_date[:10], "%Y-%m-%d").date() if isinstance(end_date, str) else (end_date.date() if isinstance(end_date, datetime) else end_date)
                local_bars = list(
                    PriceData.objects.filter(
                        stock__ticker=ticker,
                        date__gte=s_date,
                        date__lte=e_date,
                    )
                    .order_by("date")
                    .values(
                        "date",
                        "open_price",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "adjusted_close",
                    )
                )
                if local_bars and len(local_bars) >= 50:
                    # A local cache may only answer the request without a
                    # network call when it is complete in *both* directions and
                    # carries the adjusted prices the caller asked for.  Before
                    # this check a fresh tail short-circuited the fetch even
                    # when the requested start was years older, and the returned
                    # dicts omitted adjusted_close so a raw-only row could never
                    # be repaired.
                    newest = local_bars[-1]["date"]
                    oldest = local_bars[0]["date"]
                    # A requested start may fall on a weekend/holiday; only a
                    # gap over actual sessions means the local series is
                    # missing history.
                    start_gap_days = (oldest - s_date).days
                    if start_gap_days <= 0:
                        start_covered = True
                    elif start_gap_days > LOCAL_HISTORY_STALE_DAYS:
                        start_covered = False
                    else:
                        start_covered = not any(
                            is_trading_day(s_date + timedelta(days=offset))
                            for offset in range(start_gap_days)
                        )
                    end_current = (
                        e_date is None
                        or (e_date - newest).days <= LOCAL_HISTORY_STALE_DAYS
                    )
                    adjusted_ok = not adjusted or all(
                        b["adjusted_close"] is not None
                        and b["adjusted_close"] > 0
                        for b in local_bars
                    )
                    if start_covered and end_current and adjusted_ok:
                        res = [
                            {
                                "date": b["date"],
                                "open": float(b["open_price"]),
                                "high": float(b["high"]),
                                "low": float(b["low"]),
                                "close": float(b["close"]),
                                "adjusted_close": (
                                    float(b["adjusted_close"])
                                    if b["adjusted_close"] is not None
                                    else None
                                ),
                                "volume": b["volume"],
                            }
                            for b in local_bars
                        ]
                        if use_cache:
                            self._cache[cache_key] = res
                        return res

                if getattr(settings, "TESTING", False):
                    # Test mode still never reaches a real provider, but it must
                    # not hand back the same incomplete cache the production
                    # path just refused: that hides range/adjusted gaps in
                    # tests.  Callers that need offline local data preload a
                    # complete series.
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

        # SECONDARY FALLBACK: Polygon RESTClient with strict rate limiting.
        # Without a configured key there is no Polygon client; the Yahoo/local
        # paths above are the only providers available.
        if self.client is None:
            logger.info(
                "[FastDataHydration] MASSIVE_API_KEY is not configured; "
                "no Polygon fallback for %s.",
                ticker,
            )
            return []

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
                        "date": datetime.fromtimestamp(
                            agg.timestamp / 1000, tz=timezone.utc
                        ).date(),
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

        # Only fall back to the Yahoo daily chart when Polygon returned nothing
        # at all.  The old ``len(aggs) < 10`` threshold also replaced valid
        # intraday aggregates with daily bars, and it discarded a real result
        # whenever the offline guard blocked the secondary request.
        if not aggs and timespan == "day" and multiplier == 1:
            aggs = self._fetch_from_yahoo_finance(ticker, start_date, end_date)

        # Daily closes are only usable after that session has closed.  Apply the
        # same completeness rule to every provider, not just the V10 seeder.
        if aggs and timespan == "day" and multiplier == 1:
            from trading.services.v10_history import completed_sessions_only

            aggs = completed_sessions_only(aggs)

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

        if self.client is None:
            # Bulk grouped-daily requires the Polygon key; use the per-ticker
            # fallback (local DB/Yahoo) instead of crashing the caller.
            return self._fetch_bulk_momentum_data_fallback(
                tickers, calculation_date
            )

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
            if getattr(settings, "TESTING", False):
                # A guarded/offline test must not fan out hundreds of provider
                # requests (each rate-limited and sleeping) after the grouped
                # endpoint fails; return the initialized None map instead.
                logger.info(
                    "[MassiveClient] TESTING: skipping bulk fallback network fan-out"
                )
                return momentum_data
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

        if self.client is None:
            return None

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
            except Exception as exc:
                logger.debug(f"[MassiveClient] 12m fallback price lookup note: {exc}")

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
            except Exception as exc:
                logger.debug(f"[MassiveClient] 1m fallback price lookup note: {exc}")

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
            from trading.models import PriceData, SystemSettings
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

            # No bar in the tolerance window is a missing session, not a reason
            # to return an unrelated price.  The old fallback returned the
            # stock's *latest* close here, so a 12-month-ago lookup compared
            # today's price with today's price (momentum 0) whenever the back
            # bar was absent.  Fall through to the provider (or None in
            # low-bandwidth mode) instead.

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
