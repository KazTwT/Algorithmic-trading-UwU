"""The desk page's interactive controls must actually do something.

Two defects this pins down:

* The 1M/3M/6M/1Y range tabs were inert: the chart drew whatever the view
  sent and the buttons did nothing.  The view now sends a full trading year
  (252 sessions) and the template slices it by date on click.
* The Position card's Sell button had no handler at all.  It now posts to the
  same ``liquidate_all_positions`` endpoint the account page's Sell button
  uses, with a confirm that says the whole book is liquidated.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from portfolio.models import EquitySnapshot, Portfolio, Position
from trading.models import Stock, SystemSettings
from trading.ui_views import _EQUITY_SERIES_LIMIT, _equity_series

SERIES_RE = re.compile(
    r'<script id="eq-values" type="application/json">(.*?)</script>', re.S
)


class DeskTestCase(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="kaz", password="devpass123", is_staff=True
        )
        self.client.force_login(user)
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = False
        settings_obj.target_portfolio = None
        settings_obj.save(update_fields=["auto_trading_enabled", "target_portfolio"])
        self.portfolio = Portfolio.objects.create(
            name="Range Book",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
            is_active=True,
        )
        settings_obj.target_portfolio = self.portfolio
        settings_obj.save(update_fields=["target_portfolio"])

    def _seed(self, n):
        now = timezone.now()
        for i in range(n):
            EquitySnapshot.objects.create(
                portfolio=self.portfolio,
                timestamp=now - timedelta(days=n - 1 - i),
                total_equity=Decimal("100000.00") + i,
                cash_balance=Decimal("100000.00"),
                positions_value=Decimal("0.00"),
            )

    def _position(self, ticker="QQQ"):
        stock = Stock.objects.create(ticker=ticker, name="Invesco QQQ Trust")
        return Position.objects.create(
            portfolio=self.portfolio,
            stock=stock,
            quantity=Decimal("10"),
            average_cost=Decimal("100.00"),
            current_price=Decimal("110.00"),
            current_value=Decimal("1100.00"),
            unrealized_pnl=Decimal("100.00"),
            unrealized_pnl_percent=Decimal("10.00"),
        )

    def _desk(self):
        response = self.client.get(reverse("ui:desk"))
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")

    def _series(self, html):
        match = SERIES_RE.search(html)
        self.assertIsNotNone(match, "eq-values json_script missing from the desk page")
        return json.loads(match.group(1))


class DeskRangeTabsTests(DeskTestCase):
    # ---- the buttons -------------------------------------------------

    def test_desk_ships_the_five_range_tabs(self):
        html = self._desk()
        for key in ("1M", "3M", "6M", "1Y", "all"):
            self.assertIn(f'data-range="{key}"', html)

    def test_range_tabs_call_set_data(self):
        html = self._desk()
        self.assertIn("ec.setData(", html)

    # ---- the series --------------------------------------------------

    def test_series_is_capped_at_one_trading_year(self):
        self._seed(300)
        values = self._series(self._desk())
        self.assertEqual(len(values), _EQUITY_SERIES_LIMIT)
        self.assertEqual(_EQUITY_SERIES_LIMIT, 252)
        # oldest first, newest last: the cap keeps the most recent sessions
        self.assertEqual(values[-1], 100299.0)
        self.assertEqual(values[0], 100048.0)

    def test_series_keeps_everything_when_shorter_than_the_cap(self):
        self._seed(10)
        values = self._series(self._desk())
        self.assertEqual(len(values), 10)
        self.assertEqual(values[0], 100000.0)
        self.assertEqual(values[-1], 100009.0)

    def test_equity_series_default_limit_is_one_year(self):
        self._seed(300)
        values, dates = _equity_series(self.portfolio)
        self.assertEqual(len(values), 252)
        self.assertEqual(len(dates), 252)
        self.assertLess(dates[0], dates[-1])


class DeskSellButtonTests(DeskTestCase):
    def test_sell_button_posts_to_liquidate_when_a_position_exists(self):
        self._position("QQQ")
        html = self._desk()
        url = reverse("trading:liquidate_all_positions", args=[self.portfolio.pk])
        self.assertIn(f'data-post="{url}"', html)
        self.assertIn("Liquidate the whole book \u2014 all 1 position?", html)
        self.assertIn(">Liquidate book</button>", html)
        self.assertNotIn(">Sell all</button>", html)

    def test_sell_button_is_disabled_without_a_position(self):
        html = self._desk()
        self.assertIn("Nothing to sell", html)
        self.assertNotIn("liquidate-all", html)


class DeskRegimeNodesTests(DeskTestCase):
    """The 5-state ladder is a display, not a control (spec 4.3).

    It used to be five ``<button>`` elements with no handler: focusable,
    announced as buttons, dead on click.  They are spans now, and the lit
    node carries ``aria-current``.
    """

    def test_regime_nodes_are_not_buttons(self):
        html = self._desk()
        self.assertNotIn('<button class="node', html)
        # V8 has no five-rung ladder: the state is the 11-window vote.
        self.assertEqual(html.count('class="node'), 0)

    def test_only_the_lit_node_is_aria_current(self):
        html = self._desk()
        lit = html.count('class="node on"')
        self.assertLessEqual(lit, 1)
        self.assertEqual(
            html.count('class="node on" aria-current="true"'), lit
        )


class DeskSinceLabelTests(DeskTestCase):
    """The hero delta is measured from ``initial_cash``, so its date is the
    first point of the equity curve — not the day the portfolio row was made.
    A backfilled curve starts months before the row exists.
    """

    def test_since_label_uses_the_first_equity_point(self):
        self._seed(3)
        first = _equity_series(self.portfolio)[1][0]
        html = self._desk()
        self.assertIn(f"since {first.day} {first.strftime('%b')}", html)

    def test_since_label_falls_back_to_creation_without_a_curve(self):
        created = self.portfolio.created_at
        html = self._desk()
        self.assertIn(f"since {created.day} {created.strftime('%b')}", html)


class DeskEmptyChartTests(DeskTestCase):
    """With 0 or 1 equity points there is no line to draw.

    The hero used to render an empty 870x210 ``#chart`` and five live-looking
    range tabs that did nothing (the script bailed at ``values.length < 2``
    before binding them).  The template now renders ``.chart-empty`` with a
    message and disables the tabs; the chart and its handlers only exist when
    there are at least two points.
    """

    def test_no_snapshots_renders_the_empty_state(self):
        html = self._desk()
        self.assertIn('class="chart-empty"', html)
        self.assertIn("No equity snapshots yet", html)
        self.assertNotIn('id="chart"', html)
        self.assertNotIn('id="svg"', html)

    def test_one_snapshot_renders_the_empty_state(self):
        self._seed(1)
        html = self._desk()
        self.assertIn('class="chart-empty"', html)
        self.assertIn("One snapshot so far", html)
        self.assertNotIn('id="chart"', html)

    def test_tabs_are_disabled_without_a_chart(self):
        for n in (0, 1):
            if n:
                self._seed(1)
            html = self._desk()
            self.assertEqual(html.count("data-range="), 5)
            disabled = re.findall(r'data-range="[^"]+"[^>]*\bdisabled\b', html)
            self.assertEqual(len(disabled), 5, disabled)

    def test_two_points_render_the_chart_and_enable_the_tabs(self):
        self._seed(2)
        html = self._desk()
        self.assertIn('id="chart"', html)
        self.assertIn('id="svg"', html)
        self.assertNotIn('class="chart-empty"', html)
        self.assertEqual(re.findall(r'data-range="[^"]+"[^>]*\bdisabled\b', html), [])

    def test_disabled_tabs_are_styled(self):
        css = (
            Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"
        ).read_text(encoding="utf-8")
        self.assertIn(".seg button:disabled{", css)

    def test_script_bails_before_touching_the_chart_or_the_tabs(self):
        html = self._desk()
        bail = html.index("if (values.length < 2) return;")
        self.assertLess(bail, html.index("document.getElementById('chart')"))
        self.assertLess(bail, html.index("tabs.forEach("))


class DeskTooltipClampTests(DeskTestCase):
    """The equity tooltip is centred on the crosshair (``translateX(-50%)``)
    inside an ``overflow:hidden`` hero, so an unclamped ``left = x`` clipped it
    at both edges (measured: tip left 47.8 vs panel left 96 at 1440px, -32.1 at
    390px).  The mousemove handler now clamps the centre to half the tip's own
    width, measured after the text is set because the width follows the value.
    """

    def _js(self):
        response = self.client.get("/static/ui/v12.js")
        self.assertEqual(response.status_code, 200)
        return b"".join(response.streaming_content).decode("utf-8")

    def test_tooltip_left_is_clamped_to_the_chart(self):
        js = self._js()
        self.assertNotIn("tip.style.left = x + 'px';", js)
        self.assertIn("var half = (tip.offsetWidth || 98) / 2;", js)
        self.assertIn(
            "tip.style.left = Math.max(half, Math.min(cw - half, x)) + 'px';", js
        )

    def test_clamp_is_measured_after_the_text_is_set(self):
        js = self._js()
        text_at = js.index("tip.querySelector('b').textContent")
        clamp_at = js.index("var half = (tip.offsetWidth || 98) / 2;")
        self.assertLess(text_at, clamp_at, "offsetWidth must be read after the value")
