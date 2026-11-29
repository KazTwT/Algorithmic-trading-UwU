"""Strategy V10 — leveraged ETF rotation on a QQQ regime ladder.

The strategy holds **one** fund at a time and never borrows: leverage comes from
the fund itself (TQQQ = 3x, QLD = 2x), so account gross exposure stays at or
below 1.0x and no margin interest is ever charged.  That is the whole point of
the design — a leveraged ETF already embeds its financing and volatility decay
in the price series, so charging margin on top would double-count the cost.

Regime ladder, evaluated on the **session-N close** and executed on the
**session-N+1 open** (the simulator enforces that ordering):

======================  =============================================
RISK_OFF                QQQ closed at/below its 200-day SMA for
                        ``confirm_sessions`` in a row, or realised vol
                        spiked past ``panic_vol``: 100% cash proxy (BIL).
DIP                     risk-off but a washed-out bounce inside
                        ``dip_max_below`` of the SMA200: ``dip_weight`` of
                        ``dip_asset``, rest cash.  Off by default.
CALM                    above SMA200 and vol20 <= ``vol_calm``: 100% TQQQ.
ELEVATED                above SMA200 and vol20 <= ``vol_high``: 100% QLD.
CHOPPY                  above SMA200 and vol20 > ``vol_high``: 100% QQQ.
======================  =============================================

Every threshold is a single round number, the state machine has one counter
(consecutive closes below the SMA200), and there is no cross-sectional scoring,
no per-name fit and no tuned constant that is not visible in
``DEFAULT_V10_CONFIG``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple

# Regime labels (also used as the equity-curve attribution key).
RISK_OFF = "RISK_OFF"
DIP = "DIP"
CALM = "CALM"
ELEVATED = "ELEVATED"
CHOPPY = "CHOPPY"

DEFAULT_V10_CONFIG: Dict[str, Any] = {
    # -- trend ---------------------------------------------------------------
    "slow_sma": 200,
    "fast_sma": 50,
    "use_dual_sma": True,  # also require fast_sma > slow_sma to hold risk
    "confirm_sessions": 5,  # consecutive closes below slow_sma before risk-off
    "reentry_confirm": 3,  # consecutive closes above slow_sma before re-entering
    "fast_exit_enabled": False,  # de-risk when price closes below fast_sma
    "fast_exit_asset": "QQQ",
    # -- volatility ladder ---------------------------------------------------
    "vol_window": 20,
    "vol_calm": 0.20,  # <= this: full 3x
    "vol_high": 0.32,  # <= this: 2x, above: 1x
    "panic_vol": 0.60,  # instantaneous risk-off regardless of trend
    # -- assets --------------------------------------------------------------
    "calm_asset": "TQQQ",
    "elevated_asset": "QLD",
    "choppy_asset": "QQQ",
    "cash_asset": "BIL",
    "calm_blend": None,  # optional {"TQQQ": 0.6, "UPRO": 0.4}
    # -- optional dip re-entry ----------------------------------------------
    "dip_enabled": False,
    "dip_rsi": 12.0,
    "dip_weight": 0.50,
    "dip_asset": "QLD",
    "dip_max_below": 0.06,
    "rsi_len": 2,
    # -- optional post-exit cooldown ----------------------------------------
    "reentry_sessions": 0,  # first N sessions back use reentry_asset
    "reentry_asset": "QLD",
    # -- data ----------------------------------------------------------------
    "min_history": 200,
}


@dataclass(frozen=True)
class V10Frame:
    """Point-in-time view of the regime inputs for one session's close."""

    as_of: Any
    qqq_close: float
    qqq_sma_fast: float
    qqq_sma_slow: float
    qqq_vol20: float
    qqq_vol60: float
    qqq_rsi: float
    qqq_ret20: float
    qqq_dist_high: float
    ready: bool


@dataclass
class V10State:
    """Everything V10 remembers between sessions."""

    below_count: int = 0
    above_count: int = 0
    sessions_since_exit: int = -1  # -1 = never exited
    regime: str = RISK_OFF


@dataclass(frozen=True)
class V10Target:
    ticker: str
    weight: float


@dataclass(frozen=True)
class V10Decision:
    as_of: Any
    regime: str
    targets: Tuple[V10Target, ...]
    gross_target: float
    qqq_close: float
    qqq_sma_slow: float
    qqq_vol20: float
    state: V10State = field(compare=False, default_factory=V10State)
    notes: Tuple[str, ...] = ()


def _cash(cfg: Mapping[str, Any]) -> Tuple[V10Target, ...]:
    return (V10Target(str(cfg["cash_asset"]), 1.0),)


def _single(ticker: str) -> Tuple[V10Target, ...]:
    return (V10Target(ticker, 1.0),)


def _risk_targets(cfg: Mapping[str, Any], asset: str) -> Tuple[V10Target, ...]:
    """Full-weight target for ``asset``, honouring the optional calm blend."""

    blend = cfg.get("calm_blend")
    if asset == str(cfg["calm_asset"]) and isinstance(blend, Mapping) and blend:
        clean = {
            str(k): float(v) for k, v in blend.items() if float(v) > 0
        }
        total = sum(clean.values())
        if total > 0:
            return tuple(
                V10Target(ticker, weight / total)
                for ticker, weight in sorted(clean.items())
            )
    return _single(asset)


def generate_v10_decision(
    frame: Optional[V10Frame],
    state: V10State,
    config: Optional[Mapping[str, Any]] = None,
) -> V10Decision:
    """Map one session's close to the targets to hold from the next open."""

    cfg = dict(config or DEFAULT_V10_CONFIG)
    if frame is None or not frame.ready:
        # Not enough history: stay in cash rather than guess.
        new_state = V10State(
            below_count=state.below_count,
            above_count=state.above_count,
            sessions_since_exit=state.sessions_since_exit,
            regime=RISK_OFF,
        )
        return V10Decision(
            as_of=getattr(frame, "as_of", None),
            regime=RISK_OFF,
            targets=_cash(cfg),
            gross_target=1.0,
            qqq_close=0.0,
            qqq_sma_slow=0.0,
            qqq_vol20=0.0,
            state=new_state,
            notes=("not_ready",),
        )

    close = float(frame.qqq_close)
    slow = float(frame.qqq_sma_slow)
    fast = float(frame.qqq_sma_fast)
    vol20 = float(frame.qqq_vol20)
    if not (vol20 > 0):
        vol20 = float(frame.qqq_vol60) if frame.qqq_vol60 > 0 else 0.20

    below = close <= slow
    below_count = state.below_count + 1 if below else 0
    above_count = state.above_count + 1 if not below else 0

    dual_bad = bool(cfg["use_dual_sma"]) and fast < slow
    panic = vol20 >= float(cfg["panic_vol"])

    notes: list[str] = []
    if panic:
        notes.append("panic_vol")
    if dual_bad:
        notes.append("dual_sma")
    if below_count >= int(cfg["confirm_sessions"]):
        notes.append("below_slow")

    risk_off = panic or dual_bad or below_count >= int(cfg["confirm_sessions"])

    if risk_off:
        dip_ok = (
            bool(cfg["dip_enabled"])
            and below
            and not panic
            and float(frame.qqq_rsi) <= float(cfg["dip_rsi"])
            and close >= slow * (1.0 - float(cfg["dip_max_below"]))
        )
        if dip_ok:
            weight = max(0.0, min(1.0, float(cfg["dip_weight"])))
            targets = (
                (V10Target(str(cfg["dip_asset"]), weight),)
                if weight > 0
                else _cash(cfg)
            )
            if weight < 1.0 and targets[0].ticker != str(cfg["cash_asset"]):
                targets = targets + (
                    V10Target(str(cfg["cash_asset"]), 1.0 - weight),
                )
            regime = DIP
            notes.append("dip")
        else:
            targets = _cash(cfg)
            regime = RISK_OFF
        # A full exit stamps session 0 of the cooldown; a partial dip trade is
        # not an exit and leaves the cooldown clock alone.
        since = 0 if regime == RISK_OFF else state.sessions_since_exit
        new_state = V10State(
            below_count=below_count,
            above_count=above_count,
            sessions_since_exit=since,
            regime=regime,
        )
    else:
        if vol20 <= float(cfg["vol_calm"]):
            regime = CALM
            targets = _risk_targets(cfg, str(cfg["calm_asset"]))
        elif vol20 <= float(cfg["vol_high"]):
            regime = ELEVATED
            targets = _risk_targets(cfg, str(cfg["elevated_asset"]))
        else:
            regime = CHOPPY
            targets = _risk_targets(cfg, str(cfg["choppy_asset"]))

        # Pullback de-risk: still above the slow SMA but below the fast one.
        # Only ever steps *down* the ladder, never up.
        if bool(cfg["fast_exit_enabled"]) and close < fast:
            fast_asset = str(cfg["fast_exit_asset"])
            if fast_asset == str(cfg["cash_asset"]):
                targets = _cash(cfg)
            else:
                targets = _risk_targets(cfg, fast_asset)
            regime = "PULLBACK"
            notes.append("below_fast")

        cooldown = int(cfg["reentry_sessions"])
        since = state.sessions_since_exit
        if cooldown > 0 and since >= 0 and since < cooldown and regime == CALM:
            regime = ELEVATED
            targets = _risk_targets(cfg, str(cfg["reentry_asset"]))
            notes.append("reentry")

        # Fresh crosses need a few sessions above the slow SMA before risk is
        # taken again; that is what kills the 2022 bear-rally whipsaws.  This
        # only gates the risk-on branch -- it must never override a decision
        # the risk-off branch already made.
        if above_count < int(cfg["reentry_confirm"]) and regime != DIP:
            targets = _cash(cfg)
            regime = RISK_OFF
            notes.append("reentry_confirm")

        new_state = V10State(
            below_count=below_count,
            above_count=above_count,
            sessions_since_exit=since + 1 if since >= 0 else -1,
            regime=regime,
        )

    gross = sum(target.weight for target in targets)
    return V10Decision(
        as_of=frame.as_of,
        regime=regime,
        targets=targets,
        gross_target=max(0.0, min(1.0, gross)),
        qqq_close=close,
        qqq_sma_slow=slow,
        qqq_vol20=vol20,
        state=new_state,
        notes=tuple(notes),
    )


__all__ = [
    "CALM",
    "CHOPPY",
    "DEFAULT_V10_CONFIG",
    "DIP",
    "ELEVATED",
    "RISK_OFF",
    "V10Decision",
    "V10Frame",
    "V10State",
    "V10Target",
    "generate_v10_decision",
]
