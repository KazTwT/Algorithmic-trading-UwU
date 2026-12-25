"""Teardown for a portfolio book, shared by the legacy and v12 account views.

Deleting a book must revoke the brokerage authorization *first*.  Wiping local
credentials while the link is still live hides a real connection and reports a
false success, so a failed revoke aborts the whole delete.

The two callers differ only in where they redirect afterwards, so the work lives
here once instead of being copied into each view.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def revoke_broker(portfolio) -> bool:
    """Disable every SnapTrade authorization attached to ``portfolio``.

    Returns ``True`` when the link is gone (or was never there) and ``False``
    when the revoke failed — in which case the caller must not delete.
    """
    if not portfolio.snaptrade_user_id:
        return True

    try:
        from trading.services.snaptrade_client import get_trading_executor

        executor = get_trading_executor()

        if portfolio.snaptrade_user_secret and hasattr(executor.snaptrade, "connections"):
            auths_resp = executor.snaptrade.connections.list_brokerage_authorizations(
                user_id=portfolio.snaptrade_user_id,
                user_secret=portfolio.snaptrade_user_secret,
            )
            auths = auths_resp.body if hasattr(auths_resp, "body") else auths_resp
            if isinstance(auths, list):
                for auth in auths:
                    auth_id = getattr(auth, "id", None) or (
                        auth.get("id") if isinstance(auth, dict) else None
                    )
                    if auth_id:
                        executor.snaptrade.connections.disable_brokerage_authorization(
                            authorization_id=str(auth_id),
                            user_id=portfolio.snaptrade_user_id,
                            user_secret=portfolio.snaptrade_user_secret,
                        )
                        logger.info(
                            "Disabled SnapTrade authorization %s for portfolio %s",
                            auth_id,
                            portfolio.id,
                        )

        from portfolio.models import Portfolio

        other_books = Portfolio.objects.filter(
            snaptrade_user_id=portfolio.snaptrade_user_id, is_active=True
        ).exclude(id=portfolio.id)
        if not other_books.exists():
            executor.snaptrade.authentication.delete_snap_trade_user(
                user_id=portfolio.snaptrade_user_id
            )
            logger.info("Deleted SnapTrade user %s", portfolio.snaptrade_user_id)
    except Exception:
        logger.error(
            "SnapTrade revoke failed for portfolio %s", portfolio.id, exc_info=True
        )
        return False

    return True


def delete_book(portfolio) -> tuple[bool, str]:
    """Revoke the broker link, then soft-delete ``portfolio``.

    Returns ``(ok, error)``.  On ``ok=False`` nothing was changed and ``error``
    is a sentence safe to show the user.
    """
    if not revoke_broker(portfolio):
        return False, (
            f'"{portfolio.name}" was NOT deleted: the brokerage authorization '
            "could not be revoked. Retry, or revoke the connection in SnapTrade "
            "first. The details were written to the server log."
        )

    from portfolio.models import Portfolio
    from trading.models import SystemSettings, TradingSignal

    portfolio.is_active = False
    portfolio.snaptrade_user_id = ""
    portfolio.snaptrade_account_id = ""
    portfolio.snaptrade_user_secret = ""
    portfolio.save(
        update_fields=[
            "is_active",
            "snaptrade_user_id",
            "snaptrade_account_id",
            "snaptrade_user_secret",
        ]
    )

    # Stale signals from a removed book must not linger and fire later.
    TradingSignal.objects.filter(is_executed=False).delete()
    if not Portfolio.objects.filter(is_active=True).exists():
        TradingSignal.objects.all().delete()

    # Never leave the engine pointed at a book that no longer exists.  Prefer
    # another book the same operator can see (their own or a shared one) so a
    # delete never hands the engine somebody else's portfolio.
    try:
        from django.db.models import Q

        settings_obj = SystemSettings.get_settings()
        if settings_obj.target_portfolio_id == portfolio.id:
            settings_obj.target_portfolio = (
                Portfolio.objects.filter(is_active=True)
                .filter(Q(owner_id=portfolio.owner_id) | Q(owner__isnull=True))
                .order_by("id")
                .first()
            )
            settings_obj.save(update_fields=["target_portfolio"])
    except Exception:
        logger.warning(
            "Could not retarget SystemSettings after deleting portfolio %s",
            portfolio.id,
            exc_info=True,
        )

    return True, ""
