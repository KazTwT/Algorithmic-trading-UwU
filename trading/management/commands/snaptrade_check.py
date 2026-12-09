"""Diagnose SnapTrade API credentials without printing any secret.

A 401 response carries a machine code that distinguishes the two failure
modes the app used to conflate:

* ``1076`` — "Unable to verify signature sent": the request signature did
  not match the ``clientId``.  The ``SNAPTRADE_CLIENT_SECRET`` value is
  wrong, stale, or was pasted with quotes/extra characters.
* ``1083`` — "Invalid userID or userSecret provided": the per-user
  credentials are rejected.  `/authorizations` returns this *before* it
  validates the request signature, so it proves nothing about the API key
  pair and must not be used as a key check.

The probe uses a client-level reference-data call (symbol search), which is
signed but needs no user credentials.  That makes a ``1076`` unambiguous: the
client id/secret pair itself is wrong.  (The ``/authorizations`` endpoint
answers ``1083`` before it validates the signature, so it cannot be used for
this check.)
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def _mask(value: str) -> str:
    value = value or ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _mask_secret(value: str) -> str:
    """Never reveal any character of a secret."""
    return f"**** (length {len(value or '')})"


def _error_body(exc: Exception):
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        return body
    text = str(exc)
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        import json

        try:
            return json.loads(match.group(0))
        except ValueError:
            return {}
    return {}


class Command(BaseCommand):
    help = (
        "Verify the SnapTrade client id/secret pair by signature-probing the "
        "API (read-only, no secrets printed)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--portfolio-id",
            type=int,
            default=None,
            help=(
                "Also verify the stored per-user credentials of this portfolio "
                "by listing its brokerage authorizations."
            ),
        )

    def handle(self, *args, **options):
        client_id = getattr(settings, "SNAPTRADE_CLIENT_ID", "") or ""
        client_secret = getattr(settings, "SNAPTRADE_CLIENT_SECRET", "") or ""
        if not client_id or not client_secret:
            raise CommandError(
                "SnapTrade is not configured: set SNAPTRADE_CLIENT_ID and "
                "SNAPTRADE_CLIENT_SECRET."
            )

        self.stdout.write(f"client id     : {_mask(client_id)}")
        self.stdout.write(f"client secret : {_mask_secret(client_secret)}")

        from snaptrade_client import SnapTrade, SnapTradeAuth

        client = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=client_secret,
                client_id=client_id,
            )
        )

        try:
            # ``/authorizations`` answers 1083 before it ever validates the
            # request signature, so it cannot tell a bad secret from a bad
            # user id.  A client-level reference-data call is signed and needs
            # no user credentials, which makes 1076 here unambiguous.
            client.reference_data.get_symbols_by_ticker(query="AAPL")
        except Exception as exc:  # noqa: BLE001 - classification is the point
            body = _error_body(exc)
            code = str(body.get("code") or "")
            detail = str(body.get("detail") or "")[:200]
            if code == "1076":
                self.stdout.write(
                    self.style.ERROR(
                        "SIGNATURE REJECTED (1076): SnapTrade cannot verify the "
                        "signature for this client id. SNAPTRADE_CLIENT_SECRET does "
                        "not match SNAPTRADE_CLIENT_ID, is stale, or carries extra "
                        "characters (quotes, newline, stray whitespace). Copy the "
                        "current Client ID and Consumer Key from the SnapTrade "
                        "dashboard into BOTH environment variables, then redeploy."
                    )
                )
                raise CommandError(
                    "SnapTrade client secret does not match the client id."
                )
            else:
                self.stdout.write(
                    self.style.ERROR(
                        f"UNEXPECTED: HTTP code={code or '?'} detail={detail or '?'}"
                    )
                )
                raise CommandError("SnapTrade probe failed unexpectedly.")
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "SIGNATURE OK: SnapTrade accepted a signed request with this "
                    "client id/secret pair."
                )
            )

        portfolio_id = options.get("portfolio_id")
        if portfolio_id:
            self._check_portfolio(client, portfolio_id)

    def _check_portfolio(self, client, portfolio_id: int) -> None:
        from portfolio.models import Portfolio

        try:
            portfolio = Portfolio.objects.get(pk=portfolio_id)
        except Portfolio.DoesNotExist as exc:
            raise CommandError(f"Portfolio {portfolio_id} does not exist.") from exc

        if not portfolio.snaptrade_user_id or not portfolio.snaptrade_user_secret:
            raise CommandError(
                f"Portfolio {portfolio_id} has no stored SnapTrade user credentials."
            )

        self.stdout.write(f"user id       : {_mask(portfolio.snaptrade_user_id)}")
        try:
            response = client.connections.list_brokerage_authorizations(
                user_id=portfolio.snaptrade_user_id,
                user_secret=portfolio.snaptrade_user_secret,
            )
        except Exception as exc:  # noqa: BLE001
            body = _error_body(exc)
            code = str(body.get("code") or "")
            detail = str(body.get("detail") or "")[:200]
            if code == "1083":
                self.stdout.write(
                    self.style.ERROR(
                        "USER CREDENTIALS REJECTED (1083): the stored user id/secret "
                        "no longer exist at SnapTrade. Reconnect the brokerage."
                    )
                )
            else:
                self.stdout.write(
                    self.style.ERROR(f"portfolio probe failed: code={code} detail={detail}")
                )
            return

        body = getattr(response, "body", response) or []
        count = len(body) if isinstance(body, list) else 1
        self.stdout.write(
            self.style.SUCCESS(f"USER CREDENTIALS OK: {count} authorization(s) visible.")
        )
