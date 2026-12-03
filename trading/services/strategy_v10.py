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

Every threshold is a single round number, the state machine keeps two counters
(consecutive closes below the SMA200, and consecutive closes clear of it by
``reentry_buffer``), and there is no cross-sectional scoring, no per-name fit
and no tuned constant that is not visible in ``DEFAULT_V10_CONFIG``.

The optional switches (``vol_band`` hysteresis, ``exit_buffer``,
``risk_off_asset``/``risk_off_trend``) are inert at their defaults; they exist
so the ablations in the scorecard are reproducible.

A caller may pass a **partial** config: it is merged over
``DEFAULT_V10_CONFIG``, so an override such as ``{"reentry_buffer": 0.02}``
keeps every other locked threshold.  Before this merge a partial mapping
raised ``KeyError`` on the first missing key.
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
    # SMA200 buffers.  ``exit_buffer`` widens the exit trigger (it is inert in
    # practice: the SMA50 < SMA200 dead cross always fires first).
    # ``reentry_buffer`` requires a reclaim to clear the SMA200 by this much,
    # which is what filters marginal reclaims that fail within days.
    "exit_buffer": 0.0,
    "reentry_buffer": 0.0125,
    # -- volatility ladder ---------------------------------------------------
    "vol_window": 20,
    "vol_calm": 0.20,  # <= this: full 3x
    "vol_high": 0.32,  # <= this: 2x, above: 1x
    "panic_vol": 0.60,  # instantaneous risk-off regardless of trend
    # Hysteresis band around both ladder thresholds.  Zero reproduces the
    # plain ladder exactly; a positive value only steps up once vol20 exceeds
    # the threshold by the band and only steps down once it falls short by it.
    "vol_band": 0.0,
    # -- assets --------------------------------------------------------------
    "calm_asset": "TQQQ",
    "elevated_asset": "QLD",
    "choppy_asset": "QQQ",
    "cash_asset": "BIL",
    "calm_blend": None,  # optional {"TQQQ": 0.6, "UPRO": 0.4}
    # Optional defensive sleeve for RISK_OFF: hold this instead of cash while
    # it is above its own SMA200, otherwise fall back to the cash proxy.
    "risk_off_asset": "BIL",
    "risk_off_trend": False,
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
    # Optional long-term core / active rotation split.  The audited default is
    # "single" (one fund, 100 % target); enabling this requires explicit
    # configuration and keeps the sum at the original target weight.
    "slot_mode": "single",
    "slot_core_asset": "",
    "slot_active_asset": "",
    "slot_core_weight": 0.60,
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
    def_ticker: str = ""  # the RISK_OFF fallback asset, if configured
    def_above_slow: bool = False  # ... and whether it is above its SMA200


@dataclass
class V10State:
    """Everything V10 remembers between sessions."""

    below_count: int = 0
    above_count: int = 0
    sessions_since_exit: int = -1  # -1 = never exited
    regime: str = RISK_OFF
    ladder: int = -1  # 0 CALM, 1 ELEVATED, 2 CHOPPY; -1 = not yet evaluated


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
    qqq_sma_fast: float
    qqq_sma_slow: float
    qqq_vol20: float
    state: V10State = field(compare=False, default_factory=V10State)
    notes: Tuple[str, ...] = ()


def _cash(cfg: Mapping[str, Any]) -> Tuple[V10Target, ...]:
    return (V10Target(str(cfg["cash_asset"]), 1.0),)


def _single(ticker: str) -> Tuple[V10Target, ...]:
    return (V10Target(ticker, 1.0),)


def _ladder_level(vol20: float, cfg: Mapping[str, Any], current: int) -> int:
    """Map vol20 to a ladder rung, optionally with a hysteresis band.

    ``0`` = CALM, ``1`` = ELEVATED, ``2`` = CHOPPY.  With ``vol_band <= 0``
    this is the plain threshold ladder (``<= vol_calm``, ``<= vol_high``,
    else).  With a band the rung only steps *up* once vol20 clears the
    threshold by the band and only steps *down* once it falls short of it, so
    a vol20 hovering on a boundary no longer flips the book every session.
    """

    calm = float(cfg["vol_calm"])
    high = float(cfg["vol_high"])
    band = max(0.0, float(cfg.get("vol_band", 0.0) or 0.0))
    if band <= 0 or current not in (0, 1, 2):
        if vol20 <= calm:
            return 0
        if vol20 <= high:
            return 1
        return 2
    if current == 0:
        if vol20 <= calm + band:
            return 0
        if vol20 <= high + band:
            return 1
        return 2
    if current == 1:
        if vol20 > high + band:
            return 2
        if vol20 <= calm - band:
            return 0
        return 1
    if vol20 <= calm - band:
        return 0
    if vol20 <= high - band:
        return 1
    return 2


def _risk_off_targets(
    cfg: Mapping[str, Any], frame: V10Frame
) -> Tuple[V10Target, ...]:
    """Cash proxy, or an optional defensive sleeve while its own trend is up."""

    cash = str(cfg["cash_asset"])
    asset = str(cfg.get("risk_off_asset") or cash)
    if (
        bool(cfg.get("risk_off_trend"))
        and asset != cash
        and str(getattr(frame, "def_ticker", "")) == asset
        and bool(getattr(frame, "def_above_slow", False))
    ):
        return _single(asset)
    return _cash(cfg)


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


def _slot_split(
    targets: Tuple[V10Target, ...], cfg: Mapping[str, Any]
) -> Tuple[V10Target, ...]:
    """Optionally split a single risk target into core and active sleeves.

    Default ``slot_mode="single"`` is a no-op, so V10.1's audited single-fund
    behavior is unchanged.  ``slot_mode="core_active"`` is an explicit opt-in
    for a long-term core sleeve plus an active rotation sleeve; the two tickers
    must differ and the weights must sum to the original target weight.  Cash
    targets are never split.
    """

    if str(cfg.get("slot_mode", "single")).lower() != "core_active":
        return targets
    if len(targets) != 1:
        return targets
    base = targets[0]
    if base.ticker == str(cfg["cash_asset"]):
        return targets
    core = str(cfg.get("slot_core_asset") or base.ticker).strip()
    active = str(cfg.get("slot_active_asset") or base.ticker).strip()
    if not core or not active or core == active:
        return targets
    try:
        core_weight = float(cfg.get("slot_core_weight", 0.60))
    except (TypeError, ValueError):
        return targets
    if not 0.0 < core_weight < 1.0:
        return targets
    return (
        V10Target(core, base.weight * core_weight),
        V10Target(active, base.weight * (1.0 - core_weight)),
    )


def generate_v10_decision(
    frame: Optional[V10Frame],
    state: V10State,
    config: Optional[Mapping[str, Any]] = None,
) -> V10Decision:
    """Map one session's close to the targets to hold from the next open."""

    cfg = dict(DEFAULT_V10_CONFIG)
    if config:
        cfg.update(dict(config))
    if frame is None or not frame.ready:
        # Not enough history (or a hole in the regime series): stay in cash
        # rather than guess.  Both counters reset, because they count
        # *consecutive* private sessions and an unevaluable session breaks the
        # chain.  Freezing them instead would let a stale count finish a
        # confirmation window early -- e.g. two old reclaims plus one fresh one
        # would re-enter at full 3x on a single verified session.
        new_state = V10State(
            below_count=0,
            above_count=0,
            sessions_since_exit=state.sessions_since_exit,
            regime=RISK_OFF,
            ladder=state.ladder,
        )
        return V10Decision(
            as_of=getattr(frame, "as_of", None),
            regime=RISK_OFF,
            targets=_cash(cfg),
            gross_target=1.0,
            qqq_close=0.0,
            qqq_sma_fast=0.0,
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

    exit_buffer = max(0.0, float(cfg.get("exit_buffer", 0.0) or 0.0))
    reentry_buffer = max(0.0, float(cfg.get("reentry_buffer", 0.0) or 0.0))
    below = close <= slow * (1.0 - exit_buffer) if exit_buffer > 0 else close <= slow
    if exit_buffer <= 0 and reentry_buffer <= 0:
        # The locked behaviour, including the close == SMA200 tie.
        above = not below
    else:
        # Keep the two buffers independent: widening the exit trigger must not
        # quietly lower the re-entry bar.  A close inside the band is neither
        # "below" nor "above", so both counters reset there.
        above = close >= slow * (1.0 + reentry_buffer)
    below_count = state.below_count + 1 if below else 0
    above_count = state.above_count + 1 if above else 0
    level = _ladder_level(vol20, cfg, state.ladder)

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
            targets = _risk_off_targets(cfg, frame)
            regime = RISK_OFF
            if targets[0].ticker != str(cfg["cash_asset"]):
                notes.append("defensive")
        # A full exit stamps session 0 of the cooldown; a partial dip trade is
        # not an exit and leaves the cooldown clock alone.
        since = 0 if regime == RISK_OFF else state.sessions_since_exit
        new_state = V10State(
            below_count=below_count,
            above_count=above_count,
            sessions_since_exit=since,
            regime=regime,
            ladder=level,
        )
    else:
        if level == 0:
            regime = CALM
            targets = _risk_targets(cfg, str(cfg["calm_asset"]))
        elif level == 1:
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

        # Fresh crosses need a few sessions clear of the slow SMA before risk
        # is taken again; that is what kills the 2022 bear-rally whipsaws.  It
        # only gates *re-entry* from a defensive state: a book that is already
        # risk-on must not be forced to cash merely because a close sits inside
        # the 1.25 % clearance band but never went below the SMA200.  Applying
        # the gate unconditionally bypassed ``confirm_sessions`` entirely.
        if (
            state.regime in (RISK_OFF, DIP)
            and above_count < int(cfg["reentry_confirm"])
            and regime != DIP
        ):
            targets = _cash(cfg)
            regime = RISK_OFF
            notes.append("reentry_confirm")

        new_state = V10State(
            below_count=below_count,
            above_count=above_count,
            sessions_since_exit=since + 1 if since >= 0 else -1,
            regime=regime,
            ladder=level,
        )

    targets = _slot_split(targets, cfg)
    gross = sum(target.weight for target in targets)
    return V10Decision(
        as_of=frame.as_of,
        regime=regime,
        targets=targets,
        gross_target=max(0.0, min(1.0, gross)),
        qqq_close=close,
        qqq_sma_fast=fast,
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
