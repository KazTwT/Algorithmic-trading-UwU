"""Strategy V11 — cross-sectional equity breadth behind V10.1's risk envelope.

V11 is a *separate* versioned strategy.  It does not import, edit or dispatch
through the live V10.1 engine.  The live model (`strategy_v10.py`) and its
single-fund cash-only ladder are untouched; V11 is an opt-in settings choice
whose paper/backtest host is :mod:`trading.services.historical_simulator`.

The engine has four independent layers:

1. **Ranking** — cross-sectional trend, momentum and quality scores.  The
   composite is deterministic and ties are broken by lower volatility and then
   alphabetically by ticker.
2. **Sizing** — inverse-volatility weights scaled to a 16 % annual portfolio
   volatility target, capped by half-Kelly, per-name, sector and gross limits.
3. **Downside envelope** — a persisted high-water baseline trips a drawdown
   circuit breaker at 12 %, halts new entries, and releases only after a 5 %
   recovery.  A 200-day regime brake steps gross exposure down in four rungs
   (100 / 75 / 50 / 25 %) instead of jumping to cash.  An extreme branch can
   still force 0 %.
4. **Position lifecycle** — ATR stops, a trailing stop and winner pyramiding.

Every guard has a validating entry point that *raises* ``RiskLimitError`` on a
breach.  Limits are never silently clamped when a caller asks for more risk;
sizing simply never constructs an over-limit book in the first place.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

RISK_ON = "RISK_ON"
DEFENSIVE = "DEFENSIVE"
HALTED = "HALTED"
EXTREME = "EXTREME"
CASH = "CASH"

ACTION_HOLD = "HOLD"
ACTION_EXIT = "EXIT"
ACTION_PYRAMID = "PYRAMID"

DEFAULT_V11_CONFIG: Dict[str, Any] = {
    "min_positions": 10,
    "target_positions": 15,
    "max_positions": 25,
    "max_position_weight": 0.12,
    "max_sector_weight": 0.25,
    "assumed_correlation": 0.35,
    "max_gross": 1.25,
    "margin_limit": 0.25,
    "cash_only": False,
    "vol_target": 0.16,
    "vol_cap": 0.22,
    "min_position_vol": 0.08,
    "kelly_fraction": 0.50,
    "kelly_cap": 0.12,
    "min_weight": 0.005,
    "selection_buffer": 0.0,
    "trend_filter": "none",
    "trend_filter_buffer": 0.0,
    "momentum_windows": (21, 63, 126, 252),
    "momentum_weights": (0.10, 0.25, 0.35, 0.30),
    "momentum_scale": 0.30,
    "factor_weights": {"trend": 0.40, "momentum": 0.40, "quality": 0.20},
    "min_dollar_volume": 1_000_000.0,
    "min_price": 1.0,
    "rebalance_sessions": 21,
    "derisk_drawdown": 0.12,
    "halt_drawdown": 0.20,
    "recovery_drawdown": 0.05,
    "breaker_derisk_gross": 0.50,
    "breaker_review_sessions": 63,
    "regime_steps": (0.00, 0.25, 0.50, 0.75, 1.00),
    "regime_extreme_vol": 0.55,
    "regime_extreme_distance": -0.20,
    "atr_window": 14,
    "atr_stop_multiple": 3.0,
    "trailing_stop_pct": 0.18,
    "max_entry_loss_pct": 0.15,
    "pyramid_thresholds": (0.10, 0.20),
    "pyramid_add_fraction": 0.25,
    "min_history": 252,
    "exclude_tickers": ("SPY", "QQQ", "TQQQ", "QLD", "BIL", "UPRO", "SSO", "SHY"),
}

# Research profile for the T-V11B momentum-tilt hypothesis.  It is a separate
# constant so the audited DEFAULT_V11_CONFIG and its tests remain unchanged.
# The runner selects it with ``--profile momentum``.  It deliberately keeps the
# full downside envelope (drawdown breaker, stepped regime brake, ATR/trailing
# stops) and stays cash-only at a 1.00x gross cap; only the ranking, sizing and
# holding count differ from the baseline.
V11_MOMENTUM_CONFIG: Dict[str, Any] = dict(
    DEFAULT_V11_CONFIG,
    min_positions=7,
    target_positions=7,
    max_positions=7,
    max_position_weight=0.50,
    max_sector_weight=0.60,
    cash_only=True,
    max_gross=1.0,
    margin_limit=0.0,
    vol_target=0.35,
    vol_cap=0.50,
    min_position_vol=0.06,
    kelly_fraction=1.0,
    kelly_cap=0.50,
    min_weight=0.0,
    selection_buffer=0.0,
    momentum_windows=(21, 63, 126, 252),
    momentum_weights=(0.10, 0.25, 0.35, 0.30),
    momentum_scale=0.30,
    factor_weights={"trend": 0.0, "momentum": 1.0, "quality": 0.0},
    rebalance_sessions=1,
    exclude_tickers=("SPY", "TQQQ", "QLD", "BIL", "UPRO", "SSO", "SHY"),
)

# A second research profile adds a small slow-trend and quality overlay to the
# 7-name momentum book.  The overlay only changes the ranking blend; the
# downside envelope, 1.00x cash-only gross cap and safety thresholds are the
# same as V11_MOMENTUM_CONFIG.  The runner selects it with
# ``--profile momentum_blend``.
V11_MOMENTUM_BLEND_CONFIG: Dict[str, Any] = dict(
    V11_MOMENTUM_CONFIG,
    min_position_vol=0.08,
    momentum_weights=(0.0, 0.30, 0.40, 0.30),
    factor_weights={"trend": 0.10, "momentum": 0.80, "quality": 0.10},
)

# A third research profile adds a per-name long-term trend gate on top of the
# momentum blend.  A name is only eligible when its own 50-day SMA sits at or
# above its 200-day SMA (a golden-cross regime gate); the ranking blend and the
# downside envelope (drawdown breaker, stepped regime brake, ATR/trailing
# stops, 1.00x cash-only gross cap) are unchanged.  This makes the book *more*
# defensive than the baseline, never less.  The runner selects it with
# ``--profile trend_filter``.
V11_TREND_FILTER_CONFIG: Dict[str, Any] = dict(
    V11_MOMENTUM_BLEND_CONFIG,
    trend_filter="golden_cross",
)

# A fourth research profile shifts ten points of the momentum blend from the
# 126-day window to the 63-day window.  It inherits the golden-cross trend gate,
# the 7-name book, the 1.00x cash-only cap and every safety threshold from
# ``V11_TREND_FILTER_CONFIG`` unchanged; only the momentum window weighting
# moves.  The runner selects it with ``--profile momentum_tilt``.
V11_MOMENTUM_TILT_CONFIG: Dict[str, Any] = dict(
    V11_TREND_FILTER_CONFIG,
    momentum_weights=(0.0, 0.40, 0.30, 0.30),
)

# A fifth research profile lengthens the momentum blend: it moves ten points
# from the 63-day window to the 252-day window and restores a 20% quality
# weight.  The slower, less noisy ranking is intended to reduce turnover in the
# 7-name book without touching the golden-cross gate, the 1.00x cash-only cap
# or any safety threshold.  The runner selects it with
# ``--profile momentum_long``.
V11_MOMENTUM_LONG_CONFIG: Dict[str, Any] = dict(
    V11_MOMENTUM_TILT_CONFIG,
    momentum_weights=(0.0, 0.30, 0.30, 0.40),
    factor_weights={"trend": 0.0, "momentum": 0.80, "quality": 0.20},
)

# A sixth research profile tightens the per-name weight cap from 50% to 24%.
# Inverse-volatility sizing otherwise lets a low-volatility defensive ETF such
# as TLT take an outsized share of the 7-name book; the tighter cap spreads the
# same 1.00x cash-only gross across more of the ranked names without changing
# the golden-cross gate or any safety threshold.  The runner selects it with
# ``--profile momentum_cap``.
V11_MOMENTUM_CAP_CONFIG: Dict[str, Any] = dict(
    V11_MOMENTUM_LONG_CONFIG,
    max_position_weight=0.24,
)

# The volatility floor says how volatile a name is assumed to be for inverse
# volatility sizing.  Raising it from 0.08 to 0.16 compresses the weight gap
# between the calmest and the most volatile eligible ETFs, so the 7-name book
# stops over-weighting defensive low-volatility names and gives the higher-beta
# sector leaders closer to an equal share.  The holding count, golden-cross
# gate, 1.00x cash-only cap and every safety threshold are unchanged.  The
# runner selects it with ``--profile vol_floor``.
V11_VOL_FLOOR_CONFIG: Dict[str, Any] = dict(
    V11_MOMENTUM_CAP_CONFIG,
    min_position_vol=0.16,
)

# A seventh research profile tightens the simulator's reconcile band from 20%
# to 15% of equity.  The book is still decided every session from the same
# ranking, sizing and safety envelope; only the drift tolerance at which the
# host actually trades the target back to size changes, so the momentum book is
# tracked more closely instead of being allowed to drift a fifth of equity away
# from its target.  The runner selects it with ``--profile rebalance_band``.
V11_REBALANCE_BAND_CONFIG: Dict[str, Any] = dict(
    V11_VOL_FLOOR_CONFIG,
    rebalance_band=0.15,
)


class RiskLimitError(ValueError):
    """Raised when a requested target would breach the V11 risk envelope."""


def resolve_config(config: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    merged = dict(DEFAULT_V11_CONFIG)
    if config:
        merged.update(dict(config))
    merged["factor_weights"] = dict(
        DEFAULT_V11_CONFIG["factor_weights"],
        **dict(merged.get("factor_weights") or {}),
    )
    return merged


def effective_max_gross(cfg: Mapping[str, Any]) -> float:
    cap = float(cfg["max_gross"])
    if bool(cfg.get("cash_only")):
        return min(cap, 1.0)
    return min(cap, 1.0 + max(0.0, float(cfg["margin_limit"])))


def _clip(value: float, low: float = -1.0, high: float = 1.0) -> float:
    if not math.isfinite(value):
        return low
    return max(low, min(high, value))


@dataclass(frozen=True)
class V11Candidate:
    """Point-in-time inputs for one name.

    All prices/returns are known at the decision session's close.  Quality
    fields are slow-moving fundamentals supplied from the pinned snapshot; the
    engine never fetches them from a future period.
    """

    ticker: str
    sector: str
    close: float
    sma200: float
    sma50: float = 0.0
    ret_21: float = 0.0
    ret_63: float = 0.0
    ret_126: float = 0.0
    ret_252: float = 0.0
    vol_63: float = 0.20
    atr_pct: float = 0.02
    dollar_volume: float = 0.0
    roe: float = 0.10
    debt_to_equity: float = 0.50
    gross_margin_stability: float = 0.75
    positive_earnings: bool = True


@dataclass(frozen=True)
class V11Score:
    candidate: V11Candidate
    trend: float
    momentum: float
    quality: float
    composite: float
    rank: int = 0


@dataclass(frozen=True)
class V11Target:
    ticker: str
    sector: str
    weight: float
    score: float = 0.0
    volatility: float = 0.0
    reason: str = ""


@dataclass
class V11State:
    """State carried between sessions; the breaker baseline is persisted."""

    regime: str = CASH
    brake_step: int = 0
    brake_multiplier: float = 0.0
    breaker_baseline: Optional[float] = None
    breaker_tripped: bool = False
    halt_new_entries: bool = False
    halt_sessions: int = 0
    breaker_drawdown: float = 0.0
    last_equity: Optional[float] = None
    last_gross: float = 0.0
    held_tickers: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "regime": self.regime,
            "brake_step": self.brake_step,
            "brake_multiplier": self.brake_multiplier,
            "breaker_baseline": self.breaker_baseline,
            "breaker_tripped": self.breaker_tripped,
            "halt_new_entries": self.halt_new_entries,
            "halt_sessions": self.halt_sessions,
            "breaker_drawdown": self.breaker_drawdown,
            "last_equity": self.last_equity,
            "last_gross": self.last_gross,
            "held_tickers": list(self.held_tickers),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "V11State":
        return cls(
            regime=str(payload.get("regime", CASH)),
            brake_step=int(payload.get("brake_step", 0)),
            brake_multiplier=float(payload.get("brake_multiplier", 0.0)),
            breaker_baseline=payload.get("breaker_baseline"),
            breaker_tripped=bool(payload.get("breaker_tripped", False)),
            halt_new_entries=bool(payload.get("halt_new_entries", False)),
            halt_sessions=int(payload.get("halt_sessions", 0)),
            breaker_drawdown=float(payload.get("breaker_drawdown", 0.0)),
            last_equity=payload.get("last_equity"),
            last_gross=float(payload.get("last_gross", 0.0)),
            held_tickers=tuple(payload.get("held_tickers") or ()),
        )


@dataclass(frozen=True)
class V11BreakerDecision:
    tripped: bool
    halted: bool
    baseline: float
    drawdown: float
    gross_multiplier: float
    recovered: bool
    notes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class V11RegimeBrake:
    step: int
    multiplier: float
    extreme: bool
    notes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class V11Frame:
    as_of: Any
    market_close: float
    market_sma200: float
    market_vol20: float
    candidates: Tuple[V11Candidate, ...] = ()
    equity: Optional[float] = None


@dataclass(frozen=True)
class V11Decision:
    as_of: Any
    regime: str
    targets: Tuple[V11Target, ...]
    gross_target: float
    brake_multiplier: float
    breaker: V11BreakerDecision
    ranked: Tuple[V11Score, ...] = ()
    state: V11State = field(compare=False, default_factory=V11State)
    notes: Tuple[str, ...] = ()


@dataclass(frozen=True)
class V11PositionRisk:
    action: str
    stop_price: float
    reason: str
    add_fraction: float = 0.0


def _trend_score(candidate: V11Candidate) -> float:
    if candidate.close <= 0 or candidate.sma200 <= 0:
        return -1.0
    distance = candidate.close / candidate.sma200 - 1.0
    slope = (
        candidate.sma50 / candidate.sma200 - 1.0
        if candidate.sma50 > 0 and candidate.sma200 > 0
        else 0.0
    )
    return _clip(0.65 * _clip(distance / 0.15) + 0.35 * _clip(slope / 0.05))


def _momentum_score(candidate: V11Candidate, cfg: Mapping[str, Any]) -> float:
    windows = tuple(cfg["momentum_windows"])
    weights = tuple(cfg["momentum_weights"])
    values = (
        candidate.ret_21,
        candidate.ret_63,
        candidate.ret_126,
        candidate.ret_252,
    )
    if len(windows) != len(weights):
        raise ValueError("momentum_windows and momentum_weights must align")
    blended = sum(weight * value for weight, value in zip(weights, values))
    scale = max(1e-9, float(cfg.get("momentum_scale", 0.30)))
    return _clip(blended / scale)


def _quality_score(candidate: V11Candidate) -> float:
    roe = _clip(candidate.roe / 0.20)
    debt = max(0.0, candidate.debt_to_equity)
    leverage = _clip(2.0 / (1.0 + debt) - 1.0)
    stability = _clip((candidate.gross_margin_stability - 0.5) * 2.0)
    earnings = 1.0 if candidate.positive_earnings else -1.0
    low_vol = _clip((0.35 - candidate.vol_63) / 0.25)
    return (
        0.30 * roe
        + 0.20 * leverage
        + 0.20 * stability
        + 0.15 * earnings
        + 0.15 * low_vol
    )


def score_candidates(
    candidates: Iterable[V11Candidate],
    config: Optional[Mapping[str, Any]] = None,
) -> Tuple[V11Score, ...]:
    """Return a deterministic ranking.

    Order: composite descending, momentum descending, ticker ascending.  The
    final ticker key makes ties total and reproducible across Python versions.
    """

    cfg = resolve_config(config)
    factor = cfg["factor_weights"]
    rows: List[V11Score] = []
    for candidate in candidates:
        trend = _trend_score(candidate)
        momentum = _momentum_score(candidate, cfg)
        quality = _quality_score(candidate)
        composite = (
            float(factor.get("trend", 0.0)) * trend
            + float(factor.get("momentum", 0.0)) * momentum
            + float(factor.get("quality", 0.0)) * quality
        )
        rows.append(
            V11Score(
                candidate=candidate,
                trend=trend,
                momentum=momentum,
                quality=quality,
                composite=composite,
            )
        )
    rows.sort(key=lambda row: (-round(row.composite, 12), -round(row.momentum, 12), row.candidate.ticker))
    return tuple(replace(row, rank=index) for index, row in enumerate(rows))


def eligible_candidates(
    scored: Sequence[V11Score], config: Optional[Mapping[str, Any]] = None
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    minimum = float(cfg["min_dollar_volume"])
    min_price = float(cfg["min_price"])
    mode = str(cfg.get("trend_filter", "none") or "none").strip().lower()
    trend_buffer = max(0.0, float(cfg.get("trend_filter_buffer", 0.0) or 0.0))

    def _trend_ok(candidate: V11Candidate) -> bool:
        if mode in ("", "none"):
            return True
        if candidate.sma200 <= 0:
            return False
        if mode == "golden_cross":
            return candidate.sma50 > 0 and candidate.sma50 >= candidate.sma200
        if mode == "sma200":
            return candidate.close >= candidate.sma200 * (1.0 + trend_buffer)
        raise ValueError(f"unknown trend_filter mode {mode!r}")

    return tuple(
        row
        for row in scored
        if row.candidate.close >= min_price
        and row.candidate.dollar_volume >= minimum
        and row.candidate.vol_63 > 0
        and _trend_ok(row.candidate)
    )


def select_positions(
    scored: Sequence[V11Score],
    config: Optional[Mapping[str, Any]] = None,
    *,
    allowed: Optional[Iterable[str]] = None,
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    allowed_set = set(allowed) if allowed is not None else None
    rows = [
        row
        for row in eligible_candidates(scored, cfg)
        if allowed_set is None or row.candidate.ticker in allowed_set
    ]
    cap = max(1, min(int(cfg["max_positions"]), int(cfg["target_positions"])))
    rows = rows[:cap]
    minimum = max(0, int(cfg["min_positions"]))
    if len(rows) < minimum:
        rows = [
            row
            for row in eligible_candidates(scored, cfg)
            if allowed_set is None or row.candidate.ticker in allowed_set
        ][:cap]
    return tuple(rows)


def _sector_of(candidate: V11Candidate) -> str:
    return (candidate.sector or "Unknown").strip() or "Unknown"


def apply_sector_caps(
    weights: Mapping[str, float],
    sectors: Mapping[str, str],
    config: Optional[Mapping[str, Any]] = None,
) -> Dict[str, float]:
    """Trim every sector to its cap, proportionally inside the sector."""

    cfg = resolve_config(config)
    cap = max(0.0, float(cfg["max_sector_weight"]))
    by_sector: Dict[str, List[str]] = {}
    for ticker in weights:
        by_sector.setdefault(sectors.get(ticker, "Unknown"), []).append(ticker)
    out = dict(weights)
    for tickers in by_sector.values():
        total = sum(max(0.0, out[t]) for t in tickers)
        if total > cap and total > 0:
            scale = cap / total
            for ticker in tickers:
                out[ticker] = max(0.0, out[ticker]) * scale
    return out


def _inverse_vol_weights(
    rows: Sequence[V11Score], gross_target: float, cfg: Mapping[str, Any]
) -> Dict[str, float]:
    if not rows or gross_target <= 0:
        return {}
    vols = [
        max(float(cfg["min_position_vol"]), max(row.candidate.vol_63, 0.01))
        for row in rows
    ]
    inverse = [1.0 / vol for vol in vols]
    total_inverse = sum(inverse)
    raw = [value / total_inverse for value in inverse]
    rho = _clip(float(cfg["assumed_correlation"]), 0.0, 0.95)
    variance = 0.0
    for i, wi in enumerate(raw):
        variance += wi * wi * vols[i] * vols[i] * (1.0 - rho)
        for j, wj in enumerate(raw):
            if i == j:
                continue
            variance += wi * wj * vols[i] * vols[j] * rho
    portfolio_vol = math.sqrt(max(variance, 0.0))
    vol_budget = float(cfg["vol_target"]) * min(
        1.0, gross_target / max(effective_max_gross(cfg), 1e-9)
    )
    vol_budget = min(vol_budget, float(cfg["vol_cap"]))
    scale = vol_budget / portfolio_vol if portfolio_vol > 0 else 0.0
    scale = min(scale, max(0.0, gross_target))
    weights: Dict[str, float] = {}
    for row, raw_weight, vol in zip(rows, raw, vols):
        expected = max(0.02, 0.05 + 0.10 * row.momentum)
        kelly = (
            float(cfg["kelly_fraction"]) * expected / (vol * vol)
            if vol > 0
            else 0.0
        )
        kelly_cap = min(
            float(cfg["max_position_weight"]),
            float(cfg["kelly_cap"]),
            max(0.0, kelly),
        )
        weight = min(raw_weight * scale, kelly_cap)
        if weight >= float(cfg["min_weight"]):
            weights[row.candidate.ticker] = weight
    gross = sum(weights.values())
    if gross > gross_target and gross > 0:
        factor = gross_target / gross
        weights = {ticker: weight * factor for ticker, weight in weights.items()}
    return weights


def size_positions(
    rows: Sequence[V11Score],
    gross_target: float,
    config: Optional[Mapping[str, Any]] = None,
) -> Tuple[V11Target, ...]:
    cfg = resolve_config(config)
    cap = effective_max_gross(cfg)
    target = max(0.0, float(gross_target))
    if target > cap + 1e-12:
        raise RiskLimitError(
            f"requested gross {target:.4f} exceeds hard cap {cap:.4f}"
        )
    weights = _inverse_vol_weights(rows, target, cfg)
    sectors = {row.candidate.ticker: _sector_of(row.candidate) for row in rows}
    weights = apply_sector_caps(weights, sectors, cfg)
    weights = {
        ticker: weight
        for ticker, weight in weights.items()
        if weight >= float(cfg["min_weight"])
    }
    gross = sum(weights.values())
    if gross > cap + 1e-12:
        raise RiskLimitError(f"sized gross {gross:.4f} exceeds hard cap {cap:.4f}")
    row_by_ticker = {row.candidate.ticker: row for row in rows}
    return tuple(
        V11Target(
            ticker=ticker,
            sector=sectors[ticker],
            weight=weight,
            score=row_by_ticker[ticker].composite,
            volatility=row_by_ticker[ticker].candidate.vol_63,
            reason="rank",
        )
        for ticker, weight in sorted(weights.items())
    )


def validate_targets(
    targets: Sequence[V11Target] | Mapping[str, float],
    sectors: Mapping[str, str],
    config: Optional[Mapping[str, Any]] = None,
) -> float:
    """Raise ``RiskLimitError`` if a book breaches any hard envelope limit."""

    cfg = resolve_config(config)
    if isinstance(targets, Mapping):
        items = [
            V11Target(ticker=str(ticker), sector=sectors.get(str(ticker), "Unknown"), weight=float(weight))
            for ticker, weight in targets.items()
        ]
    else:
        items = list(targets)
    cap = effective_max_gross(cfg)
    if any(item.weight < -1e-12 for item in items):
        raise RiskLimitError("negative target weight")
    gross = sum(item.weight for item in items)
    if gross > cap + 1e-9:
        raise RiskLimitError(f"gross {gross:.6f} exceeds hard cap {cap:.6f}")
    per_name = float(cfg["max_position_weight"])
    for item in items:
        if item.weight > per_name + 1e-9:
            raise RiskLimitError(
                f"{item.ticker} weight {item.weight:.6f} exceeds {per_name:.6f}"
            )
    sector_weights: Dict[str, float] = {}
    for item in items:
        sector = item.sector or sectors.get(item.ticker, "Unknown")
        sector_weights[sector] = sector_weights.get(sector, 0.0) + item.weight
    sector_cap = float(cfg["max_sector_weight"])
    for sector, weight in sector_weights.items():
        if weight > sector_cap + 1e-9:
            raise RiskLimitError(
                f"sector {sector} weight {weight:.6f} exceeds {sector_cap:.6f}"
            )
    return gross


def validate_margin(requested_gross: float, config: Optional[Mapping[str, Any]] = None) -> float:
    cfg = resolve_config(config)
    cap = effective_max_gross(cfg)
    margin = max(0.0, float(cfg["margin_limit"]))
    if requested_gross > cap + 1e-12:
        raise RiskLimitError(
            f"requested gross {requested_gross:.4f} exceeds cap {cap:.4f}"
        )
    if requested_gross > 1.0 and bool(cfg.get("cash_only")):
        raise RiskLimitError("cash-only mode cannot use margin")
    if requested_gross > 1.0 + margin + 1e-12:
        raise RiskLimitError(
            f"requested gross {requested_gross:.4f} exceeds 1.0 + margin {margin:.4f}"
        )
    return requested_gross


def _regime_notes(distance: float, extremes: Sequence[str]) -> Tuple[str, ...]:
    notes = list(extremes)
    if distance < 0:
        notes.append("below_sma200")
    else:
        notes.append("above_sma200")
    return tuple(notes)


def evaluate_regime_brake(
    market_close: float,
    market_sma200: float,
    market_vol20: float,
    config: Optional[Mapping[str, Any]] = None,
) -> V11RegimeBrake:
    """Step the gross multiplier down; only the extreme branch may reach zero."""

    cfg = resolve_config(config)
    steps = tuple(float(value) for value in cfg["regime_steps"])
    if not steps:
        steps = (1.0,)
    if market_sma200 <= 0 or market_close <= 0:
        return V11RegimeBrake(step=0, multiplier=0.0, extreme=True, notes=("no_market_trend",))
    distance = market_close / market_sma200 - 1.0
    extreme_vol = float(cfg["regime_extreme_vol"])
    extreme_distance = float(cfg["regime_extreme_distance"])
    extremes: List[str] = []
    if market_vol20 >= extreme_vol:
        extremes.append("extreme_vol")
    if distance <= extreme_distance:
        extremes.append("extreme_trend")
    if extremes:
        return V11RegimeBrake(step=0, multiplier=0.0, extreme=True, notes=tuple(extremes))
    if distance >= 0:
        step = len(steps) - 1
    elif distance >= -0.02:
        step = max(0, len(steps) - 2)
    elif distance >= -0.05:
        step = max(0, len(steps) - 3)
    elif distance >= -0.10:
        step = max(0, len(steps) - 4)
    else:
        step = 1 if len(steps) > 1 else 0
    return V11RegimeBrake(
        step=step,
        multiplier=steps[step],
        extreme=False,
        notes=_regime_notes(distance, extremes),
    )


def update_drawdown_breaker(
    state: V11State,
    equity: Optional[float],
    config: Optional[Mapping[str, Any]] = None,
) -> V11BreakerDecision:
    """Persist a high-water baseline and return the breaker's gross multiplier."""

    cfg = resolve_config(config)
    if equity is None or not math.isfinite(float(equity)) or float(equity) <= 0:
        baseline = float(state.breaker_baseline or 0.0)
        tripped = bool(state.breaker_tripped)
        halted = bool(state.halt_new_entries)
        multiplier = float(cfg["breaker_derisk_gross"]) if tripped else 1.0
        return V11BreakerDecision(
            tripped=tripped,
            halted=halted,
            baseline=baseline,
            drawdown=float(state.breaker_drawdown),
            gross_multiplier=multiplier,
            recovered=False,
            notes=("no_equity",),
        )
    value = float(equity)
    if state.breaker_baseline is None or float(state.breaker_baseline) <= 0:
        state.breaker_baseline = value
        state.breaker_tripped = False
        state.halt_new_entries = False
        state.halt_sessions = 0
        state.breaker_drawdown = 0.0
        return V11BreakerDecision(
            tripped=False,
            halted=False,
            baseline=value,
            drawdown=0.0,
            gross_multiplier=1.0,
            recovered=False,
            notes=("baseline_initialised",),
        )

    baseline = float(state.breaker_baseline)
    if value > baseline:
        baseline = value
        state.breaker_baseline = baseline
        state.breaker_tripped = False
        state.halt_new_entries = False
        state.halt_sessions = 0
        state.breaker_drawdown = 0.0
        return V11BreakerDecision(
            tripped=False,
            halted=False,
            baseline=baseline,
            drawdown=0.0,
            gross_multiplier=1.0,
            recovered=True,
            notes=("new_high",),
        )

    drawdown = max(0.0, (baseline - value) / baseline)
    state.breaker_drawdown = drawdown
    recovered = False
    if state.breaker_tripped and drawdown <= float(cfg["recovery_drawdown"]):
        state.breaker_tripped = False
        state.halt_new_entries = False
        state.halt_sessions = 0
        recovered = True
    if drawdown >= float(cfg["halt_drawdown"]):
        state.breaker_tripped = True
        state.halt_new_entries = True
    elif drawdown >= float(cfg["derisk_drawdown"]):
        state.breaker_tripped = True
        state.halt_new_entries = True
    if state.halt_new_entries:
        state.halt_sessions += 1
        review = int(cfg.get("breaker_review_sessions", 0) or 0)
        if review > 0 and state.halt_sessions >= review:
            state.breaker_baseline = value
            state.breaker_tripped = False
            state.halt_new_entries = False
            state.halt_sessions = 0
            state.breaker_drawdown = 0.0
            return V11BreakerDecision(
                tripped=False,
                halted=False,
                baseline=value,
                drawdown=0.0,
                gross_multiplier=1.0,
                recovered=True,
                notes=("breaker_review_reset",),
            )
    multiplier = 1.0
    if state.breaker_tripped:
        multiplier = float(cfg["breaker_derisk_gross"])
    return V11BreakerDecision(
        tripped=bool(state.breaker_tripped),
        halted=bool(state.halt_new_entries),
        baseline=float(state.breaker_baseline),
        drawdown=drawdown,
        gross_multiplier=multiplier,
        recovered=recovered,
        notes=(("recovered",) if recovered else ("drawdown_breach",) if state.breaker_tripped else ()),
    )


def evaluate_position_risk(
    entry_price: float,
    current_price: float,
    atr: float,
    peak_price: float,
    sessions_held: int,
    config: Optional[Mapping[str, Any]] = None,
) -> V11PositionRisk:
    cfg = resolve_config(config)
    if entry_price <= 0 or current_price <= 0:
        return V11PositionRisk(ACTION_EXIT, 0.0, "invalid_price")
    atr = max(0.0, float(atr))
    peak = max(float(peak_price), current_price)
    hard_stop = entry_price - float(cfg["atr_stop_multiple"]) * atr
    trailing = peak * (1.0 - float(cfg["trailing_stop_pct"]))
    max_loss = entry_price * (1.0 - float(cfg["max_entry_loss_pct"]))
    stop_price = max(hard_stop, trailing, max_loss)
    if current_price <= stop_price + 1e-12:
        reason = (
            "trailing_stop"
            if trailing >= hard_stop and trailing >= max_loss
            else "atr_stop"
            if hard_stop >= max_loss
            else "max_loss"
        )
        return V11PositionRisk(ACTION_EXIT, stop_price, reason)
    gain = current_price / entry_price - 1.0
    thresholds = sorted(float(value) for value in cfg["pyramid_thresholds"])
    reached = sum(1 for threshold in thresholds if gain >= threshold)
    add = min(1.0, float(cfg["pyramid_add_fraction"]) * reached)
    if add > 0:
        return V11PositionRisk(ACTION_PYRAMID, stop_price, "winner_pyramid", add)
    return V11PositionRisk(ACTION_HOLD, stop_price, "hold")


def pyramid_add_fraction(
    entry_price: float,
    current_price: float,
    config: Optional[Mapping[str, Any]] = None,
) -> float:
    cfg = resolve_config(config)
    if entry_price <= 0 or current_price <= 0:
        return 0.0
    gain = current_price / entry_price - 1.0
    thresholds = sorted(float(value) for value in cfg["pyramid_thresholds"])
    add = float(cfg["pyramid_add_fraction"])
    reached = sum(1 for threshold in thresholds if gain >= threshold)
    return min(1.0, add * reached)


def _cash_decision(
    as_of: Any,
    state: V11State,
    breaker: V11BreakerDecision,
    brake: V11RegimeBrake,
    notes: Sequence[str],
) -> V11Decision:
    return V11Decision(
        as_of=as_of,
        regime=CASH,
        targets=(),
        gross_target=0.0,
        brake_multiplier=brake.multiplier,
        breaker=breaker,
        ranked=(),
        state=state,
        notes=tuple(notes),
    )


def generate_v11_decision(
    frame: Optional[V11Frame],
    state: Optional[V11State] = None,
    config: Optional[Mapping[str, Any]] = None,
    *,
    held: Optional[Iterable[str]] = None,
) -> V11Decision:
    """Map a session's close to the book to hold from the next open."""

    cfg = resolve_config(config)
    state = state or V11State()
    equity = frame.equity if frame is not None else state.last_equity
    breaker = update_drawdown_breaker(state, equity, cfg)
    held_set = set(held if held is not None else state.held_tickers)
    if frame is None:
        state.regime = CASH
        state.brake_multiplier = 0.0
        state.last_gross = 0.0
        return _cash_decision(None, state, breaker, V11RegimeBrake(0, 0.0, False), ("no_frame",))

    brake = evaluate_regime_brake(
        float(frame.market_close),
        float(frame.market_sma200),
        float(frame.market_vol20),
        cfg,
    )
    if frame.market_sma200 <= 0 or frame.market_close <= 0:
        state.regime = CASH
        state.brake_step = brake.step
        state.brake_multiplier = 0.0
        state.last_equity = equity
        state.last_gross = 0.0
        return _cash_decision(frame.as_of, state, breaker, brake, ("not_ready",))

    scored = score_candidates(frame.candidates, cfg)
    allowed = held_set if breaker.halted else None
    selected = select_positions(scored, cfg, allowed=allowed)
    buffer = max(0.0, float(cfg.get("selection_buffer", 0.0) or 0.0))
    if buffer > 0 and selected and held_set and not breaker.halted:
        best = selected[0]
        eligible = eligible_candidates(scored, cfg)
        current = next(
            (
                row
                for row in eligible
                if row.candidate.ticker in held_set
                and row.candidate.ticker != best.candidate.ticker
                and row.momentum >= best.momentum - buffer
            ),
            None,
        )
        if current is not None:
            cap = max(1, min(int(cfg["max_positions"]), int(cfg["target_positions"])))
            selected = (current,) + tuple(
                row for row in selected if row.candidate.ticker != current.candidate.ticker
            )
            selected = selected[:cap]
    gross = effective_max_gross(cfg) * brake.multiplier * breaker.gross_multiplier
    if breaker.halted:
        gross = min(gross, effective_max_gross(cfg) * brake.multiplier * float(cfg["breaker_derisk_gross"]))
    targets = size_positions(selected, gross, cfg) if gross > 0 else ()
    if targets:
        validate_targets(targets, {t.ticker: t.sector for t in targets}, cfg)

    if brake.extreme:
        regime = EXTREME
    elif breaker.halted:
        regime = HALTED
    elif brake.multiplier < 1.0 or breaker.tripped:
        regime = DEFENSIVE
    else:
        regime = RISK_ON
    if not targets and not brake.extreme and not breaker.halted:
        regime = CASH

    notes = brake.notes + breaker.notes
    if breaker.halted:
        notes = notes + ("entries_halted",)
    if len(selected) < int(cfg["min_positions"]):
        notes = notes + ("below_min_positions",)

    state.regime = regime
    state.brake_step = brake.step
    state.brake_multiplier = brake.multiplier
    state.last_equity = equity
    state.last_gross = sum(target.weight for target in targets)
    state.held_tickers = tuple(target.ticker for target in targets)
    return V11Decision(
        as_of=frame.as_of,
        regime=regime,
        targets=targets,
        gross_target=sum(target.weight for target in targets),
        brake_multiplier=brake.multiplier,
        breaker=breaker,
        ranked=scored,
        state=state,
        notes=notes,
    )


__all__ = [
    "ACTION_EXIT",
    "ACTION_HOLD",
    "ACTION_PYRAMID",
    "CASH",
    "DEFAULT_V11_CONFIG",
    "V11_MOMENTUM_CONFIG",
    "V11_MOMENTUM_BLEND_CONFIG",
    "V11_MOMENTUM_CAP_CONFIG",
    "V11_MOMENTUM_LONG_CONFIG",
    "V11_MOMENTUM_TILT_CONFIG",
    "V11_TREND_FILTER_CONFIG",
    "V11_REBALANCE_BAND_CONFIG",
    "V11_VOL_FLOOR_CONFIG",
    "DEFENSIVE",
    "EXTREME",
    "HALTED",
    "RISK_ON",
    "RiskLimitError",
    "V11BreakerDecision",
    "V11Candidate",
    "V11Decision",
    "V11Frame",
    "V11PositionRisk",
    "V11RegimeBrake",
    "V11Score",
    "V11State",
    "V11Target",
    "apply_sector_caps",
    "effective_max_gross",
    "eligible_candidates",
    "evaluate_position_risk",
    "evaluate_regime_brake",
    "generate_v11_decision",
    "pyramid_add_fraction",
    "resolve_config",
    "score_candidates",
    "select_positions",
    "size_positions",
    "update_drawdown_breaker",
    "validate_margin",
    "validate_targets",
]
