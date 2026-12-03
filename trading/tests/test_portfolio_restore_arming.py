"""#210: boot restore must not invent cash or arm live trading."""

import json
import os
import shutil
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services import portfolio_restorer


class PortfolioRestoreSafetyTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.auto_trading_enabled = False
        self.settings.rapid_fire_enabled = False
        self.settings.target_portfolio = None
        self.settings.save()

        self.tmp = tempfile.mkdtemp(prefix="restore-safety-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.snapshot = Path(self.tmp) / "saved_portfolio_snapshot.json"
        self.env = {
            "SAVED_SNAPTRADE_USER_ID": "restore-user",
            "SAVED_SNAPTRADE_USER_SECRET": "restore-secret",
            "SAVED_SNAPTRADE_ACCOUNT_ID": "restore-account",
            "SNAPTRADE_USER_ID": "",
            "SNAPTRADE_USER_SECRET": "",
            "SNAPTRADE_ACCOUNT_ID": "",
        }

    def _restore(self):
        with (
            patch.object(portfolio_restorer, "SNAPSHOT_PATH", self.snapshot),
            patch.dict(os.environ, self.env, clear=False),
            patch(
                "trading.services.snaptrade_client.get_trading_executor"
            ) as executor,
        ):
            executor.return_value.sync_portfolio_positions.return_value = []
            return portfolio_restorer.restore_connected_portfolio_if_missing()

    def _write_snapshot(self, **values):
        payload = {
            "name": "Restored From Snapshot",
            "snaptrade_user_id": "restore-user",
            "snaptrade_account_id": "restore-account",
            **values,
        }
        self.snapshot.write_text(json.dumps(payload), encoding="utf-8")

    def test_restore_does_not_invent_capital_or_arm_trading(self):
        restored = self._restore()

        self.assertIsNotNone(restored)
        self.assertEqual(restored.initial_cash, Decimal("0.00"))
        self.assertEqual(restored.current_cash, Decimal("0.00"))
        self.assertEqual(restored.total_value, Decimal("0.00"))

        settings = SystemSettings.objects.get(pk=self.settings.pk)
        self.assertFalse(settings.auto_trading_enabled)
        self.assertFalse(settings.rapid_fire_enabled)
        self.assertEqual(settings.execution_mode, "broker")
        self.assertEqual(settings.target_portfolio_id, restored.pk)

    def test_restore_uses_the_snapshot_balances_not_a_fabricated_100k(self):
        self._write_snapshot(
            initial_cash="12345.67",
            current_cash="5432.10",
            total_value="5432.10",
        )

        restored = self._restore()

        self.assertIsNotNone(restored)
        self.assertEqual(restored.initial_cash, Decimal("12345.67"))
        self.assertEqual(restored.current_cash, Decimal("5432.10"))
        self.assertEqual(restored.total_value, Decimal("5432.10"))

    def test_invalid_snapshot_balances_fall_back_to_zero(self):
        self._write_snapshot(
            initial_cash="not-a-number",
            current_cash=None,
            total_value="NaN",
        )

        restored = self._restore()

        self.assertIsNotNone(restored)
        self.assertEqual(restored.initial_cash, Decimal("0.00"))
        self.assertEqual(restored.current_cash, Decimal("0.00"))
        self.assertEqual(restored.total_value, Decimal("0.00"))

    def test_restore_without_a_secret_creates_nothing(self):
        self.env["SAVED_SNAPTRADE_USER_SECRET"] = ""
        self.env["SNAPTRADE_USER_SECRET"] = ""
        self._write_snapshot(snaptrade_user_secret="file-only-secret")

        restored = self._restore()

        self.assertIsNone(restored)
        self.assertFalse(
            Portfolio.objects.filter(
                snaptrade_user_secret="file-only-secret"
            ).exists()
        )
