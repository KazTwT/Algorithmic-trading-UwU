import os, sys, django
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()
from datetime import date
from trading.models import PriceData

all_dates = list(PriceData.objects.values_list('date', flat=True).distinct().order_by('date'))
test_starts = [all_dates[i] for i in range(50, len(all_dates) - 130, 20)]

with open('scratch/test_v3_candidate_scratch.py') as f:
    text = f.read()

# Replace scoring with:
old_scoring = """                        # --- COMPOSITE SCORING ENGINE V3 ---
                        # 1. Uncapped Momentum with 6M Alpha Horizon
                        m_6m = min(40.0, max(-10.0, r_6m * 50.0))
                        m_12_1m = min(30.0, max(-10.0, r_12_1m * 30.0))
                        m_3m = min(20.0, max(-10.0, r_3m * 40.0))
                        m_1m = min(10.0, max(-10.0, r_1m * 30.0))
                        mom_score = max(0.0, m_6m + m_12_1m + m_3m + m_1m)

                        # 2. Relative Strength vs SPY
                        rs_3m = r_3m - spy_r3m
                        rs_score = 100.0 if rs_3m > 0.40 else (75.0 if rs_3m > 0.20 else (50.0 if rs_3m > 0.05 else (30.0 if rs_3m > 0 else 0.0)))

                        # 3. Trend Alignment
                        trend_score = 0.0
                        if c_now > sma_20: trend_score += 35
                        if sma_20 > sma_50: trend_score += 35
                        if sma_50 >= sma_50_prev: trend_score += 15
                        if r_5d > 0: trend_score += 15

                        # 4. Directional Volume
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

                        # 5. Decoupled Timing
                        s_breakout = 95.0 if (is_breakout and vol_ratio > 1.2) else (80.0 if is_breakout else (60.0 if is_near_breakout else 0.0))
                        pct_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0.0
                        s_pullback = 75.0 if (-0.02 <= pct_sma20 <= 0.02 and r_3m > 0.15) else 0.0
                        if s_pullback > 0 and 40 <= rsi <= 60: s_pullback += 20.0

                        timing_score = max(s_breakout, s_pullback)
                        if r_1m > 0 and r_1m > (r_3m / 3.0): timing_score = min(100.0, timing_score + 10.0)

                        final_score = (
                            0.35 * mom_score +
                            0.15 * rs_score +
                            0.20 * trend_score +
                            0.15 * vol_score +
                            0.15 * timing_score
                        )"""

new_scoring = """                        # Dominant Core Momentum Formula
                        mom_score = 0.0
                        mom_score += min(50, max(-20, r_12_1m * 100))
                        mom_score += min(30, max(-10, r_3m * 100))
                        mom_score += min(20, max(-10, r_1m * 50))
                        mom_score = max(0, mom_score)

                        trend_score = 0.0
                        if c_now > sma_20: trend_score += 30
                        if c_now > sma_50: trend_score += 25
                        if sma_20 > sma_50: trend_score += 25
                        if r_5d > 0: trend_score += 10
                        if r_10d > 0: trend_score += 10

                        vol_score = 0.0
                        vol_now = volumes[-1] if volumes else 0
                        vol_5d_avg = sum(volumes[-5:]) / 5.0 if len(volumes) >= 5 else vol_now
                        vol_20d_avg = sum(volumes[-20:]) / 20.0 if len(volumes) >= 20 else vol_now
                        vol_ratio = vol_now / vol_20d_avg if vol_20d_avg > 0 else 1.0
                        vol_5d_ratio = vol_5d_avg / vol_20d_avg if vol_20d_avg > 0 else 1.0
                        if vol_ratio > 1.5: vol_score += 50
                        elif vol_ratio > 1.2: vol_score += 30
                        if vol_5d_ratio > 1.2: vol_score += 30
                        if vol_now > vol_20d_avg: vol_score += 20
                        vol_score = min(100, vol_score)

                        timing_score = 0.0
                        pct_from_sma20 = (c_now - sma_20) / sma_20 if sma_20 > 0 else 0
                        if is_breakout and vol_ratio > 1.3: timing_score += 60
                        elif is_near_breakout: timing_score += 35
                        if -0.03 <= pct_from_sma20 <= 0.01 and r_12_1m > 0.10: timing_score += 40
                        if 35 <= rsi <= 55: timing_score += 20
                        elif 55 < rsi <= 65: timing_score += 10
                        if r_1m > 0 and r_1m > r_3m / 3: timing_score += 15
                        timing_score = min(100, timing_score)

                        final_score = (
                            0.40 * mom_score +
                            0.25 * trend_score +
                            0.15 * vol_score +
                            0.20 * timing_score
                        )"""

assert old_scoring in text, "old_scoring not found!"
text_mod = text.replace(old_scoring, new_scoring)

exec_globals = {}
exec(text_mod, exec_globals)
SimClass = exec_globals['MegaV3CandidateSimulator']

results = []
for sd in test_starts:
    if sd in [date(2024, 12, 17), date(2025, 1, 17)]: continue
    sim = SimClass(100000.0, 100000.0, 4.5, 999.0, 4.5, 10, 'mega', False)
    r = sim.run_simulation(sd, 120)
    results.append((sd, r['total_return_pct'], r['win_rate_pct'], r['max_drawdown_pct']))
    print(f"  {sd} -> {r['total_return_pct']:+7.2f}% | WR: {r['win_rate_pct']:.0f}% | DD: {r['max_drawdown_pct']:.1f}%")

avg_ret = sum(x[1] for x in results) / len(results)
min_ret = min(x[1] for x in results)
print("=" * 60)
print(f"ALL {len(results)} PERIODS: Avg={avg_ret:+.2f}%, Worst={min_ret:+.2f}%")
r_14 = [x[1] for x in results if x[0] != date(2025, 9, 9)]
print(f"14 BASELINE PERIODS: Avg={sum(r_14)/len(r_14):+.2f}%, Worst={min(r_14):+.2f}%")
print("=" * 60)
