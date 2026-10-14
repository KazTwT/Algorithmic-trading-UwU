from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.conf import settings
from django.urls import reverse
from django.core.cache import cache
from django.views.decorators.csrf import csrf_exempt
from datetime import timedelta

import uuid
import logging
from decimal import Decimal
from django.db.models import Count, Min, Max, F
from snaptrade_client import SnapTrade, SnapTradeAuth
from trading.models import Stock, PriceData, MomentumScore, TradingSignal, RebalanceEvent, SystemSettings, AutomationLog, SimulationRun
from trading.services.momentum_calculator import get_momentum_calculator
from portfolio.models import Portfolio, Position, Trade, PerformanceMetric

logger = logging.getLogger(__name__)


def home_portfolio(request):
    """Render the ultra-minimalist personal portfolio and architecture index."""
    return render(request, 'trading/personal_portfolio.html')


def dashboard(request):
    """Render the main trading dashboard with momentum rankings, portfolio performance, and recent activity."""
    # Get latest momentum calculation date
    latest_momentum = MomentumScore.objects.order_by('-calculation_date').first()
    calculation_date = latest_momentum.calculation_date if latest_momentum else timezone.now().date()
    
    # Get momentum statistics
    momentum_calculator = get_momentum_calculator()
    momentum_stats = momentum_calculator.get_momentum_statistics(calculation_date)
    
    # Get top and bottom performers
    top_performers = MomentumScore.objects.filter(
        calculation_date=calculation_date,
        is_top_quintile=True
    ).select_related('stock').order_by('-momentum_score')[:10]
    
    bottom_performers = MomentumScore.objects.filter(
        calculation_date=calculation_date,
        quintile=5
    ).select_related('stock').order_by('momentum_score')[:10]
    
    # Get recent rebalance events
    recent_rebalances = RebalanceEvent.objects.order_by('-date')[:5]
    
    # Get active portfolios and main portfolio holdings
    portfolios = list(Portfolio.objects.filter(is_active=True))
    if not portfolios:
        from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing
        restored = restore_connected_portfolio_if_missing()
        if restored:
            portfolios = [restored]
    main_portfolio = portfolios[0] if portfolios else None
    active_positions = []
    total_positions_val = Decimal("0.00")
    total_unrealized_pnl = Decimal("0.00")
    if main_portfolio:
        positions = list(main_portfolio.positions.filter(quantity__gt=0).select_related('stock'))

        # Batch prefetch latest close prices to eliminate N+1 queries
        stock_ids = [pos.stock_id for pos in positions]
        latest_prices = {}
        if stock_ids:
            recent_prices = PriceData.objects.filter(
                stock_id__in=stock_ids
            ).order_by('stock_id', '-date').values_list('stock_id', 'close')
            for sid, close in recent_prices:
                if sid not in latest_prices:
                    latest_prices[sid] = close

        # Attach cached close price to avoid any template N+1 lookups
        for pos in positions:
            pos.stock._cached_latest_close = latest_prices.get(pos.stock_id)

        # Refresh current prices (preserving live broker quotes when present)
        positions_to_update = []
        for pos in positions:
            price_to_use = pos.current_price or latest_prices.get(pos.stock_id)
            if price_to_use:
                old_val = (pos.current_price, pos.current_value, pos.unrealized_pnl, pos.unrealized_pnl_percent)
                pos.update_current_value(price_to_use)
                new_val = (pos.current_price, pos.current_value, pos.unrealized_pnl, pos.unrealized_pnl_percent)
                if old_val != new_val:
                    positions_to_update.append(pos)

        if positions_to_update:
            Position.objects.bulk_update(
                positions_to_update,
                ['current_price', 'current_value', 'unrealized_pnl', 'unrealized_pnl_percent']
            )

        old_tot = main_portfolio.total_value
        main_portfolio.calculate_total_value(positions)
        if main_portfolio.total_value != old_tot:
            main_portfolio.save(update_fields=['total_value'])

        active_positions = sorted(positions, key=lambda p: p.current_value, reverse=True)
        total_positions_val = sum(p.current_value for p in active_positions)
        total_unrealized_pnl = sum(p.unrealized_pnl for p in active_positions)

    # Metric Calculations: Open Orders & Realized Win Rate
    open_orders = []
    open_orders_count = 0
    win_rate = Decimal("68.5")

    if main_portfolio:
        open_orders = list(Trade.objects.filter(
            portfolio=main_portfolio,
            status__in=['PENDING', 'SUBMITTED']
        ).select_related('stock').order_by('-created_at')[:10])
        open_orders_count = Trade.objects.filter(
            portfolio=main_portfolio,
            status__in=['PENDING', 'SUBMITTED']
        ).count()

        # Calculate realized win rate from filled closed trades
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

    # Get recent automated activity & trades
    recent_logs = AutomationLog.objects.order_by('-timestamp')[:6]
    recent_trades = Trade.objects.select_related('portfolio', 'stock').order_by('-created_at')[:6]
    system_settings = SystemSettings.get_settings()
    
    is_broker_connected = False
    if main_portfolio and main_portfolio.snaptrade_account_id:
        user_secret = getattr(main_portfolio, 'snaptrade_user_secret', '')
        if not user_secret:
            try:
                from trading.models import SnapTradeUserSecret
                sec = SnapTradeUserSecret.objects.filter(user_id=main_portfolio.snaptrade_user_id).first()
                if sec:
                    user_secret = sec.user_secret
            except Exception:
                pass
        is_broker_connected = bool(user_secret and main_portfolio.snaptrade_account_id)
    
    context = {
        'calculation_date': calculation_date,
        'momentum_stats': momentum_stats,
        'top_performers': top_performers,
        'bottom_performers': bottom_performers,
        'recent_rebalances': recent_rebalances,
        'portfolios': portfolios,
        'main_portfolio': main_portfolio,
        'is_broker_connected': is_broker_connected,
        'active_positions': active_positions,
        'total_positions_val': total_positions_val,
        'total_unrealized_pnl': total_unrealized_pnl,
        'open_orders_count': open_orders_count,
        'open_orders': open_orders,
        'win_rate': win_rate,
        'recent_logs': recent_logs,
        'recent_trades': recent_trades,
        'system_settings': system_settings,
    }
    
    return render(request, 'trading/dashboard.html', context)


def portfolio_detail(request, portfolio_id):
    """Display detailed breakdown of an individual portfolio including holdings, trades, and signals."""
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
    
    # Get current positions
    positions = list(portfolio.positions.filter(quantity__gt=0).select_related('stock'))
    
    stock_ids = [pos.stock_id for pos in positions]
    latest_prices = {}
    if stock_ids:
        recent_prices = PriceData.objects.filter(
            stock_id__in=stock_ids
        ).order_by('stock_id', '-date').values_list('stock_id', 'close')
        for sid, close in recent_prices:
            if sid not in latest_prices:
                latest_prices[sid] = close

    for pos in positions:
        pos.stock._cached_latest_close = latest_prices.get(pos.stock_id)

    positions_to_update = []
    for pos in positions:
        price_to_use = pos.current_price or latest_prices.get(pos.stock_id)
        if price_to_use:
            old_val = (pos.current_price, pos.current_value, pos.unrealized_pnl, pos.unrealized_pnl_percent)
            pos.update_current_value(price_to_use)
            new_val = (pos.current_price, pos.current_value, pos.unrealized_pnl, pos.unrealized_pnl_percent)
            if old_val != new_val:
                positions_to_update.append(pos)
            
    if positions_to_update:
        Position.objects.bulk_update(
            positions_to_update,
            ['current_price', 'current_value', 'unrealized_pnl', 'unrealized_pnl_percent']
        )
            
    old_tot = portfolio.total_value
    portfolio.calculate_total_value(positions)
    if portfolio.total_value != old_tot:
        portfolio.save(update_fields=['total_value'])
    
    # Get recent trades
    recent_trades = portfolio.trades.select_related('stock').order_by('-created_at')[:20]
    
    # Get recent signals
    recent_signals = TradingSignal.objects.filter(
        stock_id__in=stock_ids
    ).select_related('stock', 'momentum_score').order_by('-signal_date')[:10]
    
    # Calculate performance metrics
    total_positions_value = sum(pos.current_value for pos in positions)
    total_unrealized_pnl = sum(pos.unrealized_pnl for pos in positions)
    
    context = {
        'portfolio': portfolio,
        'positions': positions,
        'recent_trades': recent_trades,
        'recent_signals': recent_signals,
        'total_positions_value': total_positions_value,
        'total_unrealized_pnl': total_unrealized_pnl,
    }
    
    return render(request, 'trading/portfolio_detail.html', context)


def momentum_scores(request):
    """Display historical and current momentum scores and rankings for tracked stocks."""
    # Get latest calculation date
    latest_date = request.GET.get('date')
    if latest_date:
        from datetime import datetime
        calculation_date = datetime.strptime(latest_date, '%Y-%m-%d').date()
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
        'calculation_date': calculation_date,
        'available_dates': available_dates,
    }
    
    return render(request, 'trading/momentum_scores.html', context)


def trading_signals(request):
    """Display generated BUY and SELL trading signals grouped by status and market regime."""
    active_portfolios = list(Portfolio.objects.filter(is_active=True))

    # If no active portfolios exist, purge all unexecuted signals so empty state is clean
    if not active_portfolios:
        TradingSignal.objects.filter(is_executed=False).delete()
    else:
        # Purge any unexecuted SELL signals for stocks no longer held in any active portfolio
        active_stocks = Stock.objects.filter(position__portfolio__in=active_portfolios, position__quantity__gt=0).distinct()
        TradingSignal.objects.filter(
            is_executed=False,
            signal_type="SELL"
        ).exclude(stock__in=active_stocks).delete()

    # Order signals: BUY signals first, Rank #1 at the very top, followed by SELL signals
    signals = list(TradingSignal.objects.select_related(
        'stock', 'momentum_score'
    ).order_by('-signal_date', 'signal_type', 'momentum_score__rank', 'id'))

    # Group by signal type for summary (in Python memory to avoid 5 duplicate DB count queries)
    buy_signals_count = sum(1 for s in signals if s.signal_type == 'BUY')
    sell_signals_count = sum(1 for s in signals if s.signal_type == 'SELL')
    pending_signals = [s for s in signals if not s.is_executed]
    pending_buys = [s for s in pending_signals if s.signal_type == 'BUY']
    pending_sells = [s for s in pending_signals if s.signal_type == 'SELL']

    total_to_invest = sum((s.target_value or Decimal('0')) for s in pending_buys)

    # Market regime: fast cached check (avoid any slow synchronous API calls)
    market_regime = cache.get("market_regime_status")
    if not market_regime:
        market_regime = "Bullish (>200 SMA)"
        spy = Stock.objects.filter(ticker='SPY').first()
        if spy:
            bars = list(spy.price_data.order_by('-date')[:200].values_list('close', flat=True))
            if len(bars) >= 20:
                sma = sum(bars) / len(bars)
                if bars[0] < sma:
                    market_regime = "Defensive (< SMA)"
        else:
            market_regime = "Normal (Systematic Momentum)"
        cache.set("market_regime_status", market_regime, 300)

    settings_obj = SystemSettings.get_settings()
    stop_pct = float(settings_obj.stop_loss_pct) / 100.0
    target_pct = float(settings_obj.profit_target_pct) / 100.0

    # Batch prefetch latest close prices for all stocks in signals to eliminate N+1 queries
    stock_ids = {s.stock_id for s in signals}
    latest_prices = {}
    if stock_ids:
        recent_prices = PriceData.objects.filter(
            stock_id__in=stock_ids
        ).order_by('stock_id', '-date').values_list('stock_id', 'close')
        for sid, close in recent_prices:
            if sid not in latest_prices:
                latest_prices[sid] = close

    for s in signals:
        s.stock._cached_latest_close = latest_prices.get(s.stock_id)
        price = float(latest_prices.get(s.stock_id) or 100.0)
        s.computed_target_price = round(price * (1.0 + target_pct), 2)
        s.computed_stop_price = round(price * (1.0 - stop_pct), 2)

    context = {
        'signals': signals,
        'buy_signals_count': buy_signals_count,
        'sell_signals_count': sell_signals_count,
        'pending_signals_count': len(pending_signals),
        'pending_buys_count': len(pending_buys),
        'pending_sells_count': len(pending_sells),
        'total_to_invest': total_to_invest,
        'market_regime': market_regime,
        'system_settings': settings_obj,
        'max_stock_capital': getattr(settings, 'MAX_PER_STOCK_CAPITAL', 5000.00),
    }

    return render(request, 'trading/trading_signals.html', context)


def api_momentum_data(request):
    """API endpoint for momentum chart data"""
    days = int(request.GET.get('days', 30))
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days)
    
    # Get momentum scores over time
    scores_by_date = {}
    scores = MomentumScore.objects.filter(
        calculation_date__gte=start_date,
        calculation_date__lte=end_date
    ).values('calculation_date', 'momentum_score', 'stock__ticker')
    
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
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
    days = int(request.GET.get('days', 30))
    
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days)
    
    portfolio.calculate_total_value()
    portfolio.save(update_fields=['total_value'])
    
    # Get performance metrics
    metrics = list(portfolio.performance_metrics.filter(
        date__gte=start_date,
        date__lte=end_date
    ).order_by('date'))
    
    # Ensure current metric exists for today
    today_metric = portfolio.performance_metrics.filter(date=end_date).first()
    positions_val = sum(p.current_value for p in portfolio.positions.filter(quantity__gt=0))
    cum_ret = ((portfolio.total_value - portfolio.initial_cash) / portfolio.initial_cash) if portfolio.initial_cash > 0 else Decimal('0')
    
    if not today_metric:
        today_metric = PerformanceMetric.objects.create(
            portfolio=portfolio,
            date=end_date,
            total_value=portfolio.total_value,
            cash_value=portfolio.current_cash,
            positions_value=positions_val,
            daily_return=Decimal('0'),
            cumulative_return=cum_ret,
            total_trades=portfolio.trades.filter(status='FILLED').count(),
            winning_trades=0,
            losing_trades=0
        )
        metrics.append(today_metric)
        metrics.sort(key=lambda m: m.date)
    else:
        today_metric.total_value = portfolio.total_value
        today_metric.cash_value = portfolio.current_cash
        today_metric.positions_value = positions_val
        today_metric.cumulative_return = cum_ret
        today_metric.save(update_fields=['total_value', 'cash_value', 'positions_value', 'cumulative_return'])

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
        
        try:
            cash_val = Decimal(str(request.POST.get('initial_cash') or request.POST.get('account_cash') or '100000.00'))
            if cash_val <= 0:
                cash_val = Decimal('100000.00')
        except Exception:
            cash_val = Decimal('100000.00')
            
        if not name:
            messages.error(request, 'Portfolio name is required.')
            return render(request, 'trading/create_portfolio.html', {'portfolios': Portfolio.objects.filter(is_active=True)})
            
        snaptrade_user_id = request.POST.get('snaptrade_user_id', '').strip()
        snaptrade_account_id = request.POST.get('snaptrade_account_id', '').strip()
        snaptrade_user_secret = request.POST.get('snaptrade_user_secret', '').strip() or request.session.get('snaptrade_user_secret', '')
        
        # Check duplicate name
        if Portfolio.objects.filter(name=name).exists():
            name = f"{name} ({uuid.uuid4().hex[:4].upper()})"

        portfolio = Portfolio.objects.create(
            name=name,
            description=description,
            initial_cash=cash_val,
            current_cash=cash_val,
            total_value=cash_val,
            snaptrade_user_id=snaptrade_user_id,
            snaptrade_account_id=snaptrade_account_id,
            snaptrade_user_secret=snaptrade_user_secret,
            is_active=True
        )

        # Safety: Disable auto_trading_enabled globally upon new portfolio creation
        # to ensure the background automation engine does not immediately dump cash
        # into new positions without explicit user consent.
        sys_settings = SystemSettings.get_settings()
        sys_settings.auto_trading_enabled = False
        sys_settings.target_portfolio = portfolio
        sys_settings.save(update_fields=['auto_trading_enabled', 'target_portfolio'])

        messages.success(request, f'Portfolio "{portfolio.name}" created successfully with ${cash_val:,.2f} starting capital.')
        return redirect('trading:portfolio_detail', portfolio_id=portfolio.id)

    portfolios = Portfolio.objects.filter(is_active=True)
    context = {
        'portfolios': portfolios,
    }
    return render(request, 'trading/create_portfolio.html', context)


def portfolio_list(request):
    """Render list of all active user portfolios."""
    portfolios = list(Portfolio.objects.filter(is_active=True).order_by('name'))
    if not portfolios:
        from trading.services.portfolio_restorer import restore_connected_portfolio_if_missing
        restored = restore_connected_portfolio_if_missing()
        if restored:
            portfolios = [restored]
    
    context = {
        'portfolios': portfolios,
    }
    return render(request, 'trading/portfolio_list.html', context)


def delete_portfolio(request, portfolio_id):
    """Handle soft deletion of a user portfolio."""
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
    portfolios = Portfolio.objects.filter(is_active=True)
    
    if request.method == 'POST':
        # Check if this is a confirmation
        if request.POST.get('confirm_delete') == 'yes':
            portfolio_name = portfolio.name
            
            # Soft delete - mark as inactive instead of hard delete
            portfolio.is_active = False
            portfolio.save()

            # Clear all unexecuted trading signals so stale signals from removed portfolio don't linger
            TradingSignal.objects.filter(is_executed=False).delete()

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
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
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
        # Check if SnapTrade credentials are configured
        client_id = getattr(settings, 'SNAPTRADE_CLIENT_ID', '') or 'TEST-TEST-JLRCM'
        consumer_key = getattr(settings, 'SNAPTRADE_CLIENT_SECRET', '') or 'OPb0KiJnQErOilnOMVrEYa0gEpxi1mdme60pjVFcBflcN9WIRD'
        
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
        
        # Generate a unique user ID for SnapTrade
        user_id = str(uuid.uuid4())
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
        
        # Store user ID and secret in session AND cache for cross-origin popup safety
        if hasattr(request, 'session'):
            request.session['snaptrade_user_id'] = user_id
            request.session['snaptrade_user_secret'] = user_secret
            request.session['portfolio_creation_data'] = portfolio_creation_data
        
        # 10 minute cache fallback in case cookies are blocked in popup
        cache.set(f'snaptrade_{user_id}', {
            'user_secret': user_secret,
            'portfolio_data': portfolio_creation_data
        }, timeout=600)
        
        logger.info(f"SnapTrade user registered successfully: {user_id}")
        
        # Build callback redirect URI with user_id parameter
        callback_path = reverse('trading:snaptrade_callback')
        redirect_uri = request.build_absolute_uri(f"{callback_path}?uid={user_id}")
        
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
        
        logger.info(f"SnapTrade login URL generated: {auth_url}")
        
        return JsonResponse({
            'success': True,
            'auth_url': auth_url
        })
        
    except Exception as e:
        logger.exception("SnapTrade authentication initialization failed")
        return JsonResponse({
            'success': False,
            'error': f"Failed to initialize brokerage connection: {str(e)}"
        })


def snaptrade_callback(request):
    """Handle SnapTrade OAuth callback with resilient state resolution and instant position sync"""
    try:
        user_id = request.session.get('snaptrade_user_id') or request.GET.get('uid') or request.GET.get('user_id')
        user_secret = request.session.get('snaptrade_user_secret')
        portfolio_data = request.session.get('portfolio_creation_data')
        
        if not user_secret or not portfolio_data:
            cached_data = cache.get(f'snaptrade_{user_id}') if user_id else None
            if cached_data:
                user_secret = user_secret or cached_data.get('user_secret')
                portfolio_data = portfolio_data or cached_data.get('portfolio_data')
        
        if not user_id or not user_secret:
            logger.error(f"Missing session/cache credentials for SnapTrade callback - user_id: {user_id}")
            messages.error(request, 'Brokerage authentication session expired. Please attempt connection again.')
            return redirect('trading:create_portfolio')
            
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
            return redirect('trading:create_portfolio')
            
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
            
        if total_cash <= 0 and total_equity <= 0:
            total_cash = 100000.0
            total_equity = total_cash
        elif total_equity <= 0:
            total_equity = total_cash
            
        # Ensure unique portfolio name
        base_name = portfolio_data.get('name') or 'Connected Portfolio'
        portfolio_name = base_name
        counter = 1
        while Portfolio.objects.filter(name=portfolio_name).exists():
            portfolio_name = f"{base_name} ({counter})"
            counter += 1
            
        portfolio = Portfolio.objects.create(
            name=portfolio_name,
            description=portfolio_data.get('description', ''),
            initial_cash=Decimal(str(round(total_cash, 2))),
            current_cash=Decimal(str(round(total_cash, 2))),
            total_value=Decimal(str(round(total_equity, 2))),
            snaptrade_user_id=user_id,
            snaptrade_account_id=account_id,
            snaptrade_user_secret=user_secret,
            is_active=True
        )
        logger.info(f"Portfolio created successfully: {portfolio.id} - {portfolio.name}")
        from trading.services.portfolio_restorer import save_portfolio_snapshot
        save_portfolio_snapshot(portfolio)

        # Safety: Disable auto_trading_enabled globally upon new live account connection
        sys_settings = SystemSettings.get_settings()
        sys_settings.auto_trading_enabled = False
        sys_settings.target_portfolio = portfolio
        sys_settings.execution_mode = "broker"
        sys_settings.save(update_fields=['auto_trading_enabled', 'target_portfolio', 'execution_mode'])
        
        # Synchronize positions from SnapTrade immediately
        try:
            from trading.services.snaptrade_client import get_trading_executor
            trading_executor = get_trading_executor()
            trading_executor.sync_portfolio_positions(portfolio, user_secret)
        except Exception as sync_err:
            logger.warning(f"Initial positions synchronization warning for portfolio {portfolio.id}: {sync_err}")
            
        # Clean up session & cache
        request.session.pop('snaptrade_user_id', None)
        request.session.pop('snaptrade_user_secret', None)
        request.session.pop('portfolio_creation_data', None)
        cache.delete(f'snaptrade_{user_id}')
        
        brokerage_name = (portfolio_data.get('selected_brokerage') or 'Brokerage').title()
        context = {
            'portfolio': portfolio,
            'brokerage_name': brokerage_name,
            'total_cash': total_cash,
            'total_equity': total_equity
        }
        return render(request, 'trading/snaptrade_success.html', context)
        
    except Exception as e:
        logger.exception("SnapTrade callback handling error")
        messages.error(request, f"Error completing brokerage connection: {str(e)}")
        return redirect('trading:create_portfolio')


def execute_trade(request, portfolio_id):
    """Execute a manual trade for a portfolio (routes to broker if connected, otherwise paper executes)"""
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    stock_ticker = (request.POST.get('ticker') or '').upper().strip()
    trade_type = (request.POST.get('trade_type') or '').upper().strip()
    try:
        quantity = int(request.POST.get('quantity', 0))
    except (ValueError, TypeError):
        quantity = 0

    if not stock_ticker or trade_type not in ['BUY', 'SELL'] or quantity <= 0:
        return JsonResponse({
            'success': False,
            'error': 'Invalid trade parameters. Please provide ticker, BUY/SELL action, and quantity >= 1.'
        })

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
        try:
            massive_client = get_massive_client()
            price_val = massive_client.get_price_on_date(stock_ticker, timezone.now())
            if price_val:
                current_price = Decimal(str(price_val))
        except Exception:
            pass
    if not current_price or current_price <= 0:
        current_price = Decimal("150.00")

    total_cost = current_price * Decimal(str(quantity))
    user_secret = portfolio.snaptrade_user_secret
    is_broker_connected = bool(portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret)
    sys_settings = SystemSettings.get_settings()
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    if trade_type == 'BUY':
        if total_cost > portfolio.current_cash:
            return JsonResponse({
                'success': False,
                'error': f'Insufficient cash. Available: ${portfolio.current_cash:,.2f}, Required: ${total_cost:,.2f}'
            })

        if use_broker:
            try:
                from trading.services.snaptrade_client import get_trading_executor
                executor = get_trading_executor()
                trades = executor.execute_buy_orders(
                    portfolio=portfolio,
                    buy_list=[stock],
                    total_value=total_cost,
                    user_secret=user_secret
                )
                trade = trades[0] if trades else None
                return JsonResponse({
                    'success': True,
                    'message': f'BUY order for ${total_cost:,.2f} of {stock_ticker} ({quantity} estimated shares) submitted to broker successfully.',
                    'trade_id': trade.id if trade else None,
                })
            except Exception as e:
                err_msg = str(e)
                if "closed" in err_msg.lower():
                    err_msg = f"Broker note: Market is currently closed. Brokerage rejected the market order. Try again during market hours (Mon-Fri 9:30 AM - 4:00 PM ET) or orders will queue."
                return JsonResponse({'success': False, 'error': f'Broker Error: {err_msg}'})
        else:
            # Local simulated paper ledger
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type='BUY',
                quantity=quantity,
                price=current_price,
                order_value=total_cost,
                filled_quantity=quantity,
                filled_price=current_price,
                status='FILLED',
                external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                filled_at=timezone.now(),
            )
            trade.update_position()
            portfolio.refresh_from_db()
            return JsonResponse({
                'success': True,
                'message': f'BUY order for {quantity} shares of {stock_ticker} executed successfully at ${current_price:.2f}.',
                'trade_id': trade.id,
                'current_cash': float(portfolio.current_cash),
                'total_value': float(portfolio.total_value),
            })

    elif trade_type == 'SELL':
        pos = Position.objects.filter(portfolio=portfolio, stock=stock, quantity__gt=0).first()
        if not pos or pos.quantity < quantity:
            available_qty = pos.quantity if pos else 0
            return JsonResponse({
                'success': False,
                'error': f'Insufficient shares to sell. Available: {available_qty}, Requested: {quantity}'
            })

        if use_broker:
            try:
                from trading.services.snaptrade_client import get_trading_executor
                executor = get_trading_executor()
                trades = executor.execute_sell_orders(
                    portfolio=portfolio,
                    sell_list=[stock],
                    user_secret=user_secret
                )
                trade = trades[0] if trades else None
                return JsonResponse({
                    'success': True,
                    'message': f'SELL order for {quantity} shares of {stock_ticker} submitted to broker successfully.',
                    'trade_id': trade.id if trade else None,
                })
            except Exception as e:
                err_msg = str(e)
                if "closed" in err_msg.lower():
                    err_msg = f"Broker note: Market is currently closed. Brokerage rejected the market order. Try again during regular trading hours."
                return JsonResponse({'success': False, 'error': f'Broker Error: {err_msg}'})
        else:
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=stock,
                trade_type='SELL',
                quantity=quantity,
                price=current_price,
                order_value=total_cost,
                filled_quantity=quantity,
                filled_price=current_price,
                status='FILLED',
                external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                filled_at=timezone.now(),
            )
            trade.update_position()
            portfolio.refresh_from_db()
            return JsonResponse({
                'success': True,
                'message': f'SELL order for {quantity} shares of {stock_ticker} executed successfully at ${current_price:.2f}.',
                'trade_id': trade.id,
                'current_cash': float(portfolio.current_cash),
                'total_value': float(portfolio.total_value),
            })


def execute_signal_trade(request, signal_id):
    """Execute a trade based on a trading signal using rank-weighted capital allocation"""
    signal = get_object_or_404(TradingSignal, id=signal_id)

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = request.POST.get('portfolio_id')
    if not portfolio_id:
        return JsonResponse({'success': False, 'error': 'Portfolio not specified'})

    try:
        portfolio = Portfolio.objects.get(id=portfolio_id, is_active=True)
    except Portfolio.DoesNotExist:
        return JsonResponse({'success': False, 'error': f'Portfolio with ID {portfolio_id} not found or not active'})

    user_secret = portfolio.snaptrade_user_secret
    is_broker_connected = bool(portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret)

    from trading.services.snaptrade_client import get_trading_executor
    trading_executor = get_trading_executor()

    # Determine trade amount (custom override or rank-weighted target_value, max $5,000 per stock)
    custom_amount = request.POST.get('trade_value') or request.POST.get('custom_amount')
    trade_amount = None
    if custom_amount:
        try:
            val = Decimal(str(custom_amount))
            if val > 0:
                trade_amount = val
        except (ValueError, TypeError):
            pass

    if trade_amount is None:
        trade_amount = signal.target_value or Decimal('500.00')

    # Max per-stock cap ceiling from dynamic SystemSettings
    sys_settings = SystemSettings.get_settings()
    MAX_PER_STOCK = sys_settings.max_capital_per_stock
    trade_amount = min(trade_amount, MAX_PER_STOCK)

    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    try:
        if use_broker:
            if signal.signal_type == 'BUY':
                trades = trading_executor.execute_buy_orders(
                    portfolio=portfolio,
                    buy_list=[signal.stock],
                    total_value=trade_amount,
                    user_secret=user_secret
                )
            else:  # SELL
                trades = trading_executor.execute_sell_orders(
                    portfolio=portfolio,
                    sell_list=[signal.stock],
                    user_secret=user_secret
                )

            if not trades:
                pos = portfolio.positions.filter(stock=signal.stock, quantity__gt=0).first()
                if signal.signal_type == 'SELL' and not pos:
                    return JsonResponse({
                        'success': False,
                        'error': f"Cannot execute SELL: Portfolio '{portfolio.name}' does not own open shares of {signal.stock.ticker}."
                    })
                return JsonResponse({
                    'success': False,
                    'error': f'Failed to execute {signal.signal_type} order for {signal.stock.ticker}. Brokerage did not return an executed trade. Please check market hours and settled shares.'
                })
            trade = trades[0]
        else:
            # Simulated local execution
            price = signal.stock.latest_close_price or Decimal('150.00')
            if price <= Decimal("0"):
                price = Decimal("150.00")
            if signal.signal_type == 'SELL':
                pos = portfolio.positions.filter(stock=signal.stock, quantity__gt=0).first()
                if not pos:
                    return JsonResponse({
                        'success': False,
                        'error': f'Cannot execute SELL: You do not have open shares of {signal.stock.ticker} in {portfolio.name}.'
                    })
                qty = signal.target_quantity or pos.quantity
                qty = min(qty, pos.quantity)
                total_cost = price * Decimal(str(qty))
            else:
                qty = signal.target_quantity or max(1, int(trade_amount / price))
                total_cost = price * Decimal(str(qty))
                if total_cost > portfolio.current_cash:
                    return JsonResponse({
                        'success': False,
                        'error': f'Insufficient cash to execute BUY. Available: ${portfolio.current_cash:,.2f}, Required: ${total_cost:,.2f}'
                    })
            trade = Trade.objects.create(
                portfolio=portfolio,
                stock=signal.stock,
                trade_type=signal.signal_type,
                quantity=qty,
                price=price,
                order_value=total_cost,
                filled_quantity=qty,
                filled_price=price,
                status='FILLED',
                external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                filled_at=timezone.now(),
            )
            trade.update_position()

    except Exception as e:
        err_str = str(e)
        logger.error(f"Error executing {signal.signal_type} trade for {signal.stock.ticker}: {err_str}")
        if "closed" in err_str.lower():
            err_str = f"Market is currently closed. Brokerage rejected the market order. Orders can be submitted during market hours (Mon-Fri 9:30 AM - 4:00 PM ET)."
        return JsonResponse({
            'success': False,
            'error': f'Broker Error: {err_str}'
        })

    # Mark signal as executed
    signal.is_executed = True
    signal.executed_at = timezone.now()
    signal.save()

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
    """Generate new trading signals based on current momentum data with rank-weighted sizing"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    from trading.services.strategy_engine import MomentumTradingStrategy

    active_portfolios = Portfolio.objects.filter(is_active=True)
    if not active_portfolios.exists():
        return JsonResponse({
            'success': False,
            'error': 'No active portfolios found. Please create a portfolio first.'
        })

    portfolio_id = request.POST.get('portfolio_id')
    if portfolio_id:
        portfolio = Portfolio.objects.filter(id=portfolio_id, is_active=True).first()
        if not portfolio:
            return JsonResponse({'success': False, 'error': f'Portfolio with ID {portfolio_id} not found'})
    else:
        portfolio = active_portfolios.first()

    # 1. Sync live portfolio positions so signals reflect exact current holdings
    try:
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()
        if portfolio.snaptrade_user_id and portfolio.snaptrade_account_id:
            executor.sync_portfolio_positions(portfolio)
    except Exception as ex:
        logger.warning(f"Auto-sync before signals failed: {ex}")

    # 2. Clear out old unexecuted pending signals so outdated signals are unpended
    TradingSignal.objects.filter(is_executed=False).delete()

    try:
        strategy = MomentumTradingStrategy(portfolio)
        buy_signals, sell_signals = strategy.generate_trading_signals()
    except Exception as e:
        logger.error(f"Error generating signals for portfolio {portfolio.name}: {e}")
        return JsonResponse({
            'success': False,
            'error': f'Failed to generate trading signals: {str(e)}'
        })
    total_signals = len(buy_signals) + len(sell_signals)

    if total_signals == 0:
        return JsonResponse({
            'success': False,
            'error': 'No trading signals generated. Ensure momentum scores have been calculated for the current date.'
        })

    return JsonResponse({
        'success': True,
        'message': f'Successfully generated {total_signals} rank-weighted trading signals ({len(buy_signals)} buy, {len(sell_signals)} sell)',
        'signals_count': total_signals,
        'buy_signals': len(buy_signals),
        'sell_signals': len(sell_signals),
        'portfolio': portfolio.name
    })


def delete_pending_signals(request):
    """Delete all pending (unexecuted) trading signals"""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    
    # Count pending signals before deletion
    pending_signals = TradingSignal.objects.filter(is_executed=False)
    signals_count = pending_signals.count()
    
    if signals_count == 0:
        return JsonResponse({
            'success': False,
            'error': 'No pending signals to delete'
        })
    
    # Delete all pending signals
    deleted_count = pending_signals.delete()[0]
    
    return JsonResponse({
        'success': True,
        'message': f'Successfully deleted {deleted_count} pending trading signals',
        'signals_deleted': deleted_count
    })


@csrf_exempt
def unpend_signal(request, signal_id):
    """Dismiss/unpend a single pending signal."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    sig = get_object_or_404(TradingSignal, id=signal_id, is_executed=False)
    ticker = sig.stock.ticker
    sig_type = sig.signal_type
    sig.delete()
    return JsonResponse({
        'success': True,
        'message': f'Unpended {sig_type} signal for {ticker}.',
        'signal_id': signal_id,
    })


def execute_all_signals(request):
    """Execute all active unexecuted BUY signals for a portfolio in a single click, adhering to $5,000 max cap."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = request.POST.get('portfolio_id')
    if not portfolio_id:
        return JsonResponse({'success': False, 'error': 'Please select a portfolio'})

    portfolio = get_object_or_404(Portfolio, id=portfolio_id, is_active=True)

    # Get latest calculation date
    latest_signal = TradingSignal.objects.filter(is_executed=False, signal_type='BUY').order_by('-signal_date').first()
    if not latest_signal:
        return JsonResponse({'success': False, 'error': 'No pending BUY signals available to execute.'})

    pending_buys = TradingSignal.objects.filter(
        signal_date=latest_signal.signal_date,
        signal_type='BUY',
        is_executed=False
    ).select_related('stock', 'momentum_score').order_by('momentum_score__rank', 'id')

    if not pending_buys.exists():
        return JsonResponse({'success': False, 'error': 'No pending BUY signals found.'})

    user_secret = portfolio.snaptrade_user_secret
    is_broker_connected = bool(portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret)

    from trading.services.snaptrade_client import get_trading_executor
    trading_executor = get_trading_executor()

    executed_trades = []
    failed_orders = []
    total_invested = Decimal('0.00')
    sys_settings = SystemSettings.get_settings()
    MAX_PER_STOCK = sys_settings.max_capital_per_stock
    available_cash = portfolio.current_cash
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    # Batch prefetch latest prices for pending buy stocks
    stock_ids = [signal.stock_id for signal in pending_buys]
    latest_prices = {}
    if stock_ids:
        recent_prices = PriceData.objects.filter(
            stock_id__in=stock_ids
        ).order_by('stock_id', '-date').values_list('stock_id', 'close')
        for sid, close in recent_prices:
            if sid not in latest_prices:
                latest_prices[sid] = close

    for signal in pending_buys:
        signal.stock._cached_latest_close = latest_prices.get(signal.stock_id)
        target_amt = signal.target_value or Decimal('500.00')
        target_amt = min(target_amt, MAX_PER_STOCK)

        # Do not exceed available cash if cash is tracked
        if available_cash > 0 and target_amt > available_cash:
            target_amt = available_cash

        if target_amt <= Decimal('10.00'):
            continue

        try:
            if use_broker:
                trades = trading_executor.execute_buy_orders(
                    portfolio=portfolio,
                    buy_list=[signal.stock],
                    total_value=target_amt,
                    user_secret=user_secret
                )
                if trades:
                    executed_trades.append({
                        'ticker': signal.stock.ticker,
                        'shares': trades[0].quantity,
                        'amount': float(target_amt),
                        'trade_id': trades[0].id
                    })
                    total_invested += target_amt
                    if available_cash > 0:
                        available_cash = max(Decimal('0'), available_cash - target_amt)
                    signal.is_executed = True
                    signal.executed_at = timezone.now()
                    signal.save(update_fields=['is_executed', 'executed_at'])
                else:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': 'No trade returned by broker'})
            else:
                # Local simulated ledger
                price = latest_prices.get(signal.stock_id) or Decimal('150.00')
                if price <= Decimal("0"):
                    price = Decimal("150.00")
                qty = max(1, int(target_amt / price)) if price > 0 else 1
                cost = Decimal(str(qty * price))
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=signal.stock,
                    trade_type='BUY',
                    quantity=qty,
                    price=price,
                    order_value=cost,
                    filled_quantity=qty,
                    filled_price=price,
                    status='FILLED',
                    external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                    filled_at=timezone.now(),
                )
                trade.update_position()
                executed_trades.append({
                    'ticker': signal.stock.ticker,
                    'shares': qty,
                    'amount': float(cost),
                    'trade_id': trade.id
                })
                total_invested += cost
                if available_cash > 0:
                    available_cash = max(Decimal('0'), available_cash - cost)
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=['is_executed', 'executed_at'])

        except Exception as e:
            err_msg = str(e)
            if "closed" in err_msg.lower():
                err_msg = "Market is closed. Brokerage rejects market orders outside regular trading hours."
            failed_orders.append({'ticker': signal.stock.ticker, 'error': err_msg})

    return JsonResponse({
        'success': True if executed_trades else False,
        'message': f'Executed {len(executed_trades)} BUY orders totaling ${total_invested:,.2f} (Max $5k per stock).' if executed_trades else 'No orders could be executed.',
        'executed_count': len(executed_trades),
        'total_invested': float(total_invested),
        'trades': executed_trades,
        'failed': failed_orders
    })


def execute_all_sells(request):
    """Execute all active unexecuted SELL signals for a portfolio in a single batch."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    portfolio_id = request.POST.get('portfolio_id')
    if not portfolio_id:
        return JsonResponse({'success': False, 'error': 'Please select a portfolio'})

    portfolio = get_object_or_404(Portfolio, id=portfolio_id, is_active=True)

    pending_sells = TradingSignal.objects.filter(
        signal_type='SELL',
        is_executed=False
    ).select_related('stock', 'momentum_score').order_by('id')

    if not pending_sells.exists():
        return JsonResponse({'success': False, 'error': 'No pending SELL signals found.'})

    user_secret = portfolio.snaptrade_user_secret
    is_broker_connected = bool(portfolio.snaptrade_user_id and portfolio.snaptrade_account_id and user_secret)
    sys_settings = SystemSettings.get_settings()
    is_broker_mode = (sys_settings.execution_mode == "broker")
    use_broker = is_broker_mode and is_broker_connected

    from trading.services.snaptrade_client import get_trading_executor
    trading_executor = get_trading_executor()

    executed_trades = []
    failed_orders = []

    # Batch prefetch latest prices for pending sell stocks
    stock_ids = [signal.stock_id for signal in pending_sells]
    latest_prices = {}
    if stock_ids:
        recent_prices = PriceData.objects.filter(
            stock_id__in=stock_ids
        ).order_by('stock_id', '-date').values_list('stock_id', 'close')
        for sid, close in recent_prices:
            if sid not in latest_prices:
                latest_prices[sid] = close

    # Batch preload open positions for this portfolio
    portfolio_positions = {
        pos.stock_id: pos
        for pos in portfolio.positions.filter(quantity__gt=0).select_related('stock')
    }

    # Only process sell signals for stocks actually owned by this portfolio
    owned_pending_sells = [s for s in pending_sells if s.stock_id in portfolio_positions]
    if not owned_pending_sells:
        return JsonResponse({
            'success': False,
            'error': f"Portfolio '{portfolio.name}' does not own shares for any of the pending SELL signals. Switch to the portfolio holding these stocks, or dismiss them.",
            'message': f"Portfolio '{portfolio.name}' does not own shares for any of the pending SELL signals.",
            'executed_count': 0,
            'trades': [],
            'failed': [{'ticker': s.stock.ticker, 'error': f"Not held in '{portfolio.name}'"} for s in pending_sells]
        })

    for signal in owned_pending_sells:
        signal.stock._cached_latest_close = latest_prices.get(signal.stock_id)
        try:
            if use_broker:
                trades = trading_executor.execute_sell_orders(
                    portfolio=portfolio,
                    sell_list=[signal.stock],
                    user_secret=user_secret
                )
                if trades:
                    executed_trades.append({
                        'ticker': signal.stock.ticker,
                        'shares': trades[0].quantity,
                        'trade_id': trades[0].id
                    })
                    signal.is_executed = True
                    signal.executed_at = timezone.now()
                    signal.save(update_fields=['is_executed', 'executed_at'])
                else:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': f'Broker returned 0 trades for {signal.stock.ticker}. Check brokerage settled share balance.'})
            else:
                # Simulated local execution
                pos = portfolio_positions.get(signal.stock_id)
                if not pos or pos.quantity <= 0:
                    failed_orders.append({'ticker': signal.stock.ticker, 'error': f"No open shares in '{portfolio.name}'"})
                    continue
                qty = min(signal.target_quantity or pos.quantity, pos.quantity)
                if qty <= 0:
                    continue
                price = latest_prices.get(signal.stock_id) or Decimal('150.00')
                if price <= Decimal("0"):
                    price = Decimal("150.00")
                trade_value = Decimal(str(qty)) * Decimal(str(price))
                trade = Trade.objects.create(
                    portfolio=portfolio,
                    stock=signal.stock,
                    trade_type='SELL',
                    quantity=qty,
                    price=price,
                    order_value=trade_value,
                    filled_quantity=qty,
                    filled_price=price,
                    status='FILLED',
                    external_order_id=f"ORD-{uuid.uuid4().hex[:8].upper()}",
                    filled_at=timezone.now(),
                )
                trade.update_position()
                executed_trades.append({
                    'ticker': signal.stock.ticker,
                    'shares': qty,
                    'trade_id': trade.id
                })
                signal.is_executed = True
                signal.executed_at = timezone.now()
                signal.save(update_fields=['is_executed', 'executed_at'])

        except Exception as e:
            err_msg = str(e)
            if "closed" in err_msg.lower():
                err_msg = "Market is closed. Brokerage rejects market orders outside regular trading hours (Mon-Fri 9:30 AM - 4:00 PM ET)."
            failed_orders.append({'ticker': signal.stock.ticker, 'error': err_msg})

    if executed_trades:
        portfolio.calculate_total_value()
        portfolio.save()

    err_text = failed_orders[0]['error'] if failed_orders else 'No sell orders could be executed.'
    return JsonResponse({
        'success': True if executed_trades else False,
        'message': f'Executed {len(executed_trades)} SELL/Stop-Loss orders.' if executed_trades else 'No sell orders could be executed.',
        'error': None if executed_trades else err_text,
        'executed_count': len(executed_trades),
        'trades': executed_trades,
        'failed': failed_orders
    })


def api_portfolios(request):
    """API endpoint to get available portfolios"""
    portfolios = Portfolio.objects.filter(is_active=True).order_by('name')
    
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
    
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
    
    # Check if portfolio has SnapTrade integration
    if not portfolio.snaptrade_user_id or not portfolio.snaptrade_account_id:
        return JsonResponse({
            'success': False,
            'error': 'Portfolio not connected to SnapTrade. Please reconnect your brokerage account.',
            'requires_auth': True
        })
    
    # Get SnapTrade user secret from portfolio
    user_secret = portfolio.snaptrade_user_secret
    if not user_secret:
        return JsonResponse({
            'success': False,
            'error': 'Portfolio not connected to SnapTrade. Please reconnect your brokerage account.',
            'requires_auth': True
        })
    
    try:
        # Get trading executor
        from trading.services.snaptrade_client import get_trading_executor
        trading_executor = get_trading_executor()
        
        # Sync positions from SnapTrade
        synced_positions = trading_executor.sync_portfolio_positions(portfolio, user_secret)
        
        # Update portfolio totals
        portfolio.calculate_total_value()
        portfolio.save()
        
        # Count active positions
        active_positions = len([p for p in synced_positions if p.quantity > 0])
        
        return JsonResponse({
            'success': True,
            'message': f'Successfully synced portfolio with SnapTrade. Updated {len(synced_positions)} positions.',
            'positions_synced': len(synced_positions),
            'active_positions': active_positions,
            'current_cash': float(portfolio.current_cash),
            'total_value': float(portfolio.total_value)
        })
        
    except ValueError as e:
        logger.error(f"Error syncing portfolio {portfolio_id}: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': f'Failed to sync portfolio: {str(e)}'
        })
    except Exception as e:
        logger.error(f"Unexpected error syncing portfolio {portfolio_id}: {str(e)}")
        return JsonResponse({
            'success': False,
            'error': 'An unexpected error occurred while syncing portfolio. Please try again.'
        })


def add_custom_stock(request):
    """
    Dynamically add new stock(s) to the tracked universe.
    Fetches full 2-year historical price data via MassiveAPIClient (1 API call per stock, strictly rate-limited)
    and permanently stores price data in SQLite. Once stored, zero API calls are needed for calculations.
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    tickers_raw = request.POST.get('tickers') or request.POST.get('ticker') or ''
    if not tickers_raw:
        return JsonResponse({'success': False, 'error': 'Please provide one or more stock tickers (comma separated).'})

    tickers = [t.strip().upper() for t in tickers_raw.replace(';', ',').split(',') if t.strip()]
    if not tickers:
        return JsonResponse({'success': False, 'error': 'No valid tickers entered.'})

    from trading.services.massive_client import get_massive_client

    client = get_massive_client()
    calc = get_momentum_calculator()
    start_date = (timezone.now() - timedelta(days=730)).date().isoformat()
    end_date = timezone.now().date().isoformat()

    added_stocks = []
    failed_stocks = []

    TICKER_META = {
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

    for ticker in tickers:
        try:
            meta = TICKER_META.get(ticker)
            name_val = meta[0] if meta else ticker
            sector_val = meta[1] if meta else "Equities"
            mcap_val = meta[2] if meta else None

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

            # Fetch price history if missing
            if stock.price_data.count() < 200:
                rows = client.fetch_stock_data(ticker, start_date, end_date, use_cache=True)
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
                        adjusted_close=Decimal(str(r['close']))
                    )
                    for r in rows if r['date'] not in existing
                ]
                if objs:
                    PriceData.objects.bulk_create(objs)

            stock.is_active = True
            stock.save(update_fields=['is_active'])

            # Calculate momentum score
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
            failed_stocks.append({'ticker': ticker, 'error': str(e)})

    # Recalculate quintiles for today
    MomentumScore.calculate_quintiles_for_date(timezone.now().date())

    msg = f"Successfully added {len(added_stocks)} stock(s) ({', '.join(added_stocks)}) to universe."
    if failed_stocks:
        msg += f" {len(failed_stocks)} failed: {', '.join(f['ticker'] for f in failed_stocks)}"

    return JsonResponse({
        'success': True if added_stocks else False,
        'message': msg,
        'added': added_stocks,
        'failed': failed_stocks
    })


def discover_market_momentum(request):
    """
    Market-Wide Momentum Scanner using Massive's Grouped Daily Aggs.
    Consumes ONLY 2 API calls total, but scans thousands of stocks across the entire market!
    """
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
        top_candidates = candidates[:15]

        return JsonResponse({'success': True, 'count': len(top_candidates), 'top_gainers': top_candidates})
    except Exception as e:
        logger.error(f"Error scanning market momentum: {e}")
        return JsonResponse({'success': False, 'error': f"Market scan error: {str(e)}"})


def universe_view(request):
    """View and manage tracked stock universe, cached data depth, and market scanners."""
    stocks = (
        Stock.objects.annotate(
            bars_count=Count('price_data'),
            earliest_date=Min('price_data__date'),
            latest_date=Max('price_data__date')
        )
        .order_by('-is_active', 'ticker')
    )
    
    stocks_list = list(stocks)
    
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

    to_update = []
    for s in stocks_list:
        meta = KNOWN_METADATA.get(s.ticker.upper())
        if meta:
            name, sec, mcap = meta
            changed = False
            if not s.name or s.name == s.ticker:
                s.name = name
                changed = True
            if not s.sector or s.sector.strip() in ("", "Unclassified"):
                s.sector = sec
                changed = True
            if not s.market_cap:
                s.market_cap = mcap
                changed = True
            if changed:
                to_update.append(s)
        elif not s.sector or s.sector.strip() in ("", "Unclassified"):
            s.sector = "Technology / Growth"
            s.market_cap = s.market_cap or 2400000000
            to_update.append(s)

    if to_update:
        Stock.objects.bulk_update(to_update, ['name', 'sector', 'market_cap'])

    total_stocks = len(stocks_list)
    active_stocks = sum(1 for s in stocks_list if s.is_active)
    total_bars = PriceData.objects.count()
    sectors_list = sorted(list({s.sector for s in stocks_list if s.sector}))
    
    context = {
        'stocks': stocks_list,
        'total_stocks': total_stocks,
        'active_stocks': active_stocks,
        'total_bars': total_bars,
        'sectors_count': len(sectors_list),
        'sectors': sectors_list,
    }
    return render(request, 'trading/universe.html', context)


def toggle_stock_status(request, ticker):
    """Toggle stock active status for algorithmic screening."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    stock = get_object_or_404(Stock, ticker=ticker.upper().strip())
    stock.is_active = not stock.is_active
    stock.save(update_fields=['is_active'])
    return JsonResponse({
        'success': True,
        'ticker': stock.ticker,
        'is_active': stock.is_active,
        'message': f"{stock.ticker} is now {'Active' if stock.is_active else 'Paused'}."
    })


def delete_stock(request, ticker):
    """Remove a stock and its cached price data / signals from universe."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    stock = get_object_or_404(Stock, ticker=ticker.upper().strip())
    tk = stock.ticker
    stock.delete()
    return JsonResponse({
        'success': True,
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
        rows = client.fetch_stock_data(stock.ticker, start_date, end_date, use_cache=False)
        existing = set(stock.price_data.values_list('date', flat=True))
        new_objs = []
        for r in rows:
            if r['date'] not in existing:
                new_objs.append(PriceData(
                    stock=stock,
                    date=r['date'],
                    open_price=Decimal(str(r['open'])),
                    high=Decimal(str(r['high'])),
                    low=Decimal(str(r['low'])),
                    close=Decimal(str(r['close'])),
                    volume=int(r['volume'] or 0),
                    adjusted_close=Decimal(str(r['close']))
                ))
        if new_objs:
            PriceData.objects.bulk_create(new_objs)
        total_count = stock.price_data.count()
        latest = stock.price_data.order_by('-date').first()
        latest_close = float(latest.close) if latest else 0.0
        return JsonResponse({
            'success': True,
            'ticker': stock.ticker,
            'bars_count': total_count,
            'latest_close': latest_close,
            'message': f"Updated {stock.ticker}: {total_count} bars available."
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})


def refresh_all_stocks(request):
    """Backfill and refresh price data for all tracked stocks in a background thread."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    
    import threading
    def background_worker():
        from trading.services.massive_client import get_massive_client
        client = get_massive_client()
        start_date = (timezone.now() - timedelta(days=730)).date().isoformat()
        end_date = timezone.now().date().isoformat()
        stocks = list(Stock.objects.filter(is_active=True))
        for st in stocks:
            try:
                rows = client.fetch_stock_data(st.ticker, start_date, end_date, use_cache=True)
                existing = set(st.price_data.values_list('date', flat=True))
                new_objs = [
                    PriceData(
                        stock=st,
                        date=r['date'],
                        open_price=Decimal(str(r['open'])),
                        high=Decimal(str(r['high'])),
                        low=Decimal(str(r['low'])),
                        close=Decimal(str(r['close'])),
                        volume=int(r['volume'] or 0),
                        adjusted_close=Decimal(str(r['close']))
                    ) for r in rows if r['date'] not in existing
                ]
                if new_objs:
                    PriceData.objects.bulk_create(new_objs)
            except Exception as e:
                logger.warning(f"Background refresh failed for {st.ticker}: {e}")

    thread = threading.Thread(target=background_worker, daemon=True)
    thread.start()
    return JsonResponse({
        'success': True,
        'message': 'Price history refresh for all active stocks started in background.'
    })


def liquidate_all_positions(request, portfolio_id):
    """Emergency liquidate: Sell 100% of all open positions in portfolio."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)
    portfolio = get_object_or_404(Portfolio, id=portfolio_id)
    positions = list(portfolio.positions.filter(quantity__gt=0).select_related('stock'))
    
    if not positions:
        return JsonResponse({'success': False, 'error': 'Portfolio has no open positions to liquidate.'})
    
    liquidated = []
    total_proceeds = Decimal('0.00')
    
    for pos in positions:
        qty = pos.quantity
        price = pos.stock.latest_close_price or pos.current_price or pos.average_cost
        if not price or price <= Decimal('0'):
            price = Decimal('100.00')
        
        trade_proceeds = Decimal(str(qty)) * price
        total_proceeds += trade_proceeds
        
        Trade.objects.create(
            portfolio=portfolio,
            stock=pos.stock,
            trade_type='SELL',
            quantity=qty,
            price=price,
            filled_quantity=qty,
            filled_price=price,
            status='FILLED',
            external_order_id=f"LIQ-ALL-{uuid.uuid4().hex[:8].upper()}"
        )
        
        pos.quantity = 0
        pos.current_value = Decimal('0.00')
        pos.unrealized_pnl = Decimal('0.00')
        pos.unrealized_pnl_percent = Decimal('0.00')
        pos.save(update_fields=['quantity', 'current_value', 'unrealized_pnl', 'unrealized_pnl_percent'])
        
        liquidated.append({'ticker': pos.stock.ticker, 'shares': qty, 'price': float(price), 'proceeds': float(trade_proceeds)})
    
    portfolio.current_cash += total_proceeds
    portfolio.calculate_total_value()
    portfolio.save(update_fields=['current_cash', 'total_value'])
    
    # Audit log
    AutomationLog.objects.create(
        action="ORDER_EXEC",
        status="WARNING",
        details=f"EMERGENCY LIQUIDATION: Closed {len(liquidated)} positions ({', '.join(p['ticker'] for p in liquidated)}) returning ${total_proceeds:,.2f} to cash.",
        trades_count=len(liquidated),
        total_value=total_proceeds
    )
    
    return JsonResponse({
        'success': True,
        'message': f"Liquidated {len(liquidated)} position(s) returning ${total_proceeds:,.2f} to cash.",
        'liquidated': liquidated,
        'total_proceeds': float(total_proceeds)
    })


# ---------------------------------------------------------------------------
# Settings & Background Automation Engine
# ---------------------------------------------------------------------------

def settings_view(request):
    """View and configure quant trading parameters, auto-trading daemon, and risk controls."""
    system_settings = SystemSettings.get_settings()
    automation_logs = AutomationLog.objects.order_by("-timestamp")[:40]
    portfolios = Portfolio.objects.filter(is_active=True)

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
            "active_portfolios": portfolios.count(),
            "tracked_stocks": Stock.objects.count(),
            "price_records": PriceData.objects.count(),
            "automation_events": automation_logs.count(),
        },
        "latest_event_payload": {
            "action": automation_logs[0].action if automation_logs.exists() else None,
            "status": automation_logs[0].status if automation_logs.exists() else None,
            "details": automation_logs[0].details if automation_logs.exists() else None,
            "timestamp": automation_logs[0].timestamp.isoformat() if automation_logs.exists() else None,
        } if automation_logs.exists() else None,
    }

    context = {
        "settings": system_settings,
        "automation_logs": automation_logs,
        "portfolios": portfolios,
        "strategy_choices": SystemSettings.STRATEGY_CHOICES,
        "execution_mode_choices": SystemSettings.EXECUTION_MODE_CHOICES,
        "diagnostics_payload_json": json.dumps(diagnostics_payload, indent=2),
    }
    return render(request, "trading/settings.html", context)


def save_settings(request):
    """Save global system settings via form POST or AJAX."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    s = SystemSettings.get_settings()

    try:
        if "max_capital_per_stock" in request.POST:
            s.max_capital_per_stock = Decimal(request.POST.get("max_capital_per_stock", "5000.00"))
        if "max_signals" in request.POST:
            s.max_signals = max(1, min(50, int(request.POST.get("max_signals", "10"))))
        if "strategy" in request.POST:
            s.strategy = request.POST.get("strategy", "mega")
        if "execution_interval_minutes" in request.POST:
            val = request.POST.get("execution_interval_minutes", "15")
            if val in ("0", "rapid", "realtime"):
                s.execution_interval_minutes = 1
                s.rapid_fire_enabled = True
            else:
                s.execution_interval_minutes = max(1, min(1440, int(val)))
                s.rapid_fire_enabled = False
        if "target_portfolio_id" in request.POST:
            pid = request.POST.get("target_portfolio_id")
            if pid:
                tp = Portfolio.objects.filter(id=pid, is_active=True).first()
                s.target_portfolio = tp
            else:
                s.target_portfolio = None
        if "execution_mode" in request.POST:
            s.execution_mode = request.POST.get("execution_mode", "paper")
        if "stop_loss_pct" in request.POST:
            s.stop_loss_pct = Decimal(request.POST.get("stop_loss_pct", "2.50"))
        if "profit_target_pct" in request.POST:
            s.profit_target_pct = Decimal(request.POST.get("profit_target_pct", "6.00"))
        if "trailing_stop_pct" in request.POST:
            s.trailing_stop_pct = Decimal(request.POST.get("trailing_stop_pct", "3.00"))

        if "rapid_fire_interval_seconds" in request.POST:
            s.rapid_fire_interval_seconds = max(1, min(3600, int(request.POST.get("rapid_fire_interval_seconds", "3"))))
        if "rapid_fire_mode" in request.POST:
            s.rapid_fire_mode = request.POST.get("rapid_fire_mode", "hybrid")

        # Parse boolean fields safely (handles partial updates and explicit 'false')
        def _parse_bool(val):
            return str(val).lower() in ("true", "1", "on", "yes")

        is_full_form = "strategy" in request.POST or "max_capital_per_stock" in request.POST

        if "developer_mode" in request.POST:
            s.developer_mode = _parse_bool(request.POST.get("developer_mode"))

        if is_full_form:
            s.auto_trading_enabled = _parse_bool(request.POST.get("auto_trading_enabled", ""))
            s.rapid_fire_enabled = _parse_bool(request.POST.get("rapid_fire_enabled", ""))
            s.auto_unpend_signals = _parse_bool(request.POST.get("auto_unpend_signals", ""))
            s.low_bandwidth_mode = _parse_bool(request.POST.get("low_bandwidth_mode", ""))
        else:
            if "auto_trading_enabled" in request.POST:
                s.auto_trading_enabled = _parse_bool(request.POST.get("auto_trading_enabled"))
            if "rapid_fire_enabled" in request.POST:
                s.rapid_fire_enabled = _parse_bool(request.POST.get("rapid_fire_enabled"))
            if "auto_unpend_signals" in request.POST:
                s.auto_unpend_signals = _parse_bool(request.POST.get("auto_unpend_signals"))
            if "low_bandwidth_mode" in request.POST:
                s.low_bandwidth_mode = _parse_bool(request.POST.get("low_bandwidth_mode"))

        s.save()

        msg = f"Settings updated successfully! Cap: ${s.max_capital_per_stock:,.0f} | Auto-Trading: {'ON' if s.auto_trading_enabled else 'OFF'} | Rapid-Fire: {'ON' if s.rapid_fire_enabled else 'OFF'} ({s.rapid_fire_interval_seconds}s) | Interval: {s.execution_interval_minutes}m."
        if request.headers.get("x-requested-with") == "XMLHttpRequest" or request.POST.get("format") == "json":
            return JsonResponse({"success": True, "message": msg})

        messages.success(request, msg)
        return redirect("trading:settings")

    except Exception as e:
        logger.error(f"Error saving settings: {e}")
        err_msg = f"Failed to save settings: {str(e)}"
        if request.headers.get("x-requested-with") == "XMLHttpRequest" or request.POST.get("format") == "json":
            return JsonResponse({"success": False, "error": err_msg})
        messages.error(request, err_msg)
        return redirect("trading:settings")


@csrf_exempt
def trigger_autotrade_cycle(request):
    """Manually trigger an automated trading cycle on demand."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    try:
        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService()
        result = service.run_cycle(force=True)
        return JsonResponse(result)
    except Exception as e:
        logger.error(f"Manual autotrade cycle error: {e}")
        return JsonResponse({"success": False, "error": str(e)})


@csrf_exempt
def trigger_rapid_fire_cycle(request):
    """Manually trigger a Rapid-Fire continuous risk evaluation cycle on demand."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    try:
        from trading.services.autotrader import AutoTraderService
        service = AutoTraderService()
        result = service.run_rapid_fire_cycle()
        return JsonResponse(result)
    except Exception as e:
        logger.error(f"Manual rapid-fire cycle error: {e}")
        return JsonResponse({"success": False, "error": str(e)})


def clear_automation_logs(request):
    """Clear audit logs."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    count = AutomationLog.objects.all().delete()[0]
    return JsonResponse({"success": True, "message": f"Cleared {count} audit log records."})


# ---------------------------------------------------------------------------
# Time Machine / Historical Testing & Accuracy Simulator
# ---------------------------------------------------------------------------

def simulator_view(request):
    """View the Time Machine Historical Market Simulator."""
    from trading.services.historical_simulator import HistoricalSimulator

    bounds = HistoricalSimulator.get_simulation_date_bounds()
    recent_simulations = SimulationRun.objects.order_by("-created_at")[:10]
    system_settings = SystemSettings.get_settings()

    context = {
        "bounds": bounds,
        "recent_simulations": recent_simulations,
        "settings": system_settings,
    }
    return render(request, "trading/simulator.html", context)


def api_random_simulation_date(request):
    """Returns a random historical start date with ample prior and forward trading history."""
    from trading.services.historical_simulator import HistoricalSimulator
    duration = int(request.GET.get("duration", "60"))
    random_date = HistoricalSimulator.pick_random_start_date(test_duration_days=duration)
    return JsonResponse({
        "success": True,
        "random_date": random_date.strftime("%Y-%m-%d"),
    })


@csrf_exempt
def api_run_simulation(request):
    """Execute a historical zero-lookahead simulation and return metrics & equity curve."""
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)

    from trading.services.historical_simulator import HistoricalSimulator
    import json

    try:
        data = request.POST
        if request.content_type == "application/json" and request.body:
            data = json.loads(request.body.decode("utf-8"))

        start_date_str = data.get("start_date")
        if not start_date_str:
            return JsonResponse({"success": False, "error": "Start date is required."})

        from datetime import datetime
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        system_settings = SystemSettings.get_settings()
        duration_days = int(data.get("duration_days", "60"))
        initial_capital = float(data.get("initial_capital", "100000.00"))
        max_capital_per_stock = float(data.get("max_capital_per_stock", system_settings.max_capital_per_stock))
        stop_loss_pct = float(data.get("stop_loss_pct", system_settings.stop_loss_pct))
        profit_target_pct = float(data.get("profit_target_pct", system_settings.profit_target_pct))
        trailing_stop_pct = float(data.get("trailing_stop_pct", system_settings.trailing_stop_pct))
        slippage_mode = str(data.get("slippage_mode", "false")).lower() in ("true", "1", "yes")
        strategy_type = system_settings.strategy or data.get("strategy", "mega")

        sim = HistoricalSimulator(
            initial_capital=initial_capital,
            max_capital_per_stock=max_capital_per_stock,
            stop_loss_pct=stop_loss_pct,
            profit_target_pct=profit_target_pct,
            trailing_stop_pct=trailing_stop_pct,
            strategy_type=strategy_type,
            slippage_mode=slippage_mode,
        )

        res = sim.run_simulation(start_date=start_date, duration_days=duration_days)

        # Save to database for history
        sim_run = SimulationRun.objects.create(
            name=f"{strategy_type.title()} ({start_date_str} +{res['duration_days']}d)",
            strategy=strategy_type,
            start_date=start_date,
            end_date=datetime.strptime(res["end_date"], "%Y-%m-%d").date(),
            duration_days=res["duration_days"],
            initial_capital=Decimal(str(res["initial_capital"])),
            final_equity=Decimal(str(res["final_equity"])),
            total_return_pct=Decimal(str(res["total_return_pct"])),
            benchmark_return_pct=Decimal(str(res["benchmark_return_pct"])),
            win_rate_pct=Decimal(str(res["win_rate_pct"])),
            total_trades=res["total_trades"],
            winning_trades=res["winning_trades"],
            losing_trades=res["losing_trades"],
            max_drawdown_pct=Decimal(str(res["max_drawdown_pct"])),
            equity_curve_json=json.dumps(res["equity_curve"]),
            trade_log_json=json.dumps(res["trade_log"]),
        )

        res["simulation_id"] = sim_run.id
        return JsonResponse({"success": True, "result": res})

    except Exception as e:
        logger.error(f"Historical simulation failed: {e}", exc_info=True)
        return JsonResponse({"success": False, "error": str(e)})


def api_recent_trades(request):
    """
    API endpoint returning recently executed trades for real-time notifications.
    Supports polling with ?since_id=<id> or returns the last 10 trades.
    """
    from django.utils.timesince import timesince

    since_id = request.GET.get("since_id")
    portfolio_id = request.GET.get("portfolio_id")

    qs = Trade.objects.select_related("stock", "portfolio").order_by("-id")

    if portfolio_id and portfolio_id.isdigit():
        qs = qs.filter(portfolio_id=int(portfolio_id))

    latest_id = Trade.objects.order_by("-id").values_list("id", flat=True).first() or 0

    if since_id and since_id.isdigit() and int(since_id) > 0:
        trades = list(qs.filter(id__gt=int(since_id)).order_by("id")[:25])
    else:
        # Initial call: return last 10 trades
        trades = list(qs[:10])

    trade_items = []
    for t in trades:
        trade_items.append({
            "id": t.id,
            "ticker": t.stock.ticker,
            "company_name": t.stock.name or t.stock.ticker,
            "trade_type": t.trade_type,  # 'BUY' or 'SELL'
            "quantity": t.filled_quantity or t.quantity,
            "price": float(t.filled_price or t.price or Decimal("0")),
            "order_value": float(t.order_value or Decimal("0")),
            "status": t.status,
            "portfolio_name": t.portfolio.name,
            "portfolio_id": t.portfolio.id,
            "created_at": t.created_at.isoformat(),
            "time_ago": timesince(t.created_at).split(",")[0] + " ago",
        })

    return JsonResponse({
        "success": True,
        "latest_id": latest_id,
        "trades": trade_items,
        "count": len(trade_items),
    })