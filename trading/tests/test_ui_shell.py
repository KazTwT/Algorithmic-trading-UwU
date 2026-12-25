"""The account menu's Log out item must actually log you out.

Django 5+ ``LogoutView`` only accepts POST, so the old ``<a href="{% url
'logout' %}">`` returned 405 Method Not Allowed — a dead menu item.  It is now
a POST form, and the redirect lands on the styled login page instead of the
bare admin ``logged_out.html``.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase


class AccountMenuLogoutTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.client.force_login(self.operator)

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def test_logout_is_a_post_form_not_a_get_link(self):
        html = self._desk()
        self.assertNotIn('href="%s"' % reverse("logout"), html)
        form = re.search(
            r'<form[^>]*method="post"[^>]*action="%s"' % re.escape(reverse("logout")),
            html,
        )
        self.assertIsNotNone(form, "no POST form targeting the logout URL")
        self.assertIn("csrfmiddlewaretoken", html)

    def test_get_logout_is_still_rejected(self):
        response = self.client.get(reverse("logout"))
        self.assertEqual(response.status_code, 405)

    def test_post_logout_ends_the_session(self):
        response = self.client.post(reverse("logout"))
        self.assertIn(response.status_code, (302, 200))
        self.assertNotIn("_auth_user_id", self.client.session)
        # and the desk is no longer reachable
        self.assertEqual(self.client.get(reverse("ui:desk")).status_code, 302)

    def test_logout_redirects_to_the_login_page(self):
        self.assertEqual(settings.LOGOUT_REDIRECT_URL, "/accounts/login/")
        response = self.client.post(reverse("logout"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/accounts/login/")


class TopbarStatusPillTests(TestCase):
    """The topbar pill must read the daemon's watchdog heartbeat, not the
    never-written StrategyHeartbeat table.

    The production autotrader pulses the watchdog heartbeat file and never
    writes StrategyHeartbeat rows, so the old DB-only read showed "Model
    offline" on every page while the daemon was healthy.
    """

    def setUp(self):
        from trading.services.watchdog import reset_watchdog_state

        reset_watchdog_state()
        self.addCleanup(reset_watchdog_state)
        self.client = Client()
        self.client.force_login(self.operator)

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _write_daemon_heartbeat(self, stage, status="HEALTHY", age=0.0):
        """Write the heartbeat file the way the separate daemon process does.

        The web process never pulses in-process, so the pill reads the file.
        Pulsing here would also arm ``pulse_if_active`` for the desk view's own
        V8 panel load and overwrite the stage under test.
        """
        import time

        from trading.services.watchdog import write_heartbeat_file

        write_heartbeat_file(
            {
                "source": "run_autotrader",
                "mode": "rapid_fire",
                "status": status,
                "stage": stage,
                "last_pulse_timestamp": time.time() - age,
                "details": {},
            }
        )

    def test_healthy_sleeping_daemon_is_not_offline(self):
        self._write_daemon_heartbeat("market_closed_sleep")
        html = self._desk()
        self.assertNotIn("Model offline", html)
        self.assertIn("Sleeping", html)
        self.assertIn('class="status status-ok"', html)

    def test_healthy_running_daemon_shows_running(self):
        self._write_daemon_heartbeat("executing")
        html = self._desk()
        self.assertIn("Model running", html)
        self.assertIn('class="status status-ok"', html)

    def test_stale_heartbeat_shows_warn(self):
        import time

        from trading.services.watchdog import write_heartbeat_file

        write_heartbeat_file(
            {
                "source": "run_autotrader",
                "mode": "rapid_fire",
                "status": "HEALTHY",
                "last_pulse_timestamp": time.time() - 100.0,
                "details": {},
            }
        )
        html = self._desk()
        self.assertIn("Model stale", html)
        self.assertIn('class="status status-warn"', html)

    def test_no_heartbeat_shows_offline_warn(self):
        html = self._desk()
        self.assertIn("Model offline", html)
        self.assertIn('class="status status-warn"', html)

    def test_kill_switch_shows_halted_bad(self):
        from trading.models import SystemSettings

        settings_obj = SystemSettings.get_settings()
        settings_obj.kill_switch_active = True
        settings_obj.save()
        html = self._desk()
        self.assertIn("Halted", html)
        self.assertIn('class="status status-bad"', html)
