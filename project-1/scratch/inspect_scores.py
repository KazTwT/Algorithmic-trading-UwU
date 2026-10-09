import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock

# Let's inspect scores for all stocks on 2025-01-17
all_dates = list(PriceData.objects.values_list("date", flat=True).distinct().order_by("date"))
current_date = date(2025, 1, 17)

stocks = list(Stock.objects.filter(is_active=True).exclude(ticker="SPY"))
spy_stock = Stock.objects.filter(ticker="SPY").first()

spy_prices = list(PriceData.objects.filter(stock=spy_stock, date__lte=current_date).order_by("date").values_list("date", "close"))
spy_closes = [float(p[1]) for p in spy_prices]
spy_now = spy_closes[-1]
spy_sma50 = sum(spy_closes[-50:]) / 50.0
spy_sma20 = sum(spy_closes[-20:]) / 20.0
spy_r3m = (spy_now - spy_closes[-63]) / spy_closes[-63] if len(spy_closes) >= 63 else 0.0

print(f"SPY: now={spy_now:.2f}, sma20={spy_sma20:.2f}, sma50={spy_sma50:.2f}, r3m={spy_r3m:.2%}")

scores = []
for s in stocks:
    prices = list(PriceData.objects.filter(stock=s, date__lte=current_date).order_by("date").values("date", "close", "high", "low", "volume"))
    if len(prices) < 30: continue
    closes = [float(p["close"]) for p in prices]
    highs = [float(p["high"]) for p in prices]
    volumes = [int(p["volume"]) for p in prices]
    c_now = closes[-1]
    n = len(closes)
    
    c_5d = closes[-5] if n >= 5 else closes[0]
    c_10d = closes[-10] if n >= 10 else closes[0]
    c_1m = closes[-21] if n >= 21 else closes[0]
    c_2m = closes[-42] if n >= 42 else closes[0]
    c_3m = closes[-63] if n >= 63 else closes[0]
    c_6m = closes[-126] if n >= 126 else closes[0]
    c_12m = closes[-252] if n >= 252 else closes[0]

    r_5d = (c_now - c_5d) / c_5d if c_5d > 0 else 0.0
    r_10d = (c_now - c_10d) / c_10d if c_10d > 0 else 0.0
    r_1m = (c_now - c_1m) / c_1m if c_1m > 0 else 0.0
    r_2m = (c_now - c_2m) / c_2m if c_2m > 0 else 0.0
    r_3m = (c_now - c_3m) / c_3m if c_3m > 0 else 0.0
    r_6m = (c_now - c_6m) / c_6m if c_6m > 0 else 0.0
    r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0

    sma_10 = sum(closes[-10:]) / 10.0 if n >= 10 else c_now
    sma_20 = sum(closes[-20:]) / 20.0 if n >= 20 else c_now
    sma_50 = sum(closes[-50:]) / 50.0 if n >= 50 else sma_20
    sma_50_prev = sum(closes[-70:-20]) / 50.0 if n >= 70 else sma_50

    rsi = 50.0
    if n >= 15:
        diffs = [closes[i] - closes[i-1] for i in range(-14, 0)]
        gains_list = [d for d in diffs if d > 0]
        losses_list = [abs(d) for d in diffs if d < 0]
        avg_g = sum(gains_list) / 14.0 if gains_list else 0.0001
        avg_l = sum(losses_list) / 14.0 if losses_list else 0.0001
        rs = avg_g / avg_l
        rsi = 100.0 - (100.0 / (1.0 + rs))

    vol_now = volumes[-1] if volumes else 0
    vol_5d_avg = sum(volumes[-5:]) / 5.0 if len(volumes) >= 5 else vol_now
    vol_20d_avg = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else vol_now
    vol_ratio = vol_now / vol_20d_avg if vol_20d_avg > 0 else 1.0

    high_20d = max(highs[-20:]) if len(highs) >= 20 else max(highs)
    is_near_breakout = c_now >= high_20d * 0.98
    is_breakout = c_now >= high_20d

    if c_now < sma_50: continue
    if rsi > 80.0: continue
    if r_1m < -0.15: continue
    if c_now < 1.0: continue
    if sma_50 < sma_50_prev * 0.97 and r_6m < -0.05: continue

    m_6m = min(40.0, max(-10.0, r_6m * 50.0))
    m_12_1m = min(30.0, max(-10.0, r_12_1m * 30.0))
    m_3m = min(20.0, max(-10.0, r_3m * 40.0))
    m_1m = min(10.0, max(-10.0, r_1m * 30.0))
    mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)

    rs_3m = r_3m - spy_r3m
    if rs_3m > 0.40: rs_score = 100.0
    elif rs_3m > 0.20: rs_score = 75.0
    elif rs_3m > 0.05: rs_score = 50.0
    elif rs_3m > 0.0: rs_score = 30.0
    else: rs_score = 0.0

    trend_score = 0.0
    if c_now > sma_20: trend_score += 35
    if sma_20 > sma_50: trend_score += 35
    if sma_50 >= sma_50_prev: trend_score += 15
    if r_5d > 0: trend_score += 15

    vol_score = 0.0
    is_up_day = c_now >= closes[-2] if n >= 2 else True
    if vol_ratio > 1.5 and is_up_day: vol_score += 55
    elif vol_ratio > 1.2 and is_up_day: vol_score += 35
    elif vol_ratio > 1.0 and is_up_day: vol_score += 20
    if n >= 20:
        v_up = sum(volumes[k] for k in range(-19, 0) if closes[k] > closes[k-1])
        v_dn = sum(volumes[k] for k in range(-19, 0) if closes[k] < closes[k-1])
        if v_up > v_dn * 1.2: vol_score += 45
        elif v_up > v_dn: vol_score += 25
    vol_score = min(100.0, vol_score)

    s_breakout = 95.0 if (is_breakout and vol_ratio > 1.2) else (80.0 if is_breakout else (60.0 if is_near_breakout else 0.0))
    pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
    s_pullback = 75.0 if (-0.02 <= pct_from_sma20 <= 0.02 and r_3m > 0.15) else 0.0
    if s_pullback > 0 and 40 <= rsi <= 60: s_pullback += 20.0
    timing_score = max(s_breakout, s_pullback)
    if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)

    final = 0.35 * mom_score + 0.15 * rs_score + 0.20 * trend_score + 0.15 * vol_score + 0.15 * timing_score
    scores.append((s.ticker, final, mom_score, rs_score, trend_score, vol_score, timing_score, rsi, r_6m, r_3m, r_1m, n))

scores.sort(key=lambda x: x[1], reverse=True)
print(f"\nTop 10 candidates on 2025-01-17:")
print(f"{'Ticker':<6} | {'Final':<6} | {'Mom':<5} | {'RS':<5} | {'Trend':<5} | {'Vol':<5} | {'Time':<5} | {'RSI':<5} | {'R6M':<6} | {'R3M':<6} | {'Bars':<5}")
for sc in scores[:10]:
    print(f"{sc[0]:<6} | {sc[1]:5.1f} | {sc[2]:4.1f} | {sc[3]:4.1f} | {sc[4]:4.1f} | {sc[5]:4.1f} | {sc[6]:4.1f} | {sc[7]:4.1f} | {sc[8]:+5.1%} | {sc[9]:+5.1%} | {sc[11]:<5}")
