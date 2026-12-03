"""Guarded 23/5 overnight execution policy for Strategy V10.1.

Strategy V10.1 is a *daily* rotation.  Its evidence (SMA200, the 1.25 % buffer,
the 20-day volatility ladder, and the session-N close -> N+1 open trade timing)
was produced on regular-session (RTH, 09:30-16:00 ET) daily bars.  Nasdaq and
NYSE Arca add a 23-hour weekday session on 2026-12-06; from that date a bar
labelled only by *calendar date* is ambiguous:

* it can be an RTH bar (close 16:00 / 13:00 early close),
* a bar aggregated through the 20:00 post-market close,
* an unfinished bar for the current calendar day,
* or a night-session bar whose trade date is the *next* business day.

This module is deliberately pure (no models, no broker calls) so the policy can
be tested against synthetic 23/5 fixtures.  It provides three things:

1. **Signal provenance.** :func:`rth_close_problem` decides whether a stored
   daily bar is provably an RTH close.  Anything else is refused; the engine
   never falls back to "the latest bar".
2. **A guarded execution window.** :func:`overnight_window_state` describes the
   only window in which V10.1 may touch the night book: 20:00-20:30 ET on the
   evening before a business day.  At 20:30 every remaining night order is
   cancelled and the system re-arms for 09:30.
3. **Per-order gates.** :func:`assess_order` turns an action, the last verified
   RTH close, and a two-sided quote into a limit-only order plan (or a refusal
   code).  It never emits a market order, a bracket, or an OCO.

The economics are intentionally conservative.  Overnight liquidity is a small
fraction of RTH liquidity (NYSE Research measured ~0.1 % of share volume in
2025, with volume concentrated in ETPs and a 9:00 p.m. peak), spreads are wider,
and the exchange session has a one-hour maintenance pause at 20:00-21:00 ET.
Submitting a *bounded* limit order just after the RTH close lets the rotation
start moving before the 09:30 open when the book supports it; if the book does
not support it, the order is not sent and the unchanged RTH plan executes at
09:30.  That is the profit logic: capture a favourable overnight print without
ever paying an unbounded price or depending on an unverified bar.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Any, Optional

from trading.services.market_calendar import (
    get_eastern_time,
    get_market_close_minute,
    is_market_holiday,
    to_eastern_time,
)

# The date the 23/5 sessions become the live market structure.  Bars before
# this date come from the legacy daily feeds and are RTH by construction; bars
# on/after it must carry explicit provenance.
OVERNIGHT_ERA_START = date(2026, 12, 6)

MODE_OFF = "off"
MODE_EXITS_ONLY = "exits_only"
MODE_GUARDED = "guarded"
MODE_GUARDED_ENTRIES = "guarded_entries"
OVERNIGHT_MODES = (
    MODE_OFF,
    MODE_EXITS_ONLY,
    MODE_GUARDED,
    MODE_GUARDED_ENTRIES,
)

# Issue #38 window: 20:00-20:30 ET entries/exits, cancel at 20:30, re-arm 09:30.
ENTRY_START_MINUTE = 20 * 60
ENTRY_END_MINUTE = 20 * 60 + 30
# The first half hour after the cutoff is the only time the daemon needs to be
# awake solely to cancel night orders.  After that the unchanged V10.1 target
# waits for the 09:30 open.
MAINTENANCE_END_MINUTE = 21 * 60
REARM_MINUTE = 9 * 60 + 30

DEFAULT_ENTRY_TOLERANCE_PCT = Decimal("0.50")
DEFAULT_EXIT_TOLERANCE_PCT = Decimal("2.00")
# A rotation (non-risk) sell must not fill below the last RTH close.  This is a
# 0.0 % floor on purpose: a dip that has not recovered by 20:00 is left for the
# 09:30 open instead of being sold at the low.  exits_only keeps its historical
# 0.50 % floor so that existing behaviour is unchanged.
ROTATION_SELL_FLOOR_PCT = Decimal("0.00")
DEFAULT_MAX_SPREAD_BPS = 75
DEFAULT_EXIT_MAX_SPREAD_BPS = 300

# A round lot at the touch is the minimum evidence that the book is real.  A
# larger order may still fill partially; the 20:30 cancel bounds the exposure.
MIN_TOP_OF_BOOK_SHARES = 100
MAX_QUOTE_AGE_SECONDS = 60

_CENT = Decimal("0.01")

# Gate codes.  Tests and the audit log assert on the code, not the prose.
CODE_OK = "OK"
CODE_DISABLED = "OVERNIGHT_DISABLED"
CODE_EXITS_ONLY = "OVERNIGHT_EXITS_ONLY"
CODE_DEFERRED_EXIT = "OVERNIGHT_EXIT_DEFERRED"
# Aliases kept explicit so callers can use the vocabulary that reads best.
CODE_DEFERRED = CODE_DEFERRED_EXIT
CODE_EXIT_DEFERRED = CODE_DEFERRED_EXIT
CODE_SELL_DEFERRED = CODE_DEFERRED_EXIT
CODE_OUTSIDE_WINDOW = "OUTSIDE_OVERNIGHT_WINDOW"
CODE_UNVERIFIED_CLOSE = "UNVERIFIED_RTH_CLOSE"
CODE_NO_QUOTE = "NO_OVERNIGHT_QUOTE"
CODE_STALE_QUOTE = "STALE_OVERNIGHT_QUOTE"
CODE_BAD_QUOTE = "MALFORMED_OVERNIGHT_QUOTE"
CODE_WIDE_SPREAD = "OVERNIGHT_SPREAD_TOO_WIDE"
CODE_THIN_BOOK = "OVERNIGHT_TOP_OF_BOOK_TOO_THIN"
CODE_PRICE_OUTSIDE = "OVERNIGHT_PRICE_OUTSIDE_TOLERANCE"
CODE_BAD_QUANTITY = "INVALID_OVERNIGHT_QUANTITY"
CODE_BRACKET = "OVERNIGHT_BRACKET_PROHIBITED"


@dataclass(frozen=True)
class OvernightConfig:
    """Resolved, validated policy configuration."""

    mode: str = MODE_OFF
    entry_tolerance_pct: Decimal = DEFAULT_ENTRY_TOLERANCE_PCT
    exit_tolerance_pct: Decimal = DEFAULT_EXIT_TOLERANCE_PCT
    max_spread_bps: int = DEFAULT_MAX_SPREAD_BPS
    exit_max_spread_bps: int = DEFAULT_EXIT_MAX_SPREAD_BPS

    @property
    def enabled(self) -> bool:
        return self.mode in (MODE_EXITS_ONLY, MODE_GUARDED, MODE_GUARDED_ENTRIES)

    @property
    def allows_entries(self) -> bool:
        return self.mode in (MODE_GUARDED, MODE_GUARDED_ENTRIES)

    @property
    def defers_rotation_sells(self) -> bool:
        """True when a non-risk SELL is left for the 09:30 open.

        ``guarded_entries`` takes the entry side of the overnight drift but
        never sells a rotation into a dip.  RISK_OFF exits are still allowed
        (they are a risk decision, not an expected-return trade).
        """

        return self.mode == MODE_GUARDED_ENTRIES

    @property
    def allows_risk_exits(self) -> bool:
        return self.mode in (MODE_EXITS_ONLY, MODE_GUARDED, MODE_GUARDED_ENTRIES)


@dataclass(frozen=True)
class OvernightQuote:
    """A two-sided top-of-book quote, as observed by the broker feed."""

    bid: Decimal
    ask: Decimal
    bid_size: int
    ask_size: int
    as_of: datetime

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / Decimal("2")

    @property
    def spread_bps(self) -> Decimal:
        if self.mid <= 0:
            return Decimal("999999")
        return (self.ask - self.bid) / self.mid * Decimal("10000")


@dataclass(frozen=True)
class OvernightWindow:
    """The state of the guarded night window at one instant."""

    phase: str  # closed | pre_entry | entry | after_entry
    now_et: datetime
    trading_day: Optional[date]
    reason: str

    @property
    def entry_open(self) -> bool:
        return self.phase == "entry"

    @property
    def cancel_open_orders(self) -> bool:
        """True once the entry window has elapsed for this evening."""

        return self.phase == "after_entry"

    @property
    def maintenance_due(self) -> bool:
        """True only in the 20:30-21:00 ET post-cutoff cleanup window.

        ``should_run`` uses this so the daemon wakes once to cancel remaining
        night orders, then goes back to waiting for 09:30 instead of running a
        full cycle against a closed regular session all evening.
        """

        if self.phase != "after_entry":
            return False
        minute = self.now_et.hour * 60 + self.now_et.minute
        return ENTRY_END_MINUTE <= minute < MAINTENANCE_END_MINUTE


@dataclass(frozen=True)
class OvernightOrderPlan:
    """A gate decision: either a limit-only order or a fail-closed refusal."""

    allowed: bool
    code: str
    reason: str
    limit_price: Optional[Decimal] = None
    order_type: str = "LIMIT"
    time_in_force: str = "DAY"
    extended_hours: bool = True

    def as_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "reason": self.reason,
            "limit_price": (
                str(self.limit_price) if self.limit_price is not None else None
            ),
            "order_type": self.order_type,
            "time_in_force": self.time_in_force,
            "extended_hours": self.extended_hours,
        }


def _dec(value: Any, default: Optional[Decimal] = None) -> Optional[Decimal]:
    if value is None:
        return default
    try:
        return Decimal(str(value))
    except Exception:
        return default


def resolve_config(settings_obj: Any = None) -> OvernightConfig:
    """Read the policy from ``SystemSettings`` without ever guessing.

    An unknown mode resolves to ``off``.  Bad tolerances fall back to the
    audited defaults rather than widening the gates silently.
    """

    if settings_obj is None:
        return OvernightConfig()

    mode = str(getattr(settings_obj, "overnight_execution_mode", MODE_OFF) or "").strip().lower()
    if mode not in OVERNIGHT_MODES:
        mode = MODE_OFF

    entry_tol = _dec(getattr(settings_obj, "overnight_entry_tolerance_pct", None))
    exit_tol = _dec(getattr(settings_obj, "overnight_exit_tolerance_pct", None))
    if entry_tol is None or entry_tol <= 0:
        entry_tol = DEFAULT_ENTRY_TOLERANCE_PCT
    if exit_tol is None or exit_tol <= 0:
        exit_tol = DEFAULT_EXIT_TOLERANCE_PCT

    def _bps(name: str, default: int) -> int:
        raw = getattr(settings_obj, name, None)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return default
        return value if value > 0 else default

    return OvernightConfig(
        mode=mode,
        entry_tolerance_pct=entry_tol,
        exit_tolerance_pct=exit_tol,
        max_spread_bps=_bps("overnight_max_spread_bps", DEFAULT_MAX_SPREAD_BPS),
        exit_max_spread_bps=_bps(
            "overnight_exit_max_spread_bps", DEFAULT_EXIT_MAX_SPREAD_BPS
        ),
    )


def rth_close_problem(
    bar_date: date,
    session_kind: Optional[str],
    close_minute_et: Optional[int],
) -> Optional[str]:
    """Return why ``bar_date`` is *not* a provable RTH close, or ``None``.

    The legacy daily feed used by this repo before the launch (Yahoo chart
    ``interval=1d``) was an RTH aggregate by convention, so rows written before
    2026-12-06 remain usable even though they predate the provenance columns.
    A vendor that exposes pre/post/overnight trades (for example Massive or
    Alpaca's separate feeds) must not be assumed to be RTH just because the
    interval is one day.  From 2026-12-06 onward a row must say it is an RTH bar
    *and* record the matching close minute; anything else is refused, and the
    engine treats the session as missing rather than using the newest bar.
    """

    kind = (session_kind or "").strip().lower()

    if bar_date.weekday() >= 5 or is_market_holiday(bar_date):
        return (
            f"{bar_date} is not an NYSE/Nasdaq trading day; a daily close "
            "cannot be struck on a closed session"
        )

    if kind and kind not in ("rth", "unknown"):
        return (
            f"{bar_date} is a {kind} bar, not a regular-session close; "
            "refusing to use a 23/5/pre/post/partial bar as a daily close"
        )

    expected_close = int(get_market_close_minute(bar_date, "regular"))
    if close_minute_et is not None and int(close_minute_et) != expected_close:
        return (
            f"{bar_date} bar closed at minute {close_minute_et} ET, but the "
            f"regular session closes at {expected_close}; refusing an "
            "off-session close"
        )

    if bar_date >= OVERNIGHT_ERA_START:
        if kind != "rth" or close_minute_et is None:
            return (
                f"{bar_date} is on/after the 23/5 launch but has no explicit "
                "RTH provenance (session_kind='rth' and the 16:00/13:00 close "
                "minute); refusing to trade on an unverified daily close"
            )

    return None


def rth_close_is_proven(
    bar_date: date,
    session_kind: Optional[str],
    close_minute_et: Optional[int],
) -> bool:
    return rth_close_problem(bar_date, session_kind, close_minute_et) is None


def overnight_window_state(
    now: Optional[datetime] = None,
    settings_obj: Any = None,
    config: Optional[OvernightConfig] = None,
) -> OvernightWindow:
    """Classify ``now`` into the guarded night window.

    The window runs on the evening before a business day (Sunday-Thursday).
    Friday evening and the evening before a holiday are closed because the
    exchange does not run a night session into a non-business day.
    """

    now_et = to_eastern_time(now) if now is not None else get_eastern_time()
    mode = (config or resolve_config(settings_obj)).mode
    today = now_et.date()
    minute = now_et.hour * 60 + now_et.minute

    tomorrow = today + timedelta(days=1)
    session_evening = (
        tomorrow.weekday() < 5
        and not is_market_holiday(today)
        and not is_market_holiday(tomorrow)
    )

    trading_day = tomorrow if session_evening else None

    if not session_evening:
        return OvernightWindow(
            phase="closed",
            now_et=now_et,
            trading_day=None,
            reason=(
                "no 23/5 night session opens into the next calendar day "
                "(weekend, holiday, or holiday eve)"
            ),
        )

    if mode == MODE_OFF:
        return OvernightWindow(
            phase="closed",
            now_et=now_et,
            trading_day=trading_day,
            reason="overnight execution mode is off",
        )

    if minute < ENTRY_START_MINUTE:
        return OvernightWindow(
            phase="pre_entry",
            now_et=now_et,
            trading_day=trading_day,
            reason="waiting for the 20:00 ET guarded window",
        )

    if ENTRY_START_MINUTE <= minute < ENTRY_END_MINUTE:
        return OvernightWindow(
            phase="entry",
            now_et=now_et,
            trading_day=trading_day,
            reason="20:00-20:30 ET guarded entry/exit window is open",
        )

    return OvernightWindow(
        phase="after_entry",
        now_et=now_et,
        trading_day=trading_day,
        reason=(
            "20:30 ET cutoff passed; cancel remaining night orders and re-arm "
            "for the 09:30 regular session"
        ),
    )


def _round_limit(value: Decimal, action: str) -> Decimal:
    # Round *against* the trader: a buy limit never rounds up through the
    # tolerance cap, and a sell limit never rounds down through the floor.
    mode = ROUND_FLOOR if str(action).upper() == "BUY" else ROUND_CEILING
    return value.quantize(_CENT, rounding=mode)


def assess_order(
    *,
    action: str,
    quantity: int,
    last_rth_close: Optional[Decimal],
    quote: Optional[OvernightQuote],
    now: Optional[datetime] = None,
    config: Optional[OvernightConfig] = None,
    window: Optional[OvernightWindow] = None,
    close_proven: bool = False,
    is_risk_exit: bool = False,
    wants_bracket: bool = False,
) -> OvernightOrderPlan:
    """Gate one overnight order.

    ``action`` is ``BUY`` or ``SELL``.  For V10.1 a SELL is always a reduction
    of the long-only book (an exit); a BUY is an entry unless it is explicitly
    marked as a risk cover, which V10.1 never does.
    """

    action = str(action or "").upper().strip()
    cfg = config or OvernightConfig()
    state = window or overnight_window_state(now, config=cfg)
    now_et = state.now_et

    def refuse(code: str, reason: str) -> OvernightOrderPlan:
        return OvernightOrderPlan(allowed=False, code=code, reason=reason)

    if cfg.mode == MODE_OFF:
        return refuse(CODE_DISABLED, "overnight execution is disabled (mode=off)")

    if wants_bracket:
        return refuse(
            CODE_BRACKET,
            "bracket/OCO orders are not permitted with extended_hours=True; "
            "the night session is limit-only and unprotected",
        )

    if action == "SELL":
        is_exit = True
    elif action == "BUY":
        is_exit = bool(is_risk_exit)
        if not is_exit and not cfg.allows_entries:
            return refuse(
                CODE_EXITS_ONLY,
                "overnight mode is exits_only; entries wait for the 09:30 open",
            )
    else:
        return refuse(CODE_BAD_QUANTITY, f"unsupported action {action!r}")

    # guarded_entries takes the entry side only.  Defer the rotation SELL
    # before any quote/router work so no order can be left working overnight.
    # A RISK_OFF sell is a risk decision and continues to the wide exit gates.
    if action == "SELL" and not is_risk_exit and cfg.defers_rotation_sells:
        return refuse(
            CODE_DEFERRED_EXIT,
            "guarded_entries defers rotation SELL legs to the 09:30 open; "
            "no night sell into a dip",
        )

    if state.phase != "entry":
        return refuse(
            CODE_OUTSIDE_WINDOW,
            f"outside the 20:00-20:30 ET window ({state.phase}): {state.reason}",
        )

    if not close_proven:
        return refuse(
            CODE_UNVERIFIED_CLOSE,
            "the last daily close is not a verified regular-session close",
        )

    try:
        qty = int(quantity)
    except (TypeError, ValueError):
        qty = 0
    if qty <= 0:
        return refuse(CODE_BAD_QUANTITY, "overnight quantity must be at least 1 share")

    price = _dec(last_rth_close)
    if price is None:
        return refuse(
            CODE_UNVERIFIED_CLOSE,
            "no positive last regular-session close to bound the limit price",
        )
    if not price.is_finite():
        return refuse(
            CODE_BAD_QUOTE,
            f"non-finite last regular-session close ({last_rth_close})",
        )
    if price <= 0:
        return refuse(
            CODE_UNVERIFIED_CLOSE,
            "no positive last regular-session close to bound the limit price",
        )

    if quote is None:
        return refuse(CODE_NO_QUOTE, "no two-sided overnight quote for the symbol")

    bid, ask = _dec(quote.bid), _dec(quote.ask)
    if bid is None or ask is None:
        return refuse(
            CODE_BAD_QUOTE,
            f"malformed overnight quote (bid={quote.bid}, ask={quote.ask})",
        )
    if not bid.is_finite() or not ask.is_finite():
        return refuse(
            CODE_BAD_QUOTE,
            f"non-finite overnight quote (bid={quote.bid}, ask={quote.ask})",
        )
    if bid <= 0 or ask <= 0 or ask < bid:
        return refuse(
            CODE_BAD_QUOTE,
            f"malformed overnight quote (bid={quote.bid}, ask={quote.ask})",
        )

    bid_size, ask_size = _dec(quote.bid_size), _dec(quote.ask_size)
    if (
        bid_size is None
        or ask_size is None
        or not bid_size.is_finite()
        or not ask_size.is_finite()
        or bid_size < 0
        or ask_size < 0
    ):
        return refuse(
            CODE_BAD_QUOTE,
            f"malformed overnight book sizes (bid={quote.bid_size}, ask={quote.ask_size})",
        )

    # A naive timestamp cannot prove which session the quote belongs to.  The
    # broker feeds stamp quotes in UTC, so a missing tzinfo is a data defect,
    # not something to reinterpret as Eastern Time.
    if getattr(quote.as_of, "tzinfo", None) is None:
        return refuse(
            CODE_BAD_QUOTE,
            "overnight quote has no timezone; cannot prove quote freshness",
        )

    age = (now_et - to_eastern_time(quote.as_of)).total_seconds()
    if age > MAX_QUOTE_AGE_SECONDS or age < -5:
        return refuse(
            CODE_STALE_QUOTE,
            f"quote is {age:.0f}s old; maximum is {MAX_QUOTE_AGE_SECONDS}s",
        )

    mid = (bid + ask) / Decimal("2")
    spread_bps = (ask - bid) / mid * Decimal("10000") if mid > 0 else Decimal("999999")
    spread_cap = cfg.exit_max_spread_bps if (is_exit and is_risk_exit) else cfg.max_spread_bps
    if spread_bps > Decimal(str(spread_cap)):
        return refuse(
            CODE_WIDE_SPREAD,
            f"quoted spread {spread_bps:.0f} bps exceeds the "
            f"{spread_cap} bps cap",
        )

    touch_size = ask_size if action == "BUY" else bid_size
    required = min(qty, MIN_TOP_OF_BOOK_SHARES)
    if int(touch_size) < required:
        return refuse(
            CODE_THIN_BOOK,
            f"top of book shows {int(touch_size)} shares; need at least "
            f"{required} for a {action}",
        )

    if action == "BUY":
        tolerance = cfg.exit_tolerance_pct if is_risk_exit else cfg.entry_tolerance_pct
        cap = price * (Decimal("1") + tolerance / Decimal("100"))
        if ask > cap:
            return refuse(
                CODE_PRICE_OUTSIDE,
                f"ask {ask} is more than {tolerance}% above the last RTH close "
                f"{price} (cap {cap:.4f}); refusing to chase",
            )
        limit = _round_limit(min(ask, cap), "BUY")
        if limit > cap:
            limit = _round_limit(cap, "BUY")
        return OvernightOrderPlan(
            allowed=True,
            code=CODE_OK,
            reason=(
                f"guarded BUY limit {limit} within {tolerance}% of RTH close "
                f"{price}; spread {spread_bps:.0f} bps"
            ),
            limit_price=limit,
        )

    if is_risk_exit:
        tolerance = cfg.exit_tolerance_pct
    elif cfg.mode == MODE_GUARDED:
        # A rotation sell must not fill below the last RTH close.  It may fill
        # at/above it; otherwise the exit is cancelled and re-armed for 09:30.
        tolerance = ROTATION_SELL_FLOOR_PCT
    else:
        # exits_only keeps its original 0.50 % floor byte-for-byte.
        tolerance = cfg.entry_tolerance_pct
    floor = price * (Decimal("1") - tolerance / Decimal("100"))
    if bid < floor:
        return refuse(
            CODE_PRICE_OUTSIDE,
            f"bid {bid} is more than {tolerance}% below the last RTH close "
            f"{price} (floor {floor:.4f}); leaving the exit for 09:30",
        )
    limit = _round_limit(max(bid, floor), "SELL")
    return OvernightOrderPlan(
        allowed=True,
        code=CODE_OK,
        reason=(
            f"guarded SELL limit {limit} within {tolerance}% of RTH close "
            f"{price}; spread {spread_bps:.0f} bps"
        ),
        limit_price=limit,
    )


def describe_policy(config: Optional[OvernightConfig] = None) -> dict:
    """Operator-facing summary used by logs and the settings screen."""

    cfg = config or OvernightConfig()
    return {
        "mode": cfg.mode,
        "enabled": cfg.enabled,
        "allows_entries": cfg.allows_entries,
        "defers_rotation_sells": cfg.defers_rotation_sells,
        "allows_risk_exits": cfg.allows_risk_exits,
        "entry_window_et": "20:00-20:30",
        "cancel_at_et": "20:30",
        "rearm_at_et": "09:30",
        "order_type": "LIMIT",
        "time_in_force": "DAY",
        "extended_hours": True,
        "bracket_orders": "prohibited",
        "entry_tolerance_pct": str(cfg.entry_tolerance_pct),
        "exit_tolerance_pct": str(cfg.exit_tolerance_pct),
        "entry_max_spread_bps": cfg.max_spread_bps,
        "exit_max_spread_bps": cfg.exit_max_spread_bps,
        "min_top_of_book_shares": MIN_TOP_OF_BOOK_SHARES,
        "max_quote_age_seconds": MAX_QUOTE_AGE_SECONDS,
        "overnight_era_start": OVERNIGHT_ERA_START.isoformat(),
    }


__all__ = [
    "CODE_BAD_QUANTITY",
    "CODE_BAD_QUOTE",
    "CODE_BRACKET",
    "CODE_DEFERRED",
    "CODE_DEFERRED_EXIT",
    "CODE_DISABLED",
    "CODE_EXIT_DEFERRED",
    "CODE_EXITS_ONLY",
    "CODE_NO_QUOTE",
    "CODE_OK",
    "CODE_OUTSIDE_WINDOW",
    "CODE_PRICE_OUTSIDE",
    "CODE_SELL_DEFERRED",
    "CODE_STALE_QUOTE",
    "CODE_THIN_BOOK",
    "CODE_UNVERIFIED_CLOSE",
    "CODE_WIDE_SPREAD",
    "ENTRY_END_MINUTE",
    "ENTRY_START_MINUTE",
    "MAINTENANCE_END_MINUTE",
    "MAX_QUOTE_AGE_SECONDS",
    "MIN_TOP_OF_BOOK_SHARES",
    "MODE_EXITS_ONLY",
    "MODE_GUARDED",
    "MODE_GUARDED_ENTRIES",
    "MODE_OFF",
    "OVERNIGHT_ERA_START",
    "OVERNIGHT_MODES",
    "OvernightConfig",
    "OvernightOrderPlan",
    "OvernightQuote",
    "OvernightWindow",
    "REARM_MINUTE",
    "ROTATION_SELL_FLOOR_PCT",
    "assess_order",
    "describe_policy",
    "overnight_window_state",
    "resolve_config",
    "rth_close_is_proven",
    "rth_close_problem",
]
