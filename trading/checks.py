"""Deployment safety checks for ``manage.py check --deploy``."""

import os
import urllib.parse
from pathlib import Path

from decouple import config
from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def check_production_secret_key(app_configs=None, **kwargs):
    if getattr(settings, "TESTING", False) or getattr(settings, "DEBUG", False):
        return []
    if config("SECRET_KEY", default="").strip():
        return []
    return [
        Warning(
            "SECRET_KEY is not set; an ephemeral key will invalidate sessions "
            "and CSRF tokens on every restart.",
            hint="Set SECRET_KEY in the deployment environment.",
            id="trading.W001",
        )
    ]


@register(Tags.security, deploy=True)
def check_persistent_data_dir(app_configs=None, **kwargs):
    raw = os.environ.get("PERSISTENT_DATA_DIR", "").strip()
    if not raw:
        return []
    path = Path(raw)
    if path.is_dir():
        return []
    return [
        Warning(
            f"PERSISTENT_DATA_DIR={raw!r} is not an existing directory; audit "
            "logs and data snapshots will fall back to the application "
            "filesystem.",
            hint="Mount the persistent disk or correct PERSISTENT_DATA_DIR.",
            id="trading.W002",
        )
    ]


@register(Tags.security, deploy=True)
def check_database_url(app_configs=None, **kwargs):
    raw = config("DATABASE_URL", default="").strip()
    if not raw:
        return []
    parsed = urllib.parse.urlparse(raw)
    if (
        parsed.scheme not in ("postgres", "postgresql")
        or not parsed.hostname
        or not parsed.path.strip("/")
    ):
        return [
            Warning(
                "DATABASE_URL is malformed; the app expects a postgres:// URL "
                "with a host and database name.",
                hint="Example: postgres://user:pass@host:5432/dbname",
                id="trading.W003",
            )
        ]
    return []


@register(Tags.staticfiles, deploy=True)
def check_whitenoise_static_storage(app_configs=None, **kwargs):
    """Fail the deploy when the installed Django ignores the static storage key.

    Django 6 reads only ``STORAGES``; a leftover ``STATICFILES_STORAGE`` (or a
    plain backend) silently disables WhiteNoise's compressed storage/cache
    headers in production.
    """

    if getattr(settings, "TESTING", False) or getattr(settings, "DEBUG", False):
        return []
    try:
        import whitenoise  # noqa: F401
    except ImportError:
        return []

    storages = getattr(settings, "STORAGES", {}) or {}
    backend = str(
        (storages.get("staticfiles") or {}).get("BACKEND", "")
    )
    legacy = str(getattr(settings, "STATICFILES_STORAGE", "") or "")
    expected = "whitenoise.storage.CompressedStaticFilesStorage"

    if legacy and legacy != backend:
        return [
            Warning(
                f"STATICFILES_STORAGE={legacy!r} is ignored by this Django; "
                f"STORAGES['staticfiles'] is {backend!r}.",
                hint=f"Set STORAGES['staticfiles']['BACKEND'] to {expected!r}.",
                id="trading.W005",
            )
        ]
    if backend != expected:
        return [
            Warning(
                f"STORAGES['staticfiles']['BACKEND'] is {backend!r}; WhiteNoise "
                "compressed storage is not active.",
                hint=f"Set it to {expected!r}.",
                id="trading.W005",
            )
        ]
    if not any(
        "whitenoise.middleware.WhiteNoiseMiddleware" in middleware
        for middleware in (getattr(settings, "MIDDLEWARE", []) or [])
    ):
        return [
            Warning(
                "WhiteNoise storage is configured but WhiteNoiseMiddleware is "
                "not installed.",
                hint="Add whitenoise.middleware.WhiteNoiseMiddleware after SecurityMiddleware.",
                id="trading.W005",
            )
        ]
    return []


@register(Tags.security, deploy=True)
def check_broker_credentials(app_configs=None, **kwargs):
    try:
        from trading.models import SystemSettings

        mode = (
            SystemSettings.objects.order_by("id")
            .values_list("execution_mode", flat=True)
            .first()
        )
    except Exception:
        return []
    if mode != "broker":
        return []

    snap_id = config("SNAPTRADE_CLIENT_ID", default="").strip()
    snap_secret = config("SNAPTRADE_CLIENT_SECRET", default="").strip()
    alpaca_key = (
        os.environ.get("APCA_API_KEY_ID")
        or os.environ.get("ALPACA_API_KEY")
        or ""
    ).strip()
    alpaca_secret = (
        os.environ.get("APCA_API_SECRET_KEY")
        or os.environ.get("ALPACA_SECRET_KEY")
        or ""
    ).strip()

    if (snap_id and not snap_secret) or (snap_secret and not snap_id):
        return [
            Warning(
                "Only one SnapTrade client credential is configured; broker "
                "mode cannot authenticate.",
                hint="Set both SNAPTRADE_CLIENT_ID and SNAPTRADE_CLIENT_SECRET.",
                id="trading.W004",
            )
        ]
    if (alpaca_key and not alpaca_secret) or (alpaca_secret and not alpaca_key):
        return [
            Warning(
                "Only one Alpaca API credential is configured; broker mode "
                "cannot authenticate.",
                hint="Set both APCA_API_KEY_ID and APCA_API_SECRET_KEY.",
                id="trading.W004",
            )
        ]
    if not (snap_id and snap_secret) and not (alpaca_key and alpaca_secret):
        return [
            Warning(
                "Broker execution mode is enabled but no broker credentials "
                "are configured.",
                hint=(
                    "Configure SnapTrade client credentials or Alpaca API keys, "
                    "or switch execution_mode back to paper."
                ),
                id="trading.W004",
            )
        ]
    return []
