"""UI-C1: the simulator equity chart had no hover tooltip or crosshair.

``#sim-chart`` carried only the ``<svg>``; ``EquityChart`` was called without
``tip``, so the crosshair/knob stayed at opacity 0 and no value was shown on
hover.  The container now holds the same ``.tip`` markup as the account chart
and the simulator passes it through.  The simulator also reuses one chart
instance per host: every run used to build a fresh ``EquityChart`` on the same
element, stacking another mousemove handler and ResizeObserver each time.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.urls import reverse

from trading.tests.support import AuthenticatedTestCase as TestCase
from trading.tests.support import enable_dev_tool


def _js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _sim_block(js: str) -> str:
    return js.split("/* ---- 4h. simulator", 1)[1]


class SimulatorChartMarkupTests(TestCase):
    def setUp(self):
        enable_dev_tool(self.client)
        self.body = self.client.get(reverse("ui:simulator")).content.decode("utf-8")

    def _chart(self) -> str:
        self.assertIn('id="sim-chart"', self.body)
        return self.body.split('id="sim-chart"', 1)[1].split("</div>", 1)[0]

    def test_the_chart_has_a_tip_element(self):
        chart = self._chart()
        self.assertIn('class="tip"', chart)
        self.assertIn('<span class="t"></span>', chart)
        self.assertIn("<b></b>", chart)

    def test_the_tip_sits_inside_the_chart_container(self):
        chart = self._chart()
        self.assertLess(chart.index("<svg"), chart.index('class="tip"'))


class SimulatorChartScriptTests(TestCase):
    def setUp(self):
        self.js = _js()
        self.block = _sim_block(self.js)

    def test_the_simulator_passes_the_tip_to_the_chart(self):
        self.assertIn("tip: host.querySelector('.tip')", self.block)

    def test_the_simulator_reuses_one_chart_instance(self):
        self.assertIn("if (chart) {", self.block)
        self.assertIn("chart.setData(vals, dates, base)", self.block)
        self.assertEqual(self.block.count("window.EquityChart("), 1)

    def test_set_data_can_move_the_baseline(self):
        fn = self.js.split("function setData(values, dates, base) {", 1)[1].split(
            "\n  }", 1
        )[0]
        self.assertIn("if (base != null && isFinite(base)) BASE = base;", fn)
        self.assertIn("draw();", fn)
