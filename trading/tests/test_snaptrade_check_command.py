"""The SnapTrade credential probe must separate a bad secret from bad user creds."""

import io
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from portfolio.models import Portfolio


def _api_error(code, detail=""):
    body = {"code": code, "detail": detail or "probe", "status_code": 401}
    err = Exception("(401) Reason: Unauthorized")
    err.body = body
    return err


def _run(*args):
    out = io.StringIO()
    call_command("snaptrade_check", *args, stdout=out)
    return out.getvalue()


@override_settings(SNAPTRADE_CLIENT_ID="client-1234", SNAPTRADE_CLIENT_SECRET="s" * 40)
class SnapTradeCheckCommandTests(TestCase):
    def _client(self, side_effect):
        client = MagicMock()
        client.connections.list_brokerage_authorizations.side_effect = side_effect
        return client

    def test_accepted_signature_is_reported_as_ok(self):
        client = self._client(_api_error("1083"))
        with patch("snaptrade_client.SnapTrade", return_value=client):
            output = _run()
        self.assertIn("SIGNATURE OK", output)

    def test_rejected_signature_fails_loudly(self):
        client = self._client(_api_error("1076", "Unable to verify signature sent"))
        with patch("snaptrade_client.SnapTrade", return_value=client):
            with self.assertRaises(CommandError):
                _run()

    def test_missing_configuration_fails(self):
        with override_settings(SNAPTRADE_CLIENT_SECRET=""):
            with self.assertRaises(CommandError):
                _run()

    def test_probe_never_uses_real_user_credentials(self):
        client = self._client(_api_error("1083"))
        with patch("snaptrade_client.SnapTrade", return_value=client):
            _run()
        kwargs = client.connections.list_brokerage_authorizations.call_args.kwargs
        self.assertIn("probe", kwargs["user_id"])
        self.assertIn("probe", kwargs["user_secret"])

    def test_secret_is_masked_in_output(self):
        client = self._client(_api_error("1083"))
        with patch("snaptrade_client.SnapTrade", return_value=client):
            output = _run()
        self.assertNotIn("s" * 40, output)
        self.assertNotIn("client-1234", output)
        self.assertIn("clie...1234", output)


@override_settings(SNAPTRADE_CLIENT_ID="client-1234", SNAPTRADE_CLIENT_SECRET="s" * 40)
class SnapTradeCheckPortfolioTests(TestCase):
    def test_stale_user_secret_is_reported(self):
        portfolio = Portfolio.objects.create(
            name="Probe Portfolio",
            initial_cash=Decimal("1000.00"),
            current_cash=Decimal("1000.00"),
            total_value=Decimal("1000.00"),
            is_active=True,
            snaptrade_user_id="snap-user-1234",
            snaptrade_user_secret="snap-secret",
        )
        client = MagicMock()
        client.connections.list_brokerage_authorizations.side_effect = [
            _api_error("1083"),  # signature probe
            _api_error("1083"),  # portfolio probe
        ]
        with patch("snaptrade_client.SnapTrade", return_value=client):
            output = _run("--portfolio-id", str(portfolio.pk))
        self.assertIn("USER CREDENTIALS REJECTED", output)
