"""#258: documented .env keys must be read through decouple, not os.environ."""

import hashlib
import os
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from decouple import Config, RepositoryEnv
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from portfolio.models import Portfolio
from trading.models import Stock
from trading.services import process_lock
from trading.services.alpaca_client import AlpacaClient
from trading.services.order_router import get_order_router
from trading.services.risk_manager import (
    RiskGuardrailService,
    RiskViolationError,
)

DOCUMENTED_KEYS = (
    "PERSISTENT_DATA_DIR",
    "AUDIT_LOG_DIR",
    "DATA_DIR",
    "APCA_API_KEY_ID",
    "APCA_API_SECRET_KEY",
    "ALPACA_API_KEY",
    "ALPACA_SECRET_KEY",
    "ALPACA_OVERNIGHT_QUOTE_FEED",
    "SAVED_SNAPTRADE_USER_ID",
    "SAVED_SNAPTRADE_USER_SECRET",
    "SAVED_SNAPTRADE_ACCOUNT_ID",
    "SAVED_PORTFOLIO_NAME",
    "SNAPTRADE_USER_ID",
    "SNAPTRADE_USER_SECRET",
    "SNAPTRADE_ACCOUNT_ID",
    "QUANTTRADER_LOCK_NAMESPACE",
    "DJANGO_SUPERUSER_USERNAME",
    "DJANGO_SUPERUSER_PASSWORD",
    "DJANGO_SUPERUSER_EMAIL",
    "DJANGO_SUPERUSER_FORCE_PASSWORD",
    "TRADING_KILL_SWITCH",
    "EMERGENCY_HALT",
)


def _source_texts():
    root = Path(settings.BASE_DIR)
    paths = [
        root / "momentum_trader" / "settings.py",
        root / "trading" / "checks.py",
        root / "trading" / "services" / "alpaca_client.py",
        root / "trading" / "services" / "order_router.py",
        root / "trading" / "services" / "portfolio_restorer.py",
        root / "trading" / "services" / "process_lock.py",
        root / "trading" / "services" / "risk_manager.py",
        root / "trading" / "management" / "commands" / "ensure_superuser.py",
        root / "trading" / "management" / "commands" / "overnight_preflight.py",
    ]
    return {
        path: path.read_text(encoding="utf-8")
        for path in paths
        if path.exists()
    }


class DotEnvConfigContractTests(SimpleTestCase):
    def test_no_documented_key_is_read_from_os_environ(self):
        sources = _source_texts()
        for key in DOCUMENTED_KEYS:
            with self.subTest(key=key):
                combined = "\n".join(sources.values())
                self.assertIn(f'config("{key}"', combined)
                for source, text in sources.items():
                    self.assertNotIn(f'os.environ.get("{key}"', text)
                    self.assertNotIn(f'os.environ["{key}"]', text)

    def test_process_lock_namespace_honours_dotenv(self):
        with tempfile.TemporaryDirectory(prefix="dotenv-lock-") as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "QUANTTRADER_LOCK_NAMESPACE=dotenv-namespace\n",
                encoding="utf-8",
            )
            dotenv = Config(RepositoryEnv(str(env_file)))
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.object(process_lock, "config", dotenv),
            ):
                namespace = process_lock._lock_namespace()

        self.assertEqual(
            namespace,
            hashlib.sha256(b"dotenv-namespace").hexdigest()[:16],
        )

    def test_alpaca_client_reads_keys_from_dotenv(self):
        with tempfile.TemporaryDirectory(prefix="dotenv-alpaca-") as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "APCA_API_KEY_ID=dotenv-key\n"
                "APCA_API_SECRET_KEY=dotenv-secret\n",
                encoding="utf-8",
            )
            dotenv = Config(RepositoryEnv(str(env_file)))
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("trading.services.alpaca_client.config", dotenv),
            ):
                client = AlpacaClient()

        self.assertEqual(client.api_key, "dotenv-key")
        self.assertEqual(client.secret_key, "dotenv-secret")


class DotEnvSuperuserTests(TestCase):
    def test_ensure_superuser_reads_dotenv_credentials(self):
        with tempfile.TemporaryDirectory(prefix="dotenv-superuser-") as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "DJANGO_SUPERUSER_USERNAME=dotenv-operator\n"
                "DJANGO_SUPERUSER_PASSWORD=dotenv-password\n"
                "DJANGO_SUPERUSER_EMAIL=dotenv@example.com\n",
                encoding="utf-8",
            )
            dotenv = Config(RepositoryEnv(str(env_file)))
            with (
                patch.dict(os.environ, {}, clear=True),
                patch(
                    "trading.management.commands.ensure_superuser.config",
                    dotenv,
                ),
            ):
                call_command("ensure_superuser", stdout=StringIO())

        user = get_user_model().objects.get(username="dotenv-operator")
        self.assertTrue(user.check_password("dotenv-password"))
        self.assertEqual(user.email, "dotenv@example.com")


class DotEnvKillSwitchTests(TestCase):
    def test_trading_kill_switch_from_dotenv_blocks_orders(self):
        portfolio = Portfolio.objects.create(
            name="Dotenv Kill Switch",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        stock = Stock.objects.create(
            ticker="QQQ",
            name="Invesco QQQ",
            latest_close_price=Decimal("100.00"),
        )
        with tempfile.TemporaryDirectory(prefix="dotenv-kill-") as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "TRADING_KILL_SWITCH=1\n", encoding="utf-8"
            )
            dotenv = Config(RepositoryEnv(str(env_file)))
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("trading.services.risk_manager.config", dotenv),
            ):
                active, reason = RiskGuardrailService.is_kill_switch_active()
                self.assertTrue(active)
                self.assertIn("TRADING_KILL_SWITCH", reason)

                with self.assertRaises(RiskViolationError) as ctx:
                    get_order_router(portfolio).route_order(
                        portfolio=portfolio,
                        stock=stock,
                        action="BUY",
                        order_type="MARKET",
                        quantity=1,
                        price=Decimal("100.00"),
                    )
        self.assertEqual(ctx.exception.risk_code, "KILL_SWITCH_ACTIVE")
