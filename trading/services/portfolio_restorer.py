import os
import json
import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path

from decouple import config
from django.conf import settings
from portfolio.models import Portfolio

logger = logging.getLogger(__name__)

# Recovery data belongs on the persistent data disk alongside the audit trail;
# BASE_DIR is ephemeral on Render and is wiped on every redeploy.
SNAPSHOT_PATH = Path(settings.DATA_DIR) / "saved_portfolio_snapshot.json"


def _snapshot_cash(value) -> Decimal:
    """Parse a persisted balance, falling back to zero (never invented capital)."""

    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")
    return parsed if parsed.is_finite() else Decimal("0.00")


def save_portfolio_snapshot(portfolio):
    """Save connected portfolio details to snapshot file for automatic recovery."""
    try:
        # Never persist the broker user secret in a plaintext file.  The DB
        # already holds it; a fresh container must supply it via environment
        # variables (SAVED_SNAPTRADE_USER_SECRET / SNAPTRADE_USER_SECRET).
        data = {
            "name": portfolio.name,
            "description": portfolio.description,
            "snaptrade_user_id": portfolio.snaptrade_user_id,
            "snaptrade_account_id": portfolio.snaptrade_account_id,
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

    Restoration never invents capital and never enables auto-trading: a new
    book starts from the snapshot's last confirmed balances (or zero) and keeps
    the operator's persisted automation switches exactly as they were.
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
            if update_fields:
                sys_settings.save(update_fields=update_fields)
            save_portfolio_snapshot(broker_port)
            logger.info(f"Target portfolio locked to connected broker: {broker_port.name} (mode: broker)")
            return broker_port

        # 3. If no broker-connected portfolio in DB, attempt recovery from env vars or snapshot
        user_id = (
            config("SAVED_SNAPTRADE_USER_ID", default="").strip()
            or config("SNAPTRADE_USER_ID", default="").strip()
        )
        user_secret = (
            config("SAVED_SNAPTRADE_USER_SECRET", default="").strip()
            or config("SNAPTRADE_USER_SECRET", default="").strip()
        )
        account_id = (
            config("SAVED_SNAPTRADE_ACCOUNT_ID", default="").strip()
            or config("SNAPTRADE_ACCOUNT_ID", default="").strip()
        )
        env_name = config("SAVED_PORTFOLIO_NAME", default="").strip()

        # The snapshot can supply the last known balances (and any missing ids).
        # The secret is environment-only; never trust a file for it.
        snap_data = {}
        if os.path.exists(SNAPSHOT_PATH):
            try:
                with open(SNAPSHOT_PATH, "r") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    snap_data = loaded
            except Exception as read_err:
                logger.warning(f"Failed to read snapshot file: {read_err}")

        user_id = user_id or str(snap_data.get("snaptrade_user_id") or "").strip()
        account_id = account_id or str(
            snap_data.get("snaptrade_account_id") or ""
        ).strip()
        name = env_name or snap_data.get("name") or "Alpaca paper trading"

        if not (user_id and user_secret):
            return None

        # A restored book starts from the balances we can actually prove (the
        # snapshot) or zero.  Inventing $100,000 armed a brand-new live account
        # with buying power it never had; the broker sync below fills the real
        # numbers (and a failed sync leaves the book safely flat).
        initial_cash = _snapshot_cash(snap_data.get("initial_cash"))
        current_cash = _snapshot_cash(snap_data.get("current_cash"))
        total_value = _snapshot_cash(snap_data.get("total_value"))

        logger.info(f"Auto-restoring connected portfolio for user {user_id}...")
        portfolio = Portfolio.objects.create(
            name=name,
            description="Auto-restored connected brokerage portfolio",
            initial_cash=initial_cash,
            current_cash=current_cash,
            total_value=total_value,
            snaptrade_user_id=user_id,
            snaptrade_account_id=account_id,
            snaptrade_user_secret=user_secret,
            is_active=True,
        )

        # Restoring a portfolio is not operator consent to trade: preserve the
        # persisted auto-trading / rapid-fire switches exactly as they were.
        sys_settings.target_portfolio = portfolio
        sys_settings.execution_mode = "broker"
        sys_settings.save(update_fields=["target_portfolio", "execution_mode"])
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
