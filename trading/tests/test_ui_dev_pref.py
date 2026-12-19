"""The developer-tools switch must survive a reload.

The Settings switch used to flip ``<html data-dev>`` live but never wrote
``localStorage['instrument-dev']``, which the first-paint script reads on the
next load.  A stored "0" from an earlier "off" therefore overrode the server's
``data-dev="on"`` and the switch looked like it had not stuck.

The switch now writes the same key the first-paint script reads, and the
rendered switch follows the session pref (``pref_dev``) rather than only the
DB field, so the two stores cannot disagree on screen.
"""

from __future__ import annotations

import re

from django.test import Client
from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase

DEV_INPUT = re.compile(
    r'<input type="hidden" name="developer_mode"\s+value="([^"]*)"'
)


class DeveloperPrefTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)

    def _settings_html(self):
        response = self.client.get(reverse("ui:settings"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _set_session_dev(self, value):
        response = self.client.post(
            reverse("ui:prefs"),
            data='{"dev": "%s"}' % value,
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)

    def _set_db_dev(self, value):
        s = SystemSettings.get_settings()
        s.developer_mode = value
        s.save(update_fields=["developer_mode"])

    def test_switch_reads_the_session_pref_not_only_the_db_field(self):
        self._set_db_dev(False)
        self._set_session_dev("on")
        html = self._settings_html()
        self.assertIn('aria-checked="true"', html)
        self.assertEqual(DEV_INPUT.search(html).group(1), "on")

    def test_switch_off_renders_unchecked(self):
        self._set_db_dev(True)
        self._set_session_dev("off")
        html = self._settings_html()
        self.assertIn('aria-checked="false"', html)
        self.assertEqual(DEV_INPUT.search(html).group(1), "")

    def test_switch_writes_the_local_storage_key_the_first_paint_reads(self):
        response = self.client.get("/static/ui/v12.js")
        js = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("window.__setDev", js)
        self.assertIn("localStorage.setItem('instrument-dev'", js)
        self.assertIn("window.__setDev(on)", js)

    def test_first_paint_honours_a_stored_on_as_well_as_off(self):
        html = self._settings_html()
        head = html.split("</head>", 1)[0]
        self.assertIn("localStorage.getItem('instrument-dev')", head)
        self.assertIn("dv === '1'", head)
        self.assertIn("dv === '0'", head)
