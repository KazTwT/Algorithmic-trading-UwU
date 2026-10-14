import os, sys, django
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

import pandas as pd
import numpy as np
from datetime import timedelta
from trading.models import PriceData

# Load full 2-year matrix
raw = list(PriceData.objects.all().values('date', 'stock__ticker', 'close'))
df = pd.DataFrame(raw)
df['close'] = df['close'].astype(float)
prices = df.pivot(index='date', columns='stock__ticker', values='close').sort_index()
prices = prices.ffill().bfill()

all_dates = list(prices.index)
print(f"Total dates: {len(all_dates)}, from {all_dates[0]} to {all_dates[-1]}")

# 1-year walk-forward test (last 252 bars, where preceding 250 bars provide the lookback)
test_dates = all_dates[250:]
print(f"Test dates: {len(test_dates)}, from {test_dates[0]} to {test_dates[-1]}")

# Monthly rebalance dates (every 21 trading days)
rebal_dates = set(test_dates[i] for i in range(0, len(test_dates), 21))

# Compare Strategies:
# 1. Buy & Hold SPY Benchmark
spy_start = prices.loc[test_dates[0], 'SPY']
spy_end = prices.loc[test_dates[-1], 'SPY']
spy_cagr = ((spy_end - spy_start) / spy_start) * 100.0

def simulate_strategy(stop_loss_pct=None):
    initial_cash = 25000.0
    cash = initial_cash
    holdings = {} # ticker -> {'shares': float, 'entry_price': float, 'highest_price': float}
    daily_values = []

    for current_date in test_dates:
        # Mark to market
        port_val = cash
        for ticker, h in list(holdings.items()):
            cur_price = prices.loc[current_date, ticker]
            port_val += h['shares'] * cur_price
            if cur_price > h['highest_price']:
                h['highest_price'] = cur_price
            
            # Trailing stop loss check (if enabled)
            if stop_loss_pct:
                if cur_price < h['highest_price'] * (1.0 - stop_loss_pct):
                    # Trigger trailing stop
                    cash += h['shares'] * cur_price
                    del holdings[ticker]

        daily_values.append((current_date, port_val))

        # Rebalance
        if current_date in rebal_dates:
            # Momentum calculation using only data up to current_date
            history = prices.loc[:current_date]
            scores = {}
            for col in history.columns:
                if col == 'SPY':
                    continue
                series = history[col].dropna()
                if len(series) < 250:
                    continue
                
                c_now = series.iloc[-1]
                c_1m = series.iloc[-21] if len(series) >= 21 else series.iloc[0]
                c_6m = series.iloc[-126] if len(series) >= 126 else series.iloc[0]
                c_12m = series.iloc[-252] if len(series) >= 252 else series.iloc[0]

                # 12-1M and 6-1M academic momentum
                r_12_1 = (c_1m - c_12m) / c_12m
                r_6_1 = (c_1m - c_6m) / c_6m
                r_1m = (c_now - c_1m) / c_1m

                comp_ret = 0.50 * r_12_1 + 0.35 * r_6_1 + 0.15 * r_1m
                # Overbought spike dampener
                if r_1m > 0.25:
                    comp_ret *= 0.85

                sma_200 = series.tail(200).mean()
                # 200 SMA trend filter: penalize broken trend
                trend_mult = 1.0 if c_now >= sma_200 else 0.40

                ann_vol = float(series.pct_change().tail(126).std() * np.sqrt(252))
                if np.isnan(ann_vol) or ann_vol <= 0:
                    ann_vol = 0.25

                scores[col] = (comp_ret / max(0.12, ann_vol)) * trend_mult

            # Select top 10 momentum stocks
            ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:10]
            top_10 = set(t for t, _ in ranked)

            # Rebalance existing holdings: sell stocks that dropped below 200-SMA or out of top 20
            top_20 = set(t for t, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)[:20])
            for t in list(holdings.keys()):
                cur_price = prices.loc[current_date, t]
                sma_200 = history[t].tail(200).mean()
                if cur_price < sma_200 or t not in top_20:
                    cash += holdings[t]['shares'] * cur_price
                    del holdings[t]

            # Rebalance into candidates (max $5,000 per stock)
            new_candidates = [t for t in top_10 if t not in holdings]
            if new_candidates:
                capital_per_candidate = min(5000.0, cash / len(new_candidates))
                for t in new_candidates:
                    if cash < capital_per_candidate or capital_per_candidate < 100:
                        break
                    cur_price = prices.loc[current_date, t]
                    shares = capital_per_candidate / cur_price
                    holdings[t] = {'shares': shares, 'entry_price': cur_price, 'highest_price': cur_price}
                    cash -= shares * cur_price

    final_val = daily_values[-1][1]
    tot_ret = ((final_val - initial_cash) / initial_cash) * 100.0
    
    # Calculate Sharpe & Max Drawdown
    val_series = pd.Series([v for _, v in daily_values])
    daily_rets = val_series.pct_change().dropna()
    sharpe = (daily_rets.mean() / daily_rets.std()) * np.sqrt(252) if daily_rets.std() > 0 else 0.0

    peak = val_series.cummax()
    dd = (peak - val_series) / peak
    max_dd = dd.max() * 100.0

    return tot_ret, final_val, max_dd, sharpe

print("\n--- Walk-Forward Backtest Results (12-Month Period) ---")
print(f"SPY Buy & Hold Benchmark Return: {spy_cagr:+.2f}%")

ret_no_stop, fin_no_stop, dd_no_stop, sh_no_stop = simulate_strategy(stop_loss_pct=None)
print(f"1. Momentum (200-SMA Filter, No Trailing Stop): Return: {ret_no_stop:+.2f}%, Max DD: {dd_no_stop:.2f}%, Sharpe: {sh_no_stop:.2f}, Final: ${fin_no_stop:,.2f}")

ret_stop20, fin_stop20, dd_stop20, sh_stop20 = simulate_strategy(stop_loss_pct=0.20)
print(f"2. Momentum (200-SMA + 20% Trailing Stop):     Return: {ret_stop20:+.2f}%, Max DD: {dd_stop20:.2f}%, Sharpe: {sh_stop20:.2f}, Final: ${fin_stop20:,.2f}")

ret_stop25, fin_stop25, dd_stop25, sh_stop25 = simulate_strategy(stop_loss_pct=0.25)
print(f"3. Momentum (200-SMA + 25% Trailing Stop):     Return: {ret_stop25:+.2f}%, Max DD: {dd_stop25:.2f}%, Sharpe: {sh_stop25:.2f}, Final: ${fin_stop25:,.2f}")
