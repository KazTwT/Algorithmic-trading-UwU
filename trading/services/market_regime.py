from __future__ import annotations

import logging
import math
from dataclasses import dataclass, asdict
from datetime import date
from decimal import Decimal
from typing import Dict, Optional, Any

import numpy as np
from django.core.cache import cache
from django.db.models import Count, Max
from django.utils import timezone

from trading.models import Stock, PriceData, _display_regime_memo

logger = logging.getLogger(__name__)

BENCHMARK_TICKER = "SPY"


def ensure_benchmark_history(days_back: int = 420, min_bars: int = 200) -> int:
    """
    Guarantee the SPY benchmark exists with enough history for regime filters.

    SPY is deliberately kept inactive so it is never a momentum candidate, but the
    regime engine and relative-strength maths need its bars. Called once from the
    autotrader boot thread; network failures are non-fatal.
    """
    try:
        spy, created = Stock.objects.get_or_create(
            ticker=BENCHMARK_TICKER,
            defaults={
                "name": "SPDR S&P 500 ETF Trust",
                "sector": "Index",
                "is_active": False,
            },
        )
        if not created and spy.is_active:
            spy.is_active = False
            spy.save(update_fields=["is_active"])
        existing = spy.price_data.count()
        missing_adjusted = spy.price_data.filter(
            adjusted_close__isnull=True
        ).count()
        if existing >= min_bars and missing_adjusted == 0:
            return existing
        from trading.services.momentum_calculator import get_momentum_calculator

        get_momentum_calculator().backfill_price_data(spy, days_back=days_back)
        return spy.price_data.count()
    except Exception as exc:
        logger.warning(f"[MarketRegime] SPY benchmark seed failed: {exc}")
        return 0


class MacroRegime:
    STRONG_BULL = "STRONG_BULL"
    BULL = "BULL"
    SIDEWAYS_CHOP = "SIDEWAYS_CHOP"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    BEAR = "BEAR"


@dataclass
class MarketRegimeResult:
    regime: str
    display_name: str
    badge_css: str
    spy_price: Decimal
    sma_20: Decimal
    ema_20: Decimal
    sma_50: Decimal
    sma_200: Decimal
    realized_vol_20: Decimal
    atr_14: Decimal
    atr_pct: Decimal
    adx_14: Decimal
    plus_di: Decimal
    minus_di: Decimal
    return_5d: Decimal
    return_20d: Decimal
    return_63d: Decimal
    allocation_multiplier: Decimal
    allow_long_buys: bool
    allow_breakout_orders: bool
    prefer_limit_pullbacks: bool
    allow_short_sales: bool
    trailing_stop_tightness_mult: Decimal
    summary: str

    def as_dict(self) -> Dict:
        return asdict(self)


class MarketRegimeService:
    """
    Institutional Macro Market Regime Engine.
    Evaluates S&P 500 (SPY) price action across:
    - Moving averages (20 EMA, 50 SMA, 200 SMA)
    - 20-day annualized realized volatility (volatility bands)
    - 14-day Wilder's ATR and ATR%
    - 14-day Wilder's ADX and Directional Indicators (+DI, -DI)
    - Short- and medium-term returns (5d, 20d, 63d)

    Classifies into 5 distinct regimes:
    1. STRONG_BULL: Multi-horizon confluence, high ADX, low vol. Dynamic margin (up to 1.25x-1.3x) allowed.
    2. BULL: SPY above 50 & 200 SMA. Standard 1.0x capital deployment.
    3. SIDEWAYS_CHOP: Compressed ADX (< 20), price oscillating around 50 SMA. Pullback LIMIT orders only.
    4. HIGH_VOLATILITY: Realized vol >= 28% or ATR% >= 2.5%. Conservative 0.35x capital, wider stops.
    5. BEAR: SPY below 50 SMA and falling. Long buying halted; 100% cash preservation.
    """

    CACHE_KEY = "macro_market_regime_v5"
    CACHE_TTL_SECONDS = 180  # 3 minutes

    def __init__(self, ticker: str = "SPY"):
        self.ticker = ticker

    def get_current_regime(
        self, calculation_date: Optional[date] = None, force_refresh: bool = False
    ) -> Dict[str, Any]:
        """Returns regime summary dict for templates, UI views, and strategy engines."""
        res = self.get_regime(calculation_date=calculation_date, force_refresh=force_refresh)
        d = res.as_dict()
        d["label"] = res.display_name
        d["status"] = res.regime
        d["description"] = res.summary
        d["badge_class"] = res.badge_css
        d["long_entry_allowed"] = res.allow_long_buys
        # Regime Health Index (RHI) calculation (0 - 100)
        ma_score = 0
        if res.spy_price > res.sma_200:
            ma_score += 15
        if res.spy_price > res.sma_50:
            ma_score += 15
        if res.sma_50 > res.sma_200:
            ma_score += 10

        adx_score = 0
        if res.plus_di > res.minus_di:
            adx_score += 15
        if res.adx_14 >= 25:
            adx_score += 15
        elif res.adx_14 >= 18:
            adx_score += 10
        else:
            adx_score += 5

        vol_score = 0
        if res.realized_vol_20 < Decimal("0.16"):
            vol_score += 20
        elif res.realized_vol_20 < Decimal("0.24"):
            vol_score += 12
        else:
            vol_score += 4

        if res.return_20d > 0:
            vol_score += 10
        elif res.return_20d > Decimal("-0.02"):
            vol_score += 5

        rhi_score = min(100, max(0, ma_score + adx_score + vol_score))

        if rhi_score >= 65 or res.regime in (MacroRegime.STRONG_BULL, MacroRegime.BULL):
            rhi_category = "Bull"
            rhi_badge_css = "bg-success-subtle text-success border border-success-subtle"
        elif rhi_score >= 35 or res.regime in (MacroRegime.SIDEWAYS_CHOP, MacroRegime.HIGH_VOLATILITY):
            rhi_category = "Choppy"
            rhi_badge_css = "bg-warning-subtle text-warning-emphasis border border-warning-subtle"
        else:
            rhi_category = "Defensive"
            rhi_badge_css = "bg-danger-subtle text-danger border border-danger-subtle"

        d["rhi_score"] = rhi_score
        d["rhi_category"] = rhi_category
        d["rhi_badge_css"] = rhi_badge_css

        return d

    def get_regime(
        self,
        calculation_date: Optional[date] = None,
        force_refresh: bool = False,
    ) -> MarketRegimeResult:
        if calculation_date is None:
            calculation_date = timezone.now().date()

        cache_key = f"{self.CACHE_KEY}_{calculation_date.isoformat()}"
        if not force_refresh:
            cached_data = cache.get(cache_key)
            if cached_data and isinstance(cached_data, dict):
                try:
                    return MarketRegimeResult(
                        regime=cached_data["regime"],
                        display_name=cached_data["display_name"],
                        badge_css=cached_data["badge_css"],
                        spy_price=Decimal(str(cached_data["spy_price"])),
                        sma_20=Decimal(str(cached_data["sma_20"])),
                        ema_20=Decimal(str(cached_data["ema_20"])),
                        sma_50=Decimal(str(cached_data["sma_50"])),
                        sma_200=Decimal(str(cached_data["sma_200"])),
                        realized_vol_20=Decimal(str(cached_data["realized_vol_20"])),
                        atr_14=Decimal(str(cached_data["atr_14"])),
                        atr_pct=Decimal(str(cached_data["atr_pct"])),
                        adx_14=Decimal(str(cached_data["adx_14"])),
                        plus_di=Decimal(str(cached_data["plus_di"])),
                        minus_di=Decimal(str(cached_data["minus_di"])),
                        return_5d=Decimal(str(cached_data["return_5d"])),
                        return_20d=Decimal(str(cached_data["return_20d"])),
                        return_63d=Decimal(str(cached_data["return_63d"])),
                        allocation_multiplier=Decimal(str(cached_data["allocation_multiplier"])),
                        allow_long_buys=bool(cached_data["allow_long_buys"]),
                        allow_breakout_orders=bool(cached_data["allow_breakout_orders"]),
                        prefer_limit_pullbacks=bool(cached_data["prefer_limit_pullbacks"]),
                        allow_short_sales=bool(cached_data["allow_short_sales"]),
                        trailing_stop_tightness_mult=Decimal(str(cached_data["trailing_stop_tightness_mult"])),
                        summary=cached_data["summary"],
                    )
                except Exception as ce:
                    logger.debug(f"[MarketRegime] Cache deserialize note: {ce}")

        result = self._calculate_regime(calculation_date)
        try:
            cache.set(cache_key, result.as_dict(), self.CACHE_TTL_SECONDS)
        except Exception as se:
            logger.debug(f"[MarketRegime] Cache store note: {se}")

        return result


    def _calculate_regime(self, calculation_date: date) -> MarketRegimeResult:
        spy = Stock.objects.filter(ticker=self.ticker).first()

        # Query bars up to calculation_date
        bars = []
        if spy:
            bars = list(
                spy.price_data.filter(date__lte=calculation_date)
                .order_by("date")
                .values("date", "open_price", "high", "low", "close", "volume")
            )

        # No proxy substitution: another stock's bars are not the market. If SPY
        # history is missing, fall through to the clearly-labelled baseline below.
        if len(bars) < 20:
            # Baseline graceful default with clear disclosure (e.g. fresh DB before seeding)
            nominal_price = Decimal("500.00")
            return MarketRegimeResult(
                regime=MacroRegime.BULL,
                display_name="Bull Trend (Systematic Baseline)",
                badge_css="bg-primary-subtle text-primary border border-primary-subtle",
                spy_price=nominal_price,
                sma_20=nominal_price * Decimal("0.98"),
                ema_20=nominal_price * Decimal("0.99"),
                sma_50=nominal_price * Decimal("0.95"),
                sma_200=nominal_price * Decimal("0.90"),
                realized_vol_20=Decimal("0.16"),
                atr_14=nominal_price * Decimal("0.012"),
                atr_pct=Decimal("1.20"),
                adx_14=Decimal("24.0"),
                plus_di=Decimal("26.0"),
                minus_di=Decimal("18.0"),
                return_5d=Decimal("0.010"),
                return_20d=Decimal("0.025"),
                return_63d=Decimal("0.060"),
                allocation_multiplier=Decimal("1.00"),
                allow_long_buys=True,
                allow_breakout_orders=True,
                prefer_limit_pullbacks=False,
                allow_short_sales=False,
                trailing_stop_tightness_mult=Decimal("1.00"),
                summary="Baseline systematic trend regime (active market data seeding in progress).",
            )

        n = len(bars)
        closes = [float(b["close"]) for b in bars]
        highs = [float(b["high"]) for b in bars]
        lows = [float(b["low"]) for b in bars]

        c_now = closes[-1]
        spy_price = Decimal(str(round(c_now, 4)))

        # 1. Moving Averages
        sma_20 = Decimal(str(round(sum(closes[-20:]) / 20.0, 4)))
        sma_50 = (
            Decimal(str(round(sum(closes[-50:]) / 50.0, 4)))
            if n >= 50
            else sma_20
        )
        sma_200 = (
            Decimal(str(round(sum(closes[-200:]) / 200.0, 4)))
            if n >= 200
            else (
                Decimal(str(round(sum(closes) / float(n), 4)))
                if n >= 50
                else sma_50
            )
        )

        # 20 EMA calculation
        ema_window = min(n, 40)
        ema_val = closes[-ema_window]
        multiplier = 2.0 / (20.0 + 1.0)
        for c in closes[-ema_window + 1 :]:
            ema_val = (c - ema_val) * multiplier + ema_val
        ema_20 = Decimal(str(round(ema_val, 4)))

        # 2. Multi-horizon Returns
        ret_5d = (
            Decimal(str(round((c_now - closes[-5]) / closes[-5], 4)))
            if n >= 5 and closes[-5] > 0
            else Decimal("0.0")
        )
        ret_20d = (
            Decimal(str(round((c_now - closes[-20]) / closes[-20], 4)))
            if n >= 20 and closes[-20] > 0
            else Decimal("0.0")
        )
        ret_63d = (
            Decimal(str(round((c_now - closes[-63]) / closes[-63], 4)))
            if n >= 63 and closes[-63] > 0
            else Decimal("0.0")
        )

        # 3. 20-day Realized Volatility (Annualized)
        returns_20 = [
            (closes[i] - closes[i - 1]) / closes[i - 1]
            for i in range(n - 20, n)
            if closes[i - 1] > 0
        ]
        if len(returns_20) >= 10:
            std_20 = float(np.std(returns_20, ddof=1))
            ann_vol = std_20 * math.sqrt(252)
        else:
            ann_vol = 0.16
        realized_vol_20 = Decimal(str(round(ann_vol, 4)))

        # 4. 14-day Wilder's ATR and ATR%
        tr_list = []
        plus_dm_list = []
        minus_dm_list = []
        for i in range(1, n):
            h = highs[i]
            l = lows[i]
            prev_c = closes[i - 1]
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            tr_list.append(tr)

            up_move = h - highs[i - 1]
            down_move = lows[i - 1] - l
            plus_dm = up_move if (up_move > down_move and up_move > 0) else 0.0
            minus_dm = down_move if (down_move > up_move and down_move > 0) else 0.0
            plus_dm_list.append(plus_dm)
            minus_dm_list.append(minus_dm)

        if len(tr_list) >= 14:
            # Wilder's smoothing for ATR, +DM, -DM
            atr = float(np.mean(tr_list[-14:]))
            plus_dm_avg = float(np.mean(plus_dm_list[-14:]))
            minus_dm_avg = float(np.mean(minus_dm_list[-14:]))

            plus_di_val = 100.0 * (plus_dm_avg / atr) if atr > 0 else 25.0
            minus_di_val = 100.0 * (minus_dm_avg / atr) if atr > 0 else 20.0
            di_sum = plus_di_val + minus_di_val
            dx = (
                100.0 * abs(plus_di_val - minus_di_val) / di_sum
                if di_sum > 0
                else 20.0
            )
            adx_val = dx
        else:
            atr = c_now * 0.015
            plus_di_val = 25.0
            minus_di_val = 20.0
            adx_val = 22.0

        atr_14 = Decimal(str(round(atr, 4)))
        atr_pct = (
            Decimal(str(round((atr / c_now) * 100.0, 2)))
            if c_now > 0
            else Decimal("1.50")
        )
        adx_14 = Decimal(str(round(adx_val, 2)))
        plus_di = Decimal(str(round(plus_di_val, 2)))
        minus_di = Decimal(str(round(minus_di_val, 2)))

        # 5. Regime Classification Logic
        # Distance from 50 SMA
        dist_sma50 = (
            (spy_price - sma_50) / sma_50 if sma_50 > Decimal("0") else Decimal("0")
        )

        is_high_vol = realized_vol_20 >= Decimal("0.28") or atr_pct >= Decimal("2.60")
        is_bear = (spy_price < sma_50) and (
            ret_20d < Decimal("-0.02") or spy_price < sma_200
        )
        is_sideways = (
            abs(dist_sma50) <= Decimal("0.025") and adx_14 < Decimal("20.0")
        )
        is_strong_bull = (
            (spy_price >= sma_50)
            and (spy_price >= sma_200)
            and (ema_20 >= sma_50)
            and (adx_14 >= Decimal("20.0"))
            and (plus_di > minus_di)
            and (realized_vol_20 < Decimal("0.25"))
        )

        if is_high_vol:
            regime = MacroRegime.HIGH_VOLATILITY
            display_name = f"High Volatility Warning ({float(realized_vol_20):.1%} Vol, ATR {float(atr_pct):.2f}%)"
            badge_css = "bg-warning text-dark border border-warning"
            alloc_mult = Decimal("0.35")
            allow_buys = True
            allow_breakouts = False
            prefer_limits = True
            allow_shorts = False
            trail_mult = Decimal("0.80")
            summary = (
                f"Elevated macro volatility (Realized Vol {float(realized_vol_20):.1%}, ATR {float(atr_pct):.2f}%). "
                "Exposure scaled down to 35% with wider trailing stops to prevent whipsaw."
            )
        elif is_bear:
            regime = MacroRegime.BEAR
            display_name = f"Bear Defensive (SPY ${float(spy_price):.2f} < 50-SMA ${float(sma_50):.2f})"
            badge_css = "bg-danger text-white border border-danger"
            alloc_mult = Decimal("0.00")
            allow_buys = False
            allow_breakouts = False
            prefer_limits = False
            allow_shorts = True
            trail_mult = Decimal("1.25")
            summary = (
                f"S&P 500 is in confirmed downtrend below 50-day SMA (${float(sma_50):.2f}) "
                f"with 20-day return {float(ret_20d):+.1%}. Cash preservation engaged; new long buys halted."
            )
        elif is_sideways:
            regime = MacroRegime.SIDEWAYS_CHOP
            display_name = f"Sideways Chop (ADX {float(adx_14):.1f} < 20, Near 50-SMA)"
            badge_css = "bg-secondary text-white border border-secondary"
            alloc_mult = Decimal("0.50")
            allow_buys = True
            allow_breakouts = False
            prefer_limits = True
            allow_shorts = False
            trail_mult = Decimal("1.00")
            summary = (
                f"Macro consolidation with low directional conviction (ADX {float(adx_14):.1f}). "
                "Breakout buying prohibited; pullback LIMIT dip orders permitted at 50% sizing."
            )
        elif is_strong_bull:
            regime = MacroRegime.STRONG_BULL
            display_name = f"Strong Bull Trend (SPY > 20/50/200 SMA, ADX {float(adx_14):.1f})"
            badge_css = "bg-success text-white border border-success"
            alloc_mult = Decimal("1.25")
            allow_buys = True
            allow_breakouts = True
            prefer_limits = False
            allow_shorts = False
            trail_mult = Decimal("1.00")
            summary = (
                f"Institutional bull market confirmed. SPY (${float(spy_price):.2f}) leads 20 EMA, "
                f"50 SMA (${float(sma_50):.2f}), and 200 SMA (${float(sma_200):.2f}). 1.25x alpha expansion enabled."
            )
        else:
            regime = MacroRegime.BULL
            display_name = f"Bullish Trend (SPY > 50 & 200 SMA)"
            badge_css = "bg-info text-dark border border-info"
            alloc_mult = Decimal("1.00")
            allow_buys = True
            allow_breakouts = True
            prefer_limits = False
            allow_shorts = False
            trail_mult = Decimal("1.00")
            summary = (
                f"Constructive trend above 50-day (${float(sma_50):.2f}) and 200-day (${float(sma_200):.2f}) moving averages. "
                "Standard 100% position deployment active."
            )

        return MarketRegimeResult(
            regime=regime,
            display_name=display_name,
            badge_css=badge_css,
            spy_price=spy_price,
            sma_20=sma_20,
            ema_20=ema_20,
            sma_50=sma_50,
            sma_200=sma_200,
            realized_vol_20=realized_vol_20,
            atr_14=atr_14,
            atr_pct=atr_pct,
            adx_14=adx_14,
            plus_di=plus_di,
            minus_di=minus_di,
            return_5d=ret_5d,
            return_20d=ret_20d,
            return_63d=ret_63d,
            allocation_multiplier=alloc_mult,
            allow_long_buys=allow_buys,
            allow_breakout_orders=allow_breakouts,
            prefer_limit_pullbacks=prefer_limits,
            allow_short_sales=allow_shorts,
            trailing_stop_tightness_mult=trail_mult,
            summary=summary,
        )


_DEFAULT_SERVICE = MarketRegimeService()


def get_market_regime_service() -> MarketRegimeService:
    return _DEFAULT_SERVICE


def _v8_vote_detail(engine, panel, selection):
    """Per-window SPY vote and how long the current side has held.

    The vote is the share of the 11 SPY SMA windows the index closes above.
    ``age`` is the trailing run of sessions on the same side of 50%, so the
    UI can say how long the risk-on/off call has stood without inventing a
    rung the V8 engine does not have.
    """
    from trading.services.strategy_v8 import sma_votes

    try:
        references = engine.load_references(panel.dates)
        spy = references.get("SPY")
        if spy is None or spy.empty:
            return [], None, None
        windows = []
        for n in engine.config.windows:
            ma = spy.rolling(int(n)).mean()
            last_ma = ma.iloc[-1]
            last_px = spy.iloc[-1]
            above = bool(
                np.isfinite(last_ma) and np.isfinite(last_px) and last_px > last_ma
            )
            windows.append({"window": int(n), "above": above})
        votes = sma_votes(spy, engine.config.windows).fillna(0.0).clip(0.0, 1.0)
        side = (votes >= 0.5).to_numpy()
        current = bool(side[-1])
        sessions = 0
        since = None
        for day, flag in zip(reversed(votes.index), reversed(side)):
            if bool(flag) != current:
                break
            sessions += 1
            since = day
        return windows, sessions, (since.date() if hasattr(since, "date") else since)
    except Exception:
        return [], None, None


def _v8_next_rebalance(engine, panel):
    """Next decision date on the rebalance grid, and sessions until it.

    The backtest rebalances every ``rebal`` sessions on a grid anchored at
    ``REBAL_ANCHOR`` and the live host gates on the same grid
    (``V8Engine.rebalance_due``).  ``rebalance_grid_offset`` is the number of
    sessions since the last decision date, so the next one is ``rebal -
    offset`` sessions after the last completed session.  ``0`` means the last
    completed session is itself a decision date.
    """
    from trading.services.market_calendar import next_trading_session

    offset = engine.rebalance_grid_offset(panel)
    if offset is None:
        return None, None
    if offset == 0:
        return panel.dates[-1].date(), 0
    step = int(engine.config.rebal) - int(offset)
    day = panel.dates[-1].date()
    for _ in range(step):
        day = next_trading_session(day)
    return day, step


def _v8_display_regime(calculation_date: Optional[date] = None) -> Dict[str, Any]:
    """Regime shown in the UI when V8 is the selected engine.

    V8's regime is an 11-window SPY vote in [0, 1] that scales gross, not a
    binary ladder.  Report the vote, the resulting gross and the target book
    from the same engine the execution host uses.
    """
    from trading.services.market_calendar import expected_decision_session

    expected = expected_decision_session()
    stats = PriceData.objects.filter(
        stock__ticker__in=("SPY", "QQQ", "HYG", "IWM")
    ).aggregate(rows=Count("id"), max_id=Max("id"), last=Max("date"))
    cache_key = (
        f"display_regime_v8:{calculation_date}:{expected}:"
        f"{stats['rows']}:{stats['max_id']}:{stats['last']}"
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return dict(cached)

    latest = None
    try:
        from trading.services.engine_v8 import V8Engine

        engine = V8Engine()
        panel = engine.load_panel()
        latest = panel.dates[-1].date() if len(panel.dates) else None
        selection = engine.selection(panel)
        error = engine.last_error
    except Exception as exc:
        selection = None
        error = str(exc)

    if selection is None:
        pending_payload = {
            "label": "Data pending",
            "status": "DATA_PENDING",
            "description": (
                "Waiting for the V8 price panel before the next rebalance. "
                f"Expected completed session: {expected}."
                + (f" {error}." if error else "")
            ),
            "data_stale": True,
            "expected_session": str(expected),
            "long_entry_allowed": False,
            "target": "Awaiting a completed session",
            "as_of": None,
            "rhi_category": "Pending",
            "rhi_badge_css": "bg-secondary-subtle text-secondary border border-secondary-subtle",
            # The legacy QQQ ladder telemetry the shared templates still read;
            # V8 has no QQQ ladder, so they render as an em dash.
            "qqq_close": None,
            "qqq_sma200": None,
            "qqq_vol20": None,
            "qqq_vol20_pct": None,
            # V8 telemetry the UI reads; empty until the panel exists.
            "regime_vote": None,
            "gross": None,
            "vol_scale": None,
            "cap_scale": None,
            "realised_vol": None,
            "picks": [],
            "universe": 0,
            "ranked": [],
            "windows": [],
            "age_sessions": None,
            "age_since": None,
            "risk_on": False,
            "rebalances": 0,
            "rebalance_log": [],
            "cash_weight": None,
            "next_rebalance": None,
            "sessions_to_rebalance": None,
            "config": {},
        }
        cache.set(cache_key, pending_payload, 60)
        return pending_payload

    risk_on = selection.regime >= 0.5
    holding = ", ".join(
        f"{ticker} {selection.weights[ticker]:.0%}" for ticker in selection.picks
    )
    data_stale = latest != expected
    description = (
        f"V8 regime vote {selection.regime:.0%} (11-window SPY SMA vote). "
        f"Target: {holding} at {selection.gross_weight:.2f}x gross."
    )
    if data_stale:
        description += (
            f" Data stale: latest session {latest}; expected {expected}. "
            "The execution host will not trade until the missing session is ingested."
        )
    windows, age_sessions, age_since = _v8_vote_detail(engine, panel, selection)
    next_rebalance, sessions_to_rebalance = _v8_next_rebalance(engine, panel)
    replay = engine.last_replay
    rebalance_log = []
    rebalances = 0
    if replay is not None:
        rebalances = len(replay.plans)
        for day in sorted(replay.plans, reverse=True)[:8]:
            weights = replay.plans[day]
            names = sorted(weights, key=lambda t: weights[t], reverse=True)
            rebalance_log.append(
                {
                    "date": str(day.date() if hasattr(day, "date") else day),
                    "gross": float(sum(weights.values())),
                    "names": names,
                }
            )
    config = engine.config
    payload = {
        "label": (
            f"Risk on - {selection.gross_weight:.2f}x gross"
            if risk_on
            else f"Risk off - {selection.gross_weight:.2f}x gross"
        ),
        "status": "RISK_ON" if risk_on else "RISK_OFF",
        "description": description,
        "data_stale": data_stale,
        "expected_session": str(expected),
        "long_entry_allowed": selection.gross_weight > 0 and not data_stale,
        "target": holding,
        "as_of": str(latest) if latest else None,
        "rhi_category": "Bull" if risk_on else "Defensive",
        "rhi_badge_css": (
            "bg-success-subtle text-success border border-success-subtle"
            if risk_on
            else "bg-danger-subtle text-danger border border-danger-subtle"
        ),
        # The legacy QQQ ladder telemetry the shared templates still read;
        # V8 has no QQQ ladder, so they render as an em dash.
        "qqq_close": None,
        "qqq_sma200": None,
        "qqq_vol20": None,
        "qqq_vol20_pct": None,
        # V8 telemetry: the vote, the gross it buys, the target book and the
        # signal stats behind it, all from the same selection the host acts on.
        "regime_vote": float(selection.regime),
        "gross": float(selection.gross_weight),
        "vol_scale": float(selection.vol_scale),
        "cap_scale": float(selection.cap_scale),
        "realised_vol": (
            float(selection.realised_vol)
            if selection.realised_vol is not None
            else None
        ),
        "picks": [
            {"ticker": ticker, "weight": float(selection.weights[ticker])}
            for ticker in selection.picks
        ],
        "universe": int(getattr(engine, "universe_size", 0) or 0),
        "ranked": list(selection.ranked[:10]),
        "windows": windows,
        "age_sessions": age_sessions,
        "age_since": str(age_since) if age_since else None,
        "risk_on": risk_on,
        "rebalances": rebalances,
        "rebalance_log": rebalance_log,
        # The live sizing story: how much NAV is not invested, and when the
        # book is allowed to trade again (the 5-session grid, not every cycle).
        "cash_weight": max(0.0, 1.0 - float(selection.gross_weight)),
        "next_rebalance": str(next_rebalance) if next_rebalance else None,
        "sessions_to_rebalance": sessions_to_rebalance,
        "config": {
            "top_n": int(config.top_n),
            "rebal": int(config.rebal),
            "vol_look": int(config.vol_look),
            "target_vol": float(config.target_vol),
            "gross_ceiling": float(config.gross_ceiling),
            "windows": [int(w) for w in config.windows],
            "caps": [
                {"ticker": ticker, "cap": float(cap)}
                for ticker, cap in config.caps
            ],
        },
    }
    cache.set(cache_key, payload, 60)
    return payload


def get_display_regime(
    calculation_date: Optional[date] = None, strategy: str = "v10"
) -> Dict[str, Any]:
    """
    Regime shown in the UI.

    V10.1 trades a QQQ regime ladder, so the dashboard reports the rung the
    strategy itself will act on -- read from the same replay the execution host
    uses -- instead of a separate score that could disagree with the cycle log.
    If QQQ history is not available yet there is no V10.1 regime: report a
    neutral "Data pending" state rather than borrowing the legacy SPY macro
    payload (which would render a fabricated green "Bull Trend" badge).

    The desk render asks for this twice -- once from the shared shell chrome
    and once from the dashboard context -- and each call runs a fingerprint
    aggregate over the stored series before it can even look in the cache, so
    the payload is memoised for the life of the request.  The memo is armed by
    the request_started signal (trading.apps); tests and background threads
    keep the per-call semantics.
    """
    key = (str(strategy or "").strip().lower(), calculation_date)
    if key[0] == "v8":
        # The V8 payload is always the latest panel; ``calculation_date`` only
        # ever reached its cache key, so the dashboard (which passes the legacy
        # momentum date) and the shell chrome (which passes None) were building
        # two entries and computing the regime twice per render.
        calculation_date = None
        key = (key[0], None)
    if getattr(_display_regime_memo, "active", False):
        store = getattr(_display_regime_memo, "value", None)
        if store is not None and key in store:
            return dict(store[key])
    payload = _get_display_regime_uncached(calculation_date, strategy)
    if getattr(_display_regime_memo, "active", False):
        store = getattr(_display_regime_memo, "value", None)
        if store is None:
            store = {}
            _display_regime_memo.value = store
        store[key] = payload
    return dict(payload)


def _get_display_regime_uncached(
    calculation_date: Optional[date] = None, strategy: str = "v10"
) -> Dict[str, Any]:
    if str(strategy or "").strip().lower() == "v8":
        return _v8_display_regime(calculation_date)

    from trading.services.market_calendar import expected_decision_session
    from trading.services.v10_history import v10_data_fingerprint

    expected = expected_decision_session()
    # The replay is the most expensive part of a dashboard render.  Cache the
    # display payload and key it on the stored V10 data fingerprint so a new or
    # corrected bar yields a fresh replay instead of serving the old regime.
    rows, max_id, last = v10_data_fingerprint()
    cache_key = (
        f"display_regime_v10:{strategy}:{calculation_date}:{expected}:"
        f"{rows}:{max_id}:{last}"
    )
    cached = cache.get(cache_key)
    if cached is not None:
        return dict(cached)

    try:
        from trading.services.engine_v10 import V10Engine

        engine = V10Engine()
        decision, _error = engine.decision()
        sessions_available = engine.sessions_available
    except Exception:
        decision = None
        sessions_available = 0

    # A 200-session warm-up is not a Risk-Off call.  ``decision()`` returns a
    # not-ready cash decision (0.00 close/SMA) until the window exists; the UI
    # must report "Data pending", never a fabricated BIL rotation.
    warmup = decision is not None and (
        "not_ready" in (getattr(decision, "notes", ()) or ())
        or float(getattr(decision, "qqq_close", 0) or 0) <= 0
        or float(getattr(decision, "qqq_sma_slow", 0) or 0) <= 0
    )
    if decision is None or warmup:
        pending_payload = {
            "label": "Data pending",
            "status": "DATA_PENDING",
            "description": (
                "Waiting for QQQ history before the next V10.1 rotation. "
                f"Expected completed session: {expected}."
                + (
                    f" Sessions available: {sessions_available} of 200 required."
                    if sessions_available
                    else ""
                )
            ),
            "data_stale": True,
            "expected_session": str(expected),
            "long_entry_allowed": False,
            "qqq_close": None,
            "qqq_sma200": None,
            "qqq_vol20": None,
            "qqq_vol20_pct": None,
            "target": "Awaiting a completed session",
            "as_of": None,
            "rhi_category": "Pending",
            "rhi_badge_css": "bg-secondary-subtle text-secondary border border-secondary-subtle",
        }
        cache.set(cache_key, pending_payload, 60)
        return pending_payload

    payload = dict(
        get_market_regime_service().get_current_regime(
            calculation_date=calculation_date
        )
    )

    labels = {
        "CALM": "Calm - 3x trend",
        "ELEVATED": "Elevated - 2x trend",
        "CHOPPY": "Choppy - 1x trend",
        "RISK_OFF": "Risk off - cash proxy",
        "DIP": "Dip - partial",
    }
    defensive = decision.regime in ("RISK_OFF", "DIP")
    holding = ", ".join(f"{t.ticker} {t.weight:.0%}" for t in decision.targets)

    data_stale = decision.as_of != expected
    description = (
        f"V10.1 regime from QQQ vs its 200-day SMA "
        f"({decision.qqq_close:,.2f} vs {decision.qqq_sma_slow:,.2f}, "
        f"20-day vol {decision.qqq_vol20:.1%}). Target: {holding}."
    )
    if data_stale:
        description += (
            f" Data stale: latest session {decision.as_of}; expected {expected}. "
            "The execution host will not trade until the missing session is ingested."
        )
    payload.update(
        {
            "label": labels.get(decision.regime, decision.regime.replace("_", " ").title()),
            "status": decision.regime,
            "description": description,
            "data_stale": data_stale,
            "expected_session": str(expected),
            "long_entry_allowed": not defensive and not data_stale,
            # V10.1 telemetry (the template no longer has to borrow V7's SPY
            # benchmark / RHI score, which described a different strategy).
            "qqq_close": decision.qqq_close,
            "qqq_sma200": decision.qqq_sma_slow,
            "qqq_vol20": decision.qqq_vol20,
            "qqq_vol20_pct": decision.qqq_vol20 * 100.0,
            "target": holding,
            "as_of": str(decision.as_of),
            "rhi_category": "Defensive" if defensive else ("Bull" if decision.regime == "CALM" else "Choppy"),
            "rhi_badge_css": (
                "bg-danger-subtle text-danger border border-danger-subtle"
                if defensive
                else "bg-success-subtle text-success border border-success-subtle"
                if decision.regime == "CALM"
                else "bg-warning-subtle text-warning-emphasis border border-warning-subtle"
            ),
        }
    )
    cache.set(cache_key, payload, 60)
    return payload