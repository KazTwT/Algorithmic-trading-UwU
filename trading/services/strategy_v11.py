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
    "momentum_windows": (21, 63, 126, 252),
    "momentum_weights": (0.10, 0.25, 0.35, 0.30),
    # The original score saturates at +/-1 after dividing by 30 %; that turns
    # every very strong name into a tie.  Set momentum_clip=False to keep the
    # linear ordering among strong movers without touching any risk limit.
    "momentum_scale": 0.30,
    "momentum_clip": True,
    # Optional momentum-acceleration overlay (research only, off by default).
    # Adds ``weight * (ret_63 - ret_63_21_sessions_ago)`` to the 63-session
    # momentum score so the book rotates into names still accelerating rather
    # than names whose 63-session gain is already in the past.  The prior
    # 63-session return is rebuilt from ret_84 and ret_21 without new data.
    "momentum_acceleration_weight": 0.0,
    "factor_weights": {"trend": 0.40, "momentum": 0.40, "quality": 0.20},
    "min_dollar_volume": 1_000_000.0,
    "min_price": 1.0,
    "rebalance_sessions": 21,
    # Selection cadence.  The legacy default re-ranks every session; a longer
    # interval keeps the chosen names fixed between rebalances while the
    # regime brake, breaker and stops are still evaluated every session.
    "selection_rebalance_sessions": 1,
    # Sizing overlay: inverse_vol is the original V11 book.  equal and rank
    # are optional research variants that keep the same gross / per-name /
    # sector validation; they only change how the selected names are weighted.
    "weighting": "inverse_vol",
    # Optional rank-metric overlay: "momentum" is the default; the research
    # variant "momentum_vol" divides momentum by 63-session volatility so the
    # ranking rewards risk-adjusted rather than raw strength.
    "rank_metric": "momentum",
    "rank_decay": 0.60,
    # Absolute trend gate (research only, off by default): a name may be held
    # only while close > SMA200 and its absolute return over the gate window
    # is positive.  Slots that fail the gate stay in cash.
    "trend_gate": False,
    "trend_gate_return": "126",
    # Optional session filter (research only, off by default): require the
    # trailing mean close-to-next-open return to be positive.  This is the
    # daily-bar proxy for the 23/5 overnight leg, not a continuous overnight
    # history.
    "overnight_drift_gate": False,
    "overnight_drift_window": 21,
    "defensive_ticker": "",
    "max_names_per_sector": 0,
    # Barbell (core + tactical) research overlay.  When disabled the engine is
    # byte-for-byte the single-book V11 strategy.  The tactical sleeve is a
    # separate, fixed slice of gross devoted to short-horizon trades; the core
    # sleeve keeps the documented V11S-M5R rules on the remaining slice.
    "tactical_enabled": False,
    "tactical_weight": 0.0,
    "tactical_rule": "momentum10",
    "tactical_positions": 5,
    "tactical_rebalance_sessions": 1,
    "tactical_hold_sessions": 7,
    "tactical_stop_pct": 0.05,
    "tactical_max_names_per_sector": 2,
    "selection_rank_buffer": 0,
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
    ret_5: float = 0.0
    ret_10: float = 0.0
    high_20: float = 0.0
    high_60: float = 0.0
    ret_21: float = 0.0
    ret_42: float = 0.0
    ret_63: float = 0.0
    ret_84: float = 0.0
    ret_105: float = 0.0
    ret_126: float = 0.0
    ret_252: float = 0.0
    ret_12_1: float = 0.0
    overnight_drift_21: float = 0.0
    overnight_drift_63: float = 0.0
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
    selection_tickers: Tuple[str, ...] = ()
    selection_remaining: int = 0
    tactical_tickers: Tuple[str, ...] = ()
    tactical_remaining: Dict[str, int] = field(default_factory=dict)
    tactical_entry_price: Dict[str, float] = field(default_factory=dict)
    tactical_rebalance_remaining: int = 0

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
            "selection_tickers": list(self.selection_tickers),
            "selection_remaining": self.selection_remaining,
            "tactical_tickers": list(self.tactical_tickers),
            "tactical_remaining": dict(self.tactical_remaining),
            "tactical_entry_price": dict(self.tactical_entry_price),
            "tactical_rebalance_remaining": self.tactical_rebalance_remaining,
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
            selection_tickers=tuple(payload.get("selection_tickers") or ()),
            selection_remaining=int(payload.get("selection_remaining", 0)),
            tactical_tickers=tuple(payload.get("tactical_tickers") or ()),
            tactical_remaining={
                str(ticker): int(value)
                for ticker, value in dict(payload.get("tactical_remaining") or {}).items()
            },
            tactical_entry_price={
                str(ticker): float(value)
                for ticker, value in dict(payload.get("tactical_entry_price") or {}).items()
            },
            tactical_rebalance_remaining=int(
                payload.get("tactical_rebalance_remaining", 0)
            ),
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


_LOOKBACK_ALIASES = {
    "12_1": "ret_12_1",
    "12-1": "ret_12_1",
    "252_skip21": "ret_12_1",
    "252-skip-21": "ret_12_1",
}


def _lookback_value(candidate: V11Candidate, label: Any) -> float:
    key = str(label).strip()
    attr = _LOOKBACK_ALIASES.get(key, f"ret_{key}")
    return float(getattr(candidate, attr, 0.0))


def _momentum_score(candidate: V11Candidate, cfg: Mapping[str, Any]) -> float:
    blend = cfg.get("momentum_blend")
    if blend:
        blended = sum(
            float(weight) * _lookback_value(candidate, label)
            for label, weight in dict(blend).items()
        )
    else:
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
    accel_weight = float(cfg.get("momentum_acceleration_weight", 0.0) or 0.0)
    if accel_weight:
        prior_21 = 1.0 + candidate.ret_21
        prior_84 = 1.0 + candidate.ret_84
        if prior_21 > 0 and prior_84 > 0:
            ret_63_prior = prior_84 / prior_21 - 1.0
            blended += accel_weight * (candidate.ret_63 - ret_63_prior)
    scale = float(cfg.get("momentum_scale", 0.30) or 0.30)
    score = blended / scale if scale > 0 else blended
    if bool(cfg.get("momentum_clip", True)):
        return _clip(score)
    return score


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
    rank_metric = str(cfg.get("rank_metric", "momentum") or "momentum").lower()
    risk_adjusted = rank_metric in {"momentum_vol", "momentum/vol", "mom_vol"}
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
        if risk_adjusted:
            composite = momentum / max(float(candidate.vol_63), 0.01)
        rows.append(
            V11Score(
                candidate=candidate,
                trend=trend,
                momentum=momentum,
                quality=quality,
                composite=composite,
            )
        )
    def tie_break(row: V11Score) -> float:
        if risk_adjusted:
            return row.momentum / max(float(row.candidate.vol_63), 0.01)
        return row.momentum

    rows.sort(
        key=lambda row: (
            -round(row.composite, 12),
            -round(tie_break(row), 12),
            row.candidate.ticker,
        )
    )
    return tuple(replace(row, rank=index) for index, row in enumerate(rows))


def eligible_candidates(
    scored: Sequence[V11Score], config: Optional[Mapping[str, Any]] = None
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    minimum = float(cfg["min_dollar_volume"])
    min_price = float(cfg["min_price"])
    return tuple(
        row
        for row in scored
        if row.candidate.close >= min_price
        and row.candidate.dollar_volume >= minimum
        and row.candidate.vol_63 > 0
    )


def _passes_trend_gate(row: V11Score, cfg: Mapping[str, Any]) -> bool:
    if not bool(cfg.get("trend_gate")):
        return True
    candidate = row.candidate
    if candidate.sma200 <= 0 or candidate.close <= candidate.sma200:
        return False
    windows = cfg.get("trend_gate_returns")
    if windows:
        trend_ok = all(
            _lookback_value(candidate, window) > 0.0 for window in windows
        )
    else:
        window = cfg.get("trend_gate_return", "126")
        trend_ok = _lookback_value(candidate, window) > 0.0
    if not trend_ok:
        return False
    if bool(cfg.get("overnight_drift_gate")):
        drift_window = int(cfg.get("overnight_drift_window", 21) or 21)
        drift = float(
            getattr(candidate, f"overnight_drift_{drift_window}", 0.0) or 0.0
        )
        if drift <= 0.0:
            return False
    return True


def select_positions(
    scored: Sequence[V11Score],
    config: Optional[Mapping[str, Any]] = None,
    *,
    allowed: Optional[Iterable[str]] = None,
    previous: Optional[Iterable[str]] = None,
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    allowed_set = set(allowed) if allowed is not None else None
    defensive = str(cfg.get("defensive_ticker") or "").strip()
    rows = [
        row
        for row in eligible_candidates(scored, cfg)
        if (allowed_set is None or row.candidate.ticker in allowed_set)
        and (not defensive or row.candidate.ticker != defensive)
        and _passes_trend_gate(row, cfg)
    ]
    cap = max(1, min(int(cfg["max_positions"]), int(cfg["target_positions"])))
    max_per_sector = max(0, int(cfg.get("max_names_per_sector", 0) or 0))
    buffer = max(0, int(cfg.get("selection_rank_buffer", 0) or 0))

    def take(ordered: Sequence[V11Score]) -> Tuple[V11Score, ...]:
        chosen: List[V11Score] = []
        counts: Dict[str, int] = {}
        seen: set[str] = set()
        for row in ordered:
            ticker = row.candidate.ticker
            if ticker in seen:
                continue
            sector = _sector_of(row.candidate)
            if max_per_sector and counts.get(sector, 0) >= max_per_sector:
                continue
            chosen.append(row)
            seen.add(ticker)
            counts[sector] = counts.get(sector, 0) + 1
            if len(chosen) >= cap:
                break
        return tuple(chosen)

    if buffer and previous:
        order = {row.candidate.ticker: index for index, row in enumerate(rows)}
        locked = [
            row.candidate.ticker
            for row in rows
            if row.candidate.ticker in set(previous)
            and order.get(row.candidate.ticker, cap + buffer) < cap + buffer
        ]
        if locked:
            priority = [row for row in rows if row.candidate.ticker in set(locked)]
            rest = [row for row in rows if row.candidate.ticker not in set(locked)]
            return take(priority + rest)
    return take(rows)


def _tactical_score(row: V11Score, cfg: Mapping[str, Any]) -> Optional[float]:
    """Return a descending sort score for the configured tactical rule.

    ``None`` means the name fails the rule's eligibility filter.  All inputs
    are known at the decision close, so there is no lookahead.
    """

    candidate = row.candidate
    rule = str(cfg.get("tactical_rule", "momentum10") or "momentum10").lower()
    if rule in {"none", "off", "cash"}:
        return None
    if rule in {"breakout", "breakout20", "high20"}:
        if candidate.sma200 <= 0 or candidate.close <= candidate.sma200:
            return None
        if candidate.high_20 <= 0 or candidate.close < candidate.high_20:
            return None
        return candidate.ret_10
    if rule in {"reversal", "reversal5", "short_reversal"}:
        if candidate.sma200 <= 0 or candidate.close <= candidate.sma200:
            return None
        return -candidate.ret_5
    if rule in {"earnings_drift", "drift", "drift10"}:
        if candidate.sma50 <= 0 or candidate.close <= candidate.sma50:
            return None
        if candidate.high_20 <= 0 or candidate.close < candidate.high_20:
            return None
        return candidate.ret_10
    # Default: 10-session momentum above the 50-session mean.
    if candidate.sma50 <= 0 or candidate.close <= candidate.sma50:
        return None
    return candidate.ret_10


def tactical_candidates(
    scored: Sequence[V11Score], config: Optional[Mapping[str, Any]] = None
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    rows: List[Tuple[float, V11Score]] = []
    for row in eligible_candidates(scored, cfg):
        score = _tactical_score(row, cfg)
        if score is not None and math.isfinite(score):
            rows.append((score, row))
    rows.sort(key=lambda item: (-round(item[0], 12), item[1].candidate.ticker))
    return tuple(row for _, row in rows)


def select_tactical(
    scored: Sequence[V11Score],
    config: Optional[Mapping[str, Any]] = None,
    *,
    exclude: Optional[Iterable[str]] = None,
    limit: Optional[int] = None,
) -> Tuple[V11Score, ...]:
    cfg = resolve_config(config)
    excluded = set(exclude or ())
    cap = max(1, int(limit if limit is not None else cfg["tactical_positions"]))
    max_per_sector = max(0, int(cfg.get("tactical_max_names_per_sector", 0) or 0))
    chosen: List[V11Score] = []
    counts: Dict[str, int] = {}
    for row in tactical_candidates(scored, cfg):
        ticker = row.candidate.ticker
        if ticker in excluded:
            continue
        sector = _sector_of(row.candidate)
        if max_per_sector and counts.get(sector, 0) >= max_per_sector:
            continue
        chosen.append(row)
        counts[sector] = counts.get(sector, 0) + 1
        if len(chosen) >= cap:
            break
    return tuple(chosen)


def size_tactical(
    rows: Sequence[V11Score],
    gross_target: float,
    config: Optional[Mapping[str, Any]] = None,
) -> Tuple[V11Target, ...]:
    """Equal-weight the tactical sleeve inside its fixed gross budget."""

    cfg = resolve_config(config)
    if not rows or gross_target <= 0:
        return ()
    per_name = min(
        float(cfg["max_position_weight"]), float(gross_target) / len(rows)
    )
    if per_name < float(cfg["min_weight"]):
        return ()
    return tuple(
        V11Target(
            ticker=row.candidate.ticker,
            sector=_sector_of(row.candidate),
            weight=per_name,
            score=row.composite,
            volatility=row.candidate.vol_63,
            reason="tactical",
        )
        for row in rows
    )


def update_tactical_targets(
    scored: Sequence[V11Score],
    state: V11State,
    config: Optional[Mapping[str, Any]] = None,
    *,
    gross_target: float,
    exclude: Optional[Iterable[str]] = None,
    allow_new: bool = True,
) -> Tuple[V11Target, ...]:
    """Advance the tactical sleeve one session and return its targets.

    The sleeve is a fixed gross slice.  It holds each name for a configured
    number of sessions, exits early on the tactical stop, and only refreshes
    its names every ``tactical_rebalance_sessions`` sessions.  The countdown
    lives in ``V11State`` so the decision remains a pure function of the frame
    plus persisted state.
    """

    cfg = resolve_config(config)
    excluded = set(exclude or ())
    if gross_target <= 0 or not bool(cfg.get("tactical_enabled")):
        state.tactical_tickers = ()
        state.tactical_remaining = {}
        state.tactical_entry_price = {}
        state.tactical_rebalance_remaining = 0
        return ()

    by_ticker = {row.candidate.ticker: row for row in scored}
    stop = max(0.0, float(cfg.get("tactical_stop_pct", 0.05)))
    hold = max(1, int(cfg.get("tactical_hold_sessions", 7)))
    cap = max(1, int(cfg.get("tactical_positions", 5)))

    surviving: List[str] = []
    dropped: set[str] = set()
    remaining: Dict[str, int] = {}
    prices: Dict[str, float] = {}
    for ticker, countdown in dict(state.tactical_remaining).items():
        row = by_ticker.get(ticker)
        if row is None or ticker in excluded:
            dropped.add(ticker)
            continue
        left = int(countdown) - 1
        if left <= 0:
            dropped.add(ticker)
            continue
        entry = float(state.tactical_entry_price.get(ticker, 0.0))
        if entry > 0 and row.candidate.close <= entry * (1.0 - stop):
            dropped.add(ticker)
            continue
        surviving.append(ticker)
        remaining[ticker] = left
        prices[ticker] = entry if entry > 0 else row.candidate.close

    cadence = max(1, int(cfg.get("tactical_rebalance_sessions", 1)))
    cooldown = int(state.tactical_rebalance_remaining)
    if cooldown > 0:
        cooldown -= 1
        add_new = False
    else:
        add_new = allow_new
    if add_new and len(surviving) < cap:
        fresh = select_tactical(
            scored,
            cfg,
            exclude=excluded | set(surviving) | dropped,
            limit=cap - len(surviving),
        )
        if fresh:
            for row in fresh:
                ticker = row.candidate.ticker
                if ticker in remaining:
                    continue
                surviving.append(ticker)
                remaining[ticker] = hold
                prices[ticker] = row.candidate.close
            cooldown = cadence - 1

    surviving = surviving[:cap]
    state.tactical_tickers = tuple(surviving)
    state.tactical_remaining = {
        ticker: remaining[ticker] for ticker in surviving if ticker in remaining
    }
    state.tactical_entry_price = {
        ticker: prices[ticker] for ticker in surviving if ticker in prices
    }
    state.tactical_rebalance_remaining = cooldown
    rows = [by_ticker[ticker] for ticker in surviving if ticker in by_ticker]
    return size_tactical(rows, gross_target, cfg)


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
    weighting = str(cfg.get("weighting", "inverse_vol") or "inverse_vol").lower()
    if weighting == "equal":
        raw = [1.0 / len(rows)] * len(rows)
    elif weighting in {"rank", "rank_exp", "rank_sq"}:
        count = len(rows)
        if weighting == "rank":
            scores = [float(max(1, count - int(row.rank))) for row in rows]
        elif weighting == "rank_sq":
            scores = [float(max(1, count - int(row.rank)) ** 2) for row in rows]
        else:
            decay = max(0.0, float(cfg.get("rank_decay", 0.60) or 0.60))
            scores = [math.exp(-decay * max(0, int(row.rank))) for row in rows]
        total_score = sum(scores)
        raw = [score / total_score for score in scores]
    elif weighting in {"score_sq", "score_squared"}:
        scores = [max(0.01, float(row.momentum)) ** 2 for row in rows]
        total_score = sum(scores)
        raw = [score / total_score for score in scores]
    else:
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
    cadence = max(1, int(cfg.get("selection_rebalance_sessions", 1)))
    trend_gate = bool(cfg.get("trend_gate"))
    defensive = str(cfg.get("defensive_ticker") or "").strip()
    previous_selection = tuple(state.selection_tickers)
    if breaker.halted:
        # While entries are halted the book is limited to names already held;
        # force a fresh selection once the halt releases.
        selected = select_positions(scored, cfg, allowed=allowed)
        state.selection_remaining = 0
    elif (
        cadence > 1
        and state.selection_tickers
        and state.selection_remaining > 0
    ):
        by_ticker = {row.candidate.ticker: row for row in scored}
        selected = tuple(
            by_ticker[ticker]
            for ticker in state.selection_tickers
            if ticker in by_ticker
            and (not defensive or ticker != defensive)
            and _passes_trend_gate(by_ticker[ticker], cfg)
        )
        if len(selected) < int(cfg["min_positions"]) and not trend_gate:
            selected = select_positions(scored, cfg, previous=previous_selection)
            state.selection_tickers = tuple(
                row.candidate.ticker for row in selected
            )
            state.selection_remaining = cadence - 1
        else:
            state.selection_remaining -= 1
    else:
        selected = select_positions(scored, cfg, previous=previous_selection)
        state.selection_tickers = tuple(row.candidate.ticker for row in selected)
        state.selection_remaining = cadence - 1
    total_gross = effective_max_gross(cfg) * brake.multiplier * breaker.gross_multiplier
    if breaker.halted:
        total_gross = min(
            total_gross,
            effective_max_gross(cfg)
            * brake.multiplier
            * float(cfg["breaker_derisk_gross"]),
        )
    tactical_weight = 0.0
    if bool(cfg.get("tactical_enabled")):
        tactical_weight = _clip(
            float(cfg.get("tactical_weight", 0.0) or 0.0), 0.0, 1.0
        )
    core_gross = total_gross * (1.0 - tactical_weight)
    tactical_gross = total_gross * tactical_weight
    targets = list(size_positions(selected, core_gross, cfg)) if core_gross > 0 else []
    if defensive and len(selected) < int(cfg["target_positions"]):
        row = next(
            (item for item in scored if item.candidate.ticker == defensive),
            None,
        )
        if row is not None:
            used = sum(target.weight for target in targets)
            spare = max(0.0, core_gross - used)
            sleeve = min(
                spare,
                float(cfg["max_position_weight"]),
                float(cfg["max_sector_weight"]),
            )
            if sleeve >= float(cfg["min_weight"]):
                targets.append(
                    V11Target(
                        ticker=defensive,
                        sector=_sector_of(row.candidate),
                        weight=sleeve,
                        score=row.composite,
                        volatility=row.candidate.vol_63,
                        reason="defensive_sleeve",
                    )
                )
    if bool(cfg.get("tactical_enabled")):
        tactical_targets = update_tactical_targets(
            scored,
            state,
            cfg,
            gross_target=tactical_gross,
            exclude={target.ticker for target in targets},
            allow_new=not breaker.halted and not brake.extreme,
        )
        combined = {target.ticker: target for target in targets}
        for target in tactical_targets:
            combined.setdefault(target.ticker, target)
        if combined:
            sectors = {ticker: target.sector for ticker, target in combined.items()}
            capped = apply_sector_caps(
                {ticker: target.weight for ticker, target in combined.items()},
                sectors,
                cfg,
            )
            targets = [
                replace(target, weight=capped[ticker])
                for ticker, target in combined.items()
                if capped.get(ticker, 0.0) >= float(cfg["min_weight"])
            ]
        else:
            targets = []
    targets = tuple(targets)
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
    "select_tactical",
    "size_positions",
    "size_tactical",
    "tactical_candidates",
    "update_tactical_targets",
    "update_drawdown_breaker",
    "validate_margin",
    "validate_targets",
]
