"""#82: the dev toolchain must be pinned, hooked, and used by the checks."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class DevToolchainTests(SimpleTestCase):
    def _read(self, name):
        return (Path(settings.BASE_DIR) / name).read_text(encoding="utf-8")

    def test_dev_requirements_are_exactly_pinned(self):
        dev = self._read("requirements-dev.txt")
        for tool in ("ruff", "mypy", "pre-commit"):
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
        # Hooks must not rewrite the reviewer's tree on the first run.
        self.assertNotIn("--fix", precommit)
        self.assertNotIn("ruff-format", precommit)

    def test_unusable_pyright_toolchain_is_not_advertised(self):
        # Pyright produced thousands of pre-existing errors on a clean HEAD and
        # was pinned but never gated; mypy is the documented type gate.
        dev = self._read("requirements-dev.txt")
        self.assertNotIn("pyright", dev)
        self.assertFalse((Path(settings.BASE_DIR) / "pyrightconfig.json").exists())

    def test_required_checks_include_lint_and_typecheck(self):
        contributing = self._read("CONTRIBUTING.md")
        self.assertIn("ruff check", contributing)
        self.assertIn("mypy trading/services/process_lock.py", contributing)
        self.assertIn("requirements-dev.txt", contributing)

    def test_lint_gate_targets_correctness_on_a_clean_head(self):
        pyproject = self._read("pyproject.toml")
        self.assertIn('select = ["E9", "F63", "F7", "F82"]', pyproject)
        self.assertIn('target-version = "py313"', pyproject)

    def test_replay_harness_imports_union(self):
        from trading.services import offline_replay_harness

        self.assertIn("Union", vars(offline_replay_harness))

    def test_mypy_safe_fcntl_pattern_in_lock_cleanup(self):
        source = self._read("trading/services/process_lock.py")
        cleanup = source.split("def cleanup_stale_lock_files", 1)[1].split(
            "def portfolio_locked", 1
        )[0]
        self.assertIn('"LOCK_EX"', cleanup)
        self.assertIn('"LOCK_NB"', cleanup)
        self.assertIn("fcntl.flock(fd, lock_flags)", cleanup)
        self.assertIn("# type: ignore[attr-defined]", cleanup)

    def test_gitignore_covers_tool_caches(self):
        ignore = self._read(".gitignore")
        for entry in (
            ".ruff_cache/",
            ".mypy_cache/",
            ".pytest_cache/",
            ".coverage",
            "htmlcov/",
        ):
            with self.subTest(entry=entry):
                self.assertIn(entry, ignore)
