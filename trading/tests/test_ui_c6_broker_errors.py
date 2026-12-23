"""UI-C6: the broker connect form must not leak a raw JSON parse error.

``base.html`` called ``res.json()`` straight on the SnapTrade auth response.
A 500 from the proxy is an HTML page, so the user saw
``Unexpected token '<', "<html><bod"... is not valid JSON`` instead of the
real failure.  The handler now reads the body as text, parses it only when it
is JSON, and otherwise reports the HTTP status.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase


def _base_html() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "templates" / "ui" / "base.html"
    return path.read_text(encoding="utf-8")


class BrokerConnectErrorTests(TestCase):
    def setUp(self):
        self.base = _base_html()
        start = self.base.index("const bf = document.getElementById('broker-form');")
        end = self.base.index("/* account menu", start)
        self.handler = self.base[start:end]

    def test_broker_form_reads_the_body_as_text_before_parsing(self):
        self.assertIn("const text = await res.text();", self.handler)
        self.assertIn("try { data = JSON.parse(text); } catch (e) { data = null; }", self.handler)

    def test_broker_form_no_longer_calls_res_json_directly(self):
        self.assertNotIn("res.json()", self.handler)

    def test_non_json_response_names_the_http_status(self):
        self.assertIn(
            "throw new Error('Broker connection endpoint returned HTTP ' + res.status);",
            self.handler,
        )

    def test_json_error_still_shows_the_server_message(self):
        self.assertIn(
            "throw new Error(data.error || 'Could not start the brokerage connection.');",
            self.handler,
        )

    def test_accounts_page_still_posts_the_broker_form_to_snaptrade(self):
        html = self.client.get(reverse("ui:accounts")).content.decode("utf-8")
        self.assertIn('id="broker-form"', html)
        self.assertIn(f'action="{reverse("trading:snaptrade_auth")}"', html)
        self.assertIn('id="broker-err"', html)
