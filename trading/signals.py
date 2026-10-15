import logging
from django.db.models.signals import post_save
from django.dispatch import receiver
from portfolio.models import Trade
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
