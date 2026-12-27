"""E9: the ops runbook is complete, honest, and carries no secret values."""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

RUNBOOK = "docs/ops_runbook.md"

# The eight env vars the live Render service carries (names only, read from the
# Render API on 2026-12-26).
LIVE_ENV_NAMES = (
    "DATABASE_URL",
    "DEBUG",
    "DJANGO_SUPERUSER_PASSWORD",
    "DJANGO_SUPERUSER_USERNAME",
    "MASSIVE_API_KEY",
    "SECRET_KEY",
    "SNAPTRADE_CLIENT_ID",
    "SNAPTRADE_CLIENT_SECRET",
)

_ENV_PATTERN = re.compile(
    r"""(?:environ(?:\.get)?\s*[\(\[]\s*|getenv\s*\(\s*|config\s*\(\s*)["']([A-Z][A-Z0-9_]+)["']"""
)


def _runbook() -> str:
    return (Path(settings.BASE_DIR) / RUNBOOK).read_text(encoding="utf-8")


def _code_env_names() -> set[str]:
    root = Path(settings.BASE_DIR)
    names: set[str] = set()
    for folder in ("trading", "momentum_trader", "portfolio"):
        for path in (root / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            names.update(_ENV_PATTERN.findall(text))
    return names


class OpsRunbookTests(SimpleTestCase):
    def test_runbook_exists_and_covers_every_incident(self):
        text = _runbook()
        for heading in (
            "## 1. Service inventory",
            "## 2. Secrets inventory",
            "## 3. Rebuild from scratch",
            "## 4. Incident runbooks",
            "### 4.1 Render outage",
            "### 4.2 Database outage",
            "### 4.3 Broker key rotation",
            "### 4.4 Wrong order",
            "### 4.5 Stale panel",
        ):
            with self.subTest(heading=heading):
                self.assertIn(heading, text)

    def test_every_env_var_the_code_reads_is_documented(self):
        text = _runbook()
        missing = sorted(name for name in _code_env_names() if name not in text)
        self.assertEqual(missing, [], f"undocumented env vars: {missing}")

    def test_live_env_var_names_are_listed(self):
        text = _runbook()
        for name in LIVE_ENV_NAMES:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", text)

    def test_runbook_carries_no_secret_values(self):
        text = _runbook()
        # A real credential would be a long opaque token, a connection string
        # with a password, or a key-shaped literal.
        patterns = (
            r"postgres(?:ql)?://[^\s`]+:[^\s`@]+@",
            r"\bsk-[A-Za-z0-9]{16,}",
            r"\b[A-Za-z0-9_-]{40,}\b",
            r"(?i)(?:password|secret|token)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{12,}",
        )
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, text))

    def test_runbook_matches_the_render_blueprint_commands(self):
        text = _runbook()
        blueprint = (Path(settings.BASE_DIR) / "render.yaml").read_text(
            encoding="utf-8"
        )
        self.assertIn("bash build.sh", blueprint)
        self.assertIn("bash render_start.sh", blueprint)
        self.assertIn("/healthz/", blueprint)
        self.assertIn("bash build.sh", text)
        self.assertIn("bash render_start.sh", text)
        self.assertIn("/healthz/", text)

    def test_runbook_is_honest_about_the_live_service(self):
        text = _runbook()
        # The live service is on the free plan and has no disk; the blueprint
        # is not the live state.
        self.assertIn("free", text)
        self.assertIn("no disk", text.lower())
        self.assertIn("never resume", text.lower())
        self.assertIn("srv-dcmtkf6k1f9s73f1tt4g", text)

    def test_runbook_documents_the_keepalive_and_ci_workflows(self):
        text = _runbook()
        self.assertIn(".github/workflows/keepalive.yml", text)
        self.assertIn(".github/workflows/quality-gates.yml", text)
        self.assertTrue(
            (Path(settings.BASE_DIR) / ".github/workflows/keepalive.yml").exists()
        )
