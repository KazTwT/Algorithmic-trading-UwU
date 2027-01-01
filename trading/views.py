from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.views.decorators.csrf import csrf_exempt
from django.urls import reverse
from django.core.cache import cache
from datetime import timedelta

import uuid
import math
import re
import secrets
import logging
from decimal import Decimal
from django.db import transaction
from django.db.models import Count, Min, Max, F, Q
from trading.models import Stock, PriceData, MomentumScore, TradingSignal, RebalanceEvent, SystemSettings, AutomationLog, SimulationRun, SettingsChange
from trading.services.numeric import (
    parse_finite_decimal,
    parse_positive_finite_decimal,
)
from trading.services.live_mode import (
    LIVE_CONFIRM_PHRASE,
    confirmation_matches,
    is_live_transition,
    live_enable_blocker,
    record_mode_change,
)
from trading.services.price_cache import invalidate_latest_close_cache
from trading.services.bar_provenance import provider_daily_bar_fields
from portfolio.models import (
    MAX_PAPER_CASH,
    Portfolio,
    Position,
    Trade,
    PerformanceMetric,
    trim_portfolio_name,
    unique_portfolio_name,
)

logger = logging.getLogger(__name__)


def _visible_portfolios(request):
    """Books this operator may see: shared (owner=None) or their own.

    Mirrors ``trading.services.active_account.owned_portfolios`` without the
    is_active filter so a soft-deleted book stays reachable for its owner.
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return Portfolio.objects.none()
    return Portfolio.objects.filter(Q(owner__isnull=True) | Q(owner=user))


def _staff_only(request):
    """403 for a non-staff operator touching process-wide risk controls."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_staff", False):
        return None
    return JsonResponse(
        {"success": False, "error": "Staff privileges are required for global risk controls."},
        status=403,
    )


def _settings_refusal(request, message):
    """Reject a settings POST with a message both the AJAX and form paths show."""
    if request.headers.get("x-requested-with") == "XMLHttpRequest" or request.POST.get("format") == "json":
        return JsonResponse({"success": False, "error": message}, status=400)
    messages.error(request, message)
    return redirect("trading:settings")


def _clamp_to_field(field_name: str, value: Decimal) -> Decimal:
    """Clamp ``value`` into ``SystemSettings.<field_name>``'s column envelope.

    A finite number that overflows ``max_digits`` saves fine on SQLite and then
    raises ``InvalidOperation`` the next time the row is read, which bricks
    every page that touches the settings object.  Clamping to the column's own
    ceiling keeps the stored value readable whatever the form posts.
    """

    field = SystemSettings._meta.get_field(field_name)
    places = Decimal(1).scaleb(-field.decimal_places)
    ceiling = Decimal(10) ** (field.max_digits - field.decimal_places) - places
    return max(-ceiling, min(ceiling, value)).quantize(places)


def get_latest_close_prices(stock_ids):
    """
    High-performance cached price resolver for positions, universe, and signals.
    Resolves latest close price per stock using LocMemCache with indexed SQLite fallback.
    Eliminates full table scans over PriceData.
    """
    if not stock_ids:
        return {}
    cleaned_ids = list({int(sid) for sid in stock_ids if sid is not None})
    if not cleaned_ids:
        return {}

    from trading.services.price_cache import latest_close_cache_key

    cache_keys = {sid: latest_close_cache_key(sid) for sid in cleaned_ids}
    cached = cache.get_many(cache_keys.values())

    result = {}
    missing_ids = []
    for sid, k in cache_keys.items():
        if k in cached:
            # Raw SQL / an older cache entry can yield a float; every caller
            # multiplies this by a Decimal (signals target value), so normalize
            # the public resolver contract to Decimal.
            value = cached[k]
            result[sid] = (
                value if isinstance(value, Decimal) else Decimal(str(value))
            )
        else:
            missing_ids.append(sid)

    if missing_ids:
        from datetime import date as _date

        from django.db import connection

        from trading.services.bar_provenance import rth_close_problem

        placeholders = ",".join(["%s"] * len(missing_ids))
        to_cache = {}
        best = {}
        with connection.cursor() as cursor:
            # MAX(date) is not enough: a present night/partial print has a later
            # date but cannot prove an RTH close.  Rank rows per stock and keep
            # the newest bar the engine would actually accept.
            cursor.execute(
                "SELECT stock_id, date, session_kind, close_minute_et, close "
                "FROM ("
                "  SELECT stock_id, date, session_kind, close_minute_et, close,"
                "         ROW_NUMBER() OVER ("
                "             PARTITION BY stock_id ORDER BY date DESC"
                "         ) AS rn "
                "  FROM trading_pricedata "
                f"  WHERE stock_id IN ({placeholders}) AND close > 0"
                ") ranked "
                "WHERE rn <= 30 "
                "ORDER BY stock_id, date DESC",
                missing_ids,
            )
            for sid, day, kind, minute, close in cursor.fetchall():
                if sid in best:
                    continue
                if not hasattr(day, "year"):
                    try:
                        day = _date.fromisoformat(str(day)[:10])
                    except ValueError:
                        continue
                if rth_close_problem(day, kind, minute) is None:
                    best[sid] = close
        for sid, close in best.items():
            value = close if isinstance(close, Decimal) else Decimal(str(close))
            result[sid] = value
            to_cache[cache_keys[sid]] = value
        if to_cache:
            cache.set_many(to_cache, 60)

    return result


def _latest_stored_close(stock_id):
    """Newest stored close for one stock, without materializing its history."""

    return (
        PriceData.objects.filter(stock_id=stock_id)
        .order_by('-date')
        .values_list('close', flat=True)
        .first()
    )


def _latest_verified_stored_close(stock_id):
    """Newest stored RTH close for one stock (bounded tail scan)."""

    from trading.services.bar_provenance import rth_close_problem

    rows = (
        PriceData.objects.filter(stock_id=stock_id, close__isnull=False)
        .order_by("-date")
        .values_list("date", "close", "session_kind", "close_minute_et")[:10]
    )
    for day, close, kind, minute in rows:
        if close is None or close <= 0:
            continue
        if rth_close_problem(day, kind, minute) is None:
            return close
    return None


def _row_adjusted_close(row):
    """Provider-adjusted close, or ``None`` when the provider did not supply it.

    Never falls back to the raw close: a populated ``adjusted_close`` is what
    marks a bar as split/dividend-adjusted, and faking it hides split gaps.
    """
    value = row.get("adjusted_close")
    return Decimal(str(value)) if value is not None else None


def _upsert_price_history(stock, rows):
    """Insert unseen bars and repair existing dates in place.

    Universe Refresh used to skip every date it already had, so a raw-only,
    split-adjusted or provider-corrected bar could never be repaired.  Returns
    ``(created, updated)`` and writes RTH provenance for every repaired row.
    """

    existing = {
        day: (pk, adjusted)
        for day, pk, adjusted in stock.price_data.values_list(
            "date", "id", "adjusted_close"
        )
    }
    by_date = {}
    for row in rows:
        day = row["date"]
        adjusted = _row_adjusted_close(row)
        if (
            adjusted is None
            and day in existing
            and existing[day][1] is not None
        ):
            # A provider payload without adjclose must not wipe a valid one.
            adjusted = existing[day][1]
        by_date[day] = dict(
            open_price=Decimal(str(row["open"])),
            high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])),
            close=Decimal(str(row["close"])),
            volume=int(row["volume"] or 0),
            adjusted_close=adjusted,
            **provider_daily_bar_fields(day),
        )

    new_objs = []
    update_objs = []
    for day, values in by_date.items():
        existing_id = existing.get(day, (None, None))[0]
        if existing_id is not None:
            update_objs.append(
                PriceData(id=existing_id, stock=stock, date=day, **values)
            )
        else:
            new_objs.append(PriceData(stock=stock, date=day, **values))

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
    if new_objs or update_objs:
        invalidate_latest_close_cache(stock_ids=[stock.id])
    return len(new_objs), len(update_objs)


def _coerce_int(value, default, minimum=None, maximum=None):
    """Parse an untrusted query/form integer, falling back instead of raising 500."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None:
        parsed = max(minimum, parsed)
    if maximum is not None:
        parsed = min(maximum, parsed)
    return parsed


def _parse_portfolio_id(raw):
    """Return a positive integer portfolio id, or None for malformed input."""
    try:
        portfolio_id = int(raw)
    except (TypeError, ValueError):
        return None
    return portfolio_id if portfolio_id > 0 else None


def _safe_order_error(error: object) -> str:
    """Map a broker/DB exception to a public message without raw details.

    Manual order endpoints show this text (JSON or flash); the raw exception is
    logged server-side by the caller.  Never include hostnames, driver text,
    SQL, credentials, or broker payloads in it.
    """

    text = str(error).lower()
    if "closed" in text:
        return (
            "Market is currently closed. Brokerage rejected the order. Orders "
            "can be submitted during market hours (Mon-Fri 9:30 AM - 4:00 PM ET)."
        )
    if "insufficient qty" in text or "held for orders" in text:
        return (
            "The broker could not release the shares for this order. "
            "Reconcile open orders and retry."
        )
    if "buying power" in text or "insufficient funds" in text:
        return "The broker rejected the order for insufficient buying power."
    if "timeout" in text or "timed out" in text or "no response" in text:
        return (
            "The broker did not confirm the order. Check open orders before "
            "retrying."
        )
    if "401" in text or "unauthorized" in text or "signature" in text:
        return "The broker rejected the request credentials. Reconnect the broker account."
    return (
        "The order could not be completed. Check the broker connection and "
        "open orders; details were written to the server log."
    )


def home_portfolio(request):
    """Render the ultra-minimalist personal portfolio and architecture index."""
    return render(request, 'trading/personal_portfolio.html')


def _dashboard_context(request, portfolio=None):
    """Build the dashboard context.

    Split out of :func:`dashboard` so the v12 UI at ``/ui/desk/`` can render the
    same real state through a different template.  Nothing here writes to the
    database: a plain GET must stay read-only.

    ``portfolio`` is the account the caller has already resolved (the v12
    active account).  When it is given and still active it wins over the
    ``target_portfolio`` setting; the legacy dashboard passes nothing and keeps
    the old resolution order.
    """
    # Get latest momentum calculation date (cached for 60s)
    calculation_date = cache.get("latest_momentum_calculation_date")
    if calculation_date is None:
        latest_momentum = MomentumScore.objects.order_by('-calculation_date').first()
        calculation_date = latest_momentum.calculation_date if latest_momentum else timezone.now().date()
        cache.set("latest_momentum_calculation_date", calculation_date, 60)
    
    # Get momentum statistics (cached for 120s).  A missing market-data key
    # must degrade to an empty panel, never a 500: the dashboard still renders
    # the V8 state from the local history.
    momentum_stats = cache.get(f"dashboard_momentum_stats_{calculation_date}")
    if momentum_stats is None:
        try:
            from trading.services.momentum_calculator import get_momentum_calculator

            momentum_calculator = get_momentum_calculator()
            momentum_stats = momentum_calculator.get_momentum_statistics(calculation_date)
        except Exception as exc:
            logger.warning("Dashboard momentum statistics unavailable: %s", exc)
            momentum_stats = {}
        cache.set(f"dashboard_momentum_stats_{calculation_date}", momentum_stats, 120)
    
    # Get top and bottom performers (cached for 120s to eliminate DB query on every render)
    cached_performers = cache.get(f"dashboard_performers_{calculation_date}")
    if cached_performers is None:
        top_performers = list(MomentumScore.objects.filter(
            calculation_date=calculation_date,
            is_top_quintile=True
        ).select_related('stock').order_by('-momentum_score')[:10])
        bottom_performers = list(MomentumScore.objects.filter(
            calculation_date=calculation_date,
            quintile=5
        ).select_related('stock').order_by('momentum_score')[:10])
        cache.set(f"dashboard_performers_{calculation_date}", (top_performers, bottom_performers), 120)
    else:
        top_performers, bottom_performers = cached_performers
    
    # Get recent rebalance events
    recent_rebalances = list(RebalanceEvent.objects.order_by('-date')[:5])
    
    # Get active portfolios and main portfolio holdings.  Rendering the
    # dashboard is a read-only operation: it must never fabricate a $100k
    # portfolio or restore/retarget a broker connection on a plain GET.
    portfolios = list(_visible_portfolios(request).filter(is_active=True))
    connected_ports = []
    try:
        from trading.services.order_router import _is_broker_connected
        connected_ports = [p for p in portfolios if _is_broker_connected(p)]
    except Exception:
        connected_ports = [p for p in portfolios if p.snaptrade_account_id and p.snaptrade_user_id]
    # Prefer the caller's account (the v12 active account), then the configured
    # execution target for display, but never rewrite the setting from a GET.
    preferred_portfolio = SystemSettings.get_settings().target_portfolio
    if portfolio is not None and portfolio in portfolios:
        main_portfolio = portfolio
    elif preferred_portfolio is not None and preferred_portfolio in portfolios:
        main_portfolio = preferred_portfolio
    else:
        main_portfolio = connected_ports[0] if connected_ports else (portfolios[0] if portfolios else None)

    # Rendering the dashboard is a read-only operation.  It must never retarget
    # the execution settings or arm auto-trading just because a broker is
    # connected; those mutations belong to an explicit POST (settings/save).
    active_positions = []
    total_positions_val = Decimal("0.00")
    total_unrealized_pnl = Decimal("0.00")
    if main_portfolio:
        positions = list(main_portfolio.positions.filter(quantity__gt=0).select_related('stock'))

        # Batch prefetch latest close prices to eliminate N+1 queries using subquery & cache
        stock_ids = [pos.stock_id for pos in positions]
        latest_prices = get_latest_close_prices(stock_ids)

        # Attach cached close price to avoid any template N+1 lookups
        for pos in positions:
            pos.stock._cached_latest_close = latest_prices.get(pos.stock_id)

        # Refresh current prices (preserving live broker quotes when present) in-memory for zero latency
        for pos in positions:
            price_to_use = pos.current_price or latest_prices.get(pos.stock_id)
            if price_to_use:
                pos.update_current_value(price_to_use)

        main_portfolio.calculate_total_value(positions)

        active_positions = sorted(positions, key=lambda p: p.current_value, reverse=True)
        total_positions_val = sum(p.current_value for p in active_positions)
        total_unrealized_pnl = sum(p.unrealized_pnl for p in active_positions)

    # Metric Calculations: Open Orders & Realized Win Rate
    open_orders = []
    open_orders_count = 0
    win_rate = None

    if main_portfolio:
        from trading.services.order_router import OPEN_ORDER_STATUSES

        open_orders = list(Trade.objects.filter(
            portfolio=main_portfolio,
            status__in=OPEN_ORDER_STATUSES,
        ).select_related('stock').order_by('-created_at')[:10])
        open_orders_count = len(open_orders)
        if open_orders_count == 10:
            open_orders_count = Trade.objects.filter(
                portfolio=main_portfolio,
                status__in=OPEN_ORDER_STATUSES,
            ).count()

        filled_sells = Trade.objects.filter(portfolio=main_portfolio, trade_type='SELL', status='FILLED')
        if filled_sells.exists():
            latest_perf = PerformanceMetric.objects.filter(portfolio=main_portfolio).order_by('-date').first()
            if latest_perf and (latest_perf.winning_trades + latest_perf.losing_trades) > 0:
                win_rate = (Decimal(str(latest_perf.winning_trades)) / Decimal(str(latest_perf.winning_trades + latest_perf.losing_trades))) * Decimal("100")
            else:
                wins = filled_sells.filter(filled_price__gt=F('price')).count()
                total_closed = filled_sells.count()
                if total_closed > 0:
                    win_rate = (Decimal(str(wins)) / Decimal(str(total_closed))) * Decimal("100")

    # Get recent automated activity & trades (materialize as lists)
    recent_logs = list(AutomationLog.objects.order_by('-timestamp')[:15])
    recent_trades = list(Trade.objects.filter(quantity__gt=0).select_related('portfolio', 'stock').order_by('-created_at')[:8])
    system_settings = SystemSettings.get_settings()

    # Dynamic Macro Market Regime (matches the engine the bot actually trades)
    from trading.services.market_regime import get_display_regime
    market_regime_data = get_display_regime(
        calculation_date=calculation_date, strategy=system_settings.strategy
    )

    # Dynamic Session Alpha
    session_alpha = Decimal("0.00")
    if main_portfolio and main_portfolio.initial_cash and main_portfolio.initial_cash > Decimal("0"):
        session_alpha = ((main_portfolio.total_value - main_portfolio.initial_cash) / main_portfolio.initial_cash) * Decimal("100.00")
    
    is_broker_connected = False
    if main_portfolio:
        # Use the same backend-aware check as execution.  Testing only the
        # SnapTrade fields labelled Alpaca-direct deployments "Paper Mode" and
        # hid the live broker panel.
        try:
            from trading.services.order_router import _is_broker_connected
            is_broker_connected = _is_broker_connected(main_portfolio)
        except Exception:
            is_broker_connected = bool(
                getattr(main_portfolio, 'snaptrade_user_secret', '')
                and main_portfolio.snaptrade_account_id
            )
    
    # Activity Tracker (GitHub & Claude Style) - Cached with 30s TTL for fast rendering
    cached_counts = cache.get("dashboard_activity_counts")
    if not cached_counts:
        total_signals_executed = Trade.objects.filter(status='FILLED').count()
        total_orders_placed = Trade.objects.count()
        signals_activity_count = AutomationLog.objects.filter(action__in=['SIGNAL_GEN', 'UNPEND']).count()
        portfolio_activity_count = total_orders_placed + AutomationLog.objects.filter(action__in=['BROKER_SYNC', 'CYCLE_RUN']).count()
        risk_activity_count = AutomationLog.objects.filter(action__in=['STOP_LOSS', 'TAKE_PROFIT', 'ADVANCED_ORDER', 'CIRCUIT_BREAKER']).count()
        system_activity_count = AutomationLog.objects.filter(action__in=['CYCLE_RUN', 'STRATEGY_V5', 'BROKER_SYNC']).count()
        cached_counts = {
            'total_signals_executed': total_signals_executed,
            'total_orders_placed': total_orders_placed,
            'signals_activity_count': signals_activity_count,
            'portfolio_activity_count': portfolio_activity_count,
            'risk_activity_count': risk_activity_count,
            'system_activity_count': system_activity_count,
        }
        cache.set("dashboard_activity_counts", cached_counts, 30)
    else:
        total_signals_executed = cached_counts['total_signals_executed']
        total_orders_placed = cached_counts['total_orders_placed']
        signals_activity_count = cached_counts['signals_activity_count']
        portfolio_activity_count = cached_counts['portfolio_activity_count']
        risk_activity_count = cached_counts['risk_activity_count']
        system_activity_count = cached_counts['system_activity_count']

    # 28-day GitHub contribution-style grid (4 weeks) - Cached with 60s TTL
    activity_grid = cache.get("dashboard_activity_grid_28d")
    if activity_grid is None:
        from django.db.models.functions import TruncDate

        today = timezone.now().date()
        start_date = today - timedelta(days=27)
        window_start = timezone.now() - timedelta(days=28)

        # Aggregate per day in SQL: loading every trade/log timestamp into
        # Python made the dashboard cost grow with total history.
        trade_counts = dict(
            Trade.objects.filter(created_at__gte=window_start)
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(actions=Count("id"))
            .values_list("day", "actions")
        )
        log_counts = dict(
            AutomationLog.objects.filter(timestamp__gte=window_start)
            .annotate(day=TruncDate("timestamp"))
            .values("day")
            .annotate(actions=Count("id"))
            .values_list("day", "actions")
        )
        daily_actions = {}
        for source in (trade_counts, log_counts):
            for day, actions in source.items():
                daily_actions[day] = daily_actions.get(day, 0) + int(actions)

        activity_grid = []
        for day_offset in range(28):
            cur_day = start_date + timedelta(days=day_offset)
            actions_n = daily_actions.get(cur_day, 0)

            # Intensity level: 0 (none), 1 (1-2), 2 (3-5), 3 (6-10), 4 (11+)
            if actions_n == 0:
                level = 0
            elif actions_n <= 2:
                level = 1
            elif actions_n <= 5:
                level = 2
            elif actions_n <= 10:
                level = 3
            else:
                level = 4

            activity_grid.append({
                'date': cur_day.strftime('%b %d, %Y'),
                'short_date': cur_day.strftime('%b %d'),
                'weekday': cur_day.strftime('%a'),
                'actions_count': actions_n,
                'level': level,
                'is_today': (cur_day == today),
            })
        cache.set("dashboard_activity_grid_28d", activity_grid, 60)

    # Combined Claude-style activity events
    activity_timeline = []
    for t in recent_trades:
        activity_timeline.append({
            'timestamp': t.created_at,
            'type': 'TRADE',
            'action': f"{t.trade_type} {t.quantity} {t.stock.ticker}",
            'badge_class': 'bg-success-subtle text-success border border-success-subtle' if t.trade_type == 'BUY' else 'bg-danger-subtle text-danger border border-danger-subtle',
            'details': f"{t.order_type} @ ${t.price or t.filled_price or 0:.2f} Â· Status: {t.status}",
            'source_page': 'Portfolio Desk',
            'icon': 'bi-arrow-left-right',
        })
    for l in recent_logs[:8]:
        activity_timeline.append({
            'timestamp': l.timestamp,
            'type': 'LOG',
            'action': l.get_action_display() if hasattr(l, 'get_action_display') else l.action,
            'badge_class': 'bg-primary-subtle text-primary border border-primary-subtle' if l.status == 'SUCCESS' else ('bg-danger-subtle text-danger border border-danger-subtle' if l.status == 'ERROR' else 'bg-secondary-subtle text-secondary border'),
            'details': l.redacted_details or 'Engine cycle executed',
            'source_page': 'Strategy Engine' if 'SIGNAL' in l.action or 'V5' in l.action else ('Risk Desk' if 'STOP' in l.action or 'CIRCUIT' in l.action else 'System'),
            'icon': 'bi-cpu' if 'STRATEGY' in l.action or 'V5' in l.action else ('bi-shield-check' if 'STOP' in l.action or 'CIRCUIT' in l.action else 'bi-activity'),
        })
    activity_timeline.sort(key=lambda x: x['timestamp'], reverse=True)
    activity_timeline = activity_timeline[:10]

    signals = cache.get("dashboard_unexecuted_signals_v8")
    if signals is None:
        # V8 trades its own cross-section.  Legacy momentum signals for
        # individual equities are not strategy output and must never be
        # presented as actionable trades.
        from trading.services.v8_panel import universe_tickers

        signals = list(
            TradingSignal.objects.filter(
                is_executed=False, stock__ticker__in=universe_tickers()
            )
            .select_related("stock", "momentum_score")
            .order_by("-signal_date", "signal_type", "id")[:8]
        )
        for s in signals:
            try:
                if s.momentum_score and s.momentum_score.momentum_score:
                    s.display_score = int(round(float(s.momentum_score.momentum_score)))
                else:
                    s.display_score = 75
            except Exception:
                s.display_score = 75
        cache.set("dashboard_unexecuted_signals_v8", signals, 15)

    # Real prices for the quick-trade estimate.  The old template carried a
    # hardcoded legacy ticker table (NVDA/AAPL/MSFT...) which mis-stated the
    # cash requirement for the book's own holdings.
    trade_prices = {}
    for pos in active_positions:
        px = pos.current_price or getattr(pos.stock, "_cached_latest_close", None)
        if px and float(px) > 0:
            trade_prices[pos.stock.ticker.upper()] = float(px)
    # Use the indexed MAX(date) resolver instead of walking every stored bar
    # for the V8 cross-section on each dashboard render.
    from trading.services.v8_panel import universe_tickers

    v8_stocks = list(
        Stock.objects.filter(ticker__in=universe_tickers()).only("id", "ticker")
    )
    latest_v8_prices = get_latest_close_prices([s.id for s in v8_stocks])
    for stock in v8_stocks:
        close = latest_v8_prices.get(stock.id)
        if close is not None and float(close) > 0:
            trade_prices[stock.ticker.upper()] = float(close)

    context = {
        'trade_prices': trade_prices,
        'calculation_date': calculation_date,
        'momentum_stats': momentum_stats,
        'top_performers': top_performers,
        'bottom_performers': bottom_performers,
        'recent_rebalances': recent_rebalances,
        'portfolios': portfolios,
        'main_portfolio': main_portfolio,
        'is_broker_connected': is_broker_connected,
        'active_positions': active_positions,
        'active_positions_count': len(active_positions),
        'positions': active_positions,
        'long_term_count': len([p for p in active_positions if p.is_long_term]),
        'normal_trade_count': len([p for p in active_positions if not p.is_long_term]),
        'signals': signals,
        'total_positions_val': total_positions_val,
        'total_unrealized_pnl': total_unrealized_pnl,
        'session_alpha': session_alpha,
        'market_regime_data': market_regime_data,
        'open_orders_count': open_orders_count,
        'open_orders': open_orders,
        'win_rate': win_rate,
        'recent_logs': recent_logs,
        'recent_trades': recent_trades,
        'system_settings': system_settings,
        'total_signals_executed': total_signals_executed,
        'total_orders_placed': total_orders_placed,
        'signals_activity_count': signals_activity_count,
        'portfolio_activity_count': portfolio_activity_count,
        'risk_activity_count': risk_activity_count,
        'system_activity_count': system_activity_count,
        'activity_grid': activity_grid,
        'activity_timeline': activity_timeline,
    }
    
    return context


def dashboard(request):
    """Render the main trading dashboard with momentum rankings, portfolio performance, and recent activity."""
    return render(request, 'trading/dashboard.html', _dashboard_context(request))


def portfolio_detail(request, portfolio_id):
    """Display detailed breakdown of an individual portfolio including holdings, trades, and signals."""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id)
    
    # Get current positions (including short positions with quantity != 0)
    positions = list(portfolio.positions.exclude(quantity=0).select_related('stock'))
    
    stock_ids = [pos.stock_id for pos in positions]
    latest_prices = get_latest_close_prices(stock_ids)

    for pos in positions:
        pos.stock._cached_latest_close = latest_prices.get(pos.stock_id)

    # Refresh current prices (preserving live broker quotes when present) in-memory for zero latency
    for pos in positions:
        price_to_use = pos.current_price or latest_prices.get(pos.stock_id)
        if price_to_use:
            pos.update_current_value(price_to_use)
            
    portfolio.calculate_total_value(positions)
    
    # Get recent trades
    recent_trades = list(portfolio.trades.filter(quantity__gt=0).select_related('stock').order_by('-created_at')[:20])

    # Attach a plain-language "why" to each trade: the most recent strategy
    # signal for that stock at or before the trade. Falls back to the broker
    # error (for rejected orders) or "Manual order" when nothing is recorded.
    trade_stock_ids = {t.stock_id for t in recent_trades if t.stock_id}
    signals_by_stock = {}
    if trade_stock_ids:
        # Bound the lookup: only recent signals can explain a recent trade,
        # and the row cap keeps a long multi-slot signal history from being
        # loaded into memory on every page view.
        signal_cutoff = timezone.now() - timedelta(days=60)
        for sig in (
            TradingSignal.objects.filter(
                stock_id__in=trade_stock_ids,
                created_at__gte=signal_cutoff,
            )
            .exclude(reason="")
            .select_related("stock")
            .order_by("stock_id", "-created_at")[:500]
        ):
            signals_by_stock.setdefault(sig.stock_id, []).append(sig)
    from trading.services.redaction import redact_secrets

    for trade in recent_trades:
        why = ""
        candidates = signals_by_stock.get(trade.stock_id, [])
        # Prefer the signal on the same side as the trade, so an exit is never
        # explained by the original entry signal (or vice versa).
        for sig in candidates:
            if sig.created_at and sig.created_at <= trade.created_at and sig.signal_type == trade.trade_type:
                why = sig.reason
                break
        if not why:
            for sig in candidates:
                if sig.created_at and sig.created_at <= trade.created_at:
                    why = sig.reason
                    break
        if not why:
            why = redact_secrets((trade.error_message or "").strip())
        if not why and getattr(trade, "source", "manual") != "manual":
            why = trade.source_label
        trade.why = why or "Manual order"

    # Get active open/pending orders.  Use the shared status set so ACCEPTED /
    # NEW / HELD / PARTIALLY_FILLED working orders are visible instead of
    # falling through to the empty state.
    from trading.services.order_router import OPEN_ORDER_STATUSES

    open_orders = list(portfolio.trades.filter(
        status__in=OPEN_ORDER_STATUSES,
        is_settled=False,
    ).select_related('stock', 'parent_trade').order_by('-created_at'))
    
    # Get recent signals
    recent_signals = list(TradingSignal.objects.filter(
        stock_id__in=stock_ids
    ).select_related('stock', 'momentum_score').order_by('-signal_date')[:10])
    
    # Calculate performance metrics
    total_positions_value = sum(pos.current_value for pos in positions)
    total_unrealized_pnl = sum(pos.unrealized_pnl for pos in positions)

    # V8 is a four-name book; the retired 25-slot capacity view is gone.
    per_stock_cap = SystemSettings.get_settings().max_capital_per_stock or Decimal("5000.00")

    from trading.services.order_router import _is_broker_connected
    portfolio_broker_connected = _is_broker_connected(portfolio)

    context = {
        'portfolio': portfolio,
        'portfolio_broker_connected': portfolio_broker_connected,
        'positions': positions,
        'open_orders': open_orders,
        'recent_trades': recent_trades,
        'recent_signals': recent_signals,
        'total_positions_value': total_positions_value,
        'total_unrealized_pnl': total_unrealized_pnl,
        'per_stock_cap': per_stock_cap,
    }
    
    return render(request, 'trading/portfolio_detail.html', context)


def momentum_scores(request):
    """Display historical and current momentum scores and rankings for tracked stocks."""
    # Get latest calculation date
    latest_date = request.GET.get('date')
    if latest_date:
        from datetime import datetime
        try:
            calculation_date = datetime.strptime(latest_date, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            # Untrusted query input: fall back to the latest stored score
            # instead of raising a 500.
            latest_date = None
            calculation_date = timezone.now().date()
    else:
        calculation_date = timezone.now().date()
    
    if not latest_date:
        latest_momentum = MomentumScore.objects.order_by('-calculation_date').first()
        calculation_date = latest_momentum.calculation_date if latest_momentum else timezone.now().date()
    
    # Get all scores for the date
    scores = MomentumScore.objects.filter(
        calculation_date=calculation_date
    ).select_related('stock').order_by('-momentum_score')
    
    # Get available dates for dropdown
    available_dates = MomentumScore.objects.values_list(
        'calculation_date', flat=True
    ).distinct().order_by('-calculation_date')[:30]
    
    context = {
        'scores': scores,
        'top_quintile_count': scores.filter(quintile=1).count(),
        'calculation_date': calculation_date,
        'available_dates': available_dates,
        'system_settings': SystemSettings.get_settings(),
    }
    
    return render(request, 'trading/momentum_scores.html', context)


def trading_signals(request):
    """Display generated BUY and SELL trading signals grouped by status and market regime."""
    portfolio_id = request.GET.get('portfolio_id')
    active_portfolios = list(_visible_portfolios(request).filter(is_active=True))

    selected_portfolio = None
    if portfolio_id:
        try:
            selected_portfolio = _visible_portfolios(request).filter(id=portfolio_id, is_active=True).first()
        except (ValueError, TypeError):
            selected_portfolio = None
    if not selected_portfolio and active_portfolios:
        selected_portfolio = active_portfolios[0]

    if not active_portfolios:
        signals = []
    else:
        target_portfolios = [selected_portfolio] if selected_portfolio else active_portfolios
        from trading.services.v8_panel import universe_tickers

        # A GET only filters in memory.  Deleting non-universe/executed/orphan
        # rows here made a page refresh mutate the signal table.
        active_stock_ids = set(
            Stock.objects.filter(
                position__portfolio__in=target_portfolios,
                position__quantity__gt=0,
            ).values_list('id', flat=True)
        )

        all_signals = list(
            TradingSignal.objects.filter(
                is_executed=False, stock__ticker__in=universe_tickers()
            )
            .select_related("stock", "momentum_score")
            .order_by("-signal_date", "signal_type", "momentum_score__rank", "id")
        )
        # In-memory filter out unexecuted SELL signals for stocks not held in target portfolio
        signals = [
            s for s in all_signals
            if not (s.signal_type == 'SELL' and s.stock_id not in active_stock_ids)
        ]

    # Batch prefetch latest close prices for all stocks in signals before any calculations
    stock_ids = {s.stock_id for s in signals}
    latest_prices = get_latest_close_prices(stock_ids)

    for s in signals:
        s.stock._cached_latest_close = latest_prices.get(s.stock_id)

    # Group by signal type for summary (in Python memory to avoid duplicate DB queries)
    buy_signals_count = sum(1 for s in signals if s.signal_type == 'BUY')
    sell_signals_count = sum(1 for s in signals if s.signal_type == 'SELL')
    pending_signals = signals
    pending_buys = [s for s in signals if s.signal_type == 'BUY']
    pending_sells = [s for s in signals if s.signal_type == 'SELL']

    # Display a computed notional for a pending buy without persisting it on a
    # GET; execution sizes from target_quantity/price when target_value is unset.
    for s in pending_buys:
        if not s.target_value or s.target_value <= Decimal("0"):
            price = s.stock._cached_latest_close
            qty = s.target_quantity or 5
            # Without a real quote the order cannot be sized. Leave the value
            # empty so the execution path reports "price unavailable" instead
            # of inventing a $150 fill.
            if price and price > Decimal("0"):
                s.target_value = Decimal(str(qty)) * Decimal(str(price))

    total_to_invest = sum((s.target_value or Decimal('0')) for s in pending_buys)

    # Market regime reported by the same V8 replay the execution host uses.
    from trading.services.market_regime import get_display_regime
    market_regime_data = get_display_regime(
        calculation_date=timezone.now().date(),
        strategy=SystemSettings.get_settings().strategy,
    )
    market_regime = market_regime_data["label"]

    settings_obj = SystemSettings.get_settings()
    stop_pct = float(settings_obj.stop_loss_pct) / 100.0
    target_pct = float(settings_obj.profit_target_pct) / 100.0

    for s in signals:
        price = latest_prices.get(s.stock_id)
        if price and price > Decimal("0"):
            s.computed_target_price = round(float(price) * (1.0 + target_pct), 2)
            s.computed_stop_price = round(float(price) * (1.0 - stop_pct), 2)
        else:
            # No quote: do not invent target/stop levels from a $100 fallback.
            s.computed_target_price = None
            s.computed_stop_price = None

    context = {
        'signals': signals,
        'buy_signals_count': buy_signals_count,
        'sell_signals_count': sell_signals_count,
        'pending_signals_count': len(pending_signals),
        'pending_buys_count': len(pending_buys),
        'pending_sells_count': len(pending_sells),
        'total_to_invest': total_to_invest,
        'market_regime': market_regime,
        'market_regime_data': market_regime_data,
        'system_settings': settings_obj,
        'selected_portfolio': selected_portfolio,
        'last_cycle_log': AutomationLog.objects.filter(action='CYCLE_RUN').order_by('-timestamp').first(),
    }

    return render(request, 'trading/trading_signals.html', context)


def api_momentum_data(request):
    """API endpoint for momentum chart data"""
    # The legacy momentum chart was serialising every scanner ticker across up
    # to ten years (tens of MB).  One year is plenty for a trend chart.
    days = _coerce_int(request.GET.get('days'), 30, minimum=1, maximum=365)
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days)
    from trading.services.v8_panel import universe_tickers

    # Get momentum scores over time
    scores_by_date = {}
    scores = MomentumScore.objects.filter(
        calculation_date__gte=start_date,
        calculation_date__lte=end_date,
        stock__ticker__in=universe_tickers(),
    ).order_by('calculation_date').values(
        'calculation_date', 'momentum_score', 'stock__ticker'
    )[:3650]
    
    for score in scores:
        date_str = score['calculation_date'].isoformat()
        if date_str not in scores_by_date:
            scores_by_date[date_str] = []
        scores_by_date[date_str].append({
            'ticker': score['stock__ticker'],
            'momentum': float(score['momentum_score'])
        })
    
    return JsonResponse(scores_by_date)


def api_portfolio_performance(request, portfolio_id):
    """API endpoint for portfolio performance chart"""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id)
    days = _coerce_int(request.GET.get('days'), 30, minimum=1, maximum=3650)
    
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days)
    
    portfolio.calculate_total_value()
    
    # Get performance metrics
    metrics = list(portfolio.performance_metrics.filter(
        date__gte=start_date,
        date__lte=end_date
    ).order_by('date'))
    
    # Ensure current metric exists for today's chart rendering without DB write lock
    today_metric = portfolio.performance_metrics.filter(date=end_date).first()
    cum_ret = ((portfolio.total_value - portfolio.initial_cash) / portfolio.initial_cash) if portfolio.initial_cash > 0 else Decimal('0')
    
    if not today_metric:
        class EphemeralTodayMetric:
            date = end_date
            total_value = portfolio.total_value
            cumulative_return = cum_ret
        metrics.append(EphemeralTodayMetric())
        metrics.sort(key=lambda m: m.date)
    else:
        today_metric.total_value = portfolio.total_value
        today_metric.cumulative_return = cum_ret

    dates = [metric.date.isoformat() for metric in metrics]
    values = [float(metric.total_value) for metric in metrics]
    returns = [round(float(metric.cumulative_return or 0) * 100.0, 2) for metric in metrics]

    # If only 1 metric point exists, prepend creation date baseline
    if len(dates) == 1:
        created_date = portfolio.created_at.date()
        if created_date < end_date:
            dates.insert(0, created_date.isoformat())
        else:
            dates.insert(0, (end_date - timedelta(days=1)).isoformat())
        values.insert(0, float(portfolio.initial_cash))
        returns.insert(0, 0.0)

    data = {
        'dates': dates,
        'values': values,
        'returns': returns,
        'initial_cash': float(portfolio.initial_cash),
        'current_value': float(portfolio.total_value),
        'total_pnl': float(portfolio.total_value - portfolio.initial_cash),
        'total_pnl_pct': round(float(cum_ret * Decimal('100.0')), 2),
    }
    
    return JsonResponse(data)


def create_portfolio(request):
    """Handle portfolio creation for simulated paper accounts or live brokerage connections."""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        account_type = request.POST.get('account_type', 'simulated')
        
        cash_val = parse_positive_finite_decimal(
            request.POST.get('initial_cash') or request.POST.get('account_cash')
        )
        if cash_val is None or cash_val > MAX_PAPER_CASH:
            cash_val = Decimal('100000.00')
        cash_val = cash_val.quantize(Decimal('0.01'))
            
        if not name:
            messages.error(request, 'Portfolio name is required.')
            return render(request, 'trading/create_portfolio.html', {'portfolios': _visible_portfolios(request).filter(is_active=True)})
            
        snaptrade_user_id = request.POST.get('snaptrade_user_id', '').strip()
        snaptrade_account_id = request.POST.get('snaptrade_account_id', '').strip()
        snaptrade_user_secret = request.POST.get('snaptrade_user_secret', '').strip() or request.session.get('snaptrade_user_secret', '')
        
        # Check duplicate name
        name = unique_portfolio_name(name)

        portfolio = Portfolio.objects.create(
            name=name,
            description=description,
            initial_cash=cash_val,
            current_cash=cash_val,
            total_value=cash_val,
            snaptrade_user_id=snaptrade_user_id,
            snaptrade_account_id=snaptrade_account_id,
            snaptrade_user_secret=snaptrade_user_secret,
            owner=request.user if request.user.is_authenticated else None,
            is_active=True
        )

        # Safety: Disable auto_trading_enabled globally upon new portfolio creation
        # to ensure the background automation engine does not immediately dump cash
        # into new positions without explicit user consent.
        sys_settings = SystemSettings.get_settings()
        sys_settings.auto_trading_enabled = False
        sys_settings.target_portfolio = portfolio
        # A newly created paper portfolio must not inherit a stale "broker"
        # execution mode from a previously connected account.
        from trading.services.order_router import _is_broker_connected
        sys_settings.execution_mode = "broker" if _is_broker_connected(portfolio) else "paper"
        sys_settings.save(update_fields=['auto_trading_enabled', 'target_portfolio', 'execution_mode'])

        messages.success(request, f'Portfolio "{portfolio.name}" created successfully with ${cash_val:,.2f} starting capital.')
        return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)

    portfolios = _visible_portfolios(request).filter(is_active=True)
    context = {
        'portfolios': portfolios,
    }
    return render(request, 'trading/create_portfolio.html', context)


def portfolio_list(request):
    """Render list of all active user portfolios."""
    portfolios = list(_visible_portfolios(request).filter(is_active=True).order_by('name'))
    context = {
        'portfolios': portfolios,
    }
    return render(request, 'trading/portfolio_list.html', context)


def delete_portfolio(request, portfolio_id):
    """Handle soft deletion of a user portfolio."""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id)
    portfolios = _visible_portfolios(request).filter(is_active=True)
    
    if request.method == 'POST':
        # Check if this is a confirmation
        if request.POST.get('confirm_delete') == 'yes':
            portfolio_name = portfolio.name
            
            # SnapTrade user & connection cleanup.  A failed revoke must abort
            # the deletion: wiping local credentials while the brokerage link
            # remains active hides a live connection and falsely reports
            # success.
            revoke_failed = False
            if portfolio.snaptrade_user_id:
                try:
                    from trading.services.snaptrade_client import get_trading_executor
                    executor = get_trading_executor()

                    # Try to disable/delete the brokerage authorization for this connection
                    if portfolio.snaptrade_user_secret and hasattr(executor.snaptrade, "connections"):
                        auths_resp = executor.snaptrade.connections.list_brokerage_authorizations(
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=portfolio.snaptrade_user_secret,
                        )
                        auths = auths_resp.body if hasattr(auths_resp, "body") else auths_resp
                        if isinstance(auths, list):
                            for auth in auths:
                                auth_id = getattr(auth, "id", None) or (auth.get("id") if isinstance(auth, dict) else None)
                                if auth_id:
                                    executor.snaptrade.connections.disable_brokerage_authorization(
                                        authorization_id=str(auth_id),
                                        user_id=portfolio.snaptrade_user_id,
                                        user_secret=portfolio.snaptrade_user_secret,
                                    )
                                    logger.info(f"Disabled SnapTrade authorization {auth_id} for portfolio {portfolio.id}")

                    other_ports = Portfolio.objects.filter(
                        snaptrade_user_id=portfolio.snaptrade_user_id,
                        is_active=True
                    ).exclude(id=portfolio.id)
                    if not other_ports.exists():
                        executor.snaptrade.authentication.delete_snap_trade_user(user_id=portfolio.snaptrade_user_id)
                        logger.info(f"Deleted SnapTrade user {portfolio.snaptrade_user_id}")
                except Exception as ex:
                    revoke_failed = True
                    logger.error(
                        "SnapTrade revoke failed for portfolio %s: %s",
                        portfolio.id,
                        ex,
                        exc_info=True,
                    )

            if revoke_failed:
                messages.error(
                    request,
                    f'Portfolio "{portfolio_name}" was NOT deleted: the '
                    "brokerage authorization could not be revoked. Retry, or "
                    "revoke the connection in SnapTrade first. The details "
                    "were written to the server log.",
                )
                return redirect(
                    'trading:portfolio_detail', portfolio_id=portfolio.id
                )

            # Disconnect and soft delete
            portfolio.is_active = False
            portfolio.snaptrade_user_id = ""
            portfolio.snaptrade_account_id = ""
            portfolio.snaptrade_user_secret = ""
            portfolio.save(update_fields=['is_active', 'snaptrade_user_id', 'snaptrade_account_id', 'snaptrade_user_secret'])

            # Clean up snapshot JSON file
            try:
                import os
                from django.conf import settings as django_settings
                snapshot_file = django_settings.DATA_DIR / "saved_portfolio_snapshot.json"
                if os.path.exists(snapshot_file):
                    os.remove(snapshot_file)
            except Exception:
                pass

            # Clear all unexecuted trading signals so stale signals from removed portfolio don't linger
            TradingSignal.objects.filter(is_executed=False).delete()
            if not Portfolio.objects.filter(is_active=True).exists():
                TradingSignal.objects.all().delete()

            # Update SystemSettings if target_portfolio was the deleted one
            try:
                settings_obj = SystemSettings.get_settings()
                if settings_obj.target_portfolio_id == portfolio.id:
                    next_portfolio = Portfolio.objects.filter(is_active=True).first()
                    settings_obj.target_portfolio = next_portfolio
                    settings_obj.save(update_fields=['target_portfolio'])
            except Exception:
                pass

            messages.success(request, f'Portfolio "{portfolio_name}" has been deleted successfully.')
            return redirect('trading:portfolio_list')
        else:
            messages.error(request, 'Portfolio deletion was cancelled.')
            return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)
    
    # Calculate statistics for confirmation dialog
    total_positions = portfolio.positions.filter(quantity__gt=0).count()
    total_trades = portfolio.trades.count()
    
    context = {
        'portfolio': portfolio,
        'portfolios': portfolios,
        'total_positions': total_positions,
        'total_trades': total_trades,
    }
    return render(request, 'trading/delete_portfolio.html', context)


def rename_portfolio(request, portfolio_id):
    """Rename a portfolio."""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id)
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    new_name = (request.POST.get('name') or '').strip()
    new_desc = request.POST.get('description')

    if not new_name:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('format') == 'json':
            return JsonResponse({'success': False, 'error': 'Portfolio name cannot be empty.'})
        messages.error(request, 'Portfolio name cannot be empty.')
        return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)

    # Check for duplicate names (excluding self)
    new_name = trim_portfolio_name(new_name)
    if Portfolio.objects.filter(name=new_name).exclude(id=portfolio.id).exists():
        err_msg = f'A portfolio named "{new_name}" already exists. Please choose a different name.'
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('format') == 'json':
            return JsonResponse({'success': False, 'error': err_msg})
        messages.error(request, err_msg)
        return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)

    old_name = portfolio.name
    portfolio.name = new_name
    if new_desc is not None:
        portfolio.description = new_desc.strip()
    portfolio.save()

    msg = f'Portfolio renamed from "{old_name}" to "{new_name}".'
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('format') == 'json':
        return JsonResponse({'success': True, 'message': msg, 'name': new_name, 'description': portfolio.description})

    messages.success(request, msg)
    return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)


def initiate_snaptrade_auth(request):
    """Initiate SnapTrade OAuth flow using official SDK with full error protection"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    
    try:
        from snaptrade_client import SnapTrade, SnapTradeAuth

        # Check if SnapTrade credentials are configured
        client_id = getattr(settings, 'SNAPTRADE_CLIENT_ID', '')
        consumer_key = getattr(settings, 'SNAPTRADE_CLIENT_SECRET', '')
        
        if not client_id or not consumer_key:
            return JsonResponse({
                'success': False,
                'error': 'SnapTrade API credentials not configured. Please set SNAPTRADE_CLIENT_ID and SNAPTRADE_CLIENT_SECRET in your environment variables.'
            })
        
        # Initialize SnapTrade client
        snaptrade = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=consumer_key,
                client_id=client_id,
            )
        )
        
        # Generate a unique user ID for SnapTrade and an OAuth state nonce.
        # The callback must prove it belongs to this browser session; a bare
        # uid query parameter (and the global uid-keyed cache) let any visitor
        # adopt another user's broker credentials.
        user_id = str(uuid.uuid4())
        oauth_state = secrets.token_urlsafe(32)
        portfolio_name = (request.POST.get('name') or '').strip() or 'Live Portfolio'
        portfolio_desc = (request.POST.get('description') or '').strip()
        selected_brokerage = (request.POST.get('selected_brokerage') or '').strip().upper()
        
        portfolio_creation_data = {
            'name': portfolio_name,
            'description': portfolio_desc,
            'selected_brokerage': selected_brokerage or 'ALPACA'
        }
        
        # Register user with SnapTrade using SDK
        register_response = snaptrade.authentication.register_snap_trade_user(
            body={'userId': user_id}
        )
        
        user_secret = register_response.body.get('userSecret') if hasattr(register_response, 'body') and isinstance(register_response.body, dict) else register_response.get('userSecret')
        if not user_secret:
            return JsonResponse({'success': False, 'error': 'Failed to obtain SnapTrade user secret.'})
        
        # Bind the pending flow to this browser session.  The cache fallback is
        # keyed by the unguessable state nonce, never by a caller-supplied uid.
        if not hasattr(request, 'session'):
            return JsonResponse({
                'success': False,
                'error': 'A browser session is required to connect a brokerage.'
            })
        request.session['snaptrade_oauth_state'] = oauth_state
        request.session['snaptrade_user_id'] = user_id
        request.session['snaptrade_user_secret'] = user_secret
        request.session['portfolio_creation_data'] = portfolio_creation_data
        
        logger.info("SnapTrade user registered successfully.")
        
        # Build callback redirect URI with the session-bound state nonce.
        callback_path = reverse('trading:snaptrade_callback')
        redirect_uri = request.build_absolute_uri(f"{callback_path}?state={oauth_state}")
        
        # Determine target broker value
        if selected_brokerage in ['ALPACA', 'ALPACA-PAPER', 'ALPACA_PAPER']:
            broker_value = 'ALPACA-PAPER'
            immediate_redirect = True
        elif selected_brokerage in ['', 'ALL', 'LIVE', 'CHOOSE', 'CUSTOM', 'NONE']:
            # Allow user to pick ANY live brokerage from the SnapTrade portal
            broker_value = None
            immediate_redirect = False
        else:
            broker_value = selected_brokerage
            immediate_redirect = True
            
        login_body = {
            'immediateRedirect': immediate_redirect,
            'customRedirect': redirect_uri,
            'connectionType': 'trade'
        }
        if broker_value:
            login_body['broker'] = broker_value
            
        login_response = snaptrade.authentication.login_snap_trade_user(
            user_id=user_id,
            user_secret=user_secret,
            body=login_body
        )
        
        auth_url = login_response.body.get('redirectURI') if hasattr(login_response, 'body') and isinstance(login_response.body, dict) else login_response.get('redirectURI')
        if not auth_url:
            return JsonResponse({'success': False, 'error': 'Failed to generate SnapTrade authorization redirect.'})
        
        # The portal URL embeds a one-time session token; never persist it.
        logger.info("SnapTrade login URL generated (redacted).")
        
        return JsonResponse({
            'success': True,
            'auth_url': auth_url
        })
        
    except Exception as e:
        logger.exception("SnapTrade authentication initialization failed")
        return JsonResponse({
            'success': False,
            'error': "Failed to initialize brokerage connection. The details were written to the server log."
        })


def snaptrade_callback(request):
    """Handle SnapTrade OAuth callback with resilient state resolution and instant position sync

    Every exit lands in the Instrument v12 UI: the new book's account page on
    success, the desk with an ``?err=`` code on failure.  The old pre-v12
    success page is gone from the flow.
    """
    def _fail(code):
        return redirect(f"{reverse('ui:desk')}?err={code}")

    try:
        from snaptrade_client import SnapTrade, SnapTradeAuth

        session = getattr(request, 'session', None)
        provided_state = str(request.GET.get('state') or '').strip()
        session_state = session.get('snaptrade_oauth_state') if session is not None else None

        # OAuth CSRF guard: the redirect must carry the exact unguessable state
        # this browser session stored when it initiated the flow.  Never trust
        # a query-supplied uid or the process-global uid-keyed cache.
        # compare_digest only accepts ASCII str; encode both sides so a
        # non-ASCII ?state= cannot raise TypeError (issue #342).
        if (
            not provided_state
            or not session_state
            or not secrets.compare_digest(
                str(session_state).encode('utf-8'), provided_state.encode('utf-8')
            )
        ):
            logger.warning(
                "SnapTrade callback rejected: OAuth state missing or not "
                "bound to this session."
            )
            messages.error(request, 'Brokerage authentication session expired. Please attempt connection again.')
            return _fail('broker_state')

        user_id = session.get('snaptrade_user_id')
        user_secret = session.get('snaptrade_user_secret')
        portfolio_data = session.get('portfolio_creation_data')

        # Credentials live only in the initiating session, never in a
        # process-global cache: a state nonce alone must not be enough to
        # resurrect a broker secret.
        if not user_id or not user_secret:
            logger.warning(
                "SnapTrade callback missing credentials after state validation."
            )
            messages.error(request, 'Brokerage authentication session expired. Please attempt connection again.')
            return _fail('broker_state')
            
        if not portfolio_data:
            portfolio_data = {
                'name': 'Connected Brokerage Portfolio',
                'description': 'Live broker integration portfolio via SnapTrade',
                'selected_brokerage': 'BROKER'
            }
            
        # Initialize SnapTrade client
        snaptrade = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=settings.SNAPTRADE_CLIENT_SECRET,
                client_id=settings.SNAPTRADE_CLIENT_ID,
            )
        )
        
        # Get user accounts
        accounts_response = snaptrade.account_information.list_user_accounts(
            user_id=user_id,
            user_secret=user_secret
        )
        
        accounts_data = accounts_response.body if hasattr(accounts_response, 'body') else accounts_response
        if isinstance(accounts_data, dict):
            accounts_data = accounts_data.get('accounts', [accounts_data])
            
        if not accounts_data or len(accounts_data) == 0:
            logger.warning(f"No accounts found for SnapTrade user {user_id}")
            messages.error(request, 'No accounts found in your brokerage authorization. Please reconnect with account access granted.')
            return _fail('broker_no_accounts')
            
        # Use first active account
        account = accounts_data[0]
        account_id = account.get('id') if isinstance(account, dict) else getattr(account, 'id', '')
        
        # Get account balance using SDK
        total_cash = 0.0
        total_equity = 0.0
        
        # Check if account object already provides balance summary
        acct_bal = account.get('balance', {}) if isinstance(account, dict) else getattr(account, 'balance', {})
        if isinstance(acct_bal, dict) and 'total' in acct_bal:
            tot = acct_bal.get('total')
            if isinstance(tot, dict) and tot.get('amount') is not None:
                total_equity = float(tot.get('amount', 0))
                
        try:
            balance_response = snaptrade.account_information.get_user_account_balance(
                user_id=user_id,
                user_secret=user_secret,
                account_id=account_id
            )
            balance_data = balance_response.body if hasattr(balance_response, 'body') else balance_response
            if isinstance(balance_data, list) and len(balance_data) > 0:
                balance_item = balance_data[0]
                if isinstance(balance_item, dict):
                    total_cash = float(balance_item.get('cash', 0) or 0)
                    if total_equity <= 0:
                        total_equity = total_cash
            elif isinstance(balance_data, dict):
                total_cash = float(balance_data.get('cash', 0) or 0)
                if total_equity <= 0:
                    total_equity = float(balance_data.get('total', 0) or total_cash)
        except Exception as bal_err:
            logger.warning(f"Failed to fetch account balance directly: {bal_err}")

        # #321: never invent a balance.  A failed or empty balance lookup used
        # to fall through to a fabricated $100,000 book, which then became the
        # target portfolio with execution_mode="broker".  A book we could not
        # value is created at $0, flagged PARTIAL, and is NOT armed as the
        # target: the user has to see it and fix the connection first.
        balance_confirmed = total_cash > 0 or total_equity > 0
        if not balance_confirmed:
            total_cash = 0.0
            total_equity = 0.0
        elif total_equity <= 0:
            total_equity = total_cash
            
        # Ensure unique portfolio name
        base_name = portfolio_data.get('name') or 'Connected Portfolio'
        portfolio_name = base_name
        counter = 1
        while Portfolio.objects.filter(name=portfolio_name).exists():
            portfolio_name = f"{base_name} ({counter})"
            counter += 1
            
        # The book's baseline is the account's total equity at connection, not
        # its cash balance: a funded account with $348 cash and $106k of stock
        # was showing a +30,458% "return" because initial_cash was the cash.
        portfolio = Portfolio.objects.create(
            name=portfolio_name,
            description=portfolio_data.get('description', ''),
            initial_cash=Decimal(str(round(total_equity, 2))),
            current_cash=Decimal(str(round(total_cash, 2))),
            total_value=Decimal(str(round(total_equity, 2))),
            snaptrade_user_id=user_id,
            snaptrade_account_id=account_id,
            snaptrade_user_secret=user_secret,
            owner=request.user if request.user.is_authenticated else None,
            is_active=True,
            sync_status="OK" if balance_confirmed else "PARTIAL",
            broker_sync_error=(
                ""
                if balance_confirmed
                else "Broker balance could not be read at connection time; "
                "the book was created at $0 and is not the target portfolio."
            ),
        )
        logger.info(f"Portfolio created successfully: {portfolio.id} - {portfolio.name}")
        from trading.services.portfolio_restorer import save_portfolio_snapshot
        save_portfolio_snapshot(portfolio)

        # Safety: Disable auto_trading_enabled globally upon new live account connection
        sys_settings = SystemSettings.get_settings()
        sys_settings.auto_trading_enabled = False
        if balance_confirmed:
            sys_settings.target_portfolio = portfolio
            sys_settings.execution_mode = "broker"
            sys_settings.save(update_fields=['auto_trading_enabled', 'target_portfolio', 'execution_mode'])
        else:
            # An unvalued book must not become the engine's target.
            sys_settings.save(update_fields=['auto_trading_enabled'])
        
        # Synchronize positions from SnapTrade immediately
        try:
            from trading.services.snaptrade_client import get_trading_executor
            trading_executor = get_trading_executor()
            trading_executor.sync_portfolio_positions(portfolio, user_secret)
        except Exception as sync_err:
            logger.warning(f"Initial positions synchronization warning for portfolio {portfolio.id}: {sync_err}")
            
        # Clean up the one-time session state and cache entry.
        request.session.pop('snaptrade_oauth_state', None)
        request.session.pop('snaptrade_user_id', None)
        request.session.pop('snaptrade_user_secret', None)
        request.session.pop('portfolio_creation_data', None)
        
        brokerage_name = (portfolio_data.get('selected_brokerage') or 'Brokerage').title()
        logger.info(
            "SnapTrade connection complete: portfolio %s (%s, cash %.2f, equity %.2f, confirmed=%s)",
            portfolio.id, brokerage_name, total_cash, total_equity, balance_confirmed,
        )
        suffix = "connected=1" if balance_confirmed else "connected=1&unconfirmed=1"
        return redirect(f"{reverse('ui:account', args=[portfolio.id])}?{suffix}")
        
    except Exception as e:
        logger.exception("SnapTrade callback handling error")
        messages.error(request, "Error completing brokerage connection. The details were written to the server log.")
        return _fail('broker_error')


def execute_trade(request, portfolio_id):
    """Execute a manual trade for a portfolio (routes to broker if connected, otherwise paper executes via OrderRouterService)"""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    is_native_html = request.POST.get('format') == 'html'

    def _err_res(err_text, status=400, risk_code=None):
        if is_native_html:
            messages.error(request, err_text)
            return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)
        payload = {'success': False, 'error': err_text}
        if risk_code:
            payload['risk_code'] = risk_code
        return JsonResponse(payload, status=status)

    def _ok_res(msg, trade=None):
        if is_native_html:
            messages.success(request, msg)
            return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)
        return JsonResponse({
            'success': True,
            'message': msg,
            'trade_id': trade.id if trade else None,
            'status': trade.status if trade else None,
            'order_type': trade.order_type if trade else order_type,
            'current_cash': float(portfolio.current_cash),
            'total_value': float(portfolio.total_value),
        })

    stock_ticker = (request.POST.get('ticker') or '').upper().strip()
    trade_type = (request.POST.get('trade_type') or '').upper().strip()
    order_type = (request.POST.get('order_type') or 'MARKET').upper().strip()
    time_in_force = (request.POST.get('time_in_force') or 'DAY').upper().strip()

    try:
        quantity = int(request.POST.get('quantity', 0))
    except (ValueError, TypeError):
        quantity = 0

    if not stock_ticker or trade_type not in ['BUY', 'SELL'] or quantity <= 0:
        return _err_res('Invalid trade parameters. Please provide ticker, BUY/SELL action, and quantity >= 1.')

    valid_order_types = ('MARKET', 'LIMIT', 'STOP', 'STOP_LIMIT', 'TRAILING_STOP')
    if order_type not in valid_order_types:
        return _err_res(f'Invalid order type: {order_type}. Supported types: {", ".join(valid_order_types)}')

    limit_price = None
    if request.POST.get('limit_price'):
        limit_price = parse_positive_finite_decimal(request.POST.get('limit_price'))
        if limit_price is None:
            return _err_res(
                'limit_price must be a positive finite number.', status=400
            )

    stop_price = None
    if request.POST.get('stop_price'):
        stop_price = parse_positive_finite_decimal(request.POST.get('stop_price'))
        if stop_price is None:
            return _err_res(
                'stop_price must be a positive finite number.', status=400
            )

    trail_percent = None
    if request.POST.get('trail_percent'):
        trail_percent = parse_positive_finite_decimal(
            request.POST.get('trail_percent')
        )
        if trail_percent is None:
            return _err_res(
                'trail_percent must be a positive finite number.', status=400
            )

    if order_type == 'LIMIT' and limit_price is None:
        return _err_res('limit_price is required for LIMIT orders.', status=400)
    if order_type == 'STOP' and stop_price is None:
        return _err_res('stop_price is required for STOP orders.', status=400)
    if order_type == 'STOP_LIMIT':
        if limit_price is None or stop_price is None:
            return _err_res('limit_price and stop_price are required for STOP_LIMIT orders.', status=400)
    if order_type == 'TRAILING_STOP' and trail_percent is None:
        return _err_res('trail_percent is required for TRAILING_STOP orders.', status=400)

    from trading.services.massive_client import get_massive_client, SP500_UNIVERSE
    meta = SP500_UNIVERSE.get(stock_ticker, {})
    stock, _ = Stock.objects.get_or_create(
        ticker=stock_ticker,
        defaults={
            'name': meta.get('name', stock_ticker),
            'sector': meta.get('sector', ''),
            'market_cap': meta.get('market_cap'),
            'is_active': True,
        }
    )

    # Determine current price
    current_price = stock.latest_close_price
    if not current_price:
        import sys
        if 'test' not in sys.argv:
            try:
                massive_client = get_massive_client()
                price_val = massive_client.get_price_on_date(stock_ticker, timezone.now())
                if price_val:
                    current_price = Decimal(str(price_val))
            except Exception:
                pass
    if not current_price or current_price <= 0:
        # Never invent a fill price.  The old $150 fallback let a ticker with
        # no quote be "bought" in the paper ledger at a price the market never
        # traded, and made the risk notional meaningless.
        return _err_res(
            f'No usable market price for {stock_ticker}. Refresh the quote/history and retry.',
            status=400,
        )

    effective_price = limit_price or stop_price or current_price
    total_cost = effective_price * Decimal(str(quantity))

    # Basic cash and position checks for immediate user feedback
    sys_settings = SystemSettings.get_settings()
    is_short_authorized = getattr(sys_settings, "short_selling_enabled", False)

    # Only use broker buying power when the system is actually routing to a
    # connected broker. Otherwise a stale broker balance would reject valid
    # paper trades even though the paper ledger has cash.
    from trading.services.order_router import _is_broker_connected
    is_broker_connected = (
        sys_settings.execution_mode == "broker" and _is_broker_connected(portfolio)
    )
    if is_broker_connected and portfolio.broker_buying_power is not None and portfolio.broker_buying_power > Decimal("0"):
        effective_buying_power = portfolio.broker_buying_power
    else:
        effective_buying_power = portfolio.current_cash

    existing_short = Position.objects.filter(portfolio=portfolio, stock=stock, quantity__lt=0).first()
    is_buy_to_cover = (trade_type == 'BUY' and existing_short is not None)

    if trade_type == 'BUY' and not is_buy_to_cover:
        if total_cost > effective_buying_power:
            err_label = "buying power" if (is_broker_connected and portfolio.broker_buying_power is not None and portfolio.broker_buying_power > Decimal("0")) else "cash"
            return _err_res(f'Insufficient {err_label}. Available: ${effective_buying_power:,.2f}, Required: ${total_cost:,.2f}')
    elif trade_type == 'SELL':
        pos = Position.objects.filter(portfolio=portfolio, stock=stock, quantity__gt=0).first()
        available_qty = pos.quantity if pos else 0
        if not is_short_authorized and available_qty < quantity:
            return _err_res(f'Insufficient shares to sell. Available: {available_qty}, Requested: {quantity}')

    from trading.services.order_router import get_order_router
    from trading.services.risk_manager import RiskViolationError

    order_router = get_order_router(portfolio)

    # A manual order mutates the same book as an automated cycle.  It must take
    # the portfolio lock, not race the daemon into an opposite order.
    from trading.services.process_lock import (
        InterProcessLock,
        portfolio_rebalance_lock_name,
    )

    trade_lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
    if not trade_lock.acquire():
        return _err_res(
            'A portfolio cycle or manual order is already running for this portfolio.',
            status=409,
        )
    # Revalidate cash/equity under the same exclusion boundary as the order.
    portfolio.refresh_from_db()
    try:
        trade = order_router.route_order(
            portfolio=portfolio,
            stock=stock,
            action=trade_type,
            order_type=order_type,
            quantity=quantity,
            price=effective_price,
            limit_price=limit_price,
            stop_price=stop_price,
            trail_percent=trail_percent,
            time_in_force=time_in_force,
            notional_value=total_cost,
            is_short_authorized=is_short_authorized,
        )
        portfolio.refresh_from_db()

        if not trade:
            return _err_res(f'Failed to place {order_type} {trade_type} order for {stock_ticker}.', status=400)

        if trade.status in ('REJECTED', 'FAILED', 'ERROR'):
            from trading.services.redaction import redact_secrets

            err_reason = redact_secrets(
                getattr(trade, 'rejection_reason', None)
                or trade.error_message
                or f"Broker order status: {trade.status}"
            )
            return _err_res(f'Order {trade.status.lower()} for {stock_ticker}: {err_reason}', status=400)

        if trade.status == "FILLED":
            msg = f"{trade_type} order for {quantity} shares of {stock_ticker} executed successfully at ${trade.filled_price or current_price:.2f}."
        elif trade.status in ("PENDING", "SUBMITTED"):
            msg = f"{order_type} {trade_type} order for {quantity} shares of {stock_ticker} placed successfully (Status: {trade.status})."
        else:
            msg = f"{order_type} {trade_type} order for {quantity} shares of {stock_ticker} processed with status: {trade.status}."

        return _ok_res(msg, trade=trade)
    except RiskViolationError as rve:
        return _err_res(f'Risk Guardrail Rejection: {rve.message}', risk_code=rve.risk_code)
    except Exception as e:
        logger.error(f"Error executing trade: {e}", exc_info=True)
        return _err_res(f'Broker Error: {_safe_order_error(e)}')
    finally:
        trade_lock.release()


def cancel_order_view(request, portfolio_id, trade_id):
    """Cancels a pending or open order for a portfolio."""
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    from trading.services.order_router import get_order_router
    router = get_order_router(portfolio)
    trade = get_object_or_404(Trade, id=trade_id, portfolio=portfolio)

    if trade.status in ("FILLED", "CANCELLED", "REJECTED"):
        return JsonResponse({
            'success': False,
            'error': f"Order #{trade_id} cannot be cancelled because it is already {trade.status}."
        })

    from trading.services.process_lock import (
        InterProcessLock,
        portfolio_rebalance_lock_name,
    )

    cancel_lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
    if not cancel_lock.acquire():
        return JsonResponse({
            'success': False,
            'error': 'A portfolio cycle or manual order is already running for this portfolio.',
        }, status=409)
    try:
        success = router.cancel_order(
            trade_id, reason="Cancelled by user from portfolio console."
        )
    finally:
        cancel_lock.release()
    if success:
        return JsonResponse({
            'success': True,
            'message': f"Order #{trade_id} ({trade.order_type} {trade.trade_type} {trade.quantity} {trade.stock.ticker}) cancelled successfully."
        })
    else:
        return JsonResponse({
            'success': False,
            'error': f"Failed to cancel order #{trade_id}."
        })


def execute_signal_trade(request, signal_id):
    """Execute a trade based on a trading signal using rank-weighted capital allocation"""
    signal = get_object_or_404(TradingSignal, id=signal_id)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    if getattr(signal, "is_executed", False):
        return JsonResponse({'success': False, 'error': 'Signal already executed.'}, status=409)

    settings_obj = SystemSettings.get_settings()
    if settings_obj.kill_switch_active and signal.signal_type == 'BUY':
        return JsonResponse({'success': False, 'error': 'Kill switch is active; BUY blocked.'}, status=403)

    from trading.services.v8_panel import universe_tickers

    if signal.signal_type == "BUY" and signal.stock.ticker.upper() not in universe_tickers():
        return JsonResponse({
            'success': False,
            'error': (
                f"{signal.stock.ticker} is not in the V8 cross-section. "
                "Only names the V8 panel reads can be bought."
            ),
        }, status=400)

    portfolio_id = _parse_portfolio_id(request.POST.get('portfolio_id'))
    if not portfolio_id:
        return JsonResponse(
            {'success': False, 'error': 'A valid portfolio must be specified.'},
            status=400,
        )

    try:
        portfolio = _visible_portfolios(request).get(id=portfolio_id, is_active=True)
    except Portfolio.DoesNotExist:
        return JsonResponse(
            {
                'success': False,
                'error': f'Portfolio with ID {portfolio_id} not found or not active',
            },
            status=404,
        )

    # Determine trade amount (custom override or rank-weighted target_value, max $5,000 per stock)
    custom_amount = request.POST.get('trade_value') or request.POST.get('custom_amount')
    trade_amount = None
    if custom_amount is not None and str(custom_amount).strip():
        trade_amount = parse_positive_finite_decimal(custom_amount)
        if trade_amount is None:
            return JsonResponse({
                'success': False,
                'error': 'trade_value must be a positive finite number.',
            }, status=400)

    if trade_amount is not None:
        # Max per-stock cap ceiling from dynamic SystemSettings
        sys_settings = SystemSettings.get_settings()
        trade_amount = min(trade_amount, sys_settings.max_capital_per_stock)
    else:
        sys_settings = SystemSettings.get_settings()
    MAX_PER_STOCK = sys_settings.max_capital_per_stock

    # Pre-Trade Risk Gatekeeper Validation.  A signal without a real quote is
    # not executable: the old $150 fallback sized a live order from a price the
    # market never traded.
    price = signal.stock.latest_close_price
    if not price or price <= Decimal("0"):
        return JsonResponse({
            'success': False,
            'error': (
                f"No usable market price for {signal.stock.ticker}. "
                "Refresh the quote/history and retry."
            ),
        }, status=400)
    if signal.signal_type == 'SELL':
        pos = portfolio.positions.filter(stock=signal.stock, quantity__gt=0).first()
        qty = signal.target_quantity or (pos.quantity if pos else 1)
        tot_val = Decimal(str(qty)) * price
    else:
        if trade_amount is None:
            if signal.target_value and signal.target_value > Decimal("0"):
                trade_amount = signal.target_value
            elif signal.target_quantity:
                trade_amount = Decimal(str(signal.target_quantity)) * price
            else:
                return JsonResponse({
                    'success': False,
                    'error': f"No target size for {signal.stock.ticker}; signal cannot be executed.",
                }, status=400)
            trade_amount = min(trade_amount, MAX_PER_STOCK)
        qty = signal.target_quantity or max(1, int(trade_amount / price))
        tot_val = trade_amount

    from trading.services.order_router import get_order_router
    from trading.services.risk_manager import RiskViolationError

    effective_price = signal.limit_price or signal.stop_price or price
    ot = getattr(signal, "order_type", "MARKET") or "MARKET"
    is_short_auth = getattr(sys_settings, "short_selling_enabled", False)

    from trading.services.process_lock import (
        InterProcessLock,
        portfolio_rebalance_lock_name,
    )

    signal_lock = InterProcessLock(portfolio_rebalance_lock_name(portfolio.pk))
    if not signal_lock.acquire():
        return JsonResponse({
            'success': False,
            'error': 'A portfolio cycle or manual order is already running for this portfolio.',
        }, status=409)
    try:
        with transaction.atomic():
            claimed = TradingSignal.objects.select_for_update().filter(id=signal_id, is_executed=False).first()
            if not claimed:
                return JsonResponse({'success': False, 'error': 'Signal already executed or dismissed.'}, status=409)
            # Claim before external routing to prevent double-submit races.
            claimed.is_executed = True
            claimed.save(update_fields=['is_executed'])
            signal = claimed
        router = get_order_router(portfolio)
        trade = router.route_order(
            portfolio=portfolio,
            stock=signal.stock,
            action=signal.signal_type,
            order_type=ot,
            quantity=qty,
            price=effective_price,
            limit_price=signal.limit_price,
            stop_price=signal.stop_price,
            trail_percent=signal.trail_percent,
            time_in_force=getattr(signal, "time_in_force", "DAY") or "DAY",
            notional_value=tot_val,
            is_short_authorized=is_short_auth,
            take_profit_price=price * (Decimal("1.00") + (Decimal(str(sys_settings.profit_target_pct)) / Decimal("100.00"))) if signal.signal_type == "BUY" and Decimal(str(sys_settings.profit_target_pct or "12.00")) < Decimal("500.00") else None,
            trailing_stop_pct=None,
            stop_loss_price=signal.stop_price or (price * (Decimal("1.00") - (Decimal(str(sys_settings.stop_loss_pct or "6.50")) / Decimal("100.00")))) if signal.signal_type == "BUY" else None,
        )
        if not trade:
            TradingSignal.objects.filter(id=signal_id).update(is_executed=False)
            return JsonResponse(
                {
                    'success': False,
                    'error': f'Failed to execute {ot} {signal.signal_type} order for {signal.stock.ticker}.',
                },
                status=400,
            )

        if trade.status in ('REJECTED', 'FAILED', 'ERROR'):
            TradingSignal.objects.filter(id=signal_id).update(is_executed=False)
            err_reason = getattr(trade, 'rejection_reason', None) or f"Broker order status: {trade.status}"
            return JsonResponse({
                'success': False,
                'error': f'Order {trade.status.lower()} for {signal.stock.ticker}: {err_reason}',
                'status': trade.status,
                'trade_id': trade.id
            }, status=400)

    except RiskViolationError as rve:
        TradingSignal.objects.filter(id=signal_id).update(is_executed=False)
        return JsonResponse({
            'success': False,
            'error': f'Risk Guardrail Rejection: {rve.message}',
            'risk_code': rve.risk_code,
        }, status=400)
    except Exception as e:
        TradingSignal.objects.filter(id=signal_id).update(is_executed=False)
        logger.error(f"Error executing {signal.signal_type} trade for {signal.stock.ticker}: {e}", exc_info=True)
        return JsonResponse({
            'success': False,
            'error': f'Order Error: {_safe_order_error(e)}'
        })
    finally:
        signal_lock.release()

    # Auto-delete executed signal from active queue ONLY when order successfully placed/filled
    sig_ticker = signal.stock.ticker
    sig_type = signal.signal_type
    signal.delete()

    if signal.signal_type == 'BUY':
        message = f'BUY order for ${trade_amount:,.2f} of {signal.stock.ticker} submitted successfully'
    else:
        message = f'SELL order for {trade.quantity} shares of {signal.stock.ticker} submitted successfully'

    return JsonResponse({
        'success': True,
        'message': message,
        'trade_id': trade.id,
        'external_order_id': trade.external_order_id or f"LOCAL-{trade.id}",
        'status': trade.status
    })


def generate_signals(request):
    """Run a Strategy V8 cycle now.

    V8 has no screening stage: it ranks the cross-section, applies the regime
    caps and reconciles the book to the target weights.  This endpoint is the
    operator's "run the strategy now" button, so it forces one full cycle.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied

    from trading.services.autotrader import AutoTraderService

    active_portfolios = _visible_portfolios(request).filter(is_active=True)
    if not active_portfolios.exists():
        return JsonResponse({
            'success': False,
            'error': 'No active portfolios found. Please create a portfolio first.'
        })

    portfolio_id = request.POST.get('portfolio_id')
    if portfolio_id:
        portfolio = _visible_portfolios(request).filter(id=portfolio_id, is_active=True).first()
        if not portfolio:
            return JsonResponse(
            {'success': False, 'error': f'Portfolio with ID {portfolio_id} not found'},
            status=404,
        )
    else:
        portfolio = active_portfolios.first()

    try:
        result = AutoTraderService(portfolio=portfolio).run_cycle(force=True)
    except Exception as e:
        logger.error(f"V8 cycle failed for portfolio {portfolio.name}: {e}")
        return JsonResponse({
            'success': False,
            'error': 'Failed to run the V8 cycle. The details were written to the server log.'
        })

    if not result.get('success'):
        return JsonResponse({
            'success': False,
            'error': result.get('error') or result.get('message') or 'The V8 cycle did not trade.',
            'regime': result.get('regime'),
        })

    return JsonResponse({
        'success': True,
        'message': result.get('message', 'V8 cycle complete.'),
        'portfolio': portfolio.name,
        'regime': result.get('regime'),
        'targets': result.get('targets', []),
        'signals_count': result.get('total_executed', 0),
        'buy_signals': len(result.get('bought', [])),
        'sell_signals': len(result.get('sold', [])),
    })


def delete_pending_signals(request):
    """Delete every pending (unexecuted) trading signal from the queue."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied

    # Only the queue.  Executed signals are the record of what became an order;
    # a "clear pending" click used to wipe that history too.
    deleted_count = TradingSignal.objects.filter(is_executed=False).delete()[0]
    return JsonResponse({
        'success': True,
        'message': f'Cleared {deleted_count} pending trading signal{"s" if deleted_count != 1 else ""} from queue.',
        'signals_deleted': deleted_count
    })


def unpend_signal(request, signal_id):
    """Dismiss/unpend a single pending signal."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied

    sig = TradingSignal.objects.filter(id=signal_id).first()
    if not sig:
        return JsonResponse({
            'success': True,
            'message': 'Signal already dismissed or cleared.',
            'signal_id': signal_id,
        })

    ticker = sig.stock.ticker
    sig_type = sig.signal_type
    sig.delete()
    return JsonResponse({
        'success': True,
        'message': f'Dismissed {sig_type} signal for {ticker}.',
        'signal_id': signal_id,
    })


def _execute_portfolio_sells_batch(portfolio, user_secret, use_broker, trading_executor, risk_mgr):
    """Internal helper to execute pending SELL signals for positions owned by the portfolio."""
    pending_sells = TradingSignal.objects.filter(
        signal_type='SELL',
        is_executed=False
    ).select_related('stock', 'momentum_score').order_by('id')

    if not pending_sells.exists():
        return [], [], "No pending SELL signals found."

    portfolio_positions = {
        pos.stock_id: pos
        for pos in portfolio.positions.filter(quantity__gt=0).select_related('stock')
    }
    owned_pending_sells = [s for s in pending_sells if s.stock_id in portfolio_positions]
    if not owned_pending_sells:
        if pending_sells.exists():
            unowned_tickers = [s.stock.ticker for s in pending_sells[:5]]
            return [], [], f"Selected portfolio '{portfolio.name}' does not hold shares for any pending SELL signals ({', '.join(unowned_tickers)}). Switch to the holding portfolio or clear the queue."
        return [], [], "No pending SELL signals found in queue."

    stock_ids = [signal.stock_id for signal in owned_pending_sells]
    latest_prices = {}
    if stock_ids:
        # Provenance-aware: a newer night/partial row must not price the batch.
        for sid in dict.fromkeys(stock_ids):
            close = _latest_verified_stored_close(sid)
            if close is not None:
                latest_prices[sid] = close

    executed_trades = []
    failed_orders = []
    successfully_executed_ids = []

    for signal in owned_pending_sells:
        signal.stock._cached_latest_close = latest_prices.get(signal.stock_id)
        price = latest_prices.get(signal.stock_id)
        if not price or price <= Decimal("0"):
            failed_orders.append({
                'ticker': signal.stock.ticker,
                'error': f"No usable market price for {signal.stock.ticker}; refresh the quote/history and retry.",
            })
            continue
        pos = portfolio_positions.get(signal.stock_id)
        qty = min(signal.target_quantity or (pos.quantity if pos else 1), pos.quantity if pos else 1)

        risk_res = risk_mgr.validate_order(
            portfolio=portfolio,
            stock=signal.stock,
            order_type='SELL',
            quantity=qty,
            price=price,
            total_value=Decimal(str(qty)) * price,
        )
        if not risk_res.is_approved:
            failed_orders.append({'ticker': signal.stock.ticker, 'error': f"Risk Guardrail: {risk_res.rejection_reason}"})
            continue

        try:
            if use_broker:
                if hasattr(trading_executor, "execute_sell_orders"):
                    trades = trading_executor.execute_sell_orders(
                        portfolio=portfolio,
                        sell_list=[signal.stock],
                        user_secret=user_secret,
                        quantities_map={signal.stock.ticker: float(qty)},
                    )
                else:
                    # Alpaca-direct executor has no SnapTrade batch helper;
                    # route through the backend-neutral order router so the
                    # live account is actually traded, not the paper ledger.
                    from trading.services.order_router import get_order_router

                    direct = get_order_router(portfolio).route_order(
                        portfolio=portfolio,
                        stock=signal.stock,
                        action="SELL",
                        order_type="MARKET",
                        quantity=qty,
                        price=price,
                    )
                    trades = [direct] if direct else []
                if trades:
                    valid_trades = [t for t in trades if t.status not in ('REJECTED', 'FAILED', 'ERROR')]
                    if valid_trades:
                        tr = valid_trades[0]
                        executed_trades.append({
                            'ticker': signal.stock.ticker,
                            'shares': tr.quantity,
                            'trade_id': tr.id
                        })
                        signal.is_executed = True
                        signal.executed_at = timezone.now()
                        signal.save(update_fields=['is_executed', 'executed_at'])
                        successfully_executed_ids.append(signal.id)
                    else:
                        failed_orders.append({'ticker': signal.stock.ticker, 'error': f'Broker sell order was {trades[0].status}: {trades[0].rejection_reason or "rejected"}'})
                else:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': f'Broker returned 0 trades for {signal.stock.ticker}. Check brokerage settled share balance.'})
            else:
                pos = portfolio_positions.get(signal.stock_id)
                if not pos or pos.quantity <= 0:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': f"No open shares in '{portfolio.name}'"})
                    continue
                qty = min(signal.target_quantity or pos.quantity, pos.quantity)
                if qty <= 0:
                    continue
                trade = Trade.record_filled_trade(
                    portfolio=portfolio,
                    stock=signal.stock,
                    trade_type='SELL',
                    quantity=qty,
                    price=price,
                )
                executed_trades.append({
                    'ticker': signal.stock.ticker,
                    'shares': qty,
                    'trade_id': trade.id
                })
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=['is_executed', 'executed_at'])
                successfully_executed_ids.append(signal.id)

        except Exception as e:
            err_msg = str(e)
            if "closed" in err_msg.lower():
                err_msg = "Market is closed. Brokerage rejects market orders outside regular trading hours (Mon-Fri 9:30 AM - 4:00 PM ET)."
            failed_orders.append({'ticker': signal.stock.ticker, 'error': err_msg})

    if successfully_executed_ids:
        TradingSignal.objects.filter(id__in=successfully_executed_ids).delete()
        portfolio.calculate_total_value()
        portfolio.save()

    return executed_trades, failed_orders, None


def _execute_portfolio_buys_batch(portfolio, user_secret, use_broker, trading_executor, risk_mgr, sys_settings):
    """Internal helper to execute pending BUY signals adhering to buying power / max cap."""
    from trading.services.v8_panel import universe_tickers

    # V8 only trades its own cross-section.  Pending signals for names outside
    # it are stale legacy rows; purge them rather than letting a manual batch
    # click buy them.
    universe = universe_tickers()
    stale = TradingSignal.objects.filter(
        signal_type="BUY", is_executed=False
    ).exclude(stock__ticker__in=universe)
    if stale.exists():
        stale.delete()

    pending_buys = list(TradingSignal.objects.filter(
        signal_type='BUY',
        is_executed=False,
        stock__ticker__in=universe,
    ).select_related('stock', 'momentum_score').order_by('momentum_score__rank', 'id'))

    if not pending_buys:
        return [], [], Decimal('0.00'), "No pending BUY signals available to execute."

    MAX_PER_STOCK = sys_settings.max_capital_per_stock
    # Cash-only policy: no equity/notional fallback can create spending power.
    available_capital = max(Decimal('0.00'), portfolio.current_cash or Decimal('0.00'))

    stock_ids = [signal.stock_id for signal in pending_buys]
    latest_prices = {}
    if stock_ids:
        # Provenance-aware: a newer night/partial row must not price the batch.
        for sid in dict.fromkeys(stock_ids):
            close = _latest_verified_stored_close(sid)
            if close is not None:
                latest_prices[sid] = close

    executed_trades = []
    failed_orders = []
    successfully_executed_ids = []
    total_invested = Decimal('0.00')

    for signal in pending_buys:
        signal.stock._cached_latest_close = latest_prices.get(signal.stock_id)
        price = latest_prices.get(signal.stock_id)
        if not price or price <= Decimal("0"):
            failed_orders.append({
                'ticker': signal.stock.ticker,
                'error': f"No usable market price for {signal.stock.ticker}; refresh the quote/history and retry.",
            })
            continue
        target_amt = signal.target_value
        if not target_amt or target_amt <= Decimal("0"):
            if signal.target_quantity:
                target_amt = Decimal(str(signal.target_quantity)) * price
            else:
                failed_orders.append({
                    'ticker': signal.stock.ticker,
                    'error': f"No target size for {signal.stock.ticker}; signal cannot be executed.",
                })
                continue
        target_amt = min(target_amt, MAX_PER_STOCK)

        if available_capital <= Decimal('10.00'):
            failed_orders.append({
                'ticker': signal.stock.ticker,
                'error': f"Insufficient available capital (${available_capital:,.2f} remaining) to place order."
            })
            continue

        if target_amt > available_capital:
            target_amt = available_capital

        if target_amt <= Decimal('10.00'):
            failed_orders.append({
                'ticker': signal.stock.ticker,
                'error': f"Target allocation (${target_amt:,.2f}) is below minimum order size ($10.00)."
            })
            continue

        qty = int(target_amt / price) if price > 0 else 0
        if qty <= 0:
            failed_orders.append({
                'ticker': signal.stock.ticker,
                'error': f"Target allocation (${target_amt:,.2f}) is insufficient to purchase 1 share at ${price:,.2f}."
            })
            continue

        cost = Decimal(str(qty * price))

        risk_res = risk_mgr.validate_order(
            portfolio=portfolio,
            stock=signal.stock,
            order_type='BUY',
            quantity=qty,
            price=price,
            total_value=cost,
        )
        if not risk_res.is_approved:
            failed_orders.append({'ticker': signal.stock.ticker, 'error': f"Risk Guardrail: {risk_res.rejection_reason}"})
            continue

        try:
            if use_broker:
                if hasattr(trading_executor, "execute_buy_orders"):
                    trades = trading_executor.execute_buy_orders(
                        portfolio=portfolio,
                        buy_list=[signal.stock],
                        total_value=target_amt,
                        user_secret=user_secret
                    )
                else:
                    # Alpaca-direct has no SnapTrade batch helper: use the
                    # order router so the live broker receives the order.
                    from trading.services.order_router import get_order_router

                    direct = get_order_router(portfolio).route_order(
                        portfolio=portfolio,
                        stock=signal.stock,
                        action="BUY",
                        order_type="MARKET",
                        quantity=qty,
                        price=price,
                    )
                    trades = [direct] if direct else []
                if trades:
                    valid_trades = [t for t in trades if t.status not in ('REJECTED', 'FAILED', 'ERROR')]
                    if valid_trades:
                        tr = valid_trades[0]
                        executed_trades.append({
                            'ticker': signal.stock.ticker,
                            'shares': tr.quantity,
                            'amount': float(target_amt),
                            'trade_id': tr.id
                        })
                        total_invested += target_amt
                        if available_capital > 0:
                            available_capital = max(Decimal('0'), available_capital - target_amt)
                        signal.is_executed = True
                        signal.executed_at = timezone.now()
                        signal.save(update_fields=['is_executed', 'executed_at'])
                        successfully_executed_ids.append(signal.id)
                    else:
                        failed_orders.append({'ticker': signal.stock.ticker, 'error': f'Broker buy order was {trades[0].status}: {trades[0].rejection_reason or "rejected"}'})
                else:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': 'No trade returned by broker'})
            else:
                cost = Decimal(str(qty * price))
                trade = Trade.record_filled_trade(
                    portfolio=portfolio,
                    stock=signal.stock,
                    trade_type='BUY',
                    quantity=qty,
                    price=price,
                )
                executed_trades.append({
                    'ticker': signal.stock.ticker,
                    'shares': qty,
                    'amount': float(cost),
                    'trade_id': trade.id
                })
                total_invested += cost
                if available_capital > 0:
                    available_capital = max(Decimal('0'), available_capital - cost)
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=['is_executed', 'executed_at'])
                successfully_executed_ids.append(signal.id)

        except Exception as e:
            err_msg = str(e)
            if "closed" in err_msg.lower():
                err_msg = "Market is closed. Brokerage rejects market orders outside regular trading hours."
            failed_orders.append({'ticker': signal.stock.ticker, 'error': err_msg})

    if successfully_executed_ids:
        TradingSignal.objects.filter(id__in=successfully_executed_ids).delete()
        portfolio.calculate_total_value()
        portfolio.save()

    return executed_trades, failed_orders, total_invested, None


def execute_all_signals(request):
    """Execute all active unexecuted BUY signals for a portfolio in a single click, adhering to $5,000 max cap."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = _parse_portfolio_id(request.POST.get('portfolio_id'))
    if not portfolio_id:
        return JsonResponse(
            {'success': False, 'error': 'A valid portfolio must be specified.'},
            status=400,
        )

    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)

    user_secret = portfolio.snaptrade_user_secret
    # Backend-aware connectivity: an Alpaca-direct live desk has no SnapTrade
    # ids but is absolutely a live account.  Testing only SnapTrade fields made
    # these batches fill the paper ledger against real money.
    from trading.services.order_router import (
        _get_broker_executor,
        _is_broker_connected,
    )

    is_broker_connected = _is_broker_connected(portfolio)
    sys_settings = SystemSettings.get_settings()
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    trading_executor = _get_broker_executor(portfolio) if use_broker else None

    from trading.services.risk_manager import get_risk_manager
    risk_mgr = get_risk_manager()
    is_killed, kill_reason = risk_mgr.is_kill_switch_active()
    if is_killed:
        return JsonResponse({
            'success': False,
            'error': f'Risk Guardrail: Trading halted by Emergency Kill-Switch: {kill_reason}',
            'executed_count': 0,
            'trades': [],
            'failed': [],
        }, status=400)

    cb_res = risk_mgr.check_circuit_breaker(portfolio)
    if cb_res['triggered']:
        return JsonResponse({
            'success': False,
            'error': f'Risk Guardrail: {cb_res["reason"]}',
            'executed_count': 0,
            'trades': [],
            'failed': [],
        }, status=400)

    # Bulk order execution mutates the same book as an automated rebalance.
    # Take the cross-process lock so a manual click cannot submit orders
    # opposite to a V8 cycle already running in the daemon.
    from trading.services.process_lock import (
        interprocess_lock,
        portfolio_rebalance_lock_name,
    )

    with interprocess_lock(portfolio_rebalance_lock_name(portfolio.pk)) as acquired:
        if not acquired:
            return JsonResponse({
                'success': False,
                'error': 'A rebalance or batch execution is already running for this portfolio in another process.',
                'executed_count': 0,
                'trades': [],
                'failed': [],
            }, status=409)

        executed_trades, failed_orders, total_invested, err_msg = _execute_portfolio_buys_batch(
            portfolio, user_secret, use_broker, trading_executor, risk_mgr, sys_settings
        )

    if err_msg and not executed_trades:
        return JsonResponse({
            'success': False,
            'error': err_msg,
            'executed_count': 0,
            'trades': [],
            'failed': failed_orders
        })

    mode_label = f"[{'Alpaca Paper' if portfolio.is_paper_broker else 'Alpaca Live'}]" if use_broker else "[Paper Simulation]"
    if executed_trades:
        msg = f"{mode_label} Executed {len(executed_trades)} BUY order(s) totaling ${total_invested:,.2f}."
        if failed_orders:
            msg += f" ({len(failed_orders)} failed: {failed_orders[0]['ticker']} - {failed_orders[0]['error']})"
        if not use_broker and is_broker_connected:
            msg += " (Note: Execution mode is set to 'Paper' in Settings. Switch to 'Broker' to route orders to Alpaca.)"
    else:
        msg = failed_orders[0]['error'] if failed_orders else 'No orders could be executed.'

    return JsonResponse({
        'success': True if executed_trades else False,
        'message': msg,
        'error': None if executed_trades else msg,
        'executed_count': len(executed_trades),
        'total_invested': float(total_invested),
        'trades': executed_trades,
        'failed': failed_orders
    })


def execute_all_sells(request):
    """Execute all active unexecuted SELL signals for a portfolio in a single batch."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = _parse_portfolio_id(request.POST.get('portfolio_id'))
    if not portfolio_id:
        return JsonResponse(
            {'success': False, 'error': 'A valid portfolio must be specified.'},
            status=400,
        )

    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)

    user_secret = portfolio.snaptrade_user_secret
    # Backend-aware connectivity: an Alpaca-direct live desk has no SnapTrade
    # ids but is absolutely a live account.  Testing only SnapTrade fields made
    # these batches fill the paper ledger against real money.
    from trading.services.order_router import (
        _get_broker_executor,
        _is_broker_connected,
    )

    is_broker_connected = _is_broker_connected(portfolio)
    sys_settings = SystemSettings.get_settings()
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    trading_executor = _get_broker_executor(portfolio) if use_broker else None

    from trading.services.risk_manager import get_risk_manager
    risk_mgr = get_risk_manager()
    is_killed, kill_reason = risk_mgr.is_kill_switch_active()
    if is_killed:
        return JsonResponse({
            'success': False,
            'error': f'Risk Guardrail: Trading halted by Emergency Kill-Switch: {kill_reason}',
            'executed_count': 0,
            'trades': [],
            'failed': [],
        }, status=400)

    # Same cross-process guard as the rebalance endpoints: a batch sell cannot
    # overlap a V8 rebalance that is already sizing the opposite leg.
    from trading.services.process_lock import (
        interprocess_lock,
        portfolio_rebalance_lock_name,
    )

    with interprocess_lock(portfolio_rebalance_lock_name(portfolio.pk)) as acquired:
        if not acquired:
            return JsonResponse({
                'success': False,
                'error': 'A rebalance or batch execution is already running for this portfolio in another process.',
                'executed_count': 0,
                'trades': [],
                'failed': [],
            }, status=409)

        executed_trades, failed_orders, err_msg = _execute_portfolio_sells_batch(
            portfolio, user_secret, use_broker, trading_executor, risk_mgr
        )

    if err_msg and not executed_trades:
        return JsonResponse({
            'success': False,
            'error': err_msg,
            'message': err_msg,
            'executed_count': 0,
            'trades': [],
            'failed': failed_orders
        })

    mode_label = f"[{'Alpaca Paper' if portfolio.is_paper_broker else 'Alpaca Live'}]" if use_broker else "[Paper Simulation]"
    if executed_trades:
        msg = f"{mode_label} Executed {len(executed_trades)} SELL/Stop-Loss order(s)."
        if failed_orders:
            msg += f" ({len(failed_orders)} failed: {failed_orders[0]['ticker']} - {failed_orders[0]['error']})"
    else:
        msg = failed_orders[0]['error'] if failed_orders else 'No sell orders could be executed.'

    return JsonResponse({
        'success': True if executed_trades else False,
        'message': msg,
        'error': None if executed_trades else msg,
        'executed_count': len(executed_trades),
        'trades': executed_trades,
        'failed': failed_orders
    })


def execute_all_rebalance(request):
    """
    Unified 1-Click Portfolio Rebalance:
    Executes all pending SELL orders first (to harvest gains and release capital),
    syncs fresh positions & balances with broker if connected,
    then executes all pending BUY orders in ranked order adhering to buying power & risk limits.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = _parse_portfolio_id(request.POST.get('portfolio_id'))
    if not portfolio_id:
        return JsonResponse(
            {'success': False, 'error': 'A valid portfolio must be specified.'},
            status=400,
        )

    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)

    user_secret = portfolio.snaptrade_user_secret
    # Backend-aware connectivity: an Alpaca-direct live desk has no SnapTrade
    # ids but is absolutely a live account.  Testing only SnapTrade fields made
    # these batches fill the paper ledger against real money.
    from trading.services.order_router import (
        _get_broker_executor,
        _is_broker_connected,
    )

    is_broker_connected = _is_broker_connected(portfolio)
    sys_settings = SystemSettings.get_settings()
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    trading_executor = _get_broker_executor(portfolio) if use_broker else None

    from trading.services.risk_manager import get_risk_manager
    risk_mgr = get_risk_manager()
    is_killed, kill_reason = risk_mgr.is_kill_switch_active()
    cb_res = risk_mgr.check_circuit_breaker(portfolio)
    buys_blocked_reason = None
    if is_killed:
        buys_blocked_reason = f'Risk Guardrail: Trading halted by Emergency Kill-Switch: {kill_reason}'
    elif cb_res.get('triggered'):
        buys_blocked_reason = f'Risk Guardrail: {cb_res["reason"]}'

    # 1. Execute SELLs first (harvest gains & free cash) even when buys are blocked.
    from trading.services.process_lock import (
        interprocess_lock,
        portfolio_rebalance_lock_name,
    )

    with interprocess_lock(portfolio_rebalance_lock_name(portfolio.pk)) as acquired:
        if not acquired:
            return JsonResponse({
                'success': False,
                'error': 'A rebalance is already running for this portfolio in another process.',
            }, status=409)

        sold_trades, sell_fails, _ = _execute_portfolio_sells_batch(
            portfolio, user_secret, use_broker, trading_executor, risk_mgr
        )

        bought_trades, buy_fails, total_invested = [], [], 0
        if buys_blocked_reason:
            buy_fails = [{'ticker': '*', 'side': 'BUY', 'error': buys_blocked_reason}]
        else:
            # Refresh portfolio state if broker is connected and sells executed
            if use_broker and sold_trades:
                try:
                    if hasattr(trading_executor, "sync_portfolio_positions"):
                        trading_executor.sync_portfolio_positions(
                            portfolio,
                            user_secret=user_secret,
                            # This view already holds the per-portfolio
                            # rebalance lock; without this flag the sync decorator
                            # tries to re-acquire it, fails, and silently returns
                            # stale local positions just before the BUY leg.
                            already_locked=True,
                        )
                    portfolio.refresh_from_db()
                except Exception as sync_ex:
                    logger.warning(f"[Rebalance] Post-sell sync note: {sync_ex}")

            # 2. Execute BUYs next
            bought_trades, buy_fails, total_invested, _ = _execute_portfolio_buys_batch(
                portfolio, user_secret, use_broker, trading_executor, risk_mgr, sys_settings
            )

    total_executed = len(sold_trades) + len(bought_trades)
    all_fails = sell_fails + buy_fails

    msg_parts = []
    if sold_trades:
        msg_parts.append(f"Sold {len(sold_trades)} positions")
    if bought_trades:
        msg_parts.append(f"Bought {len(bought_trades)} positions (${total_invested:,.2f})")
    summary_msg = "Rebalanced successfully: " + ", ".join(msg_parts) if msg_parts else "No rebalance orders could be executed."

    return JsonResponse({
        'success': True if total_executed > 0 else False,
        'message': summary_msg,
        'executed_count': total_executed,
        'sold_count': len(sold_trades),
        'bought_count': len(bought_trades),
        'total_invested': float(total_invested),
        'sold_trades': sold_trades,
        'bought_trades': bought_trades,
        'failed': all_fails,
    })


def api_portfolios(request):
    """API endpoint to get available portfolios"""
    portfolios = _visible_portfolios(request).filter(is_active=True).order_by('name')
    
    portfolio_data = []
    for portfolio in portfolios:
        portfolio_data.append({
            'id': portfolio.id,
            'name': portfolio.name,
            'total_value': float(portfolio.total_value),
            'current_cash': float(portfolio.current_cash)
        })
    
    return JsonResponse({
        'portfolios': portfolio_data
    })


def recalculate_momentum(request):
    """Recalculate momentum scores for all stocks"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    # Get momentum calculator
    from trading.services.momentum_calculator import get_momentum_calculator

    momentum_calculator = get_momentum_calculator()
    
    # Get calculation date (today or specified date)
    calculation_date = timezone.now().date()
    
    # Get all active stocks
    active_stocks = Stock.objects.filter(is_active=True)
    
    # Calculate momentum scores for all stocks
    momentum_scores = momentum_calculator.calculate_momentum_scores_bulk(
        stock_list=list(active_stocks),
        calculation_date=calculation_date
    )
    
    # Rank stocks and calculate quintiles
    ranked_scores = momentum_calculator.rank_stocks_by_momentum(calculation_date)
    
    return JsonResponse({
        'success': True,
        'message': f'Successfully recalculated momentum scores for {len(momentum_scores)} stocks',
        'scores_updated': len(momentum_scores),
        'calculation_date': calculation_date.isoformat()
    })


def sync_portfolio(request, portfolio_id):
    """Sync portfolio positions and balances with SnapTrade"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)
    
    # Backend-aware connectivity: the sync/arming endpoint must work for an
    # Alpaca-direct account too, not only for SnapTrade.
    from trading.services.order_router import (
        _get_broker_executor,
        _is_broker_connected,
    )

    if not _is_broker_connected(portfolio):
        return JsonResponse({
            'success': False,
            'error': 'Portfolio is not connected to a broker. Please reconnect your brokerage account.',
            'requires_auth': True
        })

    user_secret = portfolio.snaptrade_user_secret

    try:
        # Resolve the configured backend executor (SnapTrade or Alpaca direct).
        trading_executor = _get_broker_executor(portfolio)

        # Sync positions from the connected broker.
        synced_positions = trading_executor.sync_portfolio_positions(portfolio, user_secret)
        
        # Refresh updated portfolio totals from database
        portfolio.refresh_from_db()

        # Count active positions and synced orders
        active_positions = len([p for p in synced_positions if p.quantity > 0])
        holdings_val = sum((p.current_value for p in synced_positions if p.quantity > 0), Decimal("0.00"))
        orders_synced = getattr(portfolio, "_last_synced_orders_count", 0)
        if portfolio.last_synced_at:
            from trading.services.market_calendar import to_eastern_time

            # The timestamp is stored in UTC (USE_TZ); label it with the real
            # Eastern wall clock so the dashboard is not 4-5 hours off.
            last_synced_at = to_eastern_time(
                portfolio.last_synced_at
            ).strftime("%Y-%m-%d %H:%M:%S ET")
        else:
            last_synced_at = "Never synced"

        # The executor reports whether both the book and the cash/equity
        # balance were confirmed.  A partial response must not arm the bot or
        # tell the operator the broker was fully synced; only a confirmed sync
        # may change the execution settings.
        sync_ok = bool(getattr(portfolio, "_broker_sync_ok", False))
        sync_status = portfolio.sync_status or ("OK" if sync_ok else "PARTIAL")
        if not sync_ok:
            sync_error = (
                getattr(portfolio, "_broker_sync_error", None)
                or portfolio.broker_sync_error
                or "broker response was incomplete"
            )
            return JsonResponse({
                'success': False,
                'partial': True,
                'error': f'Broker sync incomplete: {sync_error}. Trading settings were left unchanged.',
                'message': (
                    f'Broker sync incomplete: {sync_error}. '
                    'Positions may be partly updated, but cash/equity were not confirmed; '
                    'auto-trading was not enabled.'
                ),
                'positions_synced': len(synced_positions),
                'active_positions': active_positions,
                'orders_synced': orders_synced,
                'current_cash': float(portfolio.current_cash),
                'total_value': float(portfolio.total_value),
                'holdings_value': float(holdings_val),
                'buying_power': float(portfolio.broker_buying_power or 0),
                'last_synced_at': last_synced_at,
                'sync_status': "PARTIAL",
            })

        # A confirmed sync may adopt the book and broker execution mode, but it
        # must never turn automation back on: the operator may have disabled it
        # deliberately, and "Sync" is a data action, not a trading opt-in.
        s_set = SystemSettings.get_settings()
        s_set.target_portfolio = portfolio
        s_set.execution_mode = "broker"
        s_set.save(update_fields=["target_portfolio", "execution_mode"])

        return JsonResponse({
            'success': True,
            'message': f'Broker fully synced! Net Equity: ${float(portfolio.total_value):,.2f}, {active_positions} active positions, {orders_synced} orders/trades synced.',
            'positions_synced': len(synced_positions),
            'active_positions': active_positions,
            'orders_synced': orders_synced,
            'current_cash': float(portfolio.current_cash),
            'total_value': float(portfolio.total_value),
            'holdings_value': float(holdings_val),
            'buying_power': float(portfolio.broker_buying_power or 0),
            'last_synced_at': last_synced_at,
            'sync_status': sync_status,
        })
        
    except ValueError as e:
        logger.error(f"Error syncing portfolio {portfolio_id}: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': 'Failed to sync portfolio. The details were written to the server log.'
        })
    except Exception as e:
        logger.exception(f"Unexpected error syncing portfolio {portfolio_id}: {e}")
        return JsonResponse({
            'success': False,
            'error': 'Failed to sync broker. The details were written to the server log.'
        })


def add_custom_stock(request):
    """
    Dynamically add new stock(s) to the tracked universe.
    Fetches historical price data via MassiveAPIClient and stores price data in SQLite.
    Once stored, zero API calls are needed for calculations.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied

    is_native_html = request.POST.get('format') == 'html'

    tickers_raw = request.POST.get('tickers') or request.POST.get('ticker') or ''
    import re

    # One request must not be able to ask for an unbounded download/DB fan-out,
    # and random text must never become a Stock row.
    max_add_tickers = 50
    ticker_pattern = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
    invalid_tickers = []

    repair_all = (
        not tickers_raw
        or tickers_raw.strip().upper() in ('ALL_MISSING', 'BACKFILL', 'FETCH_ALL')
    )
    repair_remaining = 0
    if repair_all:
        from django.db.models import Count
        missing = (
            Stock.objects.all()
            .annotate(num_bars=Count('price_data'))
            .filter(num_bars__lt=500)
            .order_by('ticker')
        )
        total_missing = missing.count()
        tickers = list(
            missing.values_list('ticker', flat=True)[:max_add_tickers]
        )
        # Repair is paged exactly like an explicit add: one request may only
        # prefetch the bounded batch.  The old unbounded selection fetched every
        # under-populated row and the 10 workers bypassed the 5/min limiter.
        repair_remaining = max(0, total_missing - len(tickers))
        if not tickers:
            msg = 'All universe stocks already have complete price history (500+ bars).'
            if is_native_html:
                messages.info(request, msg)
                return redirect('trading:universe')
            return JsonResponse({'success': True, 'message': msg})
    else:
        tickers = [t.strip().upper() for t in re.split(r'[\s,;]+', tickers_raw.strip()) if t.strip()]
        tickers = list(dict.fromkeys(tickers))
        if len(tickers) > max_add_tickers:
            msg = (
                f"Too many tickers in one request ({len(tickers)}); add at "
                f"most {max_add_tickers} at a time."
            )
            if is_native_html:
                messages.error(request, msg)
                return redirect('trading:universe')
            return JsonResponse({'success': False, 'error': msg}, status=400)
        invalid_tickers = [
            ticker for ticker in tickers if not ticker_pattern.fullmatch(ticker)
        ]
        tickers = [
            ticker for ticker in tickers if ticker_pattern.fullmatch(ticker)
        ]
        if not tickers:
            msg = 'No valid ticker symbols entered.'
            if is_native_html:
                messages.error(request, msg)
                return redirect('trading:universe')
            return JsonResponse({'success': False, 'error': msg})

    from trading.services.massive_client import get_massive_client, SP500_UNIVERSE

    client = get_massive_client()
    from trading.services.momentum_calculator import get_momentum_calculator

    calc = get_momentum_calculator()
    start_date = (timezone.now() - timedelta(days=730)).date().isoformat()
    end_date = timezone.now().date().isoformat()

    added_stocks = []
    failed_stocks = [
        {'ticker': ticker[:10], 'error': 'invalid ticker symbol'}
        for ticker in invalid_tickers
    ]
    backfill_deferred = []

    # Merge SP500_UNIVERSE metadata with extra popular equities
    TICKER_META = {}
    for tk, data in SP500_UNIVERSE.items():
        TICKER_META[tk] = (data.get('name', tk), data.get('sector', 'Equities'), data.get('market_cap'))

    EXTRA_META = {
        'PLTR': ('Palantir Technologies Inc.', 'Technology', 95000000000),
        'SMCI': ('Super Micro Computer Inc.', 'Technology', 25000000000),
        'ARM': ('Arm Holdings plc', 'Semiconductors', 140000000000),
        'COIN': ('Coinbase Global Inc.', 'Financial Services', 45000000000),
        'MSTR': ('MicroStrategy Inc.', 'Technology', 30000000000),
        'TSM': ('Taiwan Semiconductor', 'Semiconductors', 880000000000),
        'ASML': ('ASML Holding N.V.', 'Semiconductors', 320000000000),
        'MU': ('Micron Technology Inc.', 'Semiconductors', 115000000000),
        'MRVL': ('Marvell Technology Inc.', 'Semiconductors', 65000000000),
        'CRWD': ('CrowdStrike Holdings', 'Technology', 70000000000),
        'APP': ('AppLovin Corporation', 'Technology', 55000000000),
        'HOOD': ('Robinhood Markets Inc.', 'Financial Services', 20000000000),
        'UBER': ('Uber Technologies Inc.', 'Technology', 150000000000),
        'PANW': ('Palo Alto Networks', 'Technology', 110000000000),
        'DELL': ('Dell Technologies', 'Technology', 80000000000),
    }
    TICKER_META.update(EXTRA_META)

    # Identify tickers that need 2Y history (< 500 bars)
    tickers_to_fetch = []
    for tk in tickers:
        stk = Stock.objects.filter(ticker=tk).first()
        if not stk or stk.price_data.count() < 500:
            tickers_to_fetch.append(tk)

    # Fast concurrent pre-fetch for needed tickers (3-5s total for 50 stocks)
    fetched_data = {}
    if tickers_to_fetch:
        import concurrent.futures
        def _fetch_one_ticker(tk):
            try:
                return tk, client.fetch_stock_data(tk, start_date, end_date, use_cache=False, force_network=True)
            except Exception as err:
                logger.warning(f"Error fetching data for {tk}: {err}")
                return tk, []

        max_workers = min(10, max(1, len(tickers_to_fetch)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            fetched_data = dict(executor.map(_fetch_one_ticker, tickers_to_fetch))

    for ticker in tickers:
        try:
            meta = TICKER_META.get(ticker)
            name_val = meta[0] if meta else ticker
            sector_val = meta[1] if meta else "Equities"
            mcap_val = meta[2] if meta else None

            existing_stock = Stock.objects.filter(ticker=ticker).first()
            existing_bars = (
                existing_stock.price_data.count() if existing_stock else 0
            )
            rows = fetched_data.get(ticker)
            if (existing_stock is None or existing_bars < 500) and rows is None:
                rows = client.fetch_stock_data(
                    ticker,
                    start_date,
                    end_date,
                    use_cache=False,
                    force_network=True,
                )

            # Never arm a ticker with an empty history: it would appear in the
            # universe with no price data and silently break scoring/UI.
            if existing_stock is None and not rows:
                failed_stocks.append(
                    {'ticker': ticker, 'error': 'no price history returned'}
                )
                continue

            stock, created = Stock.objects.get_or_create(
                ticker=ticker,
                defaults={'name': name_val, 'sector': sector_val, 'market_cap': mcap_val, 'is_active': True}
            )
            if not created and (stock.name == stock.ticker or not stock.sector) and meta:
                stock.name = name_val
                stock.sector = sector_val
                if mcap_val:
                    stock.market_cap = mcap_val
                stock.save(update_fields=['name', 'sector', 'market_cap'])

            # Store price history if missing (< 500 bars)
            if rows and stock.price_data.count() < 500:
                existing = set(stock.price_data.values_list('date', flat=True))
                objs = [
                    PriceData(
                        stock=stock,
                        date=r['date'],
                        open_price=Decimal(str(r['open'])),
                        high=Decimal(str(r['high'])),
                        low=Decimal(str(r['low'])),
                        close=Decimal(str(r['close'])),
                        volume=int(r['volume'] or 0),
                        adjusted_close=_row_adjusted_close(r),
                        **provider_daily_bar_fields(r['date']),
                    )
                    for r in rows if r['date'] not in existing
                ]
                if objs:
                    PriceData.objects.bulk_create(objs)
                    invalidate_latest_close_cache(stock_ids=[stock.id])
                    latest_bar = stock.price_data.order_by("-date").first()
                    if latest_bar and latest_bar.close:
                        stock.latest_close_price = latest_bar.close

            if not stock.price_data.exists():
                failed_stocks.append(
                    {'ticker': ticker, 'error': 'no price history available'}
                )
                if created:
                    stock.delete()
                continue

            stock.is_active = True
            stock.save(update_fields=['is_active'])

            # Calculate momentum score if price data exists
            if stock.price_data.count() >= 30:
                strat_info = calc.calculate_multi_strategy_momentum_for_stock(stock)
                score_val = strat_info.get('score') if strat_info else None
                if score_val is not None:
                    MomentumScore.objects.update_or_create(
                        stock=stock,
                        calculation_date=timezone.now().date(),
                        defaults={
                            'momentum_score': score_val,
                            'period_start': timezone.now().date() - timedelta(days=365),
                            'period_end': timezone.now().date() - timedelta(days=30),
                        }
                    )
            added_stocks.append(ticker)
        except Exception as e:
            logger.error(f"Failed to add ticker {ticker}: {e}")
            failed_stocks.append({'ticker': ticker, 'error': type(e).__name__})

    # Recalculate quintiles for today
    MomentumScore.calculate_quintiles_for_date(timezone.now().date())

    if backfill_deferred:
        def _async_backfill(tickers_to_backfill):
            try:
                from django.db import connection
                connection.close()
                bf_client = get_massive_client()
                from trading.services.momentum_calculator import (
                    get_momentum_calculator,
                )

                bf_calc = get_momentum_calculator()
                for tk in tickers_to_backfill:
                    try:
                        stk = Stock.objects.filter(ticker=tk).first()
                        if not stk or stk.price_data.count() >= 500:
                            continue
                        rows = bf_client.fetch_stock_data(tk, start_date, end_date, use_cache=False, force_network=True)
                        existing = set(stk.price_data.values_list('date', flat=True))
                        objs = [
                            PriceData(
                                stock=stk,
                                date=r['date'],
                                open_price=Decimal(str(r['open'])),
                                high=Decimal(str(r['high'])),
                                low=Decimal(str(r['low'])),
                                close=Decimal(str(r['close'])),
                                volume=int(r['volume'] or 0),
                                adjusted_close=_row_adjusted_close(r),
                                **provider_daily_bar_fields(r['date']),
                            )
                            for r in rows if r['date'] not in existing
                        ]
                        if objs:
                            PriceData.objects.bulk_create(objs)
                            invalidate_latest_close_cache(stock_ids=[stk.id])
                            latest_bar = stk.price_data.order_by("-date").first()
                            if latest_bar and latest_bar.close:
                                stk.latest_close_price = latest_bar.close
                        if stk.price_data.count() >= 30:
                            strat_info = bf_calc.calculate_multi_strategy_momentum_for_stock(stk)
                            score_val = strat_info.get('score') if strat_info else None
                            if score_val is not None:
                                MomentumScore.objects.update_or_create(
                                    stock=stk,
                                    calculation_date=timezone.now().date(),
                                    defaults={
                                        'momentum_score': score_val,
                                        'period_start': timezone.now().date() - timedelta(days=365),
                                        'period_end': timezone.now().date() - timedelta(days=30),
                                    }
                                )
                    except Exception as err:
                        logger.warning(f"Async backfill error for {tk}: {err}")
            except Exception as e:
                logger.error(f"Async backfill worker error: {e}")
            finally:
                cache.delete("universe_view_cached_stocks")

        import threading
        threading.Thread(target=_async_backfill, args=(list(backfill_deferred),), daemon=True).start()

    # The universe table is cached for 30s; an add/repair must not keep showing
    # the pre-add rows after the request returns.
    cache.delete("universe_view_cached_stocks")

    msg = f"Successfully added {len(added_stocks)} stock(s) to universe."
    if repair_remaining:
        msg += (
            f" {repair_remaining} more under-populated stock(s) remain; "
            "submit repair again to continue."
        )
    if backfill_deferred:
        msg += f" Price history for {len(backfill_deferred)} stock(s) queued for background sync."
    if failed_stocks:
        msg += f" {len(failed_stocks)} failed: {', '.join(f['ticker'] for f in failed_stocks)}"

    if is_native_html:
        if added_stocks:
            messages.success(request, msg)
        else:
            messages.error(request, msg or "Failed to add stocks.")
        return redirect('trading:universe')

    return JsonResponse({
        'success': True if added_stocks else False,
        'message': msg,
        'added': added_stocks,
        'deferred': backfill_deferred,
        'failed': failed_stocks,
        'remaining': repair_remaining,
    })


def discover_market_momentum(request):
    """
    Market-Wide Momentum Scanner using Massive's Grouped Daily Aggs.
    Consumes ONLY 2 API calls total, but scans thousands of stocks across the entire market!
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied
    limit_param = request.GET.get('limit', 50)
    try:
        limit = int(limit_param)
        limit = max(5, min(limit, 500))
    except (ValueError, TypeError):
        limit = 50

    from trading.services.massive_client import get_massive_client
    client = get_massive_client()
    calc_date = timezone.now().date()
    t_12m = calc_date - timedelta(days=365)
    t_1m = calc_date - timedelta(days=30)

    def fetch_trading_day_aggs(target_date, max_steps=5):
        cur = target_date
        for _ in range(max_steps):
            while cur.weekday() >= 5:
                cur -= timedelta(days=1)
            client._rate_limit()
            try:
                res = client.client.get_grouped_daily_aggs(date=cur, adjusted=True)
                if res and len(res) > 500:
                    return res, cur
            except Exception as ex:
                logger.warning(f"Error fetching aggs for {cur}: {ex}")
            cur -= timedelta(days=1)
        return [], cur

    try:
        # Call 1: grouped daily 12M ago
        aggs_12m, actual_12m = fetch_trading_day_aggs(t_12m)
        p_12m = {getattr(a, 'ticker', None): float(getattr(a, 'close', 0)) for a in aggs_12m if getattr(a, 'close', 0) > 5.0}

        # Call 2: grouped daily 1M ago
        aggs_1m, actual_1m = fetch_trading_day_aggs(t_1m)

        candidates = []
        for a in aggs_1m:
            tk = getattr(a, 'ticker', None)
            c1 = float(getattr(a, 'close', 0))
            vol = float(getattr(a, 'volume', 0))
            if tk and c1 > 10.0 and vol > 300000 and tk in p_12m:
                c12 = p_12m[tk]
                if c12 > 5.0:
                    ret = (c1 - c12) / c12
                    candidates.append({
                        'ticker': tk,
                        'return_12_1m': round(ret * 100, 2),
                        'price_1m': round(c1, 2),
                        'volume': int(vol)
                    })

        candidates.sort(key=lambda x: x['return_12_1m'], reverse=True)
        top_candidates = candidates[:limit]

        return JsonResponse({'success': True, 'count': len(top_candidates), 'top_gainers': top_candidates})
    except Exception as e:
        logger.exception("Error scanning market momentum: %s", e)
        return JsonResponse(
            {
                'success': False,
                'error': 'Market scan failed. The details were written to the server log.',
            },
            status=500,
        )


def universe_view(request):
    """View and manage tracked stock universe, cached data depth, and market scanners."""
    cached_data = cache.get("universe_view_cached_stocks")
    if cached_data is not None:
        stocks_list, total_bars = cached_data
    else:
        stocks = (
            Stock.objects.annotate(
                bars_count=Count('price_data'),
                earliest_date=Min('price_data__date'),
                latest_date=Max('price_data__date')
            )
            .order_by('-is_active', 'ticker')
        )
        stocks_list = list(stocks)
        total_bars = PriceData.objects.count()
        cache.set("universe_view_cached_stocks", (stocks_list, total_bars), 30)
    
    # Auto-enrich missing sectors and market caps
    KNOWN_METADATA = {
        "AAPL": ("Apple Inc.", "Technology", 3520000000000),
        "MSFT": ("Microsoft Corporation", "Technology", 3210000000000),
        "NVDA": ("NVIDIA Corporation", "Semiconductors", 3150000000000),
        "AMZN": ("Amazon.com Inc.", "Consumer Cyclical", 2080000000000),
        "GOOGL": ("Alphabet Inc. (Class A)", "Communication Services", 2130000000000),
        "GOOG": ("Alphabet Inc. (Class C)", "Communication Services", 2110000000000),
        "META": ("Meta Platforms Inc.", "Communication Services", 1490000000000),
        "TSLA": ("Tesla Inc.", "Automotive", 790000000000),
        "ABBV": ("AbbVie Inc.", "Healthcare", 340000000000),
        "INTC": ("Intel Corp.", "Semiconductors", 105000000000),
        "AXTI": ("AXT Inc.", "Semiconductors", 220000000),
        "LITE": ("Lumentum Holdings Inc.", "Technology", 4800000000),
        "MRNA": ("Moderna Inc.", "Healthcare", 35000000000),
        "SPY": ("SPDR S&P 500 ETF Trust", "Index ETF", 550000000000),
        "QQQ": ("Invesco QQQ Trust", "Index ETF", 280000000000),
        "MSTR": ("MicroStrategy Inc.", "Technology", 38000000000),
        "PLTR": ("Palantir Technologies", "Technology", 95000000000),
        "AMD": ("Advanced Micro Devices", "Semiconductors", 250000000000),
        "AVGO": ("Broadcom Inc.", "Semiconductors", 840000000000),
        "NFLX": ("Netflix Inc.", "Communication Services", 310000000000),
        "COST": ("Costco Wholesale Corp.", "Consumer Defensive", 390000000000),
        "WMT": ("Walmart Inc.", "Consumer Defensive", 640000000000),
        "JPM": ("JPMorgan Chase & Co.", "Financial Services", 640000000000),
        "V": ("Visa Inc.", "Financial Services", 580000000000),
        "MA": ("Mastercard Inc.", "Financial Services", 460000000000),
        "UNH": ("UnitedHealth Group", "Healthcare", 540000000000),
        "LLY": ("Eli Lilly and Co.", "Healthcare", 850000000000),
        "CRM": ("Salesforce Inc.", "Technology", 285000000000),
        "ADBE": ("Adobe Inc.", "Technology", 235000000000),
        "TXN": ("Texas Instruments", "Semiconductors", 190000000000),
        "QCOM": ("Qualcomm Inc.", "Semiconductors", 195000000000),
        "AMAT": ("Applied Materials", "Semiconductors", 175000000000),
        "ORCL": ("Oracle Corporation", "Technology", 480000000000),
        "IBM": ("International Business Machines", "Technology", 205000000000),
        "GE": ("GE Aerospace", "Industrials", 200000000000),
        "CAT": ("Caterpillar Inc.", "Industrials", 195000000000),
        "DIS": ("Walt Disney Co.", "Communication Services", 175000000000),
    }

    from trading.services.massive_client import SP500_UNIVERSE
    for tk, data in SP500_UNIVERSE.items():
        if tk not in KNOWN_METADATA:
            KNOWN_METADATA[tk] = (data.get('name', tk), data.get('sector', 'Equities'), data.get('market_cap'))

    for s in stocks_list:
        meta = KNOWN_METADATA.get(s.ticker.upper())
        if meta:
            name, sec, mcap = meta
            if not s.name or s.name == s.ticker:
                s.name = name
            if not s.sector or s.sector.strip() in ("", "Unclassified"):
                s.sector = sec
            if not s.market_cap:
                s.market_cap = mcap
    # Batch prefetch latest prices to eliminate N+1 queries in template
    stock_ids = [s.id for s in stocks_list]
    latest_prices = get_latest_close_prices(stock_ids)

    for s in stocks_list:
        s._cached_latest_close = latest_prices.get(s.id)

    total_stocks = len(stocks_list)
    active_stocks = sum(1 for s in stocks_list if s.is_active)
    total_bars = PriceData.objects.count()
    sectors_list = sorted(list({s.sector for s in stocks_list if s.sector}))
    
    context = {
        'stocks': stocks_list,
        'total_stocks': total_stocks,
        'active_stocks': active_stocks,
        'paused_stocks': max(0, total_stocks - active_stocks),
        'total_bars': total_bars,
        'sectors_count': len(sectors_list),
        'sectors': sectors_list,
    }
    return render(request, 'trading/universe.html', context)


def toggle_stock_status(request, ticker):
    """Toggle stock active status for algorithmic screening."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied
    stock = get_object_or_404(Stock, ticker=ticker.upper().strip())
    stock.is_active = not stock.is_active
    stock.save(update_fields=['is_active'])
    cache.delete("universe_view_cached_stocks")
    return JsonResponse({
        'success': True,
        'ticker': stock.ticker,
        'is_active': stock.is_active,
        'message': f"{stock.ticker} is now {'active' if stock.is_active else 'inactive'}."
    })


def delete_stock(request, ticker):
    """Remove an unused stock; pause instead of cascading ledger/history rows."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied
    stock = get_object_or_404(Stock, ticker=ticker.upper().strip())
    tk = stock.ticker
    # V8's reference tickers are a production input.  Their bars are the
    # regime history, needed even when the book holds none of them and no
    # Position/Trade references the ETF.  Refuse the removal instead of
    # cascading PriceData (and the whole replay) away.
    from trading.services.strategy_v8 import REFERENCE_TICKERS

    if tk in REFERENCE_TICKERS:
        return JsonResponse(
            {
                'success': False,
                'removed': False,
                'paused': False,
                'protected': True,
                'ticker': tk,
                'error': (
                    f"{tk} is a locked V8 reference asset and cannot be "
                    "removed from the universe."
                ),
            },
            status=400,
        )

    # Never hard-delete a symbol that still has ledger rows or cached market
    # history: Position/Trade/PriceData all cascade on Stock, so a universe
    # click would silently erase accounting or the price series.  Pause it.
    has_protected_data = (
        Trade.objects.filter(stock=stock).exists()
        or Position.objects.filter(stock=stock).exists()
        or PriceData.objects.filter(stock=stock).exists()
    )
    if has_protected_data:
        stock.is_active = False
        stock.save(update_fields=['is_active'])
        cache.delete("universe_view_cached_stocks")
        return JsonResponse({
            'success': True,
            'removed': False,
            'paused': True,
            'ticker': tk,
            'message': (
                f"{tk} has ledger or cached price history; paused it instead "
                "of deleting the data."
            ),
        })

    stock.delete()
    cache.delete("universe_view_cached_stocks")
    return JsonResponse({
        'success': True,
        'removed': True,
        'paused': False,
        'ticker': tk,
        'message': f"Removed {tk} from universe."
    })


def refresh_stock(request, ticker):
    """Backfill / update historical daily price bars for a specific stock."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    stock = get_object_or_404(Stock, ticker=ticker.upper().strip())
    from trading.services.massive_client import get_massive_client
    client = get_massive_client()
    start_date = (timezone.now() - timedelta(days=730)).date().isoformat()
    end_date = timezone.now().date().isoformat()
    
    try:
        rows = client.fetch_stock_data(stock.ticker, start_date, end_date, use_cache=False, force_network=True)
        if not rows:
            existing_count = stock.price_data.count()
            return JsonResponse(
                {
                    'success': False,
                    'ticker': stock.ticker,
                    'bars_count': existing_count,
                    'error': (
                        f"No price data returned for {stock.ticker}; both price "
                        f"providers failed. Existing {existing_count} bar(s) were "
                        "left unchanged."
                    ),
                },
                status=502,
            )
        created, updated = _upsert_price_history(stock, rows)
        total_count = stock.price_data.count()
        latest = stock.price_data.order_by('-date').first()
        latest_close = float(latest.close) if latest and latest.close else 0.0
        if latest and latest.close:
            stock.latest_close_price = latest.close
        cache.delete("universe_view_cached_stocks")
        return JsonResponse({
            'success': True,
            'ticker': stock.ticker,
            'bars_count': total_count,
            'bars_created': created,
            'bars_updated': updated,
            'latest_close': latest_close,
            'message': (
                f"Updated {stock.ticker}: {created} new / {updated} repaired "
                f"bar(s), {total_count} available."
            ),
        })
    except Exception as e:
        logger.exception("Error refreshing %s: %s", ticker, e)
        return JsonResponse(
            {
                'success': False,
                'error': 'Price-history refresh failed. The details were written to the server log.',
            },
            status=500,
        )


def refresh_all_stocks(request):
    """Backfill and refresh price data for all tracked stocks in a background thread."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied
    
    import threading
    from trading.services.massive_client import get_massive_client

    client = get_massive_client()
    start_date = (timezone.now() - timedelta(days=730)).date().isoformat()
    end_date = timezone.now().date().isoformat()
    stocks = list(Stock.objects.filter(is_active=True))
    if not stocks:
        return JsonResponse(
            {'success': False, 'error': 'No active stocks to refresh.'},
            status=400,
        )

    # Probe one representative ticker before claiming success: an empty
    # response means both providers are down, and the old code still showed a
    # green "refresh started" toast while nothing was being updated.
    canary = next(
        (st for st in stocks if st.ticker.upper() == "QQQ"),
        stocks[0],
    )
    try:
        canary_rows = client.fetch_stock_data(
            canary.ticker,
            start_date,
            end_date,
            use_cache=False,
            force_network=True,
        )
    except Exception as probe_err:
        logger.warning(
            "Bulk refresh provider probe failed for %s: %s",
            canary.ticker,
            probe_err,
        )
        canary_rows = []
    if not canary_rows:
        return JsonResponse(
            {
                'success': False,
                'error': (
                    'Price providers returned no data; the bulk refresh was '
                    'not started.'
                ),
            },
            status=502,
        )

    def background_worker():
        cache.delete("universe_view_cached_stocks")
        for st in stocks:
            try:
                rows = client.fetch_stock_data(st.ticker, start_date, end_date, use_cache=False, force_network=True)
                _upsert_price_history(st, rows)
                latest = st.price_data.order_by("-date").first()
                if latest and latest.close:
                    st.latest_close_price = latest.close
            except Exception as e:
                logger.warning(f"Background refresh failed for {st.ticker}: {e}")
        cache.delete("universe_view_cached_stocks")

    thread = threading.Thread(target=background_worker, daemon=True)
    thread.start()
    cache.delete("universe_view_cached_stocks")
    return JsonResponse({
        'success': True,
        'message': 'Price history refresh for all active stocks started in background.'
    })


def liquidate_all_positions(request, portfolio_id):
    """Emergency liquidate: Sell 100% of all open positions in portfolio via OrderRouter."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    portfolio = get_object_or_404(_visible_portfolios(request), id=portfolio_id, is_active=True)
    positions = list(portfolio.positions.exclude(quantity=0).select_related('stock'))

    from trading.services.order_router import OPEN_ORDER_STATUSES, get_order_router
    from trading.services.process_lock import (
        InterProcessLock,
        portfolio_rebalance_lock_name,
    )

    has_open_orders = Trade.objects.filter(
        portfolio=portfolio, status__in=OPEN_ORDER_STATUSES
    ).exists()
    if not positions and not has_open_orders:
        return JsonResponse({'success': False, 'error': 'Portfolio has no open positions to liquidate.'})

    order_router = get_order_router(portfolio)
    liquidation_lock = InterProcessLock(
        portfolio_rebalance_lock_name(portfolio.pk)
    )
    if not liquidation_lock.acquire():
        return JsonResponse({
            'success': False,
            'error': 'A portfolio cycle or manual order is already running for this portfolio.',
        }, status=409)
    try:
        report = order_router.panic_liquidate_all_report(
            portfolio=portfolio,
            reason="Manual emergency liquidation from web terminal",
            already_locked=True,
        )
        liquidated_trades = report.trades
        portfolio.refresh_from_db()
        portfolio.calculate_total_value()

        # A manual emergency liquidation is an operator override.  Pause
        # automated re-entry briefly instead of stopping the daemon forever:
        # the bot resumes after the cooldown or a fresh regime signal.
        manual_settings = SystemSettings.get_settings()
        manual_settings.manual_liquidation_at = timezone.now()
        manual_settings.save(update_fields=["manual_liquidation_at", "updated_at"])
        detail = (
            "[MANUAL OVERRIDE] Manual emergency liquidation completed. "
            "Automated V8 re-entry paused briefly; the next cycle resumes after the cooldown."
        )
        if not report.complete:
            detail += (
                f" Cancellation failures: {report.cancel_failures};"
                f" orders still working: {report.remaining_open_orders}."
            )
        AutomationLog.objects.create(
            action="ORDER_EXEC",
            status="WARNING" if report.complete else "ERROR",
            details=detail,
            trades_count=len(liquidated_trades),
            total_value=portfolio.total_value,
        )

        liquidated = []
        total_proceeds = Decimal('0.00')
        for t in liquidated_trades:
            exec_p = t.filled_price or t.price or Decimal('0.00')
            trade_val = t.order_value or (Decimal(str(t.quantity)) * exec_p)
            total_proceeds += trade_val
            liquidated.append({
                'ticker': t.stock.ticker,
                'shares': t.quantity,
                'price': float(exec_p),
                'proceeds': float(trade_val),
                'status': t.status,
            })

        message = (
            f"Liquidated {len(liquidated_trades)} position(s) returning "
            f"${total_proceeds:,.2f} to cash. Automated re-entry pauses for "
            "a short cooldown, then resumes automatically."
        )
        if not report.complete:
            message += (
                f" WARNING: {len(report.cancel_failures)} cancellation(s) "
                f"failed and {len(report.remaining_open_orders)} order(s) "
                "remain open; verify and cancel them at the broker."
            )
        return JsonResponse({
            'success': True,
            'message': message,
            'liquidated': liquidated,
            'total_proceeds': float(total_proceeds),
            'auto_trading_paused': True,
            'complete': report.complete,
            'cancel_failures': report.cancel_failures,
            'remaining_open_orders': report.remaining_open_orders,
        })
    except Exception as e:
        logger.error(f"Error in emergency liquidation: {e}", exc_info=True)
        return JsonResponse(
            {
                'success': False,
                'error': 'Liquidation failed. The details were written to the server log.',
            },
            status=500,
        )
    finally:
        liquidation_lock.release()


# ---------------------------------------------------------------------------
# Settings & Background Automation Engine
# ---------------------------------------------------------------------------

def settings_view(request):
    """View and configure quant trading parameters, auto-trading daemon, and risk controls."""
    system_settings = SystemSettings.get_settings()
    automation_logs = list(AutomationLog.objects.order_by("-timestamp")[:40])
    portfolios = list(_visible_portfolios(request).filter(is_active=True))
    first_log = automation_logs[0] if automation_logs else None

    import json
    diagnostics_payload = {
        "engine": {
            "strategy": system_settings.strategy,
            "developer_mode": system_settings.developer_mode,
            "auto_trading_enabled": system_settings.auto_trading_enabled,
            "execution_interval_minutes": system_settings.execution_interval_minutes,
            "rapid_fire_enabled": system_settings.rapid_fire_enabled,
            "rapid_fire_interval_seconds": system_settings.rapid_fire_interval_seconds,
            "rapid_fire_mode": system_settings.rapid_fire_mode,
            "execution_mode": system_settings.execution_mode,
            "low_bandwidth_mode": system_settings.low_bandwidth_mode,
            "last_autotrade_at": system_settings.last_autotrade_at.isoformat() if system_settings.last_autotrade_at else None,
        },
        "risk_parameters": {
            "max_capital_per_stock": float(system_settings.max_capital_per_stock),
            "max_signals": system_settings.max_signals,
            "stop_loss_pct": float(system_settings.stop_loss_pct),
            "profit_target_pct": float(system_settings.profit_target_pct),
            "trailing_stop_pct": float(system_settings.trailing_stop_pct),
            "auto_unpend_signals": system_settings.auto_unpend_signals,
        },
        "database_stats": {
            "active_portfolios": len(portfolios),
            "tracked_stocks": Stock.objects.count(),
            "price_records": PriceData.objects.count(),
            "automation_events": len(automation_logs),
        },
        "latest_event_payload": {
            "action": first_log.action if first_log else None,
            "status": first_log.status if first_log else None,
            "details": first_log.redacted_details if first_log else None,
            "timestamp": first_log.timestamp.isoformat() if first_log else None,
        } if first_log else None,
    }

    # Report the same V8 replay the execution host uses, not the retired
    # V7 RHI/SPY score.  The header also needs the active portfolio so the
    # paper/live pill is correct.
    from trading.services.market_regime import get_display_regime
    from trading.services.order_router import _is_broker_connected

    market_regime_data = get_display_regime(strategy=system_settings.strategy)
    main_portfolio = (
        system_settings.target_portfolio
        or next((p for p in portfolios if _is_broker_connected(p)), None)
        or (portfolios[0] if portfolios else None)
    )

    context = {
        "settings": system_settings,
        "main_portfolio": main_portfolio,
        "is_broker_connected": bool(main_portfolio and _is_broker_connected(main_portfolio)),
        "market_regime_data": market_regime_data,
        "automation_logs": automation_logs,
        "portfolios": portfolios,
        "strategy_choices": SystemSettings.STRATEGY_CHOICES,
        "execution_mode_choices": SystemSettings.EXECUTION_MODE_CHOICES,
        "live_confirm_phrase": LIVE_CONFIRM_PHRASE,
        "diagnostics_payload_json": json.dumps(diagnostics_payload, indent=2),
    }
    return render(request, "trading/settings.html", context)


def _record_settings_change(settings_obj, actor, before_snapshot):
    """Write a SettingsChange row for the editable fields that actually moved.

    ``before_snapshot`` is the editable-field state captured before the form
    mutations; the diff is computed against the committed object so a value
    coerced by ``SystemSettings.save()`` (e.g. strategy back to v8) is not
    recorded as a change that never landed.
    """
    changes = []
    for field, label in SystemSettings.EDITABLE_FIELDS:
        before = before_snapshot.get(field)
        after = SystemSettings.setting_value(settings_obj, field)
        if before != after:
            changes.append(
                {"field": field, "label": label, "before": before, "after": after}
            )
    if not changes:
        return None
    return SettingsChange.objects.create(
        actor=actor,
        source="settings",
        changes=changes,
        snapshot=before_snapshot,
    )


def save_settings(request):
    """Save global system settings via form POST or AJAX."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    denied = _staff_only(request)
    if denied:
        return denied

    s = SystemSettings.get_settings()
    before_snapshot = {
        field: SystemSettings.setting_value(s, field)
        for field, _label in SystemSettings.EDITABLE_FIELDS
    }

    def _finite_setting(field: str, current):
        """Keep the stored value when a form field is not a finite number.

        Every field routed through here is a percentage, ratio or dollar cap,
        so a negative value is clamped to zero: a negative drawdown threshold
        trips the circuit breaker on any book and a negative cap blocks every
        buy.
        """

        parsed = parse_finite_decimal(request.POST.get(field))
        if parsed is None:
            return current
        return max(Decimal("0"), _clamp_to_field(field, parsed))

    try:
        mode_change = None
        pref_update = None
        if "max_capital_per_stock" in request.POST:
            s.max_capital_per_stock = _finite_setting(
                "max_capital_per_stock", s.max_capital_per_stock
            )
        if "max_signals" in request.POST:
            try:
                s.max_signals = max(5, min(50, int(request.POST.get("max_signals", "10") or 10)))
            except (ValueError, TypeError):
                # Non-numeric or blank: keep the stored value rather than
                # silently resetting it to the default.
                pass
        elif s.max_signals < 5:
            s.max_signals = 10

        if "strategy" in request.POST:
            # V10.1 was retired on 2026-12-25.  V8 is the production engine;
            # V9 is the paper candidate and only selectable while v9_enabled
            # is on -- SystemSettings.save() coerces it back to v8 otherwise.
            # Anything else is ignored rather than persisted.
            chosen_strat = str(request.POST.get("strategy", "v8")).strip().lower()
            if chosen_strat in ("v8", "v9"):
                s.strategy = chosen_strat
        if "execution_interval_minutes" in request.POST:
            val = str(request.POST.get("execution_interval_minutes", "15")).strip().lower()
            try:
                if val.endswith("s") or val.startswith("sec"):
                    clean_s = re.sub(r"[^\d.]", "", val)
                    sec_val = float(clean_s) if clean_s else 5.0
                    if not math.isfinite(sec_val):
                        raise ValueError("non-finite interval")
                    sec_val = int(sec_val)
                    s.rapid_fire_enabled = True
                    s.rapid_fire_interval_seconds = max(2, min(3600, sec_val))
                    s.execution_interval_minutes = 1
                elif val in ("0", "rapid", "realtime"):
                    s.rapid_fire_enabled = True
                    s.rapid_fire_interval_seconds = 5
                    s.execution_interval_minutes = 1
                else:
                    clean_m = re.sub(r"[^\d.]", "", val)
                    float_min = float(clean_m) if clean_m else 15.0
                    if not math.isfinite(float_min):
                        raise ValueError("non-finite interval")
                    if float_min < 1.0:
                        s.rapid_fire_enabled = True
                        s.rapid_fire_interval_seconds = max(2, min(3600, int(round(float_min * 60))))
                        s.execution_interval_minutes = 1
                    else:
                        s.rapid_fire_enabled = False
                        s.execution_interval_minutes = max(1, min(1440, int(round(float_min))))
            except (ValueError, TypeError, OverflowError):
                # Keep stored cadence on malformed input; never reset to defaults.
                pass
        if "target_portfolio_id" in request.POST:
            pid = str(request.POST.get("target_portfolio_id") or "").strip()
            if pid:
                if pid.isdigit():
                    tp = _visible_portfolios(request).filter(id=int(pid), is_active=True).first()
                    s.target_portfolio = tp
                # else: malformed value - keep stored target
            else:
                s.target_portfolio = None
        if "execution_mode" in request.POST:
            chosen_mode = str(request.POST.get("execution_mode", "paper")).strip().lower()
            if chosen_mode not in ("paper", "broker"):
                chosen_mode = "paper"
            current_mode = s.execution_mode
            if is_live_transition(current_mode, chosen_mode):
                # E13: Paper -> Broker is the one settings change that can
                # lose real money.  It needs a broker-connected target book
                # and the typed confirmation phrase; a refused switch writes
                # a BLOCKED audit row and leaves every setting untouched.
                blocker = live_enable_blocker(s.target_portfolio)
                if blocker:
                    record_mode_change(
                        current_mode, chosen_mode, actor=request.user,
                        source="settings", status="BLOCKED",
                    )
                    return _settings_refusal(request, blocker)
                if not confirmation_matches(request.POST.get("live_confirm_phrase")):
                    record_mode_change(
                        current_mode, chosen_mode, actor=request.user,
                        source="settings", status="BLOCKED",
                    )
                    return _settings_refusal(
                        request,
                        f'Type "{LIVE_CONFIRM_PHRASE}" to switch from Paper to Broker.',
                    )
            if chosen_mode != current_mode:
                s.execution_mode = chosen_mode
                mode_change = (current_mode, chosen_mode)
        if "stop_loss_pct" in request.POST:
            s.stop_loss_pct = _finite_setting("stop_loss_pct", s.stop_loss_pct)
        if "profit_target_pct" in request.POST:
            s.profit_target_pct = _finite_setting(
                "profit_target_pct", s.profit_target_pct
            )
        if "trailing_stop_pct" in request.POST:
            s.trailing_stop_pct = _finite_setting(
                "trailing_stop_pct", s.trailing_stop_pct
            )

        if "rapid_fire_interval_seconds" in request.POST:
            try:
                rf_seconds = int(
                    float(str(request.POST.get("rapid_fire_interval_seconds", "3")).strip())
                )
            except (TypeError, ValueError, OverflowError):
                rf_seconds = s.rapid_fire_interval_seconds
            s.rapid_fire_interval_seconds = max(1, min(3600, rf_seconds))
        if "rapid_fire_mode" in request.POST:
            chosen_stream = str(request.POST.get("rapid_fire_mode", "hybrid")).strip().lower()
            s.rapid_fire_mode = (
                chosen_stream
                if chosen_stream in ("hybrid", "polling", "websocket")
                else "hybrid"
            )

        # Risk Guardrail Parameters
        if "circuit_breaker_drawdown_pct" in request.POST:
            s.circuit_breaker_drawdown_pct = _finite_setting(
                "circuit_breaker_drawdown_pct", s.circuit_breaker_drawdown_pct
            )
        if "max_portfolio_margin_ratio" in request.POST:
            s.max_portfolio_margin_ratio = _finite_setting(
                "max_portfolio_margin_ratio", s.max_portfolio_margin_ratio
            )
        if "max_position_pct_portfolio" in request.POST:
            s.max_position_pct_portfolio = _finite_setting(
                "max_position_pct_portfolio", s.max_position_pct_portfolio
            )
        if "max_short_exposure_pct" in request.POST:
            s.max_short_exposure_pct = _finite_setting(
                "max_short_exposure_pct", s.max_short_exposure_pct
            )

        # Parse boolean fields safely (handles partial updates and explicit 'false')
        def _parse_bool(val):
            return str(val).lower() in ("true", "1", "on", "yes")

        # Only the whole settings form (both templates post this marker) may
        # rewrite the four switches that are absent from a partial POST: an
        # unchecked checkbox is not submitted, so a partial update that merely
        # mentions ``strategy`` used to silently turn auto-trading, market-hours
        # and low-bandwidth off.
        is_full_form = request.POST.get("full_form") == "1"

        if "developer_mode" in request.POST:
            s.developer_mode = _parse_bool(request.POST.get("developer_mode"))

        # Reading preferences (theme, developer mode and each developer tool)
        # are part of the same Save changes request as the trading fields.
        # Nothing in the UI applies or persists them before this POST succeeds.
        if any(name.startswith("ui_pref_") for name in request.POST):
            from trading.dev_tools import DEV_TOOL_KEYS

            prefs = dict(request.session.get("ui_prefs") or {})
            if "ui_pref_theme" in request.POST:
                theme = str(request.POST.get("ui_pref_theme") or "").strip().lower()
                if theme in ("dark", "light"):
                    prefs["theme"] = theme
            if "ui_pref_dev" in request.POST:
                prefs["dev"] = "on" if _parse_bool(request.POST.get("ui_pref_dev")) else "off"
            stored_tools = prefs.get("dev_tools")
            tools = dict(stored_tools) if isinstance(stored_tools, dict) else {}
            for key in DEV_TOOL_KEYS:
                field_name = f"ui_pref_tool_{key}"
                if field_name in request.POST:
                    tools[key] = _parse_bool(request.POST.get(field_name))
            if any(f"ui_pref_tool_{key}" in request.POST for key in DEV_TOOL_KEYS):
                prefs["dev_tools"] = tools
            pref_update = prefs

        if "short_selling_enabled" in request.POST:
            s.short_selling_enabled = _parse_bool(request.POST.get("short_selling_enabled"))
        if "auto_kill_switch_on_anomaly" in request.POST:
            s.auto_kill_switch_on_anomaly = _parse_bool(request.POST.get("auto_kill_switch_on_anomaly"))

        if "kill_switch_active" in request.POST:
            should_kill = _parse_bool(request.POST.get("kill_switch_active"))
            rendered = request.POST.get("kill_switch_rendered")
            if rendered is not None and should_kill == _parse_bool(rendered):
                # The switch was not touched on this page.  A settings page
                # rendered before the kill switch engaged posts the old "off"
                # back; that stale value must not clear a live kill switch.
                should_kill = s.kill_switch_active
            from trading.services.risk_manager import get_risk_manager
            if should_kill and not s.kill_switch_active:
                get_risk_manager().trigger_kill_switch("Activated via Settings Form", anomaly_type="OPERATOR_OVERRIDE")
            elif not should_kill and s.kill_switch_active:
                get_risk_manager().reset_kill_switch(cleared_by="settings_ui")
            # The risk manager writes through its own SystemSettings instance
            # (the cache pickles, so it is never this object).  Reload the three
            # fields before s.save() or the stale values win and the toggle
            # silently reverts.
            s.refresh_from_db(
                fields=[
                    "kill_switch_active",
                    "kill_switch_reason",
                    "kill_switch_activated_at",
                ]
            )

        def _positive_bps(field: str, current, maximum: int):
            raw = request.POST.get(field)
            if raw is None or str(raw).strip() == "":
                return current
            try:
                value = int(float(str(raw).strip()))
            except (TypeError, ValueError, OverflowError):
                return current
            if value <= 0:
                return current
            return min(value, maximum)

        if "slippage_alert_cap_bps" in request.POST:
            # The settings form has always posted this field; without a handler
            # the value was silently discarded and the cap stayed at its default.
            s.slippage_alert_cap_bps = _positive_bps(
                "slippage_alert_cap_bps", s.slippage_alert_cap_bps, 1000
            )

        def _apply_rapid_fire_toggle():
            """Honour the Rapid fire switch when the whole form posts at once.

            The form used to send rapid-fire as a second request because the
            interval handler below overwrote the switch.  Now both fields
            arrive together: an explicit "on" wins over the interval-derived
            value, while "off" is already what an interval >= 1 minute means
            (and an interval below one minute turns rapid fire on by design).
            A partial update that posts only the switch keeps the old meaning.
            """
            if "rapid_fire_enabled" not in request.POST:
                return
            if "execution_interval_minutes" in request.POST:
                if _parse_bool(request.POST.get("rapid_fire_enabled")):
                    s.rapid_fire_enabled = True
            else:
                s.rapid_fire_enabled = _parse_bool(
                    request.POST.get("rapid_fire_enabled")
                )

        if is_full_form:
            s.auto_trading_enabled = _parse_bool(request.POST.get("auto_trading_enabled", ""))
            _apply_rapid_fire_toggle()
            s.auto_unpend_signals = _parse_bool(request.POST.get("auto_unpend_signals", ""))
            s.market_hours_only = _parse_bool(request.POST.get("market_hours_only", ""))
            s.low_bandwidth_mode = _parse_bool(request.POST.get("low_bandwidth_mode", ""))
        else:
            if "auto_trading_enabled" in request.POST:
                s.auto_trading_enabled = _parse_bool(request.POST.get("auto_trading_enabled"))
            _apply_rapid_fire_toggle()
            if "auto_unpend_signals" in request.POST:
                s.auto_unpend_signals = _parse_bool(request.POST.get("auto_unpend_signals"))
            if "market_hours_only" in request.POST:
                s.market_hours_only = _parse_bool(request.POST.get("market_hours_only"))
            if "low_bandwidth_mode" in request.POST:
                s.low_bandwidth_mode = _parse_bool(request.POST.get("low_bandwidth_mode"))

        # V9 paper candidate: the flag and its isolated paper book.  The flag
        # is off by default; turning it off drops strategy back to v8 in
        # SystemSettings.save().  The book must be a visible, active,
        # non-broker portfolio that is not the V8 target -- V9 never shares
        # cash, positions or orders with V8, so an unsafe pick is ignored and
        # the stored value stays.
        if "v9_enabled" in request.POST:
            s.v9_enabled = _parse_bool(request.POST.get("v9_enabled"))
        if "v9_portfolio_id" in request.POST:
            raw_v9 = str(request.POST.get("v9_portfolio_id") or "").strip()
            if not raw_v9:
                s.v9_portfolio = None
            elif raw_v9.isdigit():
                from trading.services.order_router import _is_broker_connected

                candidate = (
                    _visible_portfolios(request)
                    .filter(id=int(raw_v9), is_active=True)
                    .first()
                )
                if (
                    candidate is not None
                    and candidate.pk != s.target_portfolio_id
                    and not _is_broker_connected(candidate)
                ):
                    s.v9_portfolio = candidate
        if s.v9_portfolio_id and s.v9_portfolio_id == s.target_portfolio_id:
            # The V8 target moved onto the V9 book: V9 must never share it.
            s.v9_portfolio = None

        # E12: the scheduled digest.  Hours are clamped to 0-23 and the
        # weekday to 0-6; a junk value keeps the stored one rather than
        # resetting the schedule.  The recipient must look like an address or
        # be blank (blank falls back to the first superuser's email).
        def _bounded_int(raw, low, high):
            try:
                value = int(str(raw).strip())
            except (TypeError, ValueError):
                return None
            return max(low, min(high, value))

        if is_full_form or "digest_enabled" in request.POST:
            s.digest_enabled = _parse_bool(request.POST.get("digest_enabled", ""))
        if "digest_frequency" in request.POST:
            freq = str(request.POST.get("digest_frequency") or "").strip().lower()
            if freq in ("daily", "weekly"):
                s.digest_frequency = freq
        if "digest_hour_et" in request.POST:
            hour = _bounded_int(request.POST.get("digest_hour_et"), 0, 23)
            if hour is not None:
                s.digest_hour_et = hour
        if "digest_weekday" in request.POST:
            weekday = _bounded_int(request.POST.get("digest_weekday"), 0, 6)
            if weekday is not None:
                s.digest_weekday = weekday
        if "digest_quiet_start_hour" in request.POST:
            quiet_start = _bounded_int(request.POST.get("digest_quiet_start_hour"), 0, 23)
            if quiet_start is not None:
                s.digest_quiet_start_hour = quiet_start
        if "digest_quiet_end_hour" in request.POST:
            quiet_end = _bounded_int(request.POST.get("digest_quiet_end_hour"), 0, 23)
            if quiet_end is not None:
                s.digest_quiet_end_hour = quiet_end
        if "digest_recipient" in request.POST:
            from django.core.exceptions import ValidationError
            from django.core.validators import validate_email

            raw_recipient = str(request.POST.get("digest_recipient") or "").strip()[:254]
            if not raw_recipient:
                s.digest_recipient = ""
            else:
                try:
                    validate_email(raw_recipient)
                except ValidationError:
                    pass  # keep the stored address rather than saving junk
                else:
                    s.digest_recipient = raw_recipient

        # The daemon writes its own columns (rebalance session, last run,
        # circuit breaker, kill switch) while this request is in flight.  A
        # full-row save would write back the values read at the top of the
        # request and silently undo them (E11).
        s.refresh_daemon_owned_fields()

        # One request, one commit: a failure halfway through the form must not
        # leave half the trading settings applied.
        with transaction.atomic():
            s.save()
            if mode_change is not None:
                record_mode_change(
                    mode_change[0], mode_change[1], actor=request.user, source="settings"
                )
            _record_settings_change(s, request.user, before_snapshot)

        # The DB commit succeeded; only now persist the reading preferences in
        # the session, so a refused or failed save cannot half-apply them.
        if pref_update is not None:
            request.session["ui_prefs"] = pref_update

        msg = f"Settings updated successfully! Cap: ${s.max_capital_per_stock:,.0f} | Auto-Trading: {'ON' if s.auto_trading_enabled else 'OFF'} | Rapid-Fire: {'ON' if s.rapid_fire_enabled else 'OFF'} ({s.rapid_fire_interval_seconds}s) | Interval: {s.execution_interval_minutes}m."
        if request.headers.get("x-requested-with") == "XMLHttpRequest" or request.POST.get("format") == "json":
            return JsonResponse({"success": True, "message": msg})

        messages.success(request, msg)
        return redirect("trading:settings")

    except Exception as e:
        logger.error(f"Error saving settings: {e}")
        err_msg = "Failed to save settings. The details were written to the server log."
        if request.headers.get("x-requested-with") == "XMLHttpRequest" or request.POST.get("format") == "json":
            return JsonResponse({"success": False, "error": err_msg})
        messages.error(request, err_msg)
        return redirect("trading:settings")


def api_toggle_kill_switch(request):
    """API endpoint to engage or disengage the emergency kill switch."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    denied = _staff_only(request)
    if denied:
        return denied

    from trading.services.risk_manager import get_risk_manager
    risk_mgr = get_risk_manager()

    action = (
        request.POST.get("action") or request.GET.get("action") or ""
    ).strip().lower()
    reason = request.POST.get("reason") or "Manual operator action via API"

    # The reset URL is an unambiguous emergency stop: it must never engage
    # the switch, whatever query/body it receives.  The toggle URL requires an
    # explicit action; a missing or misspelled action must not flip the state.
    resolver = getattr(request, "resolver_match", None)
    url_name = getattr(resolver, "url_name", "")
    if url_name == "api_reset_kill_switch":
        action = "reset"

    if action in ("engage", "activate"):
        risk_mgr.trigger_kill_switch(reason=reason, anomaly_type="MANUAL_OVERRIDE")
        return JsonResponse({
            "success": True,
            "kill_switch_active": True,
            "message": f"Emergency Kill-Switch ENGAGED: {reason}",
        })
    if action in ("reset", "clear", "deactivate"):
        risk_mgr.reset_kill_switch(cleared_by="API operator")
        return JsonResponse({
            "success": True,
            "kill_switch_active": False,
            "message": "Emergency Kill-Switch RESET. Normal trading operations restored.",
        })
    return JsonResponse(
        {
            "success": False,
            "error": (
                "Explicit action required: 'engage' or 'reset' "
                f"(got {action or 'none'!r})."
            ),
        },
        status=400,
    )


def api_reset_circuit_breaker(request):
    """API endpoint to reset a tripped circuit breaker after review."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    denied = _staff_only(request)
    if denied:
        return denied

    from trading.services.risk_manager import get_risk_manager
    risk_mgr = get_risk_manager()
    risk_mgr.reset_circuit_breaker()
    return JsonResponse({
        "success": True,
        "circuit_breaker_triggered": False,
        "message": "Hard Circuit Breaker reset. Normal trading authorized.",
    })


def trigger_autotrade_cycle(request):
    """Manually trigger an automated trading cycle on demand."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    denied = _staff_only(request)
    if denied:
        return denied

    if not cache.add("manual_autotrade_lock", True, timeout=6):
        return JsonResponse({
            "success": True,
            "message": "Autonomous cycle already executing in background. Throttled.",
            "throttled": True,
        })

    try:
        from trading.services.risk_manager import get_risk_manager
        risk_mgr = get_risk_manager()
        is_killed, kill_reason = risk_mgr.is_kill_switch_active()
        if is_killed:
            return JsonResponse({
                "success": False,
                "error": (
                    "Trading is halted by the emergency kill switch "
                    f"({kill_reason}). Reset it explicitly before running a cycle."
                ),
                "kill_switch_active": True,
            }, status=409)
        if SystemSettings.get_settings().circuit_breaker_triggered:
            return JsonResponse({
                "success": False,
                "error": (
                    "Trading is halted by a tripped circuit breaker. Review "
                    "and reset it explicitly before running a cycle."
                ),
                "circuit_breaker_triggered": True,
            }, status=409)

        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService()
        result = service.run_cycle(force=True)
        return JsonResponse(result)
    except Exception as e:
        logger.error(f"Manual autotrade cycle error: {e}")
        return JsonResponse({
            "success": False,
            "error": "Manual cycle failed. The details were written to the server log.",
        })
    finally:
        cache.delete("manual_autotrade_lock")


def trigger_rapid_fire_cycle(request):
    """Manually trigger a Rapid-Fire continuous risk evaluation cycle on demand."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    denied = _staff_only(request)
    if denied:
        return denied

    if not cache.add("manual_rapid_fire_lock", True, timeout=4):
        return JsonResponse({
            "success": True,
            "message": "Rapid-fire risk evaluation already in progress.",
            "throttled": True,
        })

    try:
        from trading.services.risk_manager import get_risk_manager
        risk_mgr = get_risk_manager()
        is_killed, kill_reason = risk_mgr.is_kill_switch_active()
        if is_killed:
            return JsonResponse({
                "success": False,
                "error": (
                    "Trading is halted by the emergency kill switch "
                    f"({kill_reason}). Reset it explicitly before running a cycle."
                ),
                "kill_switch_active": True,
            }, status=409)
        if SystemSettings.get_settings().circuit_breaker_triggered:
            return JsonResponse({
                "success": False,
                "error": (
                    "Trading is halted by a tripped circuit breaker. Review "
                    "and reset it explicitly before running a cycle."
                ),
                "circuit_breaker_triggered": True,
            }, status=409)

        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService()
        result = service.run_rapid_fire_cycle()
        return JsonResponse(result)
    except Exception as e:
        logger.error(f"Manual rapid-fire cycle error: {e}")
        return JsonResponse({
            "success": False,
            "error": "Rapid-fire cycle failed. The details were written to the server log.",
        })
    finally:
        cache.delete("manual_rapid_fire_lock")


def clear_automation_logs(request):
    """Clear audit logs."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)
    denied = _staff_only(request)
    if denied:
        return denied

    count = AutomationLog.objects.all().delete()[0]
    return JsonResponse({"success": True, "message": f"Cleared {count} audit log records."})


# ---------------------------------------------------------------------------
# Historical simulator (Strategy V8)
# ---------------------------------------------------------------------------

def _stored_price_bounds():
    """First and last QQQ session stored in the operational price table."""

    from django.db.models import Max, Min

    agg = PriceData.objects.filter(stock__ticker="QQQ").aggregate(
        first=Min("date"), last=Max("date")
    )
    today = timezone.now().date()
    return {"min": agg["first"] or today, "max": agg["last"] or today}


def api_random_simulation_date(request):
    """Random start date with enough warmup behind it for a V8 decision."""
    import random
    from datetime import timedelta

    from trading.dev_tools import dev_tool_denied, dev_tool_enabled

    if not dev_tool_enabled(request, "simulator"):
        return dev_tool_denied("simulator")

    raw_duration = request.GET.get("duration")
    try:
        duration = int(raw_duration) if raw_duration is not None else 60
    except (TypeError, ValueError):
        duration = 0
    if duration < 1 or duration > 3650:
        return JsonResponse({
            "success": False,
            "error": "Simulation duration must be between 1 and 3650 days.",
        }, status=400)

    from trading.services import v8_simulator

    if not v8_simulator.panel_available():
        return JsonResponse({
            "success": False,
            "error": (
                "V8 needs the research panel or the stored price table; "
                "neither is available on this server."
            ),
        }, status=400)
    try:
        v8_bounds = v8_simulator.bounds()
    except ValueError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)
    span = (v8_bounds["max"] - v8_bounds["min"]).days
    if span <= duration:
        return JsonResponse({
            "success": False,
            "error": "Not enough staged panel history to run a V8 simulation.",
        })
    offset = random.randint(0, span - duration)
    start = v8_bounds["min"] + timedelta(days=offset)
    return JsonResponse({
        "success": True,
        "random_date": start.strftime("%Y-%m-%d"),
    })


def api_run_v8_simulation(request):
    """Run Strategy V8 (or the V9 paper candidate) over a historical window.

    The live book is V8 and this endpoint replays the same ``strategy_v8.replay``
    the live engine and ``backtest_v8`` use, over the research CSV panel.
    ``strategy=v9`` replays the V9 candidate (``strategy_v9.replay_v9``) and is
    refused while ``SystemSettings.v9_enabled`` is off.
    """
    import json
    import math
    from datetime import date, datetime
    from decimal import Decimal as _Decimal

    from trading.services import v8_simulator

    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    from trading.dev_tools import dev_tool_denied, dev_tool_enabled

    if not dev_tool_enabled(request, "simulator"):
        return dev_tool_denied("simulator")

    data = request.POST
    if request.content_type == "application/json" and request.body:
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return JsonResponse(
                {"success": False, "error": "Invalid JSON body."}, status=400
            )
        if not isinstance(data, dict):
            return JsonResponse(
                {"success": False, "error": "Invalid JSON body."}, status=400
            )

    scenario_key = str(data.get("scenario") or "").strip().lower()
    start_date_str = str(data.get("start_date") or "").strip()
    if not start_date_str and not scenario_key:
        return JsonResponse(
            {"success": False, "error": "Start date is required."}, status=400
        )
    start_date = None
    if start_date_str:
        try:
            start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return JsonResponse(
                {"success": False, "error": "Start date must be a valid YYYY-MM-DD date."},
                status=400,
            )
    try:
        duration_days = int(data.get("duration_days", "60"))
    except (TypeError, ValueError):
        return JsonResponse(
            {"success": False, "error": "duration_days must be a positive integer."},
            status=400,
        )
    if duration_days < 1 or duration_days > 3650:
        return JsonResponse(
            {"success": False, "error": "duration_days must be between 1 and 3650."},
            status=400,
        )
    try:
        initial_capital = float(data.get("initial_capital", "250000.00"))
    except (TypeError, ValueError):
        return JsonResponse(
            {"success": False, "error": "initial_capital must be a positive number."},
            status=400,
        )
    if not math.isfinite(initial_capital) or initial_capital <= 0:
        return JsonResponse(
            {"success": False, "error": "initial_capital must be a positive number."},
            status=400,
        )

    strategy = str(data.get("strategy") or "v8").strip().lower()
    if strategy not in ("v8", "v9"):
        return JsonResponse(
            {"success": False, "error": "strategy must be v8 or v9."}, status=400
        )
    if strategy == "v9" and not SystemSettings.get_settings().v9_enabled:
        return JsonResponse(
            {
                "success": False,
                "error": (
                    "V9 is a paper candidate behind a feature flag. Enable "
                    "v9_enabled in Settings before simulating it."
                ),
            },
            status=400,
        )

    if scenario_key:
        # A scenario is a window on the published 2017-2025 V8 curve: the caps
        # are the published ones, so the run slices that replay instead of
        # estimating a fresh book on the window (``run_window``).
        if strategy != "v8":
            return JsonResponse(
                {
                    "success": False,
                    "error": "Scenarios replay the published V8 curve; pick strategy v8.",
                },
                status=400,
            )
        preset = v8_simulator.scenario(scenario_key)
        if preset is None:
            return JsonResponse(
                {"success": False, "error": f"Unknown scenario '{scenario_key}'."},
                status=400,
            )
        if not v8_simulator.scenarios_available():
            return JsonResponse(
                {
                    "success": False,
                    "error": (
                        "Scenarios replay the published 2017-2025 V8 curve, which "
                        "needs the research CSV panel on this server."
                    ),
                },
                status=400,
            )
        scenario_start = preset["start"]
        scenario_end = preset["end"]
        start_date = scenario_start
        end_date = scenario_end
        try:
            res = v8_simulator.run_published_slice(
                scenario_start, scenario_end, initial_capital, scenario_key=scenario_key
            )
        except ValueError as exc:
            return JsonResponse({"success": False, "error": str(exc)}, status=400)
        except Exception as exc:  # pragma: no cover - defensive, logged below
            logger.error("V8 scenario simulation failed: %s", exc, exc_info=True)
            return JsonResponse(
                {
                    "success": False,
                    "error": "Simulation failed. The details were written to the server log.",
                },
                status=500,
            )
    else:
        if start_date is None:  # pragma: no cover - guarded above
            return JsonResponse(
                {"success": False, "error": "Start date is required."}, status=400
            )
        if not v8_simulator.panel_available():
            return JsonResponse(
                {
                    "success": False,
                    "error": (
                        "V8 needs the research panel "
                        "(data/stage_a, data/tsmom, data/refs/membership.csv) or the "
                        "stored price table; neither is available on this server."
                    ),
                },
                status=400,
            )

        try:
            bounds = v8_simulator.bounds()
        except ValueError as exc:
            return JsonResponse({"success": False, "error": str(exc)}, status=400)
        if start_date < bounds["min"] or start_date > bounds["max"]:
            return JsonResponse(
                {
                    "success": False,
                    "error": (
                        "Start date must be between "
                        f"{bounds['min']:%Y-%m-%d} and {bounds['max']:%Y-%m-%d} \u2014 "
                        "the V8 research panel needs "
                        f"{v8_simulator.WARMUP_SESSIONS} sessions of history behind "
                        "the start."
                    ),
                },
                status=400,
            )
        end_date = min(start_date + timedelta(days=duration_days), bounds["max"])

        try:
            if strategy == "v9":
                res = v8_simulator.run_window_v9(start_date, end_date, initial_capital)
            else:
                res = v8_simulator.run_window(start_date, end_date, initial_capital)
        except ValueError as exc:
            return JsonResponse({"success": False, "error": str(exc)}, status=400)
        except Exception as exc:  # pragma: no cover - defensive, logged below
            logger.error("V8 simulation failed: %s", exc, exc_info=True)
            return JsonResponse(
                {
                    "success": False,
                    "error": "Simulation failed. The details were written to the server log.",
                },
                status=500,
            )

    assert start_date is not None  # both branches above set it
    sim_run = SimulationRun.objects.create(
        owner=request.user if request.user.is_authenticated else None,
        name=res["name"],
        strategy=strategy,
        start_date=start_date,
        end_date=date.fromisoformat(res["end_date"]),
        duration_days=res["duration_days"],
        initial_capital=_Decimal(str(res["initial_capital"])),
        final_equity=_Decimal(str(res["final_equity"])),
        total_return_pct=_Decimal(str(res["total_return_pct"])),
        benchmark_return_pct=_Decimal(str(res["benchmark_return_pct"])),
        win_rate_pct=_Decimal(str(res["win_rate_pct"])),
        total_trades=res["total_trades"],
        winning_trades=res["winning_trades"],
        losing_trades=res["losing_trades"],
        max_drawdown_pct=_Decimal(str(res["max_drawdown_pct"])),
        equity_curve_json=json.dumps(res["equity_curve"]),
        trade_log_json=json.dumps(res["trade_log"]),
    )
    res["simulation_id"] = sim_run.id
    return JsonResponse({"success": True, "result": res})


def api_recent_trades(request):
    """
    API endpoint returning recently executed trades for real-time notifications.
    Supports continuous streaming with ?since_id=<id> or returns the last 10 trades.
    Guarantees no dropped trades during high-frequency rapid-fire execution.
    """
    try:
        from trading.services.notification_service import get_notification_publisher
        publisher = get_notification_publisher()

        since_id_raw = request.GET.get("since_id")
        portfolio_id_raw = request.GET.get("portfolio_id")
        limit_raw = request.GET.get("limit", "50")

        since_id = int(since_id_raw) if (since_id_raw and since_id_raw.isdigit()) else None
        portfolio_id = int(portfolio_id_raw) if (portfolio_id_raw and portfolio_id_raw.isdigit()) else None
        limit = int(limit_raw) if (limit_raw and limit_raw.isdigit()) else 50

        visible_ids = list(_visible_portfolios(request).values_list("id", flat=True))
        if portfolio_id is not None:
            if portfolio_id not in visible_ids:
                return JsonResponse({
                    "success": False,
                    "error": "Portfolio not found.",
                    "latest_id": 0,
                    "has_more": False,
                    "trades": [],
                    "count": 0,
                }, status=404)
            scoped_ids = [portfolio_id]
        else:
            scoped_ids = visible_ids

        data = publisher.get_recent_trades(
            since_id=since_id,
            limit=limit,
            portfolio_id=portfolio_id,
            portfolio_ids=scoped_ids,
        )
        return JsonResponse(data)
    except Exception as e:
        logger.error(f"Error in api_recent_trades: {e}", exc_info=True)
        return JsonResponse({
            "success": False,
            "error": "Could not load recent trades. The details were written to the server log.",
            "latest_id": 0,
            "has_more": False,
            "trades": [],
            "count": 0,
        }, status=500)


def api_notification_stream(request):
    """
    Real-time Server-Sent Events (SSE) notification stream.
    Delivers instant sub-millisecond trade and alert events to clients with:
    - Bounded per-subscriber queue with backpressure handling (drop oldest on slow client).
    - Periodic heartbeat ping (: ping\n\n) every 15s to keep connections alive through proxies.
    - Automatic catch-up for reconnecting clients via Last-Event-ID or ?since_id=.
    - Clean disconnection handling without leaking threads or sockets.
    """
    import json
    import time
    from django.http import StreamingHttpResponse
    from trading.services.notification_queue import get_notification_bus

    bus = get_notification_bus()
    portfolio_id_raw = request.GET.get("portfolio_id")
    p_id = int(portfolio_id_raw) if (portfolio_id_raw and portfolio_id_raw.isdigit()) else None
    visible_ids = list(_visible_portfolios(request).values_list("id", flat=True))
    if p_id is not None:
        if p_id not in visible_ids:
            return JsonResponse({"success": False, "error": "Portfolio not found."}, status=404)
        allowed_portfolio_ids = {p_id}
    else:
        allowed_portfolio_ids = set(visible_ids)

    # Determine catch-up ID from Last-Event-ID header or query param
    header_last_id = request.headers.get("Last-Event-ID") or request.META.get("HTTP_LAST_EVENT_ID")
    query_since_id = request.GET.get("since_id")
    since_id = 0
    if header_last_id and header_last_id.isdigit():
        since_id = int(header_last_id)
    elif query_since_id and query_since_id.isdigit():
        since_id = int(query_since_id)

    def event_stream():
        subscriber = bus.subscribe(
            maxsize=100,
            filter_portfolio_id=p_id,
            coalesce=True,
        )
        try:
            # 1. Initial connect event with telemetry
            stats = bus.get_stats()
            yield f"event: connect\ndata: {json.dumps({'status': 'connected', 'stats': stats})}\n\n"

            # 2. Replay missed events from in-memory history if reconnecting
            if since_id > 0:
                missed = bus.get_history(since_id=since_id, filter_portfolio_id=p_id, limit=50)
                for ev in missed:
                    ev_pid = (ev.data or {}).get("portfolio_id")
                    if ev_pid is None or ev_pid in allowed_portfolio_ids:
                        yield ev.to_sse()

            # 3. Non-blocking event check: deliver any queued events immediately and exit to protect WSGI threads
            bus.sync_unbroadcasted_trades(limit=10)
            stream_start = time.time()
            while time.time() - stream_start < 1.0:
                event = subscriber.get(timeout=0.2)
                if event is not None:
                    ev_pid = (event.data or {}).get("portfolio_id")
                    if ev_pid is None or ev_pid in allowed_portfolio_ids:
                        yield event.to_sse()
                else:
                    break
            yield ": ping\n\n"

        except (GeneratorExit, BrokenPipeError, ConnectionResetError):
            logger.debug("[NotificationStream] Client disconnected cleanly.")
        except Exception as e:
            logger.debug(f"[NotificationStream] Stream terminated: {e}")
        finally:
            bus.unsubscribe(subscriber)

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache, no-transform"
    response["Content-Encoding"] = "identity"
    response["X-Accel-Buffering"] = "no"
    response["Connection"] = "keep-alive"
    return response


def api_notification_stats(request):
    """
    Returns real-time diagnostics and telemetry on the notification broadcast queue.
    Useful for health checks, backpressure monitoring, and queue profiling.
    """
    denied = _staff_only(request)
    if denied:
        return denied
    from trading.services.notification_queue import get_notification_bus

    bus = get_notification_bus()
    stats = bus.get_stats()
    return JsonResponse({
        "success": True,
        "stats": stats,
    })


@login_not_required
def ping(request):
    """
    Liveness probe: proves the process is serving HTTP, nothing more.

    Deliberately touches no database, cache, or model. Render's health check and
    the in-process keep-alive pinger both hit this, so a database outage must not
    make the container look dead -- that turns a recoverable DB problem into a
    restart loop. Use /api/health/ for readiness (it does check the database).
    """
    return JsonResponse({"status": "ok"})


@login_not_required
def health_check(request):
    """
    Production healthcheck probe endpoint for Render, load balancers, and monitoring probes.
    URL mappings: /healthz, /health/, /api/health/
    Validates:
    1. Database connectivity & query round-trip latency
    2. Autotrader process lifecycle and watchdog heartbeat freshness
    3. Active portfolio status and buying power
    4. Automation engine settings
    Returns HTTP 200 (or HTTP 503 if database fails or ?strict=true and daemon is dead).

    Anonymous probes get the liveness-only payload (status, timestamp, database
    connected/schema_ok); an authenticated operator gets the full diagnostics.
    """
    from trading.services.watchdog import check_system_health, public_health_payload
    strict = request.GET.get("strict", "").lower() in ("true", "1", "yes")
    health = check_system_health(strict=strict)
    http_status = health.pop("http_status", 200)
    if not request.user.is_authenticated:
        health = public_health_payload(health)
    return JsonResponse(health, status=http_status)


@login_not_required
@csrf_exempt
def autotrader_tick(request):
    """
    Free-tier scheduled autotrader tick (100% free alternative to an always-on daemon).
    Protected by AUTOTRADER_TICK_SECRET via X-Autotrader-Tick-Secret header or ?token=.
    Runs ONE rapid-fire cycle and returns the result. Safe to call from GitHub Actions cron.
    """
    import hmac
    import os

    if request.method not in ("POST", "GET"):
        return JsonResponse({"error": "method_not_allowed"}, status=405)

    secret = (os.environ.get("AUTOTRADER_TICK_SECRET") or "").strip()
    if not secret:
        return JsonResponse({"error": "AUTOTRADER_TICK_SECRET_not_configured"}, status=503)

    provided = (request.headers.get("X-Autotrader-Tick-Secret") or request.GET.get("token") or "").strip()
    if not provided or not hmac.compare_digest(provided, secret):
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        from trading.services.autotrader import AutoTraderService

        service = AutoTraderService()
        result = service.run_rapid_fire_cycle()
        return JsonResponse({"ok": True, "result": result}, status=200)
    except Exception as exc:
        logger.exception("[autotrader_tick] tick failed: %s", exc)
        return JsonResponse({"ok": False, "error": type(exc).__name__}, status=500)


def api_watchdog_status(request):
    """
    Operator telemetry endpoint returning granular watchdog state:
    heartbeat age, PID, loop iteration count, recent errors, and process stage.

    Requires an authenticated operator (LoginRequiredMiddleware); the public
    liveness probe is /healthz/.
    """
    import math

    from trading.services.watchdog import (
        get_watchdog_status,
        public_watchdog_status,
    )

    try:
        stale_threshold = float(request.GET.get("threshold", 60.0))
    except (TypeError, ValueError):
        stale_threshold = 60.0
    if not math.isfinite(stale_threshold) or stale_threshold <= 0:
        stale_threshold = 60.0
    stale_threshold = min(stale_threshold, 86400.0)
    status = get_watchdog_status(stale_threshold_seconds=stale_threshold)
    return JsonResponse({
        "success": True,
        "watchdog": public_watchdog_status(status),
    })


def api_bot_activity(request):
    """API endpoint providing the latest bot audit logs for the dashboard live console."""
    denied = _staff_only(request)
    if denied:
        return denied
    limit = _coerce_int(request.GET.get('limit'), 20, minimum=1, maximum=50)
    action_filter = request.GET.get('action')
    qs = AutomationLog.objects.all()
    if action_filter:
        qs = qs.filter(action=action_filter)
    logs = list(qs.order_by('-timestamp')[:limit])
    data = [
        {
            "id": l.id,
            "timestamp": l.timestamp.strftime("%H:%M:%S"),
            "action": l.action,
            "status": l.status,
            "details": l.redacted_details,
            "signals_count": l.signals_count,
            "trades_count": l.trades_count,
            "total_value": float(l.total_value),
        }
        for l in logs
    ]
    return JsonResponse({"success": True, "logs": data})


def api_market_regime(request):
    """API endpoint for current quantitative macro regime data."""
    from trading.services.market_regime import get_market_regime_service
    force = request.GET.get('refresh') == '1'
    data = get_market_regime_service().get_current_regime(force_refresh=force)
    out = {}
    for k, v in data.items():
        if isinstance(v, Decimal):
            out[k] = float(v)
        else:
            out[k] = v
    return JsonResponse({"success": True, "regime": out})


