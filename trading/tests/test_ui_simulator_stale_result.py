"""UI-B3: a failed simulator run must not leave the previous result on screen.

After a good run, a second run that fails showed the error in ``#sim-status``
but kept the old metrics, chart and trade table visible under it — the numbers
no longer matched the form.  The catch now clears the result panel and shows
the empty state with a failure message.
"""

import re
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from trading.tests.support import enable_dev_tool


def _v12_js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _sim_block() -> str:
    """The simulator IIFE from v12.js."""
    js = _v12_js()
    return js.split("/* ---- 4h. simulator", 1)[1]


class SimulatorStaleResultTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        enable_dev_tool(self.client)

    def test_the_simulator_page_has_the_result_and_empty_panels(self):
        html = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

        self.assertIn('id="sim-result"', html)
        self.assertIn('id="sim-empty"', html)
        self.assertIn('id="sim-status"', html)
        self.assertIn('id="sim-chip"', html)
        self.assertIn('id="sim-sub"', html)

    def test_the_catch_clears_the_result_panel(self):
        block = _sim_block()
        catch = block.split(".catch(function (err) {", 1)[1].split("})", 1)[0]

        self.assertIn("clearResult(", catch)
        self.assertIn("status.textContent = err.message", catch)

    def test_clear_result_hides_the_result_and_shows_the_empty_state(self):
        block = _sim_block()
        fn = block.split("function clearResult(message) {", 1)[1].split("\n    }", 1)[0]

        self.assertIn("box.hidden = true", fn)
        self.assertIn("empty.hidden = false", fn)
        self.assertIn("p.textContent = message || emptyText", fn)
        self.assertIn("sub.textContent = 'Run a window to see its metrics'", fn)
        self.assertIn("chip.textContent = '\\u2014'", fn)

    def test_a_good_run_restores_the_original_empty_copy(self):
        block = _sim_block()
        render = block.split("function render(r) {", 1)[1].split("\n    }", 1)[0]

        self.assertIn("empty.hidden = true", render)
        self.assertIn("p.textContent = emptyText", render)
        self.assertIn("box.hidden = false", render)

    def test_the_failure_message_is_not_the_initial_empty_copy(self):
        block = _sim_block()

        self.assertIn("The last run failed", block)
        self.assertNotIn("The last run failed", _v12_js().split("/* ---- 4h. simulator", 1)[0])

    def test_clear_result_is_defined_before_it_is_used(self):
        block = _sim_block()

        self.assertLess(
            block.index("function clearResult("),
            block.index("clearResult('The last run failed"),
        )
        self.assertTrue(re.search(r"var emptyText = empty", block))
