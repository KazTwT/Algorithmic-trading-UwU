"""v12.js audit fixes: dead selector, theme redraw, stale curve, null guard.

Four small defects found reading ``trading/static/ui/v12.js`` against the
templates:

1. The ``[data-menu]`` outside-click block bound to nothing — no template has
   a ``data-menu`` element (the account switcher is a modal now).
2. ``window.__redrawChart`` was only assigned inside the ``[data-chart]`` loop,
   so the simulator chart (built on the first run) never redrew on a theme
   switch and kept the old ``--pos`` fill.
3. A run whose equity curve has one point skipped the chart update entirely,
   leaving the previous run's line under the new metrics.
4. ``r-dd`` printed ``NaN%`` when ``max_drawdown_pct`` was missing, unlike the
   neighbouring metrics which print an em dash.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings as django_settings
from django.test import SimpleTestCase


def _js() -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.js"
    return path.read_text(encoding="utf-8")


def _sim_block() -> str:
    return _js().split("/* ---- 4h. simulator", 1)[1]


class V12JsAuditTests(SimpleTestCase):
    def test_the_dead_data_menu_selector_is_gone(self):
        self.assertNotIn("[data-menu]", _js())

    def test_the_simulator_chart_registers_the_theme_redraw_hook(self):
        block = _sim_block()

        self.assertIn("window.__redrawChart = chart.redraw;", block)

    def test_a_one_point_curve_hides_the_chart_instead_of_leaving_the_old_line(self):
        block = _sim_block()

        self.assertIn("host.hidden = false;", block)
        self.assertIn("host.hidden = true;", block)
        self.assertIn("staleSvg.innerHTML = ''", block)

    def test_the_drawdown_metric_has_a_null_guard(self):
        self.assertIn(
            "r.max_drawdown_pct == null ? '—' : pct(-Math.abs(r.max_drawdown_pct))",
            _js(),
        )
