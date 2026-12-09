"""Diagnose SnapTrade API credentials without printing any secret.

A 401 response carries a machine code that distinguishes the two failure
modes the app used to conflate:

* ``1076`` — "Unable to verify signature sent": the request signature did
  not match the ``clientId``.  The ``SNAPTRADE_CLIENT_SECRET`` value is
  wrong, stale, or was pasted with quotes/extra characters.
* ``1083`` — "Invalid userID or userSecret provided": the signature was
  accepted, so the API key pair is valid; only the per-user credentials
  are being rejected.

The probe deliberately uses a throwaway user id/secret so the check never
touches real brokerage data or mutates anything.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


PROBE_USER_ID = "opencode-credential-probe"
PROBE_USER_SECRET = "opencode-credential-probe"


def _mask(value: str) -> str:
    value = value or ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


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
        self.stdout.write(f"client secret : {_mask(client_secret)}")

        from snaptrade_client import SnapTrade, SnapTradeAuth

        client = SnapTrade(
            auth=SnapTradeAuth.commercial_api_key(
                consumer_key=client_secret,
                client_id=client_id,
            )
        )

        try:
            client.connections.list_brokerage_authorizations(
                user_id=PROBE_USER_ID,
                user_secret=PROBE_USER_SECRET,
            )
        except Exception as exc:  # noqa: BLE001 - classification is the point
            body = _error_body(exc)
            code = str(body.get("code") or "")
            detail = str(body.get("detail") or "")[:200]
            if code == "1083":
                self.stdout.write(
                    self.style.SUCCESS(
                        "SIGNATURE OK: the API key pair is valid "
                        "(probe user correctly rejected with 1083)."
                    )
                )
            elif code == "1076":
                self.stdout.write(
                    self.style.ERROR(
                        "SIGNATURE REJECTED (1076): the API received a signature "
                        "that does not match SNAPTRADE_CLIENT_ID. Re-enter "
                        "SNAPTRADE_CLIENT_SECRET in the environment, taking care "
                        "not to include quotes or trailing characters. If the key "
                        "was rotated in the SnapTrade dashboard, update both "
                        "SNAPTRADE_CLIENT_ID and SNAPTRADE_CLIENT_SECRET together."
                    )
                )
                raise CommandError(
                    "SnapTrade client secret does not match the client id."
                )
            else:
                self.stdout.write(
                    self.style.ERROR(
                        f"UNEXPECTED: HTTP 401 code={code or '?'} detail={detail or '?'}"
                    )
                )
                raise CommandError("SnapTrade probe failed with an unexpected 401.")
        else:  # pragma: no cover - the probe user cannot legitimately exist
            self.stdout.write(
                self.style.WARNING(
                    "Probe user unexpectedly resolved; re-run with a different probe id."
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
