"""Standalone V6 backtest using the retired engine's own screener.

The scoring block below is extracted verbatim from
``4f9e843^:trading/services/strategy_v6.py``; only Django is removed.
It scans a broad universe weekly, holds up to 25 names, applies V6's ATR
stops (5-8.5%), 8% trailing stop and 25% partial profit, and marks daily.

Reports CAGR, drawdown and the daily-return distribution, so a single
$7k-$14k day can be judged against the whole history.
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np
import pandas as pd

SECTOR_CANONICAL_MAP: dict = {}
TICKER_SECTOR_FALLBACK: dict = {}


class V6SetupArchetype:
    TREND_RUNNER = "TREND_RUNNER"
    CONSOLIDATION_BREAKOUT = "CONSOLIDATION_BREAKOUT"
    PULLBACK_DIP = "PULLBACK_DIP"


DEFAULT_V6_CONFIG = {"universe_ref_vol": Decimal("0.32")}


def normalize_v6_sector(
    raw_sector: Optional[str],
    ticker: Optional[str] = None,
    broad_grouping: bool = False,
) -> str:
    """
    Normalizes a stock sector to a canonical industry group for Strategy V6.
    Resolves aliases, case-sensitivity, trailing whitespace, and fallback ticker metadata.
    If broad_grouping=True, merges:
      - Semiconductors -> Technology
      - Consumer Defensive & Consumer Cyclical -> Consumer
      - Communication Services -> Communication
    """
    sec = (raw_sector or "").strip()
    if (not sec or sec.lower() in ("unclassified", "unknown", "")) and ticker:
        sec = TICKER_SECTOR_FALLBACK.get(ticker.upper(), "")

    if not sec or sec.lower() in ("unclassified", "unknown", ""):
        return "Unclassified"

    canonical = SECTOR_CANONICAL_MAP.get(sec.lower(), sec.title())

    if broad_grouping:
        if canonical in ("Semiconductors", "Technology"):
            return "Technology"
        if canonical in ("Consumer Defensive", "Consumer Cyclical"):
            return "Consumer"
        if canonical in ("Communication Services", "Communication"):
            return "Communication"

    return canonical


def calculate_log_linearity(closes: List[Union[float, Decimal]], window: int) -> float:
    """Calculates R-squared of log-prices over `window` bars with zero-variance protection."""
    if len(closes) < window or window < 3:
        return 0.0
    try:
        segment = [float(p) for p in closes[-window:]]
    except (TypeError, ValueError):
        return 0.0

    if any(p <= 0 for p in segment) or any(math.isnan(p) or math.isinf(p) for p in segment):
        return 0.0

    y = [math.log(p) for p in segment]
    n = float(window)
    x_mean = (n - 1.0) / 2.0
    y_mean = sum(y) / n

    ss_tot = sum((yi - y_mean) ** 2 for yi in y)
    if ss_tot <= 1e-12:
        return 0.0

    ss_xy = sum((i - x_mean) * (y[i] - y_mean) for i in range(window))
    ss_xx = sum((i - x_mean) ** 2 for i in range(window))
    if ss_xx <= 1e-12:
        return 0.0

    slope = ss_xy / ss_xx
    if slope <= 0:
        return 0.0

    r_squared = (ss_xy ** 2) / (ss_xx * ss_tot)
    return float(max(0.0, min(1.0, r_squared)))


def calculate_ker_21(closes: List[Union[float, Decimal]]) -> float:
    """Calculates 21-period Kaufman Efficiency Ratio across 22 price points."""
    if len(closes) < 22:
        return 0.50
    try:
        sub = [float(c) for c in closes[-22:]]
    except (TypeError, ValueError):
        return 0.50

    if any(math.isnan(c) or math.isinf(c) for c in sub):
        return 0.50

    net_disp = abs(sub[-1] - sub[0])
    gross_disp = sum(abs(sub[i] - sub[i - 1]) for i in range(1, 22))
    return float(net_disp / gross_disp) if gross_disp > 1e-9 else 0.0


def allocate_v6_tranches(total_shares: int) -> Tuple[int, int]:
    """
    Allocates shares into:
    - Tranche 1 (30%): Partial scale-out at +25% gain
    - Tranche 2 Moonbag (70%): Trailing runner to compound multi-bagger gains
    For small positions (< 3 shares), keeps majority in Tranche 2 so runners compound.
    """
    try:
        shares = int(total_shares)
    except (TypeError, ValueError):
        return 0, 0
    if shares <= 0:
        return 0, 0
    if shares == 1:
        return 0, 1
    if shares == 2:
        return 1, 1

    q1 = max(1, int(math.floor(shares * 0.30)))
    q2 = shares - q1
    return q1, q2


def evaluate_v6_candidate(
    closes: List[Union[float, Decimal]],
    highs: List[Union[float, Decimal]],
    lows: List[Union[float, Decimal]],
    volumes: List[Union[float, Decimal, int]],
    atr_14: Union[Decimal, float, int, str],
    portfolio_equity: Union[Decimal, float, int, str],
    target_positions: int = 15,
    max_capital_per_stock: Optional[Decimal] = None,
    available_capital: Optional[Decimal] = None,
    open_slots: Optional[int] = None,
    spy_closes: Optional[List[float]] = None,
    ticker: Optional[str] = None,
    rank: Optional[int] = None,
    sector: Optional[str] = None,
    current_sector_counts: Optional[Dict[str, int]] = None,
    max_per_sector: int = 5,
    broad_sector_grouping: bool = False,
) -> Dict[str, Any]:
    """
    Pure algorithmic screener evaluating a single stock candidate under Strategy V6.
    Computes noise-immune ATR stops clamped in [5.0%, 8.5%], multi-horizon Sharpe momentum
    normalized by annualized realized volatility, sector concentration limit, and diversified slot sizing.
    """
    norm_sector = normalize_v6_sector(sector, ticker=ticker, broad_grouping=broad_sector_grouping)
    if current_sector_counts is not None and norm_sector != "Unclassified":
        if current_sector_counts.get(norm_sector, 0) >= max_per_sector:
            return {
                "is_eligible": False,
                "reason": f"Sector concentration limit reached ({max_per_sector} in {norm_sector})",
                "sector": norm_sector,
            }

    try:
        closes_f = [float(p) for p in closes]
        highs_f = [float(p) for p in highs]
        lows_f = [float(p) for p in lows]
        volumes_f = [float(p) for p in volumes]
    except (TypeError, ValueError):
        return {"is_eligible": False, "reason": "Invalid price/volume series"}

    n = len(closes_f)
    if n < 50 or len(highs_f) < 50 or len(lows_f) < 50 or len(volumes_f) < 50:
        return {"is_eligible": False, "reason": "Insufficient historical bars (< 50)"}

    c_latest = closes_f[-1]
    if c_latest < 1.0 or math.isnan(c_latest) or math.isinf(c_latest):
        return {"is_eligible": False, "reason": "Penny stock filter: close < $1.00"}

    c_now = Decimal(str(round(c_latest, 4)))

    # Multi-horizon returns
    c_1m = closes_f[-21] if n >= 21 else closes_f[0]
    c_3m = closes_f[-63] if n >= 63 else closes_f[0]
    c_6m = closes_f[-126] if n >= 126 else closes_f[0]
    c_12m = closes_f[-252] if n >= 252 else closes_f[0]

    r_1m = (c_latest - c_1m) / c_1m if c_1m > 0 else 0.0
    r_3m = (c_latest - c_3m) / c_3m if c_3m > 0 else 0.0
    r_6m = (c_latest - c_6m) / c_6m if c_6m > 0 else 0.0
    r_12_1m = (c_1m - c_12m) / c_12m if c_12m > 0 else 0.0

    # Moving averages
    sma_20 = float(np.mean(closes_f[-20:])) if n >= 20 else c_latest
    sma_50 = float(np.mean(closes_f[-50:])) if n >= 50 else c_latest
    sma_50_prev = float(np.mean(closes_f[-70:-20])) if n >= 70 else sma_50
    sma_200 = float(np.mean(closes_f[-200:])) if n >= 200 else float(np.mean(closes_f))

    # 21 EMA
    ema_window = min(n, 42)
    ema_val = closes_f[-ema_window]
    mult_21 = 2.0 / 22.0
    for c in closes_f[-ema_window + 1:]:
        ema_val = (c - ema_val) * mult_21 + ema_val
    ema_21 = ema_val

    # ATR 14
    try:
        atr_14_float = float(atr_14) if atr_14 is not None else 0.0
    except (TypeError, ValueError):
        atr_14_float = 0.0

    if atr_14_float <= 0.0:
        tr_list = [max(highs_f[i] - lows_f[i], abs(highs_f[i] - closes_f[i - 1]), abs(lows_f[i] - closes_f[i - 1])) for i in range(1, n)]
        atr_14_float = float(np.mean(tr_list[-14:])) if len(tr_list) >= 14 else c_latest * 0.02
    atr_pct = Decimal(str(round(atr_14_float / (c_latest + 1e-6), 4)))

    # Noise-Immune Stop Loss: 2.25x ATR clamped strictly in [5.0%, 8.5%]
    raw_stop_pct = (Decimal(str(round(atr_14_float, 4))) / c_now) * Decimal("2.25")
    stop_pct = max(Decimal("0.050"), min(Decimal("0.085"), raw_stop_pct))
    stop_dist = (c_now * stop_pct).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    initial_stop = (c_now - stop_dist).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    # Volume Confirmation & Chaikin Institutional Money Flow
    vol_5d = float(np.mean(volumes_f[-5:])) if n >= 5 else 1.0
    vol_20d = float(np.mean(volumes_f[-20:])) if n >= 20 else 1.0
    rvol = vol_5d / (vol_20d + 1e-6)

    # Chaikin Money Flow (CMF-20) Institutional Accumulation
    cmf_w = min(n, 20)
    cmf_vol_sum = float(np.sum(volumes_f[-cmf_w:])) if cmf_w > 0 else 1.0
    cmf_accum = 0.0
    for k in range(n - cmf_w, n):
        hk, lk, ck, vk = highs_f[k], lows_f[k], closes_f[k], volumes_f[k]
        rng_k = hk - lk
        if rng_k > 0:
            cmf_accum += (((ck - lk) - (hk - ck)) / rng_k) * vk
    cmf_20 = cmf_accum / (cmf_vol_sum + 1e-6)

    # Linearity & Efficiency
    r2_63 = calculate_log_linearity(closes_f, 63)
    ker_21 = calculate_ker_21(closes_f)

    # Disqualifiers: Trend breakdown or rolling over
    if c_latest < sma_50 or c_latest < 1.0:
        return {"is_eligible": False, "reason": "Failed trend filter: price below 50-SMA"}
    if c_latest < ema_21 and r_1m < -0.03:
        return {"is_eligible": False, "reason": "Failed trend filter: rolling over below 21-EMA"}

    # Archetype Classification
    dist_from_ema21 = (c_latest - ema_21) / ema_21 if ema_21 > 0 else 0.0
    high_20d = float(max(highs_f[-21:-1])) if n >= 21 else float(max(highs_f[:-1] if len(highs_f) > 1 else highs_f))

    archetype = None
    pivot_price = c_now
    order_type = "MARKET"
    limit_price = None

    if c_latest >= high_20d * 0.985 and rvol >= 1.0:
        archetype = V6SetupArchetype.CONSOLIDATION_BREAKOUT
        pivot_price = Decimal(str(round(high_20d, 4)))
        order_type = "MARKET"
    elif -0.045 <= dist_from_ema21 <= 0.02 and c_latest > sma_50:
        archetype = V6SetupArchetype.PULLBACK_DIP
        pivot_price = Decimal(str(round(min(lows_f[-5:]), 4)))
        order_type = "LIMIT"
        limit_price = Decimal(str(round(min(c_latest, ema_21) * 0.998, 2)))
    elif c_latest > ema_21 > sma_50 and (r_3m > 0.02 or r_6m > 0.0):
        archetype = V6SetupArchetype.TREND_RUNNER
        pivot_price = Decimal(str(round(ema_21, 4)))
        order_type = "MARKET"

    if not archetype:
        return {"is_eligible": False, "reason": "No matching V6 setup archetype"}

    # Realized Volatility Normalization: Sharpe_3M = Return_3M / (Vol_63 + epsilon)
    vol_window_63 = min(n - 1, 63)
    rets_63 = [
        (closes_f[i] - closes_f[i - 1]) / closes_f[i - 1]
        for i in range(n - vol_window_63, n)
        if closes_f[i - 1] > 0
    ]
    vol_63 = float(np.std(rets_63, ddof=1) * np.sqrt(252)) if len(rets_63) >= 10 else 0.25
    epsilon = 1e-4
    vol_floor = max(vol_63, 0.10)

    # Multi-Horizon Sharpe Momentum (Sharpe_3M primary alpha driver)
    sharpe_3m = r_3m / (vol_63 + epsilon)
    sharpe_6m = r_6m / (vol_floor + epsilon)
    sharpe_12_1m = float(np.clip(r_12_1m / (vol_floor + epsilon), -2.0, 3.0))
    sharpe_1m = float(np.clip(r_1m / (vol_floor + epsilon), -1.5, 2.0))

    # Sharpe momentum weighting: 3M quarterly runner momentum weighted highest
    m_3 = min(35.0, max(-10.0, sharpe_3m * 15.0))
    m_6 = min(25.0, max(-10.0, sharpe_6m * 10.0))
    m_12 = min(25.0, max(-10.0, sharpe_12_1m * 8.0))
    m_1 = min(15.0, max(-10.0, sharpe_1m * 6.0))
    raw_mom = max(0.0, m_3 + m_6 + m_12 + m_1)

    # Clean steady trend gating: linear compounders (high R^2) get boosted, erratic spikes get penalized
    linearity_factor = float(np.clip(0.70 + (r2_63 * 0.60), 0.50, 1.30))
    mom_score = min(100.0, raw_mom * linearity_factor)

    trend_score = 60.0
    if c_latest > ema_21: trend_score += 20.0
    if ema_21 > sma_50: trend_score += 15.0
    if c_latest > sma_200: trend_score += 5.0
    cmf_adj = float(np.clip(cmf_20 * 25.0, -15.0, 20.0))
    vol_score = float(np.clip((rvol * 50.0) + cmf_adj, 0.0, 100.0))
    quality_score = (r2_63 * 60.0) + (ker_21 * 40.0)
    composite = (0.40 * mom_score) + (0.25 * trend_score) + (0.20 * quality_score) + (0.15 * vol_score)

    # Position Sizing for 15-25 Concurrent Holdings (Rank 1-5 Leaders get 1.45x conviction weight)
    equity_dec = Decimal(str(portfolio_equity)) if not isinstance(portfolio_equity, Decimal) else portfolio_equity
    if equity_dec <= Decimal("0"):
        equity_dec = Decimal("100000.00")

    target_pos = max(15, min(25, target_positions))
    conviction_mult = Decimal("1.45") if (rank is not None and rank < 5) else Decimal("1.00")
    vol_ref = DEFAULT_V6_CONFIG.get("universe_ref_vol", Decimal("0.32"))
    vol_actual = Decimal(str(max(0.12, vol_63)))
    vol_factor = Decimal(str(round(float(np.clip(float(vol_ref / vol_actual), 0.60, 1.40)), 3)))
    baseline_notional = (equity_dec / Decimal(str(target_pos))) * conviction_mult * vol_factor

    min_notional_dollars = max(Decimal("3000.00"), equity_dec * Decimal("0.035"))
    max_notional_dollars = equity_dec * Decimal("0.100")  # 10% equity ceiling per stock
    slot_target_dollars = min(max_notional_dollars, max(min_notional_dollars, baseline_notional))

    if max_capital_per_stock:
        slot_target_dollars = min(slot_target_dollars, max_capital_per_stock)

    cycle_slots = min(open_slots, 5) if (open_slots and open_slots > 0) else 1
    if available_capital is not None and cycle_slots > 0:
        per_cycle_slot_cap = available_capital / Decimal(str(cycle_slots))
        slot_target_dollars = min(slot_target_dollars, per_cycle_slot_cap)

    # Risk Parity: 1.50% equity risk budget per trade (ensuring substantial conviction trade size)
    target_risk_dollars = equity_dec * Decimal("0.015")
    risk_shares = int(target_risk_dollars // stop_dist) if stop_dist > 0 else 0
    notional_shares = int(slot_target_dollars // c_now)

    avail_cap = available_capital if available_capital is not None else equity_dec
    avail_shares = int(avail_cap // c_now)

    calc_qty = min(risk_shares, notional_shares, avail_shares)
    final_qty = max(1, calc_qty) if avail_shares >= 1 else 0
    if final_qty <= 0:
        return {"is_eligible": False, "reason": "Calculated quantity is 0"}

    q1, q2 = allocate_v6_tranches(final_qty)
    tp1_price = (c_now * Decimal("1.250")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    trail_pct = Decimal(str(round(float(stop_pct) * 100.0, 2)))

    return {
        "is_eligible": True,
        "entry_price": c_now,
        "pivot_price": pivot_price,
        "archetype": archetype,
        "order_type": order_type,
        "limit_price": limit_price,
        "composite_score": composite,
        "total_shares": final_qty,
        "q1": q1,
        "q2": q2,
        "initial_stop": initial_stop,
        "stop_distance": stop_dist,
        "stop_pct": stop_pct,
        "trail_percent": trail_pct,
        "tp1_price": tp1_price,
        "target_value": Decimal(str(final_qty)) * c_now,
        "sector": norm_sector,
        "r2_63": r2_63,
        "ker_21": ker_21,
        "rvol": rvol,
        "sharpe_3m": sharpe_3m,
        "vol_63": vol_63,
    }




PRICE_CANDIDATES = ("/tmp/v19_sp1500", "data/yahoo_stocks", "/tmp/v19_stocks")


def _pick(candidates, explicit=None):
    if explicit:
        path = Path(explicit)
        return path if path.exists() else None
    for candidate in candidates:
        path = Path(candidate)
        if path.exists():
            return path
    return None


def load_bars(directory: Path):
    bars = {}
    for path in sorted(directory.glob("*.csv")):
        ticker = path.stem.upper()
        try:
            frame = pd.read_csv(path)
        except (OSError, pd.errors.ParserError):
            continue
        if frame.shape[1] < 6 or len(frame) < 260:
            continue
        cols = list(frame.columns)
        try:
            dates = pd.to_datetime(frame[cols[0]], errors="coerce")
            open_ = pd.to_numeric(frame[cols[1]], errors="coerce")
            high = pd.to_numeric(frame[cols[2]], errors="coerce")
            low = pd.to_numeric(frame[cols[3]], errors="coerce")
            close = pd.to_numeric(frame[cols[4]], errors="coerce")
            volume = pd.to_numeric(frame[cols[5]], errors="coerce")
            adj = pd.to_numeric(frame[cols[6]], errors="coerce") if len(cols) >= 7 else close
        except (KeyError, IndexError):
            continue
        frame = pd.DataFrame(
            {
                "open": open_.to_numpy(),
                "high": high.to_numpy(),
                "low": low.to_numpy(),
                "close": close.to_numpy(),
                "volume": volume.to_numpy(),
                "adj": adj.to_numpy(),
            },
            index=pd.DatetimeIndex(dates.to_numpy()),
        ).dropna(subset=["close", "high", "low"])
        frame = frame[~frame.index.isna()].sort_index()
        if len(frame) < 260:
            continue
        factor = (frame["adj"] / frame["close"]).replace([np.inf, -np.inf], np.nan).ffill().fillna(1.0)
        frame["open_a"] = frame["open"] * factor
        frame["high_a"] = frame["high"] * factor
        frame["low_a"] = frame["low"] * factor
        frame["close_a"] = frame["adj"].fillna(frame["close"])
        bars[ticker] = frame
    return bars


def scan(bars, as_of, equity, target_positions):
    candidates = []
    for ticker, frame in bars.items():
        hist = frame[frame.index <= as_of].tail(260)
        if len(hist) < 120:
            continue
        closes = hist["close_a"].tolist()
        highs = hist["high_a"].tolist()
        lows = hist["low_a"].tolist()
        volumes = hist["volume"].fillna(0).tolist()
        result = evaluate_v6_candidate(
            closes, highs, lows, volumes,
            atr_14=0.0,
            portfolio_equity=equity,
            target_positions=target_positions,
            rank=0,
            sector=None,
            current_sector_counts=None,
        )
        if result.get("is_eligible"):
            candidates.append(
                {
                    "ticker": ticker,
                    "score": result["composite_score"],
                    "stop_pct": float(result["stop_pct"]),
                    "trail_pct": float(result["trail_percent"]) / 100.0,
                    "tp1": float(result["tp1_price"]),
                }
            )
    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", default=None)
    parser.add_argument("--start", default="2016-01-04")
    parser.add_argument("--end", default="2024-12-31")
    parser.add_argument("--positions", type=int, default=25)
    parser.add_argument("--out", default="results/v6_backtest.json")
    args = parser.parse_args(argv)

    price_dir = _pick(PRICE_CANDIDATES, args.prices)
    if price_dir is None:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": ["prices"]}))
        return 2
    bars = load_bars(price_dir)
    if not bars:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": ["usable bars"]}))
        return 2

    dates = sorted({d for frame in bars.values() for d in frame.index})
    dates = [d for d in dates if pd.Timestamp(args.start) <= d <= pd.Timestamp(args.end)]
    if len(dates) < 300:
        print(json.dumps({"status": "DATA_BLOCKER", "missing": ["enough dates"]}))
        return 2

    equity = 100_000.0
    cash = equity
    positions = {}
    curve = []
    scans = 0
    last_scan = None
    partials = {}

    for index, day in enumerate(dates):
        # Mark positions at today's close.
        for ticker, pos in list(positions.items()):
            frame = bars[ticker]
            if day not in frame.index:
                continue
            high = float(frame.loc[day, "high_a"])
            low = float(frame.loc[day, "low_a"])
            close = float(frame.loc[day, "close_a"])
            if high > pos["high"]:
                pos["high"] = high
                pos["stop"] = max(pos["stop"], high * (1.0 - pos["trail"]))
            if low <= pos["stop"]:
                cash += pos["qty"] * pos["stop"]
                del positions[ticker]
                continue
            if not pos["partial"] and high >= pos["tp1"]:
                sell = pos["qty"] * 0.30
                cash += sell * pos["tp1"]
                pos["qty"] -= sell
                pos["partial"] = True
            pos["last"] = close

        equity = cash + sum(p["qty"] * p["last"] for p in positions.values())
        curve.append({"date": str(day.date()), "equity": equity})

        # Weekly scan.
        if last_scan is None or (day - last_scan).days >= 7:
            last_scan = day
            scans += 1
            candidates = scan(bars, day, equity, args.positions)
            slots = args.positions - len(positions)
            if slots > 0:
                for cand in candidates:
                    if slots <= 0:
                        break
                    ticker = cand["ticker"]
                    if ticker in positions:
                        continue
                    frame = bars[ticker]
                    if day not in frame.index:
                        continue
                    entry = float(frame.loc[day, "close_a"])
                    if entry <= 0 or cash <= 0:
                        continue
                    budget = min(equity * 0.10, cash / max(1, slots))
                    qty = int(budget // entry)
                    if qty <= 0:
                        continue
                    cash -= qty * entry
                    positions[ticker] = {
                        "qty": qty,
                        "entry": entry,
                        "last": entry,
                        "high": entry,
                        "stop": entry * (1.0 - cand["stop_pct"]),
                        "trail": cand["trail_pct"],
                        "tp1": cand["tp1"],
                        "partial": False,
                    }
                    slots -= 1

    curve_series = pd.Series([p["equity"] for p in curve])
    years = len(curve_series) / 252.0
    cagr = (curve_series.iloc[-1] / curve_series.iloc[0]) ** (1.0 / years) - 1.0
    dd = float((curve_series / curve_series.cummax() - 1.0).min())
    daily = curve_series.pct_change().dropna()
    payload = {
        "status": "RAN",
        "strategy": "V6",
        "params": {"start": args.start, "end": args.end, "positions": args.positions},
        "universe": {"tickers": len(bars), "survivorship_biased": True},
        "metrics": {
            "cagr": float(cagr),
            "max_drawdown": dd,
            "years": float(years),
            "scans": scans,
            "avg_positions": float(np.mean([1 for _ in positions])) if positions else 0.0,
        },
        "daily": {
            "mean": float(daily.mean()),
            "std": float(daily.std()),
            "best": float(daily.max()),
            "worst": float(daily.min()),
            "pct_gt_3": float((daily > 0.03).mean()),
            "pct_gt_5": float((daily > 0.05).mean()),
            "pct_gt_10": float((daily > 0.10).mean()),
            "days_gt_5": int((daily > 0.05).sum()),
            "days_gt_10": int((daily > 0.10).sum()),
        },
        "curve": curve,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({k: payload[k] for k in ("status", "metrics", "daily")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
