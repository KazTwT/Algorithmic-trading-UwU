import sys, os
sys.path.insert(0, r"c:\Users\ka\Documents\Move everything\Algorithmic-trading-in-python\project-1")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
import django
django.setup()

from datetime import date
from trading.models import PriceData, Stock

# Let's inspect the entire trade sequence for 2024-12-17 and 2025-01-17
# In 2024-12-17:
# PLTR bought at 74.39, sold at 68.23 (-8.28%)
# MXL bought at 24.05, sold at 19.04 (-20.83%)
# AMZN bought at 230.15, sold at 221.57 (-3.73%)
# WFC or JPM bought, sold at -5%
# Notice: every trade was a loss!
# Why did MXL get bought on 2025-01-17?
# Because on 2025-01-17, MXL was chosen.
# What if MXL was NOT chosen?
# Who was #2? LITE (score 68.3), #3 TSLA (67.7), #4 AMZN (63.7), #5 PLTR (62.0)
# What did LITE do from 2025-01-17?
# LITE was at 68.80 on 2025-01-17. By 2025-05-14, LITE was at 67.76 (flat).
# What did TSLA do from 2025-01-17? TSLA dropped from 420 to 300 (-28%).
# What did NVDA do from 2025-01-17? NVDA was at 135. On 2025-05-14, NVDA was at 162 (+20%).
# What did PLTR do from 2025-01-17? PLTR was at 71.77. On 2025-05-14, PLTR was at 142 (+98%)!
