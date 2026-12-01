"""#82: the dev toolchain must be pinned, hooked, and used by the checks."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class DevToolchainTests(SimpleTestCase):
    def _read(self, name):
        return (Path(settings.BASE_DIR) / name).read_text(encoding="utf-8")

    def test_dev_requirements_are_exactly_pinned(self):
        dev = self._read("requirements-dev.txt")
        for tool in ("ruff", "mypy", "pyright", "pre-commit"):
            with self.subTest(tool=tool):
                lines = [l for l in dev.splitlines() if l.startswith(tool)]
                self.assertEqual(len(lines), 1, dev)
                self.assertIn("==", lines[0])
                self.assertNotIn(">=", lines[0])

    def test_precommit_ruff_matches_the_dev_pin_and_runs_mypy(self):
        dev = self._read("requirements-dev.txt")
        ruff_version = next(
            line.split("==")[1]
            for line in dev.splitlines()
            if line.startswith("ruff==")
        )
        precommit = self._read(".pre-commit-config.yaml")
        self.assertIn(f"rev: v{ruff_version}", precommit)
        self.assertIn("mirrors-mypy", precommit)
        self.assertIn("id: mypy", precommit)

    def test_pyright_strictness_matches_the_runtime(self):
        config = self._read("pyrightconfig.json")
        self.assertIn('"pythonVersion": "3.15"', config)
        self.assertIn('"useLibraryCodeForTypes": true', config)

    def test_required_checks_include_lint_and_typecheck(self):
        contributing = self._read("CONTRIBUTING.md")
        self.assertIn("ruff check", contributing)
        self.assertIn("mypy trading portfolio", contributing)
        self.assertIn("requirements-dev.txt", contributing)
