from decimal import Decimal
import math


def calculate_rank_weighted_signals(portfolio, top_scores):
    """Calculates position sizes proportional to momentum ranking.

    top_scores must be ordered by rank ascending (rank 1 to 10).
    """
    total_cash = portfolio.current_cash
    n = len(top_scores)

    if n == 0 or total_cash <= 0:
        return []

    # Sum of ranks denominator: n * (n + 1) / 2
    rank_sum = Decimal(str((n * (n + 1)) // 2))

    signals = []
    for score_record in top_scores:
        stock = score_record.stock
        rank = score_record.rank  # 1 for highest momentum, 10 for lowest

        # Compute weight: (N - rank + 1) / rank_sum
        rank_weight = Decimal(str(n - rank + 1)) / rank_sum
        target_allocation = total_cash * rank_weight

        # Fetch latest price
        latest_price_obj = stock.prices.order_by('-date').first()
        if not latest_price_obj or latest_price_obj.close <= 0:
            continue

        price = latest_price_obj.close

        # Calculate integer shares
        target_shares = math.floor(target_allocation / price)

        if target_shares > 0:
            signals.append(
                {
                    'stock': stock,
                    'action': 'BUY',
                    'quantity': target_shares,
                    'price': price,
                    'target_value': Decimal(str(target_shares)) * price,
                    'weight_percent': rank_weight * Decimal('100'),
                }
            )

    return signals