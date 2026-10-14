"""
Management command to run a walk-forward backtest of the quantitative momentum strategy
against SPY buy-and-hold benchmark using historical PriceData stored in SQLite.
0 API calls, completely reproducible.
"""
from django.core.management.base import BaseCommand
from datetime import timedelta
from decimal import Decimal
import numpy as np
import pandas as pd

from trading.models import PriceData, Stock


class Command(BaseCommand):
    help = "Run walk-forward backtest of the quantitative momentum trading strategy"

    def add_arguments(self, parser):
        parser.add_argument(
            "--months",
            type=int,
            default=12,
            help="Number of months to backtest (default: 12)",
        )
        parser.add_argument(
            "--capital",
            type=float,
            default=25000.0,
            help="Initial portfolio capital (default: 25000)",
        )
        parser.add_argument(
            "--max-per-stock",
            type=float,
            default=5000.0,
            help="Maximum investment per individual stock (default: 5000)",
        )
        parser.add_argument(
            "--stop-loss",
            type=float,
            default=0.25,
            help="Catastrophic trailing stop-loss threshold (default: 0.25 / 25%%, 0 to disable)",
        )

    def handle(self, *args, **options):
        months_back = options["months"]
        initial_capital = float(options["capital"])
        max_per_stock = float(options["max_per_stock"])
        stop_pct = float(options["stop_loss"]) if options["stop_loss"] > 0 else None

        self.stdout.write(self.style.NOTICE("\n========================================================"))
        self.stdout.write(self.style.NOTICE(" Quantitative Momentum Walk-Forward Backtest Engine"))
        self.stdout.write(self.style.NOTICE(f" Period: {months_back} months | Starting Capital: ${initial_capital:,.2f} | Max/Stock: ${max_per_stock:,.2f}"))
        self.stdout.write(self.style.NOTICE("========================================================\n"))

        raw = list(PriceData.objects.all().values("date", "stock__ticker", "close"))
        if not raw:
            self.stdout.write(self.style.ERROR("No price data found in database. Run backfill first."))
            return

        df = pd.DataFrame(raw)
        df["close"] = df["close"].astype(float)
        prices = df.pivot(index="date", columns="stock__ticker", values="close").sort_index()
        prices = prices.ffill().bfill()

        all_dates = list(prices.index)
        days_count = int(months_back * 21) # ~21 trading days per month
        if len(all_dates) < days_count + 126:
            days_count = len(all_dates) - 126

        test_dates = all_dates[-days_count:]
        self.stdout.write(f"Testing across {len(test_dates)} trading days ({test_dates[0]} to {test_dates[-1]})\n")

        # SPY benchmark
        spy_start = prices.loc[test_dates[0], "SPY"] if "SPY" in prices.columns else prices.iloc[0, 0]
        spy_history = []
        for d in test_dates:
            cur_spy = prices.loc[d, "SPY"] if "SPY" in prices.columns else spy_start
            spy_history.append((d, initial_capital * (cur_spy / spy_start)))

        # Run momentum strategy simulation
        cash = initial_capital
        holdings = {}
        daily_values = []
        rebal_dates = set(test_dates[i] for i in range(0, len(test_dates), 21))

        for current_date in test_dates:
            # Mark to market
            port_val = cash
            for ticker, h in list(holdings.items()):
                cur_price = prices.loc[current_date, ticker]
                port_val += h["shares"] * cur_price
                if cur_price > h["highest"]:
                    h["highest"] = cur_price

                # Trailing stop loss check (if configured)
                if stop_pct:
                    if cur_price < h["highest"] * (1.0 - stop_pct):
                        cash += h["shares"] * cur_price
                        del holdings[ticker]

            daily_values.append((current_date, port_val))

            # Rebalance
            if current_date in rebal_dates:
                history = prices.loc[:current_date]
                scores = {}
                for col in history.columns:
                    if col == "SPY":
                        continue
                    series = history[col].dropna()
                    if len(series) < 126:
                        continue

                    c_now = series.iloc[-1]
                    c_1m = series.iloc[-21] if len(series) >= 21 else series.iloc[0]
                    c_6m = series.iloc[-126] if len(series) >= 126 else series.iloc[0]
                    c_12m = series.iloc[-252] if len(series) >= 252 else series.iloc[0]

                    r_12_1 = (c_1m - c_12m) / c_12m if c_12m > 0 else 0
                    r_6_1 = (c_1m - c_6m) / c_6m if c_6m > 0 else 0
                    r_1m = (c_now - c_1m) / c_1m if c_1m > 0 else 0

                    comp_ret = 0.50 * r_12_1 + 0.35 * r_6_1 + 0.15 * r_1m
                    if r_1m > 0.25:
                        comp_ret *= 0.85

                    sma_200 = series.tail(200).mean() if len(series) >= 200 else series.mean()
                    trend_mult = 1.0 if c_now >= sma_200 else 0.40

                    ann_vol = float(series.pct_change().tail(126).std() * np.sqrt(252))
                    if np.isnan(ann_vol) or ann_vol <= 0:
                        ann_vol = 0.25

                    scores[col] = (comp_ret / max(0.12, ann_vol)) * trend_mult

                ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:10]
                top_10 = set(t for t, _ in ranked)
                top_20 = set(t for t, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)[:20])

                # Sell holdings that dropped below 200 SMA or out of top 20
                for t in list(holdings.keys()):
                    cur_price = prices.loc[current_date, t]
                    sma_200 = history[t].tail(200).mean() if len(history[t]) >= 200 else history[t].mean()
                    if cur_price < sma_200 or t not in top_20:
                        cash += holdings[t]["shares"] * cur_price
                        del holdings[t]

                # Allocate available cash across top candidates
                new_candidates = [t for t in top_10 if t not in holdings]
                if new_candidates and cash > 200:
                    capital_per_candidate = min(max_per_stock, cash / len(new_candidates))
                    for t in new_candidates:
                        if cash < capital_per_candidate or capital_per_candidate < 50:
                            break
                        cur_price = prices.loc[current_date, t]
                        shares = capital_per_candidate / cur_price
                        holdings[t] = {"shares": shares, "entry": cur_price, "highest": cur_price}
                        cash -= shares * cur_price

        # Performance summary
        final_val = daily_values[-1][1]
        strategy_return = ((final_val - initial_capital) / initial_capital) * 100.0

        val_series = pd.Series([v for _, v in daily_values])
        daily_rets = val_series.pct_change().dropna()
        sharpe = (daily_rets.mean() / daily_rets.std()) * np.sqrt(252) if daily_rets.std() > 0 else 0.0

        peak = val_series.cummax()
        dd = (peak - val_series) / peak
        max_dd_pct = dd.max() * 100.0

        spy_final = spy_history[-1][1]
        spy_return = ((spy_final - initial_capital) / initial_capital) * 100.0
        spy_series = pd.Series([v for _, v in spy_history])
        spy_rets = spy_series.pct_change().dropna()
        spy_sharpe = (spy_rets.mean() / spy_rets.std()) * np.sqrt(252) if spy_rets.std() > 0 else 0.0
        spy_peak = spy_series.cummax()
        spy_dd = (spy_peak - spy_series) / spy_peak
        spy_max_dd_pct = spy_dd.max() * 100.0

        self.stdout.write(self.style.SUCCESS("Backtest Execution Completed!\n"))
        self.stdout.write("+-----------------------------------+--------------------+--------------------+")
        self.stdout.write("| Metric                            | Momentum Strategy  | SPY Benchmark      |")
        self.stdout.write("+-----------------------------------+--------------------+--------------------+")
        self.stdout.write(f"| Total Return                      | {strategy_return:>16.2f}% | {spy_return:>16.2f}% |")
        self.stdout.write(f"| Starting Capital                  | ${initial_capital:>15,.2f} | ${initial_capital:>15,.2f} |")
        self.stdout.write(f"| Final Capital                     | ${final_val:>15,.2f} | ${spy_final:>15,.2f} |")
        self.stdout.write(f"| Max Drawdown                      | {max_dd_pct:>16.2f}% | {spy_max_dd_pct:>16.2f}% |")
        self.stdout.write(f"| Annualized Sharpe Ratio           | {sharpe:>18.2f} | {spy_sharpe:>18.2f} |")
        self.stdout.write("+-----------------------------------+--------------------+--------------------+\n")
