import os
import json
import logging
from decimal import Decimal
from django.conf import settings
from portfolio.models import Portfolio

logger = logging.getLogger(__name__)

SNAPSHOT_PATH = settings.BASE_DIR / "saved_portfolio_snapshot.json"


def save_portfolio_snapshot(portfolio):
    """Save connected portfolio details to snapshot file for automatic recovery."""
    try:
        data = {
            "name": portfolio.name,
            "description": portfolio.description,
            "snaptrade_user_id": portfolio.snaptrade_user_id,
            "snaptrade_account_id": portfolio.snaptrade_account_id,
            "snaptrade_user_secret": portfolio.snaptrade_user_secret,
            "initial_cash": str(portfolio.initial_cash),
            "current_cash": str(portfolio.current_cash),
            "total_value": str(portfolio.total_value),
        }
        with open(SNAPSHOT_PATH, "w") as f:
            json.dump(data, f, indent=2)
        logger.info(f"Saved persistent snapshot for portfolio {portfolio.name}")
    except Exception as e:
        logger.warning(f"Could not write portfolio snapshot: {e}")


def restore_connected_portfolio_if_missing():
    """
    Checks if active broker-connected portfolios exist in the database,
    guaranteeing that system settings target the live broker portfolio and use execution_mode="broker".
    If none exist (e.g. fresh container deployment on Render),
    it automatically restores the connected brokerage portfolio from:
    1. Render environment variables (SAVED_SNAPTRADE_USER_ID / SECRET / ACCOUNT_ID)
    2. Local persistent snapshot JSON
    and synchronizes live positions immediately.
    """
    try:
        from trading.models import SystemSettings
        sys_settings = SystemSettings.get_settings()

        # 1. Clean up any lingering UUID stock references & 0-value trades
        try:
            from trading.services.snaptrade_client import TradingExecutor
            TradingExecutor._cleanup_uuid_stocks()
        except Exception:
            pass

        try:
            from portfolio.models import Trade
            for t in Trade.objects.filter(order_value__lte=0):
                t.save()
        except Exception:
            pass

        # 2. Check if a broker-connected portfolio already exists in database
        try:
            from trading.services.order_router import _is_broker_connected
            broker_port = next(
                (p for p in Portfolio.objects.filter(is_active=True) if _is_broker_connected(p)),
                None,
            )
        except Exception:
            broker_port = Portfolio.objects.filter(
                is_active=True,
                snaptrade_user_id__isnull=False,
                snaptrade_account_id__isnull=False,
            ).exclude(snaptrade_user_id="").exclude(snaptrade_account_id="").first()

        if broker_port:
            update_fields = []
            if sys_settings.target_portfolio_id != broker_port.id:
                sys_settings.target_portfolio = broker_port
                update_fields.append("target_portfolio")
            if sys_settings.execution_mode != "broker":
                sys_settings.execution_mode = "broker"
                update_fields.append("execution_mode")
            if not sys_settings.auto_trading_enabled:
                sys_settings.auto_trading_enabled = True
                update_fields.append("auto_trading_enabled")
            if not sys_settings.rapid_fire_enabled:
                sys_settings.rapid_fire_enabled = True
                update_fields.append("rapid_fire_enabled")
            if update_fields:
                sys_settings.save(update_fields=update_fields)
            save_portfolio_snapshot(broker_port)
            logger.info(f"Target portfolio locked to connected broker: {broker_port.name} (mode: broker)")
            return broker_port

        # 3. If no broker-connected portfolio in DB, attempt recovery from env vars or snapshot
        user_id = os.environ.get("SAVED_SNAPTRADE_USER_ID", "").strip() or os.environ.get("SNAPTRADE_USER_ID", "").strip()
        user_secret = os.environ.get("SAVED_SNAPTRADE_USER_SECRET", "").strip() or os.environ.get("SNAPTRADE_USER_SECRET", "").strip()
        account_id = os.environ.get("SAVED_SNAPTRADE_ACCOUNT_ID", "").strip() or os.environ.get("SNAPTRADE_ACCOUNT_ID", "").strip()
        name = os.environ.get("SAVED_PORTFOLIO_NAME", "").strip() or "Alpaca paper trading"

        # Check snapshot file if env vars not fully present
        if not (user_id and user_secret and account_id) and os.path.exists(SNAPSHOT_PATH):
            try:
                with open(SNAPSHOT_PATH, "r") as f:
                    snap_data = json.load(f)
                    user_id = snap_data.get("snaptrade_user_id") or user_id
                    user_secret = snap_data.get("snaptrade_user_secret") or user_secret
                    account_id = snap_data.get("snaptrade_account_id") or account_id
                    name = snap_data.get("name") or name
            except Exception as read_err:
                logger.warning(f"Failed to read snapshot file: {read_err}")

        if not (user_id and user_secret):
            return None

        logger.info(f"Auto-restoring connected portfolio for user {user_id}...")
        portfolio = Portfolio.objects.create(
            name=name,
            description="Auto-restored connected brokerage portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            snaptrade_user_id=user_id,
            snaptrade_account_id=account_id,
            snaptrade_user_secret=user_secret,
            is_active=True,
        )

        sys_settings.target_portfolio = portfolio
        sys_settings.execution_mode = "broker"
        sys_settings.auto_trading_enabled = True
        sys_settings.rapid_fire_enabled = True
        sys_settings.save(update_fields=["target_portfolio", "execution_mode", "auto_trading_enabled", "rapid_fire_enabled"])
        save_portfolio_snapshot(portfolio)

        # Immediate sync from SnapTrade
        try:
            from trading.services.snaptrade_client import get_trading_executor
            trading_executor = get_trading_executor()
            trading_executor.sync_portfolio_positions(portfolio, user_secret)
            logger.info(f"Successfully auto-restored and synchronized portfolio: {portfolio.name}")
        except Exception as sync_err:
            logger.warning(f"Position sync during restoration: {sync_err}")

        return portfolio
    except Exception as e:
        logger.error(f"Error in restore_connected_portfolio_if_missing: {e}", exc_info=True)
        return None
