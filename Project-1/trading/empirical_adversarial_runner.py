import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import django
import json
from datetime import date

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "momentum_trader.settings")
django.setup()

from trading.services.historical_simulator import HistoricalSimulator
from trading.models import Stock, PriceData


def run_empirical_investigation():
    results = {}

    # 1. Standard Benchmark Run (100k capital, 5 positions, 252 days)
    sim = HistoricalSimulator(
        initial_capital=100000.0,
        max_positions=5,
        stop_loss_pct=4.5,
        profit_target_pct=12.0,
        strategy_type="mega",
    )
    start_d = date(2025, 1, 1)
    res = sim.run_simulation(start_date=start_d, duration_days=252)

    equity_curve = res["equity_curve"]
    cash_series = [e["cash"] for e in equity_curve]
    equity_series = [e["equity"] for e in equity_curve]

    min_cash = min(cash_series)
    max_cash = max(cash_series)
    neg_cash_days = sum(1 for c in cash_series if c < 0)

    min_equity = min(equity_series)
    max_equity = max(equity_series)
    neg_equity_days = sum(1 for eq in equity_series if eq < 0)

    # Compute daily leverage and regime
    # Fetch SPY prices to reconstruct market regime per day
    spy_stock = Stock.objects.filter(ticker="SPY").first()
    spy_prices = {}
    if spy_stock:
        rows = PriceData.objects.filter(stock=spy_stock).values("date", "close")
        spy_prices = {r["date"]: float(r["close"]) for r in rows}

    leverage_data = []
    max_lev_strong_bull = 0.0
    max_lev_regular = 0.0
    regime_lev_breaches_13 = []
    regime_lev_breaches_10 = []

    for e in equity_curve:
        cur_d = date.fromisoformat(e["date"])
        eq = e["equity"]
        c = e["cash"]
        pos_val = eq - c
        leverage = (pos_val / eq) if eq > 0 else 0.0

        # SPY regime reconstruction
        spy_hist = [p for d, p in spy_prices.items() if d <= cur_d]
        market_regime = "STRONG_BULL"
        if len(spy_hist) >= 50:
            spy_sma50 = sum(spy_hist[-50:]) / 50.0
            spy_sma20 = sum(spy_hist[-20:]) / 20.0
            spy_now = spy_hist[-1]
            market_is_bullish = spy_now >= spy_sma50
            market_is_strong_bull = spy_now >= spy_sma20 and spy_now >= spy_sma50
            if market_is_strong_bull:
                market_regime = "STRONG_BULL"
            elif market_is_bullish:
                market_regime = "CHOPPY_BULL"
            else:
                market_regime = "BEAR"

        if market_regime == "STRONG_BULL":
            if leverage > max_lev_strong_bull:
                max_lev_strong_bull = leverage
            if leverage > 1.3001:
                regime_lev_breaches_13.append((e["date"], leverage, market_regime, c, eq))
        else:
            if leverage > max_lev_regular:
                max_lev_regular = leverage
            if leverage > 1.0001:
                regime_lev_breaches_10.append((e["date"], leverage, market_regime, c, eq))

        leverage_data.append({
            "date": e["date"],
            "cash": c,
            "equity": eq,
            "pos_val": pos_val,
            "leverage": round(leverage, 4),
            "regime": market_regime,
        })

    results["standard_run"] = {
        "initial_capital": 100000.0,
        "final_equity": res["final_equity"],
        "total_return_pct": res["total_return_pct"],
        "max_drawdown_pct": res["max_drawdown_pct"],
        "win_rate_pct": res["win_rate_pct"],
        "sharpe_ratio": res["sharpe_ratio"],
        "profit_factor": res["profit_factor"],
        "total_trades": res["total_trades"],
        "min_cash": round(min_cash, 2),
        "max_cash": round(max_cash, 2),
        "neg_cash_days": neg_cash_days,
        "total_days": len(equity_curve),
        "min_equity": round(min_equity, 2),
        "neg_equity_days": neg_equity_days,
        "max_lev_strong_bull": round(max_lev_strong_bull, 4),
        "max_lev_regular": round(max_lev_regular, 4),
        "breaches_over_13_strong_bull_count": len(regime_lev_breaches_13),
        "breaches_over_10_regular_count": len(regime_lev_breaches_10),
        "sample_regular_breaches": regime_lev_breaches_10[:5],
    }

    # 2. Parameter Extremes Tests
    extremes = [
        {"initial_capital": 1000.0, "max_positions": 5, "label": "low_cap_default_pos"},
        {"initial_capital": 1000.0, "max_positions": 1, "label": "low_cap_single_pos"},
        {"initial_capital": 1000.0, "max_positions": 20, "label": "low_cap_twenty_pos"},
        {"initial_capital": 100000.0, "max_positions": 1, "label": "normal_cap_single_pos"},
        {"initial_capital": 100000.0, "max_positions": 20, "label": "normal_cap_twenty_pos"},
    ]

    results["extremes"] = {}
    for p in extremes:
        try:
            s = HistoricalSimulator(
                initial_capital=p["initial_capital"],
                max_positions=p["max_positions"],
                stop_loss_pct=4.5,
                profit_target_pct=12.0,
                strategy_type="mega",
            )
            out = s.run_simulation(start_date=start_d, duration_days=252)
            results["extremes"][p["label"]] = {
                "initial_capital": p["initial_capital"],
                "max_positions": p["max_positions"],
                "final_equity": out["final_equity"],
                "total_return_pct": out["total_return_pct"],
                "max_drawdown_pct": out["max_drawdown_pct"],
                "total_trades": out["total_trades"],
                "win_rate_pct": out["win_rate_pct"],
                "sharpe_ratio": out["sharpe_ratio"],
                "error": None,
            }
        except Exception as ex:
            results["extremes"][p["label"]] = {
                "initial_capital": p["initial_capital"],
                "max_positions": p["max_positions"],
                "error": str(ex),
            }

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    run_empirical_investigation()
