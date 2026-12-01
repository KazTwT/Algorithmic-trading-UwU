"""HTTPS hardening defaults and developer tooling are present."""

import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class HttpsHardeningTests(SimpleTestCase):
    def _settings_value(self, name, env_updates):
        env = os.environ.copy()
        env.update(env_updates)
        code = (
            "import momentum_trader.settings as s;"
            f"print(getattr(s, {name!r}))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(settings.BASE_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_production_https_flags_are_enabled(self):
        env = {"DEBUG": "0", "SECURE_HTTPS": "1"}
        for name in (
            "SECURE_SSL_REDIRECT",
            "SESSION_COOKIE_SECURE",
            "CSRF_COOKIE_SECURE",
            "SECURE_HSTS_INCLUDE_SUBDOMAINS",
        ):
            with self.subTest(name=name):
                self.assertEqual(self._settings_value(name, env), "True")
        self.assertGreater(
            int(self._settings_value("SECURE_HSTS_SECONDS", env)), 0
        )
        self.assertEqual(
            self._settings_value("SECURE_PROXY_SSL_HEADER", env),
            "('HTTP_X_FORWARDED_PROTO', 'https')",
        )

    def test_explicit_http_opt_out_is_honoured(self):
        env = {"DEBUG": "0", "SECURE_HTTPS": "0"}
        self.assertEqual(
            self._settings_value("SECURE_SSL_REDIRECT", env), "False"
        )
        self.assertEqual(
            self._settings_value("SESSION_COOKIE_SECURE", env), "False"
        )

    def test_build_runs_the_deployment_check(self):
        build = (Path(settings.BASE_DIR) / "build.sh").read_text(encoding="utf-8")
        self.assertIn("check --deploy --fail-level WARNING", build)


class DeveloperToolingTests(SimpleTestCase):
    def test_lint_typecheck_and_precommit_manifests_exist(self):
        root = Path(settings.BASE_DIR)
        self.assertTrue((root / "pyproject.toml").exists())
        self.assertTrue((root / "requirements-dev.txt").exists())
        self.assertTrue((root / ".pre-commit-config.yaml").exists())
        self.assertTrue((root / ".editorconfig").exists())

        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("[tool.ruff]", pyproject)
        self.assertIn("[tool.mypy]", pyproject)

        pyright = (root / "pyrightconfig.json").read_text(encoding="utf-8")
        self.assertIn('"include"', pyright)
        self.assertIn('"typeCheckingMode"', pyright)

    def test_windows_launchers_fail_clearly_without_a_venv(self):
        root = Path(settings.BASE_DIR)
        for name in ("Start-Web-And-Trader.bat", "Start-Autonomous-Trader.bat"):
            with self.subTest(launcher=name):
                text = (root / name).read_text(encoding="utf-8")
                self.assertIn('if not exist ".venv\\Scripts\\python.exe"', text)
