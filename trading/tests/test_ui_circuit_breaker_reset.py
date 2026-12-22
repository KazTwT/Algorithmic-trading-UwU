"""UI-B5: the Settings page must offer a working circuit-breaker reset.

``settings.html`` told the operator to "reset it from the desk" but no desk or
settings control called ``POST /api/circuit-breaker/reset/`` — only the backend
endpoint existed.  The Settings row now renders a "Reset circuit breaker"
button (``type="button"`` so it never submits the settings form, CSRF via the
shared ``data-post`` helper, confirm first) while the breaker is tripped, and
the copy points at that button instead of a desk control that does not exist.
"""

from __future__ import annotations

import re

from django.test import Client
from django.urls import reverse

from trading.models import AutomationLog, SystemSettings
from trading.tests.support import AuthenticatedTestCase


class CircuitBreakerResetUITests(AuthenticatedTestCase):
    def _set_tripped(self, tripped: bool) -> None:
        SystemSettings.objects.update_or_create(
            pk=1,
            defaults={
                "circuit_breaker_triggered": tripped,
                "circuit_breaker_triggered_at": None,
            },
        )

    def _body(self) -> str:
        return self.client.get(reverse("ui:settings")).content.decode()

    def _reset_button(self, body: str):
        return re.search(
            r'<button[^>]*data-post="[^"]*circuit-breaker/reset/"[^>]*>.*?</button>',
            body,
            re.S,
        )

    def test_tripped_settings_render_a_reset_button_wired_to_the_endpoint(self):
        self._set_tripped(True)
        body = self._body()
        url = reverse("trading:api_reset_circuit_breaker")
        self.assertIn(f'data-post="{url}"', body)
        button = self._reset_button(body)
        self.assertIsNotNone(button, "reset button not rendered while tripped")
        tag = button.group(0)
        self.assertIn('type="button"', tag)
        self.assertIn("data-confirm=", tag)
        self.assertIn("Reset circuit breaker", tag)
        self.assertIn("Tripped", body)
        self.assertNotIn("Read-only. Reset it from the desk", body)

    def test_clear_settings_do_not_render_the_reset_button(self):
        self._set_tripped(False)
        body = self._body()
        self.assertIsNone(self._reset_button(body))
        self.assertNotIn("circuit-breaker/reset/", body)
        self.assertIn("Clear. Trips automatically", body)

    def test_reset_button_post_clears_the_flag_and_the_page_follows(self):
        self._set_tripped(True)
        url = reverse("trading:api_reset_circuit_breaker")
        response = self.client.post(url, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["success"])
        self.assertFalse(payload["circuit_breaker_triggered"])
        self.assertFalse(SystemSettings.get_settings().circuit_breaker_triggered)
        self.assertTrue(
            AutomationLog.objects.filter(action="CIRCUIT_BREAKER").exists()
        )
        body = self._body()
        self.assertIsNone(self._reset_button(body))
        self.assertIn("Clear. Trips automatically", body)

    def test_reset_endpoint_rejects_get(self):
        response = self.client.get(reverse("trading:api_reset_circuit_breaker"))
        self.assertEqual(response.status_code, 405)

    def test_reset_endpoint_requires_login(self):
        self._set_tripped(True)
        anon = Client()
        response = anon.post(reverse("trading:api_reset_circuit_breaker"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(SystemSettings.get_settings().circuit_breaker_triggered)
