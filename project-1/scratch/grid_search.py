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

all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
stocks = list(Stock.objects.filter(is_active=True))
stock_ids = [s.id for s in stocks]
stock_map = {s.id: s for s in stocks}

price_rows = PriceData.objects.filter(stock_id__in=stock_ids).values("stock_id", "date", "open_price", "high", "low", "close", "volume")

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

def test_config(sl, pt, trail, rsi_min=35, rsi_max=65, spy_ma=50):
    test_dates = all_dates[100:len(all_dates)-70:20]
    total_rets = []
    win_rates = []
    pfs = []
    dds = []
    
    for start_date in test_dates:
        sim_dates = [d for d in all_dates if d >= start_date][:60]
        if len(sim_dates) < 60:
            continue
        
        initial_cash = 100000.0
        cash = initial_cash
        positions = {}
        trade_log = []
        equity_curve = []
        peak_equity = initial_cash
        max_dd = 0.0

        for current_date in sim_dates:
            # Market regime
            market_ok = True
            if spy_prices:
                spy_hist = [b["close"] for d, b in spy_prices.items() if d <= current_date]
                if len(spy_hist) >= spy_ma:
                    spy_sma = sum(spy_hist[-spy_ma:]) / float(spy_ma)
                    market_ok = spy_hist[-1] >= spy_sma

            # Exits
            to_exit = []
            for sid, pos in positions.items():
                bar = stock_prices.get(sid, {}).get(current_date)
                if not bar: continue
                c = bar["close"]
                pos["last_price"] = c
                if c > pos["peak_price"]: pos["peak_price"] = c
                pnl = (c - pos["avg_price"]) / pos["avg_price"]
                dd_peak = (pos["peak_price"] - c) / pos["peak_price"] if pos["peak_price"] > 0 else 0.0

                if pnl <= -sl:
                    to_exit.append((sid, c))
                elif pnl >= pt:
                    to_exit.append((sid, c))
                elif pnl >= 0.035 and dd_peak >= trail:
                    to_exit.append((sid, c))

            for sid, exit_p in to_exit:
                pos = positions.pop(sid)
                proceeds = pos["shares"] * exit_p
                cash += proceeds
                g = proceeds - (pos["shares"] * pos["avg_price"])
                trade_log.append({"is_win": g > 0, "gain": g})

            # Entries
            if market_ok and len(positions) < 10 and cash >= 1000.0:
                cands = []
                for sid, s in stock_map.items():
                    if sid in positions: continue
                    hist = [(d, b["close"]) for d, b in stock_prices.get(sid, {}).items() if d <= current_date]
                    if len(hist) < 60: continue
                    hist.sort(key=lambda x: x[0])
                    closes = [h[1] for h in hist]
                    c_now = closes[-1]
                    c_60 = closes[-60] if len(closes) >= 60 else closes[0]
                    sma_20 = sum(closes[-20:]) / 20.0
                    sma_50 = sum(closes[-50:]) / 50.0 if len(closes) >= 50 else sma_20

                    if c_now < sma_50: continue

                    diffs = [closes[i] - closes[i-1] for i in range(-14, 0)]
                    gains = [d for d in diffs if d > 0]
                    losses = [abs(d) for d in diffs if d < 0]
                    rs = (sum(gains)/14.0) / (sum(losses)/14.0 or 0.0001)
                    rsi = 100.0 - (100.0 / (1.0 + rs))
                    if not (rsi_min <= rsi <= rsi_max): continue

                    pct_sma20 = (c_now - sma_20) / sma_20
                    if not (-0.01 <= pct_sma20 <= 0.06): continue

                    # 3-Month Momentum Score
                    score = (c_now - c_60) / c_60
                    if score > 0.05:
                        cands.append((sid, s.ticker, score, c_now))

                cands.sort(key=lambda x: x[2], reverse=True)
                for sid, ticker, score, buy_p in cands[:(10 - len(positions))]:
                    alloc = min(5000.0, cash)
                    if alloc < 500.0: break
                    shs = int(math.floor(alloc / buy_p))
                    if shs <= 0: continue
                    cash -= shs * buy_p
                    positions[sid] = {"shares": shs, "avg_price": buy_p, "peak_price": buy_p, "last_price": buy_p}

            tot_eq = cash + sum(pos["shares"] * pos["last_price"] for pos in positions.values())
            equity_curve.append(tot_eq)
            peak_equity = max(peak_equity, tot_eq)
            max_dd = max(max_dd, (peak_equity - tot_eq) / peak_equity)

        fin_eq = equity_curve[-1] if equity_curve else initial_cash
        ret = ((fin_eq - initial_cash) / initial_cash) * 100.0
        total_rets.append(ret)
        wins = [t for t in trade_log if t["is_win"]]
        win_rates.append(len(wins) / len(trade_log) * 100.0 if trade_log else 0.0)
        gw = sum(t["gain"] for t in wins)
        gl = abs(sum(t["gain"] for t in trade_log if not t["is_win"]))
        pfs.append(gw / gl if gl > 0 else 99.0)
        dds.append(max_dd * 100.0)

    win_windows = sum(1 for r in total_rets if r > 0)
    print(f"SL={sl*100:.1f}%, PT={pt*100:.1f}%, Trail={trail*100:.1f}%, SPY_MA={spy_ma} | Win Win: {win_windows}/{len(total_rets)} ({win_windows/len(total_rets)*100:.1f}%) | Avg Ret: {np.mean(total_rets):+.2f}% | WinRate: {np.mean(win_rates):.1f}% | PF: {np.mean(pfs):.2f} | MaxDD: {np.mean(dds):.2f}%")

print("Grid search across risk parameters:")
for sl in [0.035, 0.045, 0.055]:
    for pt in [0.10, 0.12, 0.15]:
        for trail in [0.03, 0.04]:
            test_config(sl, pt, trail)
