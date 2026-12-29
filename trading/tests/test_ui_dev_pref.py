"""The developer-tools switch must survive a reload.

The Settings switch used to flip ``<html data-dev>`` live but never wrote
``localStorage['instrument-dev']``, which the first-paint script reads on the
next load.  A stored "0" from an earlier "off" therefore overrode the server's
``data-dev="on"`` and the switch looked like it had not stuck.

The switch now writes the same key the first-paint script reads, and the
rendered switch follows the session pref (``pref_dev``) rather than only the
DB field.  The session copy can still lag localStorage (another device, a
pref POST that never landed), so on load the switch is re-synced from the
root attribute — the one the first-paint script actually applies.
"""

from __future__ import annotations

import re

from django.test import Client
from django.urls import reverse

from trading.models import SystemSettings
from trading.tests.support import AuthenticatedTestCase as TestCase

DEV_SWITCH = re.compile(
    r'aria-checked="(true|false)"\s+data-switch="developer_mode"'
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
        self.assertEqual(DEV_SWITCH.search(html).group(1), "true")

    def test_switch_off_renders_unchecked(self):
        self._set_db_dev(True)
        self._set_session_dev("off")
        html = self._settings_html()
        self.assertEqual(DEV_SWITCH.search(html).group(1), "false")

    def test_save_does_not_post_the_developer_pref(self):
        """It is a reading pref: Save changes must not write the DB field."""
        self.assertNotIn('name="developer_mode"', self._settings_html())

    def test_switch_writes_the_local_storage_key_the_first_paint_reads(self):
        response = self.client.get("/static/ui/v12.js")
        js = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("window.__setDev", js)
        self.assertIn("localStorage.setItem('instrument-dev'", js)
        self.assertIn("localStorage.setItem('instrument-dev', devOn ? '1' : '0')", js)
        # Flipping the Settings switch must not apply immediately.
        self.assertNotIn("window.__setDev(on)", js)

    def test_switch_follows_the_applied_root_attribute_on_load(self):
        """localStorage is what applies; the switch must not show a stale session copy."""
        response = self.client.get("/static/ui/v12.js")
        js = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("getAttribute('data-eli5') === 'on' ? 'true' : 'false'", js)
        self.assertIn("getAttribute('data-dev') !== 'off' ? 'true' : 'false'", js)

    def test_first_paint_honours_a_stored_on_as_well_as_off(self):
        html = self._settings_html()
        head = html.split("</head>", 1)[0]
        self.assertIn("localStorage.getItem('instrument-dev')", head)
        self.assertIn("dv === '1'", head)
        self.assertIn("dv === '0'", head)
