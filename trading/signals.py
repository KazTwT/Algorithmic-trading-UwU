import logging
from django.db.models.signals import post_save
from django.dispatch import receiver
from portfolio.models import Trade, TradeFill
from trading.services.notification_queue import broadcast_trade

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Trade)
def on_trade_post_save(sender, instance, created, **kwargs):
    """
    Automatically dispatches trade execution events to the notification broadcast bus.
    Triggers when a trade is created or its status transitions to FILLED.
    Guarantees that trades created from any module (AutoTrader daemon, Web API, UI, or scripts)
    are immediately pushed to active real-time subscribers.
    """
    try:
        if created or instance.status == "FILLED":
            broadcast_trade(instance)
    except Exception as e:
        logger.debug(f"[Signals] Error broadcasting trade {getattr(instance, 'id', None)}: {e}")


@receiver(post_save, sender=Trade)
def on_trade_execution_quality(sender, instance, created, raw=False, **kwargs):
    """Measure realized slippage whenever a trade reaches a filled state.

    Every fill path (paper ledger, broker sync, pending-order evaluator,
    overnight reconciliation) saves the ``Trade`` row, so this single hook is
    the guarantee that a filled trade cannot exist without a quality record.
    A trade with no reference is stored as ``unknown``, never as zero.
    """

    if raw:
        return
    try:
        from trading.services.execution_quality import recompute_trade_quality

        recompute_trade_quality(instance)
    except Exception as e:
        logger.debug(
            "[Signals] Error measuring execution quality for trade %s: %s",
            getattr(instance, "id", None),
            e,
        )


@receiver(post_save, sender=TradeFill)
def on_trade_fill_execution_quality(sender, instance, created, raw=False, **kwargs):
    """Recompute the parent trade when a broker slice fill is appended."""

    if raw or not created:
        return
    try:
        from trading.services.execution_quality import recompute_trade_quality

        trade = instance.trade
        if trade is not None:
            recompute_trade_quality(trade)
    except Exception as e:
        logger.debug(
            "[Signals] Error measuring execution quality for fill %s: %s",
            getattr(instance, "id", None),
            e,
        )
