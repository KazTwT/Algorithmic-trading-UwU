"""E13: real-money consent and safety for the paper <-> broker switch.

Broker mode sends real orders to a connected brokerage account.  Switching
into it is the one settings change that can lose real money, so it is gated
by a typed confirmation phrase, a broker-connected target book, and an audit
trail.  Switching back to paper is always allowed and always audited.

The phrase is checked server-side in ``save_settings``; the settings page
asks for the same phrase before it posts, so the operator sees the gate even
when JavaScript is the one driving the form.
"""

from __future__ import annotations

#: The exact phrase the operator has to type to switch Paper -> Broker.
LIVE_CONFIRM_PHRASE = "ENABLE LIVE TRADING"

#: The AutomationLog action recorded for every execution-mode change.
MODE_CHANGE_ACTION = "MODE_CHANGE"


def is_live_transition(current_mode: str, requested_mode: str) -> bool:
    """True only for paper -> broker; re-saving broker mode is not a transition."""
    return requested_mode == "broker" and (current_mode or "") != "broker"


def confirmation_matches(posted) -> bool:
    """The typed phrase must match exactly (case and spacing)."""
    return str(posted or "").strip() == LIVE_CONFIRM_PHRASE


def live_enable_blocker(portfolio) -> str:
    """Why broker mode cannot be enabled right now ('' when it can).

    A book with no broker connection cannot route a live order: the
    autotrader would flip the mode straight back to paper on its next cycle.
    Refusing here keeps the switch honest instead of silently undoing it.
    """
    if portfolio is None:
        return (
            "Broker mode needs a target account. Pick a broker-connected "
            "account before switching from Paper to Broker."
        )
    if not getattr(portfolio, "is_active", False):
        return (
            "The target account is not active. Pick an active "
            "broker-connected account before switching from Paper to Broker."
        )
    from trading.services.order_router import _is_broker_connected

    if not _is_broker_connected(portfolio):
        return (
            "The target account has no broker connection. Connect a brokerage "
            "account before switching from Paper to Broker."
        )
    return ""


def record_mode_change(
    old_mode: str,
    new_mode: str,
    *,
    actor=None,
    source: str = "settings",
    status: str = "SUCCESS",
) -> None:
    """Write the audit row for an execution-mode change."""
    from trading.models import AutomationLog

    who = ""
    if actor is not None:
        getter = getattr(actor, "get_username", None)
        who = getter() if callable(getter) else str(actor)
    who = who or "system"
    AutomationLog.objects.create(
        action=MODE_CHANGE_ACTION,
        status=status,
        details=(
            f"Execution mode changed {old_mode or '?'} -> {new_mode} "
            f"by {who} via {source}."
        ),
    )


__all__ = [
    "LIVE_CONFIRM_PHRASE",
    "MODE_CHANGE_ACTION",
    "confirmation_matches",
    "is_live_transition",
    "live_enable_blocker",
    "record_mode_change",
]
