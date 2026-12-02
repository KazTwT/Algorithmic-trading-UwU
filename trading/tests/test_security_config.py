"""Regression tests for secret handling, unsafe settings defaults, and
fail-closed security behavior in owned security/config modules.
"""

import ast
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.db.utils import OperationalError
from django.test import RequestFactory, override_settings
from trading.tests.support import AuthenticatedTestCase as TestCase

from momentum_trader.settings import _env_flag, _parse_allowed_hosts
from trading.models import SystemSettings
from trading.services.massive_client import MassiveAPIClient
from trading.services.risk_manager import RiskGuardrailService
from trading.services.watchdog import check_system_health
from trading.views import initiate_snaptrade_auth


SECRET_SETTINGS = (
    "SECRET_KEY",
    "MASSIVE_API_KEY",
    "SNAPTRADE_CLIENT_SECRET",
    "SNAPTRADE_CLIENT_ID",
)


def _find_assignment(tree: ast.Module, name: str) -> ast.AST:
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return node
    raise AssertionError(f"Assignment for {name} not found in settings.py")


class SettingsSecretHygieneTests(TestCase):
    """Secrets must come from the environment, never from committed defaults."""

    def setUp(self):
        self.settings_path = Path(settings.BASE_DIR) / "momentum_trader" / "settings.py"
        self.tree = ast.parse(self.settings_path.read_text(encoding="utf-8"))

    def test_secret_settings_have_no_hardcoded_fallback(self):
        for name in SECRET_SETTINGS:
            with self.subTest(setting=name):
                node = _find_assignment(self.tree, name)
                self.assertNotIsInstance(
                    node.value,
                    ast.Constant,
                    msg=f"{name} must not be a hardcoded literal",
                )

                config_calls = [
                    call
                    for call in ast.walk(node.value)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "config"
                ]
                self.assertTrue(config_calls, msg=f"{name} must be read via decouple config()")

                default = next(
                    (kw.value for kw in config_calls[0].keywords if kw.arg == "default"),
                    None,
                )
                self.assertIsInstance(default, ast.Constant)
                self.assertEqual(default.value, "", msg=f"{name} must default to empty")

    def test_debug_defaults_to_disabled(self):
        node = _find_assignment(self.tree, "DEBUG")
        self.assertIsInstance(node.value, ast.Call)
        self.assertEqual(getattr(node.value.func, "id", None), "_env_flag")
        default = next(kw.value for kw in node.value.keywords if kw.arg == "default")
        self.assertIs(default.value, False)

    def test_allowed_hosts_never_defaults_to_wildcard(self):
        node = _find_assignment(self.tree, "ALLOWED_HOSTS")
        self.assertIsInstance(node.value, ast.Call)
        self.assertEqual(getattr(node.value.func, "id", None), "_parse_allowed_hosts")
        self.assertNotIn("*", settings.ALLOWED_HOSTS)


class SettingsHelperTests(TestCase):
    def test_parse_allowed_hosts_ignores_blank_entries(self):
        self.assertEqual(
            _parse_allowed_hosts(" example.com, ,localhost "),
            ["example.com", "localhost"],
        )

    def test_parse_allowed_hosts_never_returns_wildcard_by_default(self):
        self.assertNotIn("*", _parse_allowed_hosts(""))
        self.assertIn("testserver", _parse_allowed_hosts(""))

    def test_parse_allowed_hosts_appends_render_hostname(self):
        hosts = _parse_allowed_hosts("localhost", render_hostname="app.onrender.com")
        self.assertIn("app.onrender.com", hosts)

    def test_env_flag_defaults_off_and_parses_explicit_values(self):
        self.assertFalse(_env_flag("MOMENTUM_TRADER_TEST_UNSET_FLAG", default=False))
        with mock.patch.dict(os.environ, {"MOMENTUM_TRADER_TEST_FLAG": "YES"}):
            self.assertTrue(_env_flag("MOMENTUM_TRADER_TEST_FLAG", default=False))
        with mock.patch.dict(os.environ, {"MOMENTUM_TRADER_TEST_FLAG": "0"}):
            self.assertFalse(_env_flag("MOMENTUM_TRADER_TEST_FLAG", default=True))


class KillSwitchFailClosedTests(TestCase):
    def test_missing_db_state_blocks_orders_instead_of_allowing_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            with (
                mock.patch.dict(
                    os.environ,
                    {"TRADING_KILL_SWITCH": "0", "EMERGENCY_HALT": "0"},
                ),
                mock.patch.object(
                    RiskGuardrailService,
                    "get_kill_switch_file_path",
                    return_value=Path(tmp) / "KILL_SWITCH",
                ),
                mock.patch.object(
                    SystemSettings,
                    "get_settings",
                    side_effect=RuntimeError("database offline"),
                ),
            ):
                active, reason = RiskGuardrailService.is_kill_switch_active()

        self.assertTrue(active)
        self.assertIn("could not be verified", reason)
        self.assertIn("RuntimeError", reason)

    def test_inactive_state_is_reported_when_db_is_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_settings = mock.Mock(kill_switch_active=False)
            with (
                mock.patch.dict(
                    os.environ,
                    {"TRADING_KILL_SWITCH": "0", "EMERGENCY_HALT": "0"},
                ),
                mock.patch.object(
                    RiskGuardrailService,
                    "get_kill_switch_file_path",
                    return_value=Path(tmp) / "KILL_SWITCH",
                ),
                mock.patch.object(
                    SystemSettings,
                    "get_settings",
                    return_value=fake_settings,
                ),
            ):
                active, reason = RiskGuardrailService.is_kill_switch_active()

        self.assertFalse(active)
        self.assertEqual(reason, "")


class HealthCheckRedactionTests(TestCase):
    def test_database_error_detail_is_not_exposed_publicly(self):
        driver_error = 'password authentication failed for user "prod_admin"'
        with mock.patch(
            "trading.services.watchdog.connection.cursor",
            side_effect=OperationalError(driver_error),
        ):
            health = check_system_health()

        self.assertFalse(health["database"]["connected"])
        self.assertEqual(health["database"]["error"], "OperationalError")
        self.assertNotIn("prod_admin", json.dumps(health))


class CredentialFallbackRemovalTests(TestCase):
    """The API clients must fail explicitly instead of silently using a
    committed test key when the environment is not configured."""

    def test_massive_client_without_key_uses_no_provider_but_does_not_crash(self):
        # The key is optional (README): daily bars come from local DB/Yahoo.
        # What must never happen is a silent fallback to a committed key.
        with override_settings(MASSIVE_API_KEY=""):
            client = MassiveAPIClient()

        self.assertEqual(client.api_key, "")
        self.assertIsNone(client.client)

    def test_snaptrade_initiation_rejects_missing_credentials(self):
        request = RequestFactory().post("/snaptrade/initiate/")
        with override_settings(SNAPTRADE_CLIENT_ID="", SNAPTRADE_CLIENT_SECRET=""):
            response = initiate_snaptrade_auth(request)

        payload = json.loads(response.content)
        self.assertFalse(payload["success"])
        self.assertIn("not configured", payload["error"])


class CommittedCredentialScanTests(TestCase):
    def test_previous_literal_credentials_are_gone_from_source(self):
        # Split so this regression test does not itself contain the secrets.
        banned = (
            "TEST-" + "TEST-JLRCM",
            "jlNY3Kc5" + "Rp5dSH6Wqn9TM12ISEO0feqf",
            "OPb0KiJn" + "QErOilnOMVrEYa0gEpxi1mdme60pjVFcBflcN9WIRD",
        )
        root = Path(settings.BASE_DIR)
        scanned = [root / "momentum_trader" / "settings.py"]
        scanned.extend(
            path
            for path in (root / "trading").rglob("*.py")
            if "tests" not in path.parts
        )

        offenders = []
        for path in scanned:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for secret in banned:
                if secret in text:
                    offenders.append(f"{path.relative_to(root)} contains a banned literal")

        self.assertFalse(offenders, offenders)

class CsrfProtectionOnTradingActionsTests(TestCase):
    """State-changing endpoints must not be reachable cross-site.

    The dashboard and settings JS already send X-CSRFToken.  A malicious page
    in the same browser could otherwise POST to localhost and place a trade or
    trip the kill switch.
    """

    def setUp(self):
        from django.test import Client
        from portfolio.models import Portfolio

        self.client = Client(enforce_csrf_checks=True)
        self.portfolio = Portfolio.objects.create(
            name="CSRF Portfolio",
            initial_cash=100000,
            current_cash=100000,
            total_value=100000,
            is_active=True,
        )

    def test_trade_endpoint_requires_csrf(self):
        resp = self.client.post(
            f"/portfolio/{self.portfolio.id}/trade/",
            {"ticker": "BIL", "trade_type": "BUY", "quantity": "1"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_cycle_endpoint_requires_csrf(self):
        resp = self.client.post("/api/autotrade/cycle/")
        self.assertEqual(resp.status_code, 403)

    def test_kill_switch_endpoint_requires_csrf(self):
        resp = self.client.post("/api/kill-switch/toggle/", {"action": "engage"})
        self.assertEqual(resp.status_code, 403)
