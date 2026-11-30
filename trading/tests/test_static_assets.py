from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import Client, SimpleTestCase


class StaticAssetServingTests(SimpleTestCase):
    """The app must ship its stylesheet even when DEBUG is off and the
    deployment has not populated STATIC_ROOT yet."""

    def test_app_css_is_discoverable_by_staticfiles_finders(self):
        self.assertIsNotNone(finders.find("trading/css/app.css"))

    def test_whitenoise_serves_app_css_without_collectstatic(self):
        response = Client().get("/static/trading/css/app.css")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/css", response.get("Content-Type", ""))

    def test_build_script_collects_static_assets(self):
        build_script = (Path(settings.BASE_DIR) / "build.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("collectstatic", build_script)
