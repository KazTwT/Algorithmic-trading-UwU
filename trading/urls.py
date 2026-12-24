from django.conf import settings
from django.urls import path
from . import views

app_name = 'trading'

# The pre-v12 pages live under /legacy/ so the Instrument v12 UI can own the
# site root (see ``trading.ui_urls``).  Every POST/API endpoint stays at the
# root: the v12 templates post to them too, so they are shared infrastructure
# rather than part of either UI.
#
# The legacy pages are a dead end.  Nothing in the v12 UI links to them and
# the last flow that landed on one (the SnapTrade callback) now redirects into
# the v12 UI, so the whole /legacy/ tree is only mounted while
# ``LEGACY_UI_ENABLED`` is on (the test suite).  In production it 404s.
_legacy_urlpatterns = [
    path('legacy/', views.dashboard, name='dashboard'),
    path('legacy/dashboard/', views.dashboard, name='dashboard_direct'),
    path('legacy/portfolio/', views.dashboard, name='portfolio_direct'),
    path('legacy/home/', views.dashboard, name='home'),
    path('legacy/personal-portfolio/', views.home_portfolio, name='personal_portfolio'),
    path('legacy/how-it-works/', views.v10_how_it_works_math, name='how_it_works'),
    path('legacy/how-it-works/math/', views.v10_how_it_works_math, name='how_it_works_math'),
    path('legacy/desk/', views.dashboard, name='dashboard_alt'),
    path('legacy/portfolio/<int:portfolio_id>/', views.portfolio_detail, name='portfolio_detail'),
    path('legacy/portfolio/<int:portfolio_id>/delete/', views.delete_portfolio, name='delete_portfolio'),
    path('legacy/portfolio/<int:portfolio_id>/rename/', views.rename_portfolio, name='rename_portfolio'),
    path('legacy/portfolios/', views.portfolio_list, name='portfolio_list'),
    path('legacy/portfolios/create/', views.create_portfolio, name='create_portfolio'),
    path('legacy/momentum/', views.momentum_scores, name='momentum_scores'),
    path('legacy/signals/', views.trading_signals, name='trading_signals'),
    path('legacy/universe/', views.universe_view, name='universe'),
    path('legacy/settings/', views.settings_view, name='settings'),
    path('legacy/test/', views.simulator_view, name='test_simulator'),
    path('legacy/simulator/', views.simulator_view, name='simulator'),
]

urlpatterns = [
    # SnapTrade integration
    path('snaptrade/auth/', views.initiate_snaptrade_auth, name='snaptrade_auth'),
    path('snaptrade/callback/', views.snaptrade_callback, name='snaptrade_callback'),
    
    # Trading endpoints
    path('portfolio/<int:portfolio_id>/trade/', views.execute_trade, name='execute_trade'),
    path('portfolio/<int:portfolio_id>/order/<int:trade_id>/cancel/', views.cancel_order_view, name='cancel_order'),
    path('portfolio/<int:portfolio_id>/sync/', views.sync_portfolio, name='sync_portfolio'),
    path('portfolio/<int:portfolio_id>/liquidate-all/', views.liquidate_all_positions, name='liquidate_all_positions'),
    path('signal/<int:signal_id>/execute/', views.execute_signal_trade, name='execute_signal_trade'),
    path('signal/<int:signal_id>/unpend/', views.unpend_signal, name='unpend_signal'),
    path('signals/execute-all/', views.execute_all_signals, name='execute_all_signals'),
    path('signals/execute-all-sells/', views.execute_all_sells, name='execute_all_sells'),
    path('signals/execute-all-rebalance/', views.execute_all_rebalance, name='execute_all_rebalance'),
    path('signals/generate/', views.generate_signals, name='generate_signals'),
    path('signals/delete-pending/', views.delete_pending_signals, name='delete_pending_signals'),
    path('momentum/recalculate/', views.recalculate_momentum, name='recalculate_momentum'),
    
    # Universe Management
    path('universe/add/', views.add_custom_stock, name='add_custom_stock'),
    path('universe/discover/', views.discover_market_momentum, name='discover_market_momentum'),
    path('universe/<str:ticker>/toggle/', views.toggle_stock_status, name='toggle_stock_status'),
    path('universe/<str:ticker>/delete/', views.delete_stock, name='delete_stock'),
    path('universe/<str:ticker>/refresh/', views.refresh_stock, name='refresh_stock'),
    path('universe/refresh-all/', views.refresh_all_stocks, name='refresh_all_stocks'),
    
    # API endpoints
    path('api/momentum-data/', views.api_momentum_data, name='api_momentum_data'),
    path('api/portfolio/<int:portfolio_id>/performance/', views.api_portfolio_performance, name='api_portfolio_performance'),
    path('api/portfolios/', views.api_portfolios, name='api_portfolios'),
    path('api/notifications/recent/', views.api_recent_trades, name='api_recent_trades'),
    path('api/notifications/stream/', views.api_notification_stream, name='api_notification_stream'),
    path('api/notifications/stats/', views.api_notification_stats, name='api_notification_stats'),
    path('api/bot-activity/', views.api_bot_activity, name='api_bot_activity'),
    path('api/market-regime/', views.api_market_regime, name='api_market_regime'),

    # Settings & Automation Engine
    path('settings/save/', views.save_settings, name='save_settings'),
    path('settings/trigger-cycle/', views.trigger_autotrade_cycle, name='trigger_autotrade_cycle'),
    path('api/autotrade/cycle/', views.trigger_autotrade_cycle, name='api_trigger_autotrade_cycle'),
    path('api/autotrade/rapid-fire/', views.trigger_rapid_fire_cycle, name='api_trigger_rapid_fire_cycle'),
    path('settings/clear-logs/', views.clear_automation_logs, name='clear_automation_logs'),
    path('api/circuit-breaker/reset/', views.api_reset_circuit_breaker, name='api_reset_circuit_breaker'),
    path('api/kill-switch/toggle/', views.api_toggle_kill_switch, name='api_toggle_kill_switch'),
    path('api/kill-switch/reset/', views.api_toggle_kill_switch, name='api_reset_kill_switch'),

    # Time Machine / Testing Simulator
    path('api/simulator/random-date/', views.api_random_simulation_date, name='api_random_simulation_date'),
    path('api/simulator/run/', views.api_run_simulation, name='api_run_simulation'),
    path('api/simulator/run-v8/', views.api_run_v8_simulation, name='api_run_v8_simulation'),

    # Production Healthcheck Probes & Watchdog Telemetry
    path('ping/', views.ping, name='ping'),
    path('api/ping/', views.ping, name='api_ping'),
    path('health/', views.health_check, name='health_check'),
    path('healthz/', views.health_check, name='healthz'),
    path('api/health/', views.health_check, name='api_health'),
    path('api/watchdog/status/', views.api_watchdog_status, name='api_watchdog_status'),
]

if getattr(settings, 'LEGACY_UI_ENABLED', False):
    urlpatterns += _legacy_urlpatterns
