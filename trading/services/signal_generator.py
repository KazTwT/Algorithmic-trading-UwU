from decimal import Decimal
import math
from typing import List, Dict, Optional
import logging

logger = logging.getLogger(__name__)


def get_rank_weight(rank_index: int, total_candidates: int) -> Decimal:
    """
    Computes linearly decreasing rank weight for candidate at index (0-based, 0 = highest momentum).
    Sum of weights across all candidates equals 1.0 (100%).
    Candidate 0 (Rank 1) gets the highest weight, descending to candidate N-1.
    """
    if total_candidates <= 0:
        return Decimal("0")
    if total_candidates == 1:
        return Decimal("1.0")

    # Sum of 1..N = N * (N + 1) / 2
    rank_sum = Decimal(str((total_candidates * (total_candidates + 1)) // 2))
    # Rank 1 (index 0) gets N, Rank 2 gets N-1, etc.
    numerator = Decimal(str(total_candidates - rank_index))
    return numerator / rank_sum


def calculate_rank_weighted_signals(
    portfolio, top_scores, total_capital: Optional[Decimal] = None
) -> List[Dict]:
    """Calculates position sizes proportional to momentum ranking.

    The higher the momentum score (and higher the rank), the more capital is allocated.
    top_scores can be MomentumScore objects or Stock objects with momentum info.
    """
    n = len(top_scores)
    if n == 0:
        return []

    # Determine available capital pool to distribute
    from django.conf import settings
    MAX_PER_STOCK = Decimal(str(getattr(settings, "MAX_PER_STOCK_CAPITAL", "5000.00")))
    if total_capital is not None and total_capital > 0:
        capital_pool = Decimal(str(total_capital))
    elif portfolio and portfolio.current_cash > 0:
        capital_pool = Decimal(str(portfolio.current_cash))
    elif portfolio and portfolio.total_value > 0:
        capital_pool = Decimal(str(portfolio.total_value))
    else:
        # Default baseline for simulated/dry-run signal sizing (e.g. $25,000 for top 10 stocks)
        capital_pool = MAX_PER_STOCK * Decimal(str(max(5, n)))

    # Batch prefetch latest prices to eliminate N+1 database queries
    stocks = [s.stock if hasattr(s, "stock") else s for s in top_scores]
    latest_prices = {}
    for s in stocks:
        if getattr(s, "latest_close_price", None) and s.latest_close_price > 0:
            latest_prices[s.id] = s.latest_close_price

    missing_ids = [s.id for s in stocks if s.id not in latest_prices]
    if missing_ids:
        from trading.models import PriceData
        # Single query for missing stock prices
        recent_rows = (
            PriceData.objects.filter(stock_id__in=missing_ids)
            .order_by("stock_id", "-date")
            .values_list("stock_id", "close")
        )
        for sid, close in recent_rows:
            if sid not in latest_prices and close:
                latest_prices[sid] = Decimal(str(close))

    signals = []
    for idx, score_record in enumerate(top_scores):
        if hasattr(score_record, "stock"):
            stock = score_record.stock
            rank = getattr(score_record, "rank", idx + 1)
            score_val = getattr(score_record, "momentum_score", None)
        else:
            stock = score_record
            rank = idx + 1
            score_val = None

        # Compute rank weight (Higher momentum -> Higher allocation)
        rank_weight = get_rank_weight(idx, n)
        # Cap at $5,000 per stock maximum
        target_allocation = min(round(capital_pool * rank_weight, 2), MAX_PER_STOCK)

        # Fetch latest price from pre-fetched map or fallback
        price = latest_prices.get(stock.id) or getattr(stock, "latest_close_price", None) or Decimal("100.00")
        if price <= Decimal("0"):
            price = Decimal("100.00")

        # Calculate integer shares
        target_shares = math.floor(float(target_allocation) / float(price)) if price > 0 else 0

        signals.append(
            {
                "stock": stock,
                "action": "BUY",
                "rank": rank,
                "momentum_score": score_val,
                "quantity": max(1, target_shares),
                "price": price,
                "target_value": target_allocation,
                "weight_percent": round(rank_weight * Decimal("100"), 2),
            }
        )

    return signals