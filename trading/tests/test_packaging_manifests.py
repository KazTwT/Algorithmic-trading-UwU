"""Dependency manifests must be complete and reproducible."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class DependencyManifestTests(SimpleTestCase):
    def test_requirements_are_pinned_complete_and_lockable(self):
        root = Path(settings.BASE_DIR)
        requirements = (root / "requirements.txt").read_text(encoding="utf-8")
        lines = [
            line.strip()
            for line in requirements.splitlines()
            if line.strip() and not line.startswith("#")
        ]

        self.assertFalse([line for line in lines if ">=" in line])

        names = {
            line.split("==", 1)[0].lower().replace("_", "-")
            for line in lines
            if "==" in line
        }
        # urllib3 is imported directly by the market-data client and must be
        # declared, not merely inherited from a provider SDK.
        self.assertIn("urllib3", names)

        lock = root / "requirements.lock"
        self.assertTrue(lock.exists())
        locked = {
            line.split("==", 1)[0].lower().replace("_", "-")
            for line in lock.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#") and "==" in line
        }
        self.assertTrue(names.issubset(locked), names - locked)
