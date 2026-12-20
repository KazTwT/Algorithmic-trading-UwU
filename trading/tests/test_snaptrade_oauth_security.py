"""#105/#106: SnapTrade OAuth state binding and redacted portal logging."""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase


class _FakeAccountInfo:
    def list_user_accounts(self, **kwargs):
        return SimpleNamespace(
            body=[
                {
                    "id": "attacker-or-legit-account",
                    "balance": {"total": {"amount": 1000.0}},
                }
            ]
        )

    def get_user_account_balance(self, **kwargs):
        return SimpleNamespace(body=[{"cash": 1000.0}])


class _FakeSnapTrade:
    instance = None
    last_login_body = None

    def __init__(self, *args, **kwargs):
        self.account_information = _FakeAccountInfo()

        def _login(**kw):
            _FakeSnapTrade.last_login_body = kw.get("body")
            return SimpleNamespace(
                body={
                    "redirectURI": (
                        "https://portal.snaptrade.test/connect"
                        "?token=ONE-TIME-PORTAL-TOKEN"
                    )
                }
            )

        self.authentication = SimpleNamespace(
            register_snap_trade_user=lambda **kw: SimpleNamespace(
                body={"userSecret": "legit-user-secret"}
            ),
            login_snap_trade_user=_login,
        )
        _FakeSnapTrade.instance = self


class _FakeAccountInfoNoBalance:
    """The balance endpoint raises, and the account carries no balance summary."""

    def list_user_accounts(self, **kwargs):
        return SimpleNamespace(body=[{"id": "acct-no-balance"}])

    def get_user_account_balance(self, **kwargs):
        raise RuntimeError("balance endpoint unavailable")


class _FakeAccountInfoZeroBalance:
    """The balance endpoint answers, but with zero cash and zero equity."""

    def list_user_accounts(self, **kwargs):
        return SimpleNamespace(body=[{"id": "acct-zero-balance"}])

    def get_user_account_balance(self, **kwargs):
        return SimpleNamespace(body=[{"cash": 0.0}])


class _FakeAccountInfoFundedWithStock:
    """Cash is a small slice of equity: the baseline must be the equity."""

    def list_user_accounts(self, **kwargs):
        return SimpleNamespace(
            body=[
                {
                    "id": "acct-funded",
                    "balance": {"total": {"amount": 106478.07}},
                }
            ]
        )

    def get_user_account_balance(self, **kwargs):
        return SimpleNamespace(body=[{"cash": 348.44}])


class _FakeSnapTradeFundedWithStock(_FakeSnapTrade):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.account_information = _FakeAccountInfoFundedWithStock()


class _FakeSnapTradeNoBalance(_FakeSnapTrade):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.account_information = _FakeAccountInfoNoBalance()


class _FakeSnapTradeZeroBalance(_FakeSnapTrade):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.account_information = _FakeAccountInfoZeroBalance()


class SnapTradeOAuthStateTests(TestCase):
    def setUp(self):
        self.settings = SystemSettings.get_settings()
        self.settings.execution_mode = "paper"
        self.settings.target_portfolio = None
        self.settings.save()

    def _attacker_cache(self):
        # The vulnerable code trusted this global uid-keyed entry.
        cache.set(
            "snaptrade_attacker-uid",
            {
                "user_secret": "ATTACKER-SECRET",
                "portfolio_data": {
                    "name": "Attacker Portfolio",
                    "description": "attacker",
                    "selected_brokerage": "ALPACA",
                },
            },
            timeout=600,
        )

    def _callback(self, query, snaptrade_cls=None):
        with (
            patch("snaptrade_client.SnapTrade", snaptrade_cls or _FakeSnapTrade),
            patch("trading.services.portfolio_restorer.save_portfolio_snapshot"),
            patch(
                "trading.services.snaptrade_client.get_trading_executor",
                return_value=MagicMock(),
            ),
        ):
            return self.client.get(reverse("trading:snaptrade_callback") + query)

    def test_uid_alone_cannot_adopt_cached_broker_credentials(self):
        self._attacker_cache()

        response = self._callback("?uid=attacker-uid")

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Portfolio.objects.filter(snaptrade_user_id="attacker-uid").exists()
        )
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.target_portfolio)
        self.assertEqual(self.settings.execution_mode, "paper")

    def test_mismatched_state_is_rejected_even_with_session_credentials(self):
        session = self.client.session
        session["snaptrade_oauth_state"] = "expected-state"
        session["snaptrade_user_id"] = "victim-user"
        session["snaptrade_user_secret"] = "victim-secret"
        session["portfolio_creation_data"] = {
            "name": "Victim Portfolio",
            "description": "",
            "selected_brokerage": "ALPACA",
        }
        session.save()

        response = self._callback("?state=attacker-state")

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Portfolio.objects.filter(snaptrade_user_id="victim-user").exists()
        )

    def test_session_bound_state_completes_the_flow(self):
        state = "legit-state"
        session = self.client.session
        session["snaptrade_oauth_state"] = state
        session["snaptrade_user_id"] = "legit-user"
        session["snaptrade_user_secret"] = "legit-user-secret"
        session["portfolio_creation_data"] = {
            "name": "Legit Portfolio",
            "description": "connected",
            "selected_brokerage": "ALPACA",
        }
        session.save()

        response = self._callback(f"?state={state}")

        portfolio = Portfolio.objects.get(snaptrade_user_id="legit-user")
        # The callback lands in the Instrument v12 UI, never a legacy template.
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response["Location"],
            f"/accounts/{portfolio.id}/?connected=1",
        )
        self.assertEqual(portfolio.snaptrade_user_secret, "legit-user-secret")
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.target_portfolio_id, portfolio.id)
        self.assertEqual(self.settings.execution_mode, "broker")
        self.assertIsNone(cache.get(f"snaptrade_oauth_{state}"))

    def test_callback_does_not_fabricate_cash_when_balance_lookup_fails(self):
        # #321: a failed balance lookup used to invent a $100,000 book and arm
        # it as the target portfolio with execution_mode="broker".
        state = "no-balance-state"
        session = self.client.session
        session["snaptrade_oauth_state"] = state
        session["snaptrade_user_id"] = "no-balance-user"
        session["snaptrade_user_secret"] = "no-balance-secret"
        session["portfolio_creation_data"] = {
            "name": "No Balance Portfolio",
            "description": "connected",
            "selected_brokerage": "ALPACA",
        }
        session.save()

        response = self._callback(f"?state={state}", _FakeSnapTradeNoBalance)

        portfolio = Portfolio.objects.get(snaptrade_user_id="no-balance-user")
        self.assertEqual(portfolio.initial_cash, Decimal("0"))
        self.assertEqual(portfolio.current_cash, Decimal("0"))
        self.assertEqual(portfolio.total_value, Decimal("0"))
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.assertTrue(portfolio.broker_sync_error)
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.target_portfolio)
        self.assertEqual(self.settings.execution_mode, "paper")
        self.assertFalse(self.settings.auto_trading_enabled)
        self.assertEqual(
            response["Location"],
            f"/accounts/{portfolio.id}/?connected=1&unconfirmed=1",
        )

    def test_callback_does_not_treat_zero_balance_as_100k(self):
        state = "zero-balance-state"
        session = self.client.session
        session["snaptrade_oauth_state"] = state
        session["snaptrade_user_id"] = "zero-balance-user"
        session["snaptrade_user_secret"] = "zero-balance-secret"
        session["portfolio_creation_data"] = {
            "name": "Zero Balance Portfolio",
            "description": "connected",
            "selected_brokerage": "ALPACA",
        }
        session.save()

        response = self._callback(f"?state={state}", _FakeSnapTradeZeroBalance)

        portfolio = Portfolio.objects.get(snaptrade_user_id="zero-balance-user")
        self.assertEqual(portfolio.initial_cash, Decimal("0"))
        self.assertEqual(portfolio.total_value, Decimal("0"))
        self.assertEqual(portfolio.sync_status, "PARTIAL")
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.target_portfolio)
        self.assertEqual(self.settings.execution_mode, "paper")
        self.assertEqual(
            response["Location"],
            f"/accounts/{portfolio.id}/?connected=1&unconfirmed=1",
        )

    def test_callback_baselines_return_on_equity_not_cash(self):
        # A funded account with $348 cash and $106k of stock showed +30,458%
        # because initial_cash was the cash balance, not the account equity.
        state = "funded-state"
        session = self.client.session
        session["snaptrade_oauth_state"] = state
        session["snaptrade_user_id"] = "funded-user"
        session["snaptrade_user_secret"] = "funded-user-secret"
        session["portfolio_creation_data"] = {
            "name": "Funded Portfolio",
            "description": "connected",
            "selected_brokerage": "ALPACA",
        }
        session.save()

        response = self._callback(f"?state={state}", _FakeSnapTradeFundedWithStock)

        portfolio = Portfolio.objects.get(snaptrade_user_id="funded-user")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(portfolio.initial_cash, Decimal("106478.07"))
        self.assertEqual(portfolio.current_cash, Decimal("348.44"))
        self.assertEqual(portfolio.total_value, Decimal("106478.07"))

    def test_state_keyed_cache_cannot_resurrect_broker_credentials(self):
        # #105: even a cache entry keyed by the correct state must not be
        # enough to complete the flow without the initiating session creds.
        state = "cache-only-state"
        session = self.client.session
        session["snaptrade_oauth_state"] = state
        session.save()
        cache.set(
            f"snaptrade_oauth_{state}",
            {
                "user_id": "attacker-user",
                "user_secret": "ATTACKER-SECRET",
                "portfolio_data": {
                    "name": "Attacker Portfolio",
                    "description": "attacker",
                    "selected_brokerage": "ALPACA",
                },
            },
            timeout=600,
        )

        response = self._callback(f"?state={state}")

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Portfolio.objects.filter(snaptrade_user_id="attacker-user").exists()
        )
        self.settings.refresh_from_db()
        self.assertIsNone(self.settings.target_portfolio)
        self.assertEqual(self.settings.execution_mode, "paper")


class SnapTradePortalLoggingTests(TestCase):
    @override_settings(
        SNAPTRADE_CLIENT_ID="test-client-id",
        SNAPTRADE_CLIENT_SECRET="test-client-secret",
    )
    def test_initiation_binds_state_to_the_session_without_a_global_cache(self):
        with (
            patch("snaptrade_client.SnapTrade", _FakeSnapTrade),
            patch("snaptrade_client.SnapTradeAuth") as auth,
        ):
            auth.commercial_api_key.return_value = "fake-auth"
            response = self.client.post(reverse("trading:snaptrade_auth"))

        self.assertEqual(response.status_code, 200)
        body = _FakeSnapTrade.last_login_body
        self.assertIsNotNone(body)
        redirect = body["customRedirect"]
        state = parse_qs(urlparse(redirect).query)["state"][0]
        self.assertEqual(self.client.session["snaptrade_oauth_state"], state)
        self.assertIsNone(cache.get(f"snaptrade_oauth_{state}"))

    @override_settings(
        SNAPTRADE_CLIENT_ID="test-client-id",
        SNAPTRADE_CLIENT_SECRET="test-client-secret",
    )
    def test_initiation_never_logs_the_one_time_portal_url(self):
        with (
            patch("snaptrade_client.SnapTrade", _FakeSnapTrade),
            patch("snaptrade_client.SnapTradeAuth") as auth,
            self.assertLogs("trading.views", level="INFO") as captured,
        ):
            auth.commercial_api_key.return_value = "fake-auth"
            response = self.client.post(reverse("trading:snaptrade_auth"))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertIn("ONE-TIME-PORTAL-TOKEN", payload["auth_url"])

        joined = "\n".join(captured.output)
        self.assertNotIn("ONE-TIME-PORTAL-TOKEN", joined)
        self.assertNotIn("portal.snaptrade.test", joined)
        self.assertIn("redacted", joined)
