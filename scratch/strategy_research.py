import os
import sys
import django
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
import math
import random
from datetime import date, timedelta
import numpy as np

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'momentum_trader.settings')
django.setup()

from trading.models import Stock, PriceData

# Preload price data into memory
all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
stocks = list(Stock.objects.filter(is_active=True))
stock_ids = [s.id for s in stocks]
stock_map = {s.id: s for s in stocks}

price_rows = PriceData.objects.filter(
    stock_id__in=stock_ids,
).values("stock_id", "date", "open_price", "high", "low", "close", "volume")

stock_prices = {}
for row in price_rows:
    sid = row["stock_id"]
    d = row["date"]
    if sid not in stock_prices:
        stock_prices[sid] = {}
    stock_prices[sid][d] = {
        "close": float(row["close"]),
        "open": float(row["open_price"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "volume": int(row["volume"]),
    }

spy_stock = Stock.objects.filter(ticker="SPY").first()
spy_prices = stock_prices.get(spy_stock.id, {}) if spy_stock else {}

print(f"Loaded {len(all_dates)} dates and {len(stock_prices)} stocks.")

def backtest_strategy(start_date, duration_days=60, stop_loss_pct=0.045, profit_target_pct=0.12, trailing_stop_pct=0.04, min_rsi=35, max_rsi=65, use_market_filter=True):
    sim_dates = [d for d in all_dates if d >= start_date][:duration_days]
    if len(sim_dates) < duration_days:
        return None
    
    initial_cash = 100000.0
    cash = initial_cash
    positions = {}
    trade_log = []
    equity_curve = []
    peak_equity = initial_cash
    max_drawdown = 0.0

    for current_date in sim_dates:
        # Market regime check
        market_is_bullish = True
        if use_market_filter and spy_prices:
            spy_history = [bar["close"] for d, bar in spy_prices.items() if d <= current_date]
            if len(spy_history) >= 50:
                spy_sma50 = sum(spy_history[-50:]) / 50.0
                market_is_bullish = spy_history[-1] >= spy_sma50

        # Check exits
        stocks_to_exit = []
        for sid, pos in positions.items():
            bar = stock_prices.get(sid, {}).get(current_date)
            if not bar:
                continue
            curr_close = bar["close"]
            pos["last_price"] = curr_close
            if curr_close > pos["peak_price"]:
                pos["peak_price"] = curr_close
            
            pnl_pct = (curr_close - pos["avg_price"]) / pos["avg_price"]
            dd_from_peak = (pos["peak_price"] - curr_close) / pos["peak_price"] if pos["peak_price"] > 0 else 0.0

            # Exit rules:
            if pnl_pct <= -stop_loss_pct:
                stocks_to_exit.append((sid, "Stop Loss", curr_close))
            elif pnl_pct >= profit_target_pct:
                stocks_to_exit.append((sid, "Target Hit", curr_close))
            elif pnl_pct >= 0.04 and dd_from_peak >= trailing_stop_pct:
                stocks_to_exit.append((sid, "Trailing Stop", curr_close))

        for sid, reason, exit_price in stocks_to_exit:
            pos = positions.pop(sid)
            proceeds = pos["shares"] * exit_price
            cash += proceeds
            gain = proceeds - (pos["shares"] * pos["avg_price"])
            gain_pct = (exit_price - pos["avg_price"]) / pos["avg_price"]
            trade_log.append({
                "ticker": pos["ticker"],
                "gain": gain,
                "gain_pct": gain_pct,
                "is_win": gain > 0,
                "reason": reason
            })

        # Entries (only if market is bullish)
        if market_is_bullish and len(positions) < 10 and cash >= 1000.0:
            candidates = []
            for sid, s in stock_map.items():
                if sid in positions:
                    continue
                history = [(d, b["close"]) for d, b in stock_prices.get(sid, {}).items() if d <= current_date]
                if len(history) < 60:
                    continue
                history.sort(key=lambda x: x[0])
                closes = [h[1] for h in history]
                c_now = closes[-1]
                c_20 = closes[-20] if len(closes) >= 20 else closes[0]
                c_60 = closes[-60] if len(closes) >= 60 else closes[0]

                sma_20 = sum(closes[-20:]) / 20.0
                sma_50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else sma_20

                # Must be in medium-term uptrend: price > sma_50
                if c_now < sma_50:
                    continue

                # 14-day RSI calculation
                diffs = [closes[i] - closes[i-1] for i in range(-14, 0)]
                gains = [d for d in diffs if d > 0]
                losses = [abs(d) for d in diffs if d < 0]
                avg_gain = sum(gains) / 14.0 if gains else 0.0001
                avg_loss = sum(losses) / 14.0 if losses else 0.0001
                rs = avg_gain / avg_loss
                rsi = 100.0 - (100.0 / (1.0 + rs))

                # Pullback entry: Not overbought!
                if not (min_rsi <= rsi <= max_rsi):
                    continue

                # Price is close to 20 SMA (within 0% to 4% above it - NOT extended)
                pct_above_sma20 = (c_now - sma_20) / sma_20
                if not (-0.01 <= pct_above_sma20 <= 0.05):
                    continue

                # Momentum score: strong 3-month trend
                m_score = (c_now - c_60) / c_60
                if m_score > 0.05:
                    candidates.append((sid, s.ticker, m_score, c_now))

            candidates.sort(key=lambda x: x[2], reverse=True)
            open_slots = 10 - len(positions)
            for sid, ticker, score, buy_price in candidates[:open_slots]:
                alloc = min(5000.0, cash)
                if alloc < 500.0:
                    break
                shares = int(math.floor(alloc / buy_price))
                if shares <= 0:
                    continue
                cost = shares * buy_price
                cash -= cost
                positions[sid] = {
                    "shares": shares,
                    "avg_price": buy_price,
                    "peak_price": buy_price,
                    "last_price": buy_price,
                    "ticker": ticker
                }

        open_val = sum(pos["shares"] * pos["last_price"] for pos in positions.values())
        tot_eq = cash + open_val
        equity_curve.append(tot_eq)
        peak_equity = max(peak_equity, tot_eq)
        dd = (peak_equity - tot_eq) / peak_equity
        max_drawdown = max(max_drawdown, dd)

    final_eq = equity_curve[-1] if equity_curve else initial_cash
    tot_ret = ((final_eq - initial_cash) / initial_cash) * 100.0
    wins = [t for t in trade_log if t["is_win"]]
    win_rate = (len(wins) / len(trade_log) * 100.0) if trade_log else 0.0
    gross_win = sum(t["gain"] for t in wins)
    losses = [t for t in trade_log if not t["is_win"]]
    gross_loss = abs(sum(t["gain"] for t in losses))
    pf = (gross_win / gross_loss) if gross_loss > 0 else 99.0
    
    return {
        "final_equity": final_eq,
        "total_return_pct": tot_ret,
        "win_rate": win_rate,
        "trades": len(trade_log),
        "profit_factor": pf,
        "max_drawdown_pct": max_drawdown * 100.0
    }

# Run across 15 different start dates spread across the dataset
test_dates = all_dates[100:len(all_dates)-70:20]
print(f"Testing {len(test_dates)} historical dates...")
results = []
for d in test_dates:
    res = backtest_strategy(d)
    if res:
        results.append(res)
        print(f"Date: {d} | Return: {res['total_return_pct']:+.2f}% | Win Rate: {res['win_rate']:.1f}% | Trades: {res['trades']} | PF: {res['profit_factor']:.2f} | DD: {res['max_drawdown_pct']:.2f}%")

avg_ret = np.mean([r['total_return_pct'] for r in results])
avg_win = np.mean([r['win_rate'] for r in results])
pos_returns = sum(1 for r in results if r['total_return_pct'] > 0)
print(f"\nOVERALL SUMMARY:")
print(f"Profitable Windows: {pos_returns}/{len(results)} ({pos_returns/len(results)*100:.1f}%)")
print(f"Average Return: {avg_ret:+.2f}%")
print(f"Average Win Rate: {avg_win:.1f}%")
