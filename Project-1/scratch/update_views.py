import os

with open('trading/views.py', 'r', encoding='utf-8') as f:
    content = f.read()

target = """    strategy = MomentumTradingStrategy(portfolio)
    buy_signals, sell_signals = strategy.generate_trading_signals()"""

replacement = """    # 1. Sync live portfolio positions so signals reflect exact current holdings
    try:
        from trading.services.snaptrade_client import get_trading_executor
        executor = get_trading_executor()
        if portfolio.snaptrade_user_id and portfolio.snaptrade_account_id:
            executor.sync_portfolio_positions(portfolio)
    except Exception as ex:
        logger.warning(f"Auto-sync before signals failed: {ex}")

    # 2. Clear out old unexecuted pending signals so outdated signals are unpended
    TradingSignal.objects.filter(is_executed=False).delete()

    strategy = MomentumTradingStrategy(portfolio)
    buy_signals, sell_signals = strategy.generate_trading_signals()"""

if target in content:
    content = content.replace(target, replacement, 1)
    with open('trading/views.py', 'w', encoding='utf-8') as f:
        f.write(content)
    print('Updated generate_signals with auto-unpend!')
else:
    print('Target not found')
