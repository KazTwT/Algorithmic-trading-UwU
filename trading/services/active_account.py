"""The operator's active account — one session-scoped pointer for the v12 UI.

Every v12 page and every account-scoped mutation resolves the account through
this module, so the header switcher, the desk and the engine agree on which
book is open.

Resolution order:

1. ``request.session["active_account_id"]`` — what the operator last chose.
2. ``SystemSettings.target_portfolio`` — the engine's target (legacy default).
3. the first active portfolio.

Ownership: a portfolio belongs to the operator when ``owner_id`` is the request
user or NULL (a legacy book created before owners existed).  A book owned by
somebody else is invisible and cannot be mutated.

Switching is the only thing that retargets the engine: ``set_active_account``
writes the session pointer *and* mirrors it into ``target_portfolio``, so the
"Target account" setting is gone from the UI and the open account is the
target.  A plain GET never writes.
"""

from __future__ import annotations

from django.core.cache import cache
from django.db.models import Q, QuerySet
from django.http import Http404
from django.shortcuts import get_object_or_404

from portfolio.models import Portfolio
from trading.models import SystemSettings

SESSION_KEY = "active_account_id"

#: Dashboard caches that are not account-scoped but are cheap to drop on a
#: switch, so the next render refetches instead of showing the old book's
#: numbers for up to a minute.
_SWITCH_CACHE_KEYS = (
    "dashboard_activity_counts",
    "dashboard_activity_grid_28d",
    "dashboard_unexecuted_signals_v10",
    "latest_momentum_calculation_date",
)


def is_owned(portfolio, user) -> bool:
    """True when ``user`` may see and mutate ``portfolio``."""
    if portfolio is None:
        return False
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return portfolio.owner_id is None or portfolio.owner_id == user.pk


def owned_portfolios(user) -> QuerySet:
    """Active books this operator may see, ordered by name."""
    qs = Portfolio.objects.filter(is_active=True)
    if user is None or not getattr(user, "is_authenticated", False):
        return qs.none()
    return qs.filter(Q(owner__isnull=True) | Q(owner=user))


def get_active_account(request):
    """The book the operator is looking at, or ``None``.

    Read-only: a stale session pointer is ignored, never rewritten here.
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    visible = owned_portfolios(user)

    pointer = request.session.get(SESSION_KEY)
    if pointer is not None:
        try:
            pointer = int(pointer)
        except (TypeError, ValueError):
            pointer = None
        if pointer is not None:
            chosen = visible.filter(pk=pointer).first()
            if chosen is not None:
                return chosen

    target = SystemSettings.get_settings().target_portfolio
    if target is not None and target.is_active and is_owned(target, user):
        return target

    return visible.order_by("id").first()


def set_active_account(request, portfolio) -> None:
    """Make ``portfolio`` the active account: session pointer + engine target."""
    request.session[SESSION_KEY] = portfolio.pk
    request.session.modified = True

    settings_obj = SystemSettings.get_settings()
    if settings_obj.target_portfolio_id != portfolio.pk:
        settings_obj.target_portfolio = portfolio
        settings_obj.save(update_fields=["target_portfolio"])

    for key in _SWITCH_CACHE_KEYS:
        cache.delete(key)


def clear_active_account(request) -> None:
    """Drop the session pointer (the book was deleted or is no longer owned)."""
    if SESSION_KEY in request.session:
        request.session.pop(SESSION_KEY, None)
        request.session.modified = True


def require_owned(request, portfolio_id):
    """The portfolio, or 404 when it does not exist or is not this operator's."""
    portfolio = get_object_or_404(Portfolio, pk=portfolio_id)
    if not is_owned(portfolio, request.user):
        raise Http404("No such account")
    return portfolio
