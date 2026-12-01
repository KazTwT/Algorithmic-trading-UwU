"""#119: deployment checks catch silent production misconfiguration."""

import os
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase, override_settings

from trading import checks
from trading.models import SystemSettings


def _config(values):
    def fake(key, default=None, **_kwargs):
        return values.get(key, default)

    return fake


class DeployCheckTests(TestCase):
    def test_missing_secret_key_is_reported(self):
        with (
            override_settings(DEBUG=False, TESTING=False),
            patch.object(checks, "config", _config({"SECRET_KEY": ""})),
        ):
            messages = checks.check_production_secret_key()

        self.assertEqual([message.id for message in messages], ["trading.W001"])

    def test_present_secret_key_is_clean(self):
        with (
            override_settings(DEBUG=False, TESTING=False),
            patch.object(checks, "config", _config({"SECRET_KEY": "configured"})),
        ):
            self.assertEqual(checks.check_production_secret_key(), [])

    def test_ignored_persistent_data_dir_is_reported(self):
        with patch.dict(
            os.environ,
            {"PERSISTENT_DATA_DIR": "/definitely/not/a/mounted/disk"},
            clear=False,
        ):
            messages = checks.check_persistent_data_dir()

        self.assertEqual([message.id for message in messages], ["trading.W002"])

    def test_persistent_data_dir_that_is_a_file_is_reported(self):
        import tempfile
        from pathlib import Path

        path = Path(tempfile.mkdtemp(prefix="audit-dir-check-")) / "not-a-dir"
        path.write_text("x", encoding="utf-8")
        with patch.dict(
            os.environ, {"PERSISTENT_DATA_DIR": str(path)}, clear=False
        ):
            messages = checks.check_persistent_data_dir()

        self.assertEqual([message.id for message in messages], ["trading.W002"])

    def test_whitenoise_storage_is_clean_in_a_deploy(self):
        with override_settings(DEBUG=False, TESTING=False):
            self.assertEqual(checks.check_whitenoise_static_storage(), [])

    def test_plain_staticfiles_storage_is_reported(self):
        with (
            override_settings(DEBUG=False, TESTING=False),
            override_settings(
                STORAGES={
                    "default": {
                        "BACKEND": "django.core.files.storage.FileSystemStorage"
                    },
                    "staticfiles": {
                        "BACKEND": (
                            "django.contrib.staticfiles.storage."
                            "StaticFilesStorage"
                        )
                    },
                }
            ),
        ):
            messages = checks.check_whitenoise_static_storage()

        self.assertEqual([message.id for message in messages], ["trading.W005"])

    def test_legacy_staticfiles_storage_key_is_reported(self):
        with (
            override_settings(DEBUG=False, TESTING=False),
            override_settings(
                STATICFILES_STORAGE=(
                    "django.contrib.staticfiles.storage.StaticFilesStorage"
                )
            ),
        ):
            messages = checks.check_whitenoise_static_storage()

        self.assertEqual([message.id for message in messages], ["trading.W005"])
        self.assertIn("ignored", messages[0].msg)

    def test_missing_whitenoise_middleware_is_reported(self):
        with (
            override_settings(DEBUG=False, TESTING=False),
            override_settings(
                MIDDLEWARE=[
                    mw
                    for mw in settings.MIDDLEWARE
                    if "WhiteNoiseMiddleware" not in mw
                ]
            ),
        ):
            messages = checks.check_whitenoise_static_storage()

        self.assertEqual([message.id for message in messages], ["trading.W005"])

    def test_unset_persistent_data_dir_is_not_a_deploy_warning(self):
        # Render build commands run without the persistent disk.  An unset
        # (or unconfigured) root must stay warning-free so the build gate can
        # keep --fail-level WARNING without breaking every deploy.
        env = {
            key: value
            for key, value in os.environ.items()
            if key != "PERSISTENT_DATA_DIR"
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(checks.check_persistent_data_dir(), [])

    def test_malformed_database_url_is_reported(self):
        with patch.object(
            checks, "config", _config({"DATABASE_URL": "not-a-postgres-url"})
        ):
            messages = checks.check_database_url()

        self.assertEqual([message.id for message in messages], ["trading.W003"])

    def test_broker_mode_without_credentials_is_reported(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "broker"
        settings_obj.save(update_fields=["execution_mode"])

        with (
            patch.object(
                checks,
                "config",
                _config(
                    {
                        "SNAPTRADE_CLIENT_ID": "",
                        "SNAPTRADE_CLIENT_SECRET": "",
                    }
                ),
            ),
            patch.dict(
                os.environ,
                {
                    "APCA_API_KEY_ID": "",
                    "APCA_API_SECRET_KEY": "",
                    "ALPACA_API_KEY": "",
                    "ALPACA_SECRET_KEY": "",
                },
                clear=False,
            ),
        ):
            messages = checks.check_broker_credentials()

        self.assertEqual([message.id for message in messages], ["trading.W004"])

    def test_broker_mode_with_alpaca_credentials_is_clean(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "broker"
        settings_obj.save(update_fields=["execution_mode"])

        with (
            patch.object(
                checks,
                "config",
                _config(
                    {
                        "SNAPTRADE_CLIENT_ID": "",
                        "SNAPTRADE_CLIENT_SECRET": "",
                    }
                ),
            ),
            patch.dict(
                os.environ,
                {
                    "APCA_API_KEY_ID": "key",
                    "APCA_API_SECRET_KEY": "secret",
                },
                clear=False,
            ),
        ):
            self.assertEqual(checks.check_broker_credentials(), [])
