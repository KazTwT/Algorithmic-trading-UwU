# Momentum Calculator Comprehensive Investigation Report (Explorer 2)

## 1. Observation

Direct examination of `project-1/trading/services/momentum_calculator.py`, `historical_simulator.py`, `strategy_engine.py`, and `trading/models.py` reveals the following concrete facts, lines of code, and operational behaviors:

### A. Code Locations & Verbatim Code Analysis

1. **Mutual Infinite Recursion Bug (`RecursionError`) on Incomplete Data**:
   - Location: `trading/services/momentum_calculator.py:43-57` and `trading/services/momentum_calculator.py:228-238`
   - In `calculate_multi_strategy_momentum_for_stock`:
     ```python
     43: if len(price_list) < 40:
     44:     basic_mom = self.calculate_momentum_for_stock(stock, calculation_date)
     45:     if basic_mom is not None:
     46:         return { ... }
     47:     return None
     ```
   - In `calculate_momentum_for_stock`:
     ```python
     228: def calculate_momentum_for_stock(self, stock: Stock, calculation_date: datetime = None) -> Optional[Decimal]:
     234:     # Check if multi-strategy momentum is available
     235:     multi = self.calculate_multi_strategy_momentum_for_stock(stock, calculation_date)
     236:     if multi:
     237:         return multi["score"]
     ```
   - *Observation*: If a stock has `len(price_list) < 40`, `calculate_multi_strategy_momentum_for_stock` immediately delegates to `calculate_momentum_for_stock`, which immediately calls `calculate_multi_strategy_momentum_for_stock`. This executes an unchecked mutual infinite recursion resulting in `RecursionError: maximum recursion depth exceeded` whenever called directly on newly listed or thinly populated tickers (e.g. via `validate_momentum_calculation`, `views.py:265`, or `strategy_engine.py:122`).

2. **Pandas Up/Down Volume Filtering Bug (Wrong Lookback Slicing)**:
   - Location: `trading/services/momentum_calculator.py:182-185`
     ```python
     182: if n >= 20:
     183:     v_up = float(df.loc[df["close"] > df["close"].shift(1), "volume"].tail(20).sum())
     184:     v_dn = float(df.loc[df["close"] < df["close"].shift(1), "volume"].tail(20).sum())
     185:     if v_up > v_dn * 1.2: vol_score += 45
     ```
   - *Observation*: `df.loc[mask, "volume"]` filters the entire price dataframe first (e.g. 250+ bars) for all historical up-days, and `.tail(20)` takes the last 20 up-days across the entire history, rather than taking the last 20 trading days and summing up-days vs down-days within that 20-day window. If a stock is currently crashing and had 15 down days in the past 20 bars, `v_up.tail(20)` reaches back months to sum 20 green days from long ago, falsely reporting heavy volume accumulation (`vol_score += 45`) during an active selloff!
   - Compare with `historical_simulator.py:446-447`, which correctly bounds the index:
     ```python
     v_up = sum(volumes[k] for k in range(-19, 0) if closes[k] > closes[k-1])
     v_dn = sum(volumes[k] for k in range(-19, 0) if closes[k] < closes[k-1])
     ```

3. **Query Column Exclusion Omitting Highs (`high` is Always Missing)**:
   - Location: `trading/services/momentum_calculator.py:37-41` and `120-123`
     ```python
     37: prices_qs = (
     38:     stock.price_data.filter(date__lte=calculation_date)
     39:     .order_by("date")
     40:     .values("date", "close", "volume")
     41: )
     ...
     120: high_20d = float(df["high"].tail(20).max()) if "high" in df.columns and n >= 20 else float(df["close"].tail(20).max())
     121: is_breakout = (c_latest >= high_20d * 0.985) and (c_latest >= sma_20)
     ```
   - *Observation*: `values("date", "close", "volume")` on line 40 explicitly omits `"high"` and `"low"`. Therefore, `"high" in df.columns` is always `False`. The breakout calculation permanently falls back to `df["close"].tail(20).max()`. Because `c_latest` is itself in `tail(20)`, `c_latest >= high_20d * 0.985` triggers whenever the latest close is within 1.5% of its 20-day closing high, completely ignoring intraday resistance, upper wicks, and true intraday highs. In contrast, `historical_simulator.py:341,389,391` inspects `highs = [h[1]["high"] for h in history]` and requires `c_now >= high_20d`.

4. **Phantom Volatility Normalization (Unused `ann_vol`)**:
   - Location: `trading/services/momentum_calculator.py:28-32` and `91-96`
     ```python
     28: """
     29: Calculates institutional-grade quantitative momentum incorporating:
     30: 2. Volatility normalization (Sharpe-adjusted trend quality)
     ...
     91: vol_window = min(n, 126)
     92: ann_vol = float(df["return"].tail(vol_window).std() * np.sqrt(252))
     93: if np.isnan(ann_vol) or ann_vol <= 0:
     94:     ann_vol = 0.25
     ```
   - *Observation*: `ann_vol` is calculated and packaged into the return dict (`"volatility": Decimal(...)`), but in lines 131-203 (`final_score` computation), `ann_vol` is never used. There is zero volatility adjustment in `mom_score`, `rs_score`, `trend_score`, `vol_score`, `timing_score`, or the hard filters. A wildly erratic speculative stock with 150% annualized volatility receives the exact same momentum score as a smooth compounding institutional leader with 15% volatility.

5. **Phantom `composite_ret` and Unused `vol_5d`**:
   - Location: `trading/services/momentum_calculator.py:85-89` and `176`
     ```python
     85: composite_ret = 0.40 * r_12_1m + 0.30 * r_6_1m + 0.20 * r_3m + 0.10 * r_12m
     89: if r_1m > 0.25:
     90:     composite_ret *= 0.85
     ...
     176: vol_5d = float(df["volume"].tail(5).mean()) if n >= 5 else vol_now
     ```
   - *Observation*: `composite_ret` has an overbought dampener (`*= 0.85`), but `final_score` ignores `composite_ret` entirely and instead uses `mom_score` (lines 139-143). Line 176 computes `vol_5d`, which is never referenced again in the entire file.

6. **Scale Mismatch in Bulk Ranking (`calculate_momentum_scores_bulk`)**:
   - Location: `trading/services/momentum_calculator.py:350-369` vs `385-403`
     ```python
     350: score_val = multi["score"]  # Scale 0 to 100 (e.g., 75.5)
     ...
     386: momentum = Decimal(str((price_1m - price_12m) / price_12m))  # Raw decimal return (e.g., 0.25 for +25%)
     ...
     414: MomentumScore.calculate_quintiles_for_date(calculation_date)
     ```
   - *Observation*: Stocks with local price history get scores on a 0-100 scale, while stocks processed via API fallback get raw 12-1m percentage returns (typically between -0.50 and +1.50). When ranked together in `calculate_quintiles_for_date`, all API stocks are placed in quintile 5 regardless of stellar momentum because 1.20 < 25.0.

7. **Cutler's SMA-Based RSI vs Wilder's Smoothed RSI**:
   - Location: `trading/services/momentum_calculator.py:103-114`
     ```python
     104: delta = df["close"].diff()
     105: gain = delta.clip(lower=0)
     106: loss = -delta.clip(upper=0)
     107: avg_gain = float(gain.tail(14).mean()) if n >= 15 else 0.0
     108: avg_loss = float(loss.tail(14).mean()) if n >= 15 else 0.0
     ```
   - *Observation*: Uses simple rolling 14-day arithmetic average (Cutler's RSI). When a strong up-day falls off 14 days later, RSI experiences a sudden discontinuous cliff drop even if the price has been moving sideways or slightly up.

8. **Coarse Step Function in Relative Strength vs SPY**:
   - Location: `trading/services/momentum_calculator.py:159-163`
     ```python
     159: if rs_3m > 0.40: rs_score = 100.0
     160: elif rs_3m > 0.20: rs_score = 75.0
     161: elif rs_3m > 0.05: rs_score = 50.0
     162: elif rs_3m > 0.0: rs_score = 30.0
     163: else: rs_score = 0.0
     ```
   - *Observation*: A coarse discrete 5-step ladder. A stock with `rs_3m = 0.399` receives 75.0, while `rs_3m = 0.401` receives 100.0 (a 25-point jump from a 0.2% change). If `rs_3m = -0.0001`, it plummets to 0.0 (30-point cliff edge). Furthermore, it relies exclusively on a single 3-month window (`r_3m - spy_r3m`).

9. **Hardcoded Strategy Tags**:
   - Location: `trading/services/momentum_calculator.py:204-205`
     ```python
     204: is_dip_buy = False
     205: is_trend_leader = False
     ```
   - *Observation*: Flags are hardcoded to `False`, permanently incapacitating strategy attribution tags in `strategy_engine.py:255-258`.

10. **Oldest Date Selection in `_get_price_from_db`**:
    - Location: `trading/services/momentum_calculator.py:280-282`
      ```python
      280: price_data = (
      281:     stock.price_data.filter(date__gte=start_date, date__lte=end_date)
      282:     .order_by("date")
      283:     .first()
      284: )
      ```
    - *Observation*: `start_date = target_date - 7 days`. `.order_by("date").first()` selects the oldest price in the 14-day tolerance window (up to a full week before the intended date) rather than the closest available date.

11. **Discrepancy Between `momentum_calculator.py` and `historical_simulator.py`**:
    - `momentum_calculator.py:118,137`: Enforces `is_rolling_over = (c_latest < sma_20) and (r_1m < -0.02)` as a zero-score disqualifier.
    - `historical_simulator.py:405-414`: Does NOT contain `is_rolling_over` in its candidate filters (only checks `r_1m < -0.15`).
    - `historical_simulator.py:471`: Applies `final_score *= 1.15` when `market_is_strong_bull`, whereas `momentum_calculator.py` has no market regime multiplier.
    - Baseline backtest (`scratch/run_sim.py`) execution result:
      `Total Return: 540.35%`, `Max Drawdown: 18.06%`, `Win Rate: 62.50%`.

---

## 2. Logic Chain

From the observations above, the logical chain demonstrates why the current calculation suffers from drawdowns, noise, and signal distortion:

```
[Observation 4 & 5: ann_vol computed but ignored; no volatility adjustment in mom_score]
       │
       ▼
High-beta, erratic stocks with 100%+ volatility get top momentum scores equal to steady institutional winners.
       │
       ▼
When market turns or momentum exhausts, these high-volatility positions plunge 30-50%, producing the observed 18.06% Max Drawdown.
       │
       ▼
Mega V4 requires volatility-adjusted momentum (Sharpe/Information-Ratio momentum) and trend linearity (R^2).
```

```
[Observation 2: v_up/v_dn sums last 20 up-days across all history instead of 20-day window]
       │
       ▼
During sharp distribution / markdown phases, crashing stocks with high historical volume still get +45 volume score.
       │
       ▼
Stocks actively being dumped by institutions slip through the volume filter and get purchased, generating immediate losses.
       │
       ▼
Mega V4 requires proper window slicing and Relative Volume (RVOL 5d / 20d) confirmation.
```

```
[Observation 8: Discrete step function in Relative Strength vs SPY (0, 30, 50, 75, 100)]
       │
       ▼
Boundary jitter causes erratic rank flipping: 0.1% price movement alters score by 25-30 points.
       │
       ▼
Causes turnover churn and ranks unstable borderline stocks above steady out的大盘 alpha generators.
       │
       ▼
Mega V4 requires continuous sigmoid or linear multi-horizon RS scoring.
```

```
[Observation 1: Mutual recursion between calculate_multi_strategy_momentum and calculate_momentum_for_stock]
       │
       ▼
Calling calculate_momentum_for_stock on any stock with < 40 prices triggers RecursionError crash.
       │
       ▼
Fatal production vulnerability for live trading daemon (`autotrader.py`) when new IPOs or newly added tickers enter universe.
```

```
[Observation 3: Exclusion of 'high' from values query forces close-only breakout checks]
       │
       ▼
Breakout detector cannot see intraday reversals, failed tests of highs, or upper wicks.
       │
       ▼
Entries trigger on false breakouts right at the top of closing spikes.
       │
       ▼
Mega V4 requires true high/low extraction and Volatility Contraction Pattern (VCP) filters before breakout.
```

---

## 3. Caveats

1. **Backtest Data Limitations**: The local SQLite database contains historical daily price bars for the tracked S&P 500 universe. Intraday tick data is not available; all indicators operate on daily OHLCV bars.
2. **Execution Independence**: Explorer 2 is strictly a read-only survey. Source code modifications must be enacted by the implementing agents and tested against the 540.35% / 18.06% baseline.
3. **API vs Local Mode**: In offline backtesting, local database records are used. In live trading mode with API fallbacks, API payload structures differ from local queryset fields.

---

## 4. Conclusion & Concrete Mathematical Additions for Mega V4

To elevate the strategy beyond Mega V3 (targeting >600% Total Return, <12% Max Drawdown, and >68% Win Rate), the following concrete mathematical improvements must be implemented in `momentum_calculator.py` and synchronized with `historical_simulator.py`:

### Architectural & Mathematical Additions for Mega V4:

1. **Volatility-Adjusted Momentum (Trend Sharpe & Exponential Linearity $R^2$)**:
   - Instead of unadjusted raw returns $r_{6m}, r_{3m}$, define the Volatility-Normalized Return:
     $$\text{SharpeMom}_H = \frac{r_H}{\max(\sigma_{\text{ann}}, 0.15)}$$
   - Add **Exponential Regression Trend Linearity ($R^2$)**:
     Compute the linear regression of $\ln(\text{close}_t)$ over the last 63 trading days (3 months):
     $$\ln(P_t) = \alpha + \beta \cdot t + \epsilon_t, \quad R^2 = 1 - \frac{\sum \epsilon_t^2}{\sum (\ln(P_t) - \overline{\ln P})^2}$$
     $$\text{TrendQuality} = R^2 \times \max(0, \beta \times 252)$$
     - Smooth compounders have $R^2 > 0.80$ (rewarded with high alpha).
     - Choppy, erratic lottery stocks have $R^2 < 0.40$ (heavily penalized, drastically lowering Max Drawdown).

2. **Trend Strength / Regime Filter (Wilder's ADX & Directional Movement)**:
   - Calculate True Range ($TR$), $+DM_{14}$, $-DM_{14}$, $+DI_{14}$, $-DI_{14}$, and $ADX(14)$:
     $$+DI = 100 \times \frac{EMA(+DM, 14)}{ATR(14)}, \quad -DI = 100 \times \frac{EMA(-DM, 14)}{ATR(14)}$$
     $$DX = 100 \times \frac{|+DI - -DI|}{+DI + -DI}, \quad ADX = EMA(DX, 14)$$
   - **Mega V4 Rule**: Only enter positions where $ADX \ge 22$ and $+DI > -DI$. In choppy consolidation ($ADX < 20$), momentum strategies fail; filtering them out suppresses whipsaws and false breakouts.

3. **Continuous Multi-Horizon Relative Strength vs SPY**:
   - Replace the discrete 5-step ladder with a multi-horizon continuous function:
     $$RS_{\text{composite}} = 0.50 \cdot (r_{3m} - spy_{3m}) + 0.35 \cdot (r_{6m} - spy_{6m}) + 0.15 \cdot (r_{1m} - spy_{1m})$$
     $$RS_{\text{score}} = \text{clip}\left(50.0 + (RS_{\text{composite}} \times 125.0), 0.0, 100.0\right)$$
   - Eliminates cliff-edge ranking instability and incorporates medium and short term relative strength.

4. **Correct Volume Slicing & Relative Volume (RVOL 5d/20d)**:
   - Fix the slicing bug: slice `df.tail(20)` first, then calculate $V_{\text{up}} / V_{\text{dn}}$:
     ```python
     df_tail = df.tail(20)
     up_mask = df_tail["close"] > df_tail["close"].shift(1)
     v_up = float(df_tail.loc[up_mask, "volume"].sum())
     v_dn = float(df_tail.loc[~up_mask, "volume"].sum())
     ```
   - Add Multi-Day Relative Volume ($\text{RVOL}_{5d}$):
     $$\text{RVOL}_{5d} = \frac{\text{Mean}(\text{Volume}_{5d})}{\text{Mean}(\text{Volume}_{20d})}$$
     $$\text{vol\_score} = 50 \times \min(1.0, \frac{\text{RVOL}_{5d}}{1.20}) + 50 \times \min(1.0, \frac{v_{\text{up}}}{v_{\text{dn}} + 1e-6})$$

5. **True High/Low Database Fetching & Volatility Contraction Pattern (VCP)**:
   - Update query on line 40:
     `values("date", "open", "high", "low", "close", "volume")`
   - Breakout requires surpassing true intraday 20-day high:
     `high_20d = float(df["high"].tail(20).max())`
     `is_breakout = (c_latest >= high_20d) and (vol_ratio >= 1.25)`
   - Add Volatility Contraction Pattern (VCP):
     $$\text{VCP\_Ratio} = \frac{ATR(5)}{ATR(20)}$$
     If $\text{VCP\_Ratio} \le 0.85$, volatility has compressed prior to the breakout, providing the highest probability entry with minimal stop-out risk.

6. **Fix Infinite Recursion Bug**:
   - In `calculate_multi_strategy_momentum_for_stock`, when `len(price_list) < 40`, call a private non-recursive helper `self._calculate_basic_12_1_momentum(stock, calculation_date)` instead of `self.calculate_momentum_for_stock()`.

7. **Harmonize `momentum_calculator.py` and `historical_simulator.py`**:
   - Both modules must share the exact same scoring math, filters, and market regime multipliers so simulator backtests directly reflect live execution rankings.

---

## 5. Verification Method

To independently verify the observations, bugs, and proposed additions:

1. **Verify Infinite Recursion Bug**:
   Inspect `trading/services/momentum_calculator.py:44` and `235`. Notice circular dependency between `calculate_multi_strategy_momentum_for_stock` and `calculate_momentum_for_stock`.
   Run isolated Python command:
   ```powershell
   .venv\Scripts\python.exe -c "import django; django.setup(); from trading.services.momentum_calculator import get_momentum_calculator; from trading.models import Stock; calc = get_momentum_calculator(); s = Stock.objects.create(ticker='TEST_REC', name='Test'); print(calc.calculate_momentum_for_stock(s))"
   ```
   (Will hit `RecursionError` unless handled).

2. **Verify Pandas Volume Slicing Bug**:
   Inspect `trading/services/momentum_calculator.py:183`. Observe that `.tail(20)` is applied to the filtered Series rather than the DataFrame prior to filtering.

3. **Verify Baseline Simulation Results**:
   Execute:
   ```powershell
   .venv\Scripts\python.exe scratch\run_sim.py
   ```
   Expected baseline output:
   `Total Return: 540.35%`, `Max Drawdown: 18.06%`, `Win Rate: 62.50%`.

4. **Invalidation Conditions**:
   - If `composite_ret` or `ann_vol` can be shown to influence `final_score` in lines 131-203, Observation 4/5 is invalidated.
   - If `df["high"]` is present in `prices_qs.values("date", "close", "volume")`, Observation 3 is invalidated.
