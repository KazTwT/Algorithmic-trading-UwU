"""Run a reproducible V7 historical backtest on the local price database.

Runs ``HistoricalSimulator(strategy_type="v7")`` over several rolling windows
and reports aggregate return, alpha, profit factor, win rate and drawdown.

Synthetic/UAT tickers (anything not in the bundled S&P 500 list or the known
benchmarks) are excluded and restored automatically, so the benchmark reflects
a tradable universe rather than test fixtures.

Usage:
    python manage.py v7_backtest
    python manage.py v7_backtest --windows 8 --duration 120 --json-path out.json
"""

import json
from datetime import date

from django.core.management.base import BaseCommand

from trading.models import Stock
from trading.services.historical_simulator import HistoricalSimulator
from trading.services.sp500_constituents import SP500_CONSTITUENTS

REAL_TICKERS = set(SP500_CONSTITUENTS) | {"SPY", "QQQ", "IWM", "DIA"}
DEFAULT_STARTS = [
    date(2025, 2, 3),
    date(2025, 5, 1),
    date(2025, 8, 1),
    date(2025, 11, 3),
    date(2026, 2, 2),
    date(2026, 5, 1),
    date(2025, 3, 3),
    date(2025, 9, 2),
]


class Command(BaseCommand):
    help = "Backtest Strategy V7 on local historical price data."

    def add_arguments(self, parser):
        parser.add_argument("--windows", type=int, default=6, help="Number of windows to run.")
        parser.add_argument("--duration", type=int, default=120, help="Trading days per window.")
        parser.add_argument("--capital", type=float, default=100000.0, help="Starting capital.")
        parser.add_argument("--max-positions", type=int, default=20, help="Target open positions.")
        parser.add_argument(
            "--include-synthetic",
            action="store_true",
            help="Include tickers outside the bundled S&P 500 list (test fixtures).",
        )
        parser.add_argument("--json-path", default="", help="Optional path to write full results as JSON.")

    def handle(self, *args, **options):
        deactivated = []
        if not options["include_synthetic"]:
            deactivated = list(
                Stock.objects.filter(is_active=True)
                .exclude(ticker__in=REAL_TICKERS)
                .values_list("id", flat=True)
            )
            Stock.objects.filter(id__in=deactivated).update(is_active=False)

        try:
            results = []
            for start in DEFAULT_STARTS[: options["windows"]]:
                sim = HistoricalSimulator(
                    initial_capital=options["capital"],
                    max_capital_per_stock=options["capital"] * 0.30,
                    stop_loss_pct=5.0,
                    profit_target_pct=12.0,
                    trailing_stop_pct=3.5,
                    max_positions=options["max_positions"],
                    strategy_type="v7",
                )
                try:
                    res = sim.run_simulation(
                        start, duration_days=options["duration"], rebalance_interval_days=5
                    )
                except Exception as exc:  # noqa: BLE001
                    self.stdout.write(self.style.WARNING(f"Window {start} skipped: {exc}"))
                    continue
                results.append(
                    {
                        "start": res["start_date"],
                        "end": res["end_date"],
                        "return_pct": res["total_return_pct"],
                        "benchmark_pct": res["benchmark_return_pct"],
                        "alpha_pct": res["alpha_pct"],
                        "trades": res["total_trades"],
                        "win_rate": res["win_rate_pct"],
                        "profit_factor": res["profit_factor"],
                        "max_dd": res["max_drawdown_pct"],
                        "sharpe": res["sharpe_ratio"],
                        "expectancy": res["expectancy_usd"],
                        "full": res,
                    }
                )
        finally:
            Stock.objects.filter(id__in=deactivated).update(is_active=True)

        if not results:
            self.stdout.write(self.style.ERROR("No windows could be simulated (missing price data)."))
            return

        n = len(results)
        agg = {
            "windows": n,
            "mean_return_pct": round(sum(r["return_pct"] for r in results) / n, 2),
            "median_return_pct": round(sorted(r["return_pct"] for r in results)[n // 2], 2),
            "mean_alpha_pct": round(sum(r["alpha_pct"] for r in results) / n, 2),
            "mean_win_rate": round(sum(r["win_rate"] for r in results) / n, 1),
            "mean_profit_factor": round(sum(r["profit_factor"] for r in results) / n, 2),
            "mean_max_dd": round(sum(r["max_dd"] for r in results) / n, 2),
            "worst_max_dd": round(max(r["max_dd"] for r in results), 2),
            "mean_sharpe": round(sum(r["sharpe"] for r in results) / n, 2),
            "total_trades": sum(r["trades"] for r in results),
        }

        self.stdout.write("")
        self.stdout.write(f"{'Window':<12}{'Return':>10}{'SPY':>10}{'Alpha':>10}{'Trades':>8}{'Win%':>8}{'PF':>7}{'MaxDD':>9}")
        for r in results:
            self.stdout.write(
                f"{r['start']:<12}{r['return_pct']:>9.2f}%{r['benchmark_pct']:>9.2f}%"
                f"{r['alpha_pct']:>9.2f}%{r['trades']:>8}{r['win_rate']:>7.1f}%"
                f"{r['profit_factor']:>7.2f}{r['max_dd']:>8.2f}%"
            )
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Aggregate"))
        for key, value in agg.items():
            self.stdout.write(f"  {key:<22}{value}")

        if options["json_path"]:
            payload = {"aggregate": agg, "windows": [{k: v for k, v in r.items() if k != "full"} for r in results]}
            with open(options["json_path"], "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            self.stdout.write(self.style.NOTICE(f"Wrote {options['json_path']}"))
