"""UI-B4: the Settings chrome must follow ``execution_mode``, not say "paper".

The header chip was hardcoded to ``paper · single operator`` and the sheet
subtitle printed ``· paper ·`` even when the live ``execution_mode`` select was
set to ``broker``.  Both now render the mode the settings actually hold.
"""

from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from trading.models import SystemSettings


class SettingsModeLabelTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="kaz", password="devpass123")
        self.client.force_login(self.user)

    def _set_mode(self, mode: str) -> None:
        SystemSettings.objects.update_or_create(
            pk=1, defaults={"execution_mode": mode}
        )

    def _body(self) -> str:
        return self.client.get(reverse("ui:settings")).content.decode()

    def _chip(self, body: str) -> str:
        match = re.search(r'<span class="chip">([^<]*)</span>', body)
        self.assertIsNotNone(match, "header chip not found")
        return match.group(1)

    def _meta(self, body: str) -> str:
        match = re.search(r'<div class="ovl-meta">(.*?)</div>', body, re.S)
        self.assertIsNotNone(match, "ovl-meta not found")
        return " ".join(match.group(1).split())

    def test_broker_mode_is_labelled_broker_in_chip_and_subtitle(self):
        self._set_mode("broker")
        body = self._body()
        self.assertEqual(self._chip(body), "broker · single operator")
        self.assertIn("· broker ·", self._meta(body))
        self.assertNotIn("paper · single operator", body)
        self.assertNotIn("· paper ·", self._meta(body))

    def test_paper_mode_is_labelled_paper_in_chip_and_subtitle(self):
        self._set_mode("paper")
        body = self._body()
        self.assertEqual(self._chip(body), "paper · single operator")
        self.assertIn("· paper ·", self._meta(body))
        self.assertNotIn("broker · single operator", body)

    def test_label_matches_the_selected_execution_mode_option(self):
        for mode, label in (("broker", "Broker"), ("paper", "Paper")):
            self._set_mode(mode)
            body = self._body()
            self.assertIn(
                f'<option value="{mode}" selected>{label}</option>', body
            )
            self.assertIn(label.lower(), self._chip(body))
