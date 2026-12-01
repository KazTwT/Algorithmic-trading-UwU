"""#80/#81: deploy must install the lock and the Python target must match it."""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class PackagingManifestTests(SimpleTestCase):
    def _read(self, name):
        return (Path(settings.BASE_DIR) / name).read_text(encoding="utf-8")

    def test_build_installs_the_resolved_lock(self):
        build = self._read("build.sh")
        self.assertIn("pip install -r requirements.lock", build)
        self.assertIn("requirements.txt", build)  # documented fallback only

    def test_python_target_matches_the_lock(self):
        version = self._read(".python-version").strip()
        self.assertEqual(version, "3.15.0")
        self.assertIn(
            "Python 3.15.0", self._read("requirements.lock")
        )
        self.assertIn('python_version = "3.15"', self._read("pyproject.toml"))

    def test_runbooks_install_the_lock(self):
        readme = self._read("README.md")
        contributing = self._read("CONTRIBUTING.md")
        self.assertIn("requirements.lock", readme)
        self.assertIn("requirements.lock", contributing)
        self.assertNotIn("py -3.12", readme + contributing)
