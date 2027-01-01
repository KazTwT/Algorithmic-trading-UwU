"""E15: test depth — seeded randomized settings, order lifecycle, fuzz, permissions, load.

Every randomized test draws from a fixed seed list (``SEEDS``) so a failure
reproduces exactly: the seed is part of the assertion message.  Nothing here
touches the network.

The four surfaces the queue item names:

* property-based / randomized settings saves — a random subset of the form
  fields with adversarial values must never 500, never brick the settings row
  and never leave a value outside its column envelope;
* randomized order lifecycle — a scripted broker report sequence (zero or more
  partials, then one terminal status) must settle the ledger exactly once and
  never double-count a fill;
* fuzz inputs — every numeric field against a table of hostile strings;
* permission tests — every ``ui:`` and ``trading:`` route anonymous, the
  staff-only gates, and cross-owner isolation;
* load — a bounded concurrent request loop over the read-only pages.
"""

import random
import threading
import time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import OperationalError, connection
from django.test import Client, TestCase, TransactionTestCase
from django.urls import URLPattern, reverse

import trading.ui_urls as ui_urls
import trading.urls as trading_urls
from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.order_router import get_order_router
from trading.tests.support import AuthenticatedTestCase

#: Fixed seeds.  A failure message always names the seed that produced it.
SEEDS = tuple(range(24))

#: Strings an operator (or a bot) can put in a numeric form field.
HOSTILE_NUMBERS = (
    "",
    " ",
    "abc",
    "nan",
    "NaN",
    "sNaN",
    "inf",
    "-inf",
    "Infinity",
    "-Infinity",
    "1e999",
    "1e-999",
    "1e309",
    "9" * 40,
    "-1",
    "-0",
    "0",
    "1.5.5",
    "1,000",
    "1_000",
    "0x10",
    "\u0661\u0662\u0663",
    "1e",
    "+",
    "--5",
    "null",
    "None",
    "true",
    "<script>alert(1)</script>",
    "\x00",
    " 12 ",
    "12.3456789",
    "1e30",
    "1e-30",
    "0.0000001",
    "99999999999999999999999999999999999999999999999999",
)

#: Decimal settings the settings form writes, with the column envelope.
DECIMAL_SETTINGS = (
    "max_capital_per_stock",
    "stop_loss_pct",
    "profit_target_pct",
    "trailing_stop_pct",
    "circuit_breaker_drawdown_pct",
    "max_portfolio_margin_ratio",
    "max_position_pct_portfolio",
    "max_short_exposure_pct",
)

#: Every numeric field the settings form parses.
NUMERIC_FIELDS = DECIMAL_SETTINGS + (
    "max_signals",
    "execution_interval_minutes",
    "rapid_fire_interval_seconds",
    "slippage_alert_cap_bps",
    "digest_hour_et",
    "digest_weekday",
    "digest_quiet_start_hour",
    "digest_quiet_end_hour",
)


def _column_ceiling(field_name: str) -> Decimal:
    field = SystemSettings._meta.get_field(field_name)
    places = Decimal(1).scaleb(-field.decimal_places)
    return Decimal(10) ** (field.max_digits - field.decimal_places) - places


def _assert_settings_invariants(test: TestCase, settings_obj: SystemSettings, label: str):
    """The row must stay readable and every field inside its own envelope."""
    test.assertIn(settings_obj.strategy, ("v8", "v9"), label)
    test.assertIn(settings_obj.execution_mode, ("paper", "broker"), label)
    test.assertIn(settings_obj.rapid_fire_mode, ("hybrid", "polling", "websocket"), label)
    test.assertIn(settings_obj.digest_frequency, ("daily", "weekly"), label)
    test.assertTrue(5 <= settings_obj.max_signals <= 50, f"{label}: max_signals")
    test.assertTrue(
        1 <= settings_obj.execution_interval_minutes <= 1440,
        f"{label}: execution_interval_minutes",
    )
    test.assertTrue(
        1 <= settings_obj.rapid_fire_interval_seconds <= 3600,
        f"{label}: rapid_fire_interval_seconds",
    )
    test.assertTrue(1 <= settings_obj.slippage_alert_cap_bps <= 1000, f"{label}: bps")
    test.assertTrue(0 <= settings_obj.digest_hour_et <= 23, f"{label}: digest_hour_et")
    test.assertTrue(0 <= settings_obj.digest_weekday <= 6, f"{label}: digest_weekday")
    test.assertTrue(
        0 <= settings_obj.digest_quiet_start_hour <= 23, f"{label}: quiet_start"
    )
    test.assertTrue(0 <= settings_obj.digest_quiet_end_hour <= 23, f"{label}: quiet_end")
    for field_name in DECIMAL_SETTINGS:
        value = getattr(settings_obj, field_name)
        test.assertTrue(value.is_finite(), f"{label}: {field_name} not finite")
        test.assertGreaterEqual(value, Decimal("0"), f"{label}: {field_name} negative")
        test.assertLessEqual(
            value, _column_ceiling(field_name), f"{label}: {field_name} overflows"
        )


class SettingsPropertyTests(AuthenticatedTestCase):
    """Randomized settings saves keep every invariant, for every seed."""

    def setUp(self):
        super().setUp()
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.strategy = "v8"
        settings_obj.save()

    def _random_payload(self, rng: random.Random) -> dict:
        payload = {"format": "json"}
        fields = rng.sample(NUMERIC_FIELDS, rng.randint(1, len(NUMERIC_FIELDS)))
        for field_name in fields:
            if rng.random() < 0.7:
                payload[field_name] = rng.choice(HOSTILE_NUMBERS)
            else:
                payload[field_name] = str(rng.choice([0, 1, 5, 15, 60, 1440, 3600, 99999]))
        if rng.random() < 0.5:
            payload["strategy"] = rng.choice(["v8", "v9", "v10", "", "junk", "V8"])
        if rng.random() < 0.5:
            payload["rapid_fire_mode"] = rng.choice(
                ["hybrid", "polling", "websocket", "junk", ""]
            )
        if rng.random() < 0.5:
            payload["digest_frequency"] = rng.choice(["daily", "weekly", "hourly", ""])
        if rng.random() < 0.5:
            payload["digest_recipient"] = rng.choice(
                ["", "not-an-email", "ops@example.com", "a@b", "x" * 300]
            )
        if rng.random() < 0.5:
            payload["target_portfolio_id"] = rng.choice(
                ["", "abc", "-1", "999999999999999999999", "1; DROP TABLE", "1.0", " 2 "]
            )
        if rng.random() < 0.5:
            payload["v9_portfolio_id"] = rng.choice(["", "abc", "-1", "999999999999"])
        if rng.random() < 0.5:
            payload["full_form"] = rng.choice(["1", "0", ""])
        for switch in (
            "auto_trading_enabled",
            "market_hours_only",
            "low_bandwidth_mode",
            "developer_mode",
            "short_selling_enabled",
            "auto_kill_switch_on_anomaly",
            "v9_enabled",
            "digest_enabled",
        ):
            if rng.random() < 0.4:
                payload[switch] = rng.choice(["on", "off", "true", "false", "1", "0", ""])
        return payload

    def test_random_settings_posts_never_break_the_row(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            payload = self._random_payload(rng)
            response = self.client.post(reverse("trading:save_settings"), payload)
            label = f"seed={seed} payload={payload!r}"
            self.assertIn(response.status_code, (200, 302, 400), label)
            # The row must still be readable: an overflowing column would raise
            # InvalidOperation here and brick every page that reads settings.
            settings_obj = SystemSettings.objects.get(pk=SystemSettings.get_settings().pk)
            _assert_settings_invariants(self, settings_obj, label)
            # And the pages that read it must still render.
            self.assertEqual(self.client.get(reverse("ui:desk")).status_code, 200, label)

    def test_the_same_seed_produces_the_same_state(self):
        """Determinism: replaying a seed lands on the same stored values."""
        for seed in SEEDS[:8]:
            outcomes = []
            for _ in range(2):
                SystemSettings.objects.all().delete()
                settings_obj = SystemSettings.get_settings()
                settings_obj.execution_mode = "paper"
                settings_obj.save()
                payload = self._random_payload(random.Random(seed))
                self.client.post(reverse("trading:save_settings"), payload)
                fresh = SystemSettings.objects.get()
                outcomes.append(
                    (
                        fresh.max_signals,
                        fresh.execution_interval_minutes,
                        fresh.rapid_fire_interval_seconds,
                        fresh.stop_loss_pct,
                        fresh.max_capital_per_stock,
                        fresh.strategy,
                        fresh.digest_frequency,
                    )
                )
            self.assertEqual(outcomes[0], outcomes[1], f"seed={seed}")

    def test_a_partial_post_never_touches_the_switches_it_omits(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.auto_trading_enabled = True
        settings_obj.market_hours_only = True
        settings_obj.low_bandwidth_mode = True
        settings_obj.save()

        for seed in SEEDS[:8]:
            rng = random.Random(seed)
            payload = {"format": "json", "strategy": rng.choice(["v8", "v9"])}
            self.client.post(reverse("trading:save_settings"), payload)
            fresh = SystemSettings.objects.get(pk=settings_obj.pk)
            self.assertTrue(fresh.auto_trading_enabled, f"seed={seed}")
            self.assertTrue(fresh.market_hours_only, f"seed={seed}")
            self.assertTrue(fresh.low_bandwidth_mode, f"seed={seed}")


class SettingsFuzzTests(AuthenticatedTestCase):
    """Every numeric field against the hostile-string table."""

    def setUp(self):
        super().setUp()
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.save()

    def test_hostile_values_never_500_or_overflow_a_column(self):
        for field_name in NUMERIC_FIELDS:
            for raw in HOSTILE_NUMBERS:
                response = self.client.post(
                    reverse("trading:save_settings"),
                    {"format": "json", field_name: raw},
                )
                label = f"{field_name}={raw!r}"
                self.assertIn(response.status_code, (200, 302, 400), label)
                settings_obj = SystemSettings.objects.get()
                _assert_settings_invariants(self, settings_obj, label)

    def test_unparseable_values_keep_the_stored_value(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.max_signals = 17
        settings_obj.execution_interval_minutes = 42
        settings_obj.stop_loss_pct = Decimal("7.25")
        settings_obj.digest_hour_et = 5
        settings_obj.save()

        # Values that survive the digit-stripping but still fail to parse.
        for raw in ("1.5.5", "1..2", "..", "1.2.3"):
            self.client.post(
                reverse("trading:save_settings"),
                {
                    "format": "json",
                    "max_signals": raw,
                    "execution_interval_minutes": raw,
                    "stop_loss_pct": raw,
                    "digest_hour_et": raw,
                },
            )
            fresh = SystemSettings.objects.get(pk=settings_obj.pk)
            self.assertEqual(fresh.max_signals, 17, raw)
            self.assertEqual(fresh.execution_interval_minutes, 42, raw)
            self.assertEqual(fresh.stop_loss_pct, Decimal("7.25"), raw)
            self.assertEqual(fresh.digest_hour_et, 5, raw)

    def test_an_empty_interval_falls_back_to_the_default_cadence(self):
        """A value that cleans to nothing lands on the 15-minute default.

        Documented behaviour, not a silent reset to an arbitrary value: the
        cadence stays inside its bounds either way.
        """
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_interval_minutes = 42
        settings_obj.save()

        for raw in ("abc", "nan", "inf", ""):
            self.client.post(
                reverse("trading:save_settings"),
                {"format": "json", "execution_interval_minutes": raw},
            )
            fresh = SystemSettings.objects.get(pk=settings_obj.pk)
            self.assertEqual(fresh.execution_interval_minutes, 15, raw)
            self.assertTrue(1 <= fresh.rapid_fire_interval_seconds <= 3600, raw)

    def test_interval_strings_land_inside_the_cadence_bounds(self):
        cases = {
            "5s": (1, 5),
            "sec": (1, 5),
            "0.5": (1, 30),
            "0": (1, 5),
            "rapid": (1, 5),
            "realtime": (1, 5),
            "15": (15, None),
            "1440": (1440, None),
            "99999": (1440, None),
            "1e999": None,
            "nan": None,
            "inf": None,
            "abc": None,
        }
        for raw, expected in cases.items():
            self.client.post(
                reverse("trading:save_settings"),
                {"format": "json", "execution_interval_minutes": raw},
            )
            fresh = SystemSettings.objects.get()
            self.assertTrue(
                1 <= fresh.execution_interval_minutes <= 1440, f"{raw!r} minutes"
            )
            self.assertTrue(
                1 <= fresh.rapid_fire_interval_seconds <= 3600, f"{raw!r} seconds"
            )
            if expected is not None:
                minutes, seconds = expected
                self.assertEqual(fresh.execution_interval_minutes, minutes, raw)
                if seconds is not None:
                    self.assertEqual(fresh.rapid_fire_interval_seconds, seconds, raw)

    def test_hostile_portfolio_ids_never_move_the_target(self):
        book = Portfolio.objects.create(
            name="Fuzz Target",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        settings_obj = SystemSettings.get_settings()
        settings_obj.target_portfolio = book
        settings_obj.save()

        # A value that is not an id at all must leave the stored target alone.
        for raw in ("abc", "-1", "1.0", "1; DROP TABLE", "1e3", "0x1"):
            self.client.post(
                reverse("trading:save_settings"),
                {"format": "json", "target_portfolio_id": raw},
            )
            fresh = SystemSettings.objects.get(pk=settings_obj.pk)
            self.assertEqual(fresh.target_portfolio_id, book.pk, raw)

        # An explicit blank is the documented way to clear the target.
        self.client.post(
            reverse("trading:save_settings"),
            {"format": "json", "target_portfolio_id": "  "},
        )
        self.assertIsNone(SystemSettings.objects.get(pk=settings_obj.pk).target_portfolio_id)

        # An id that resolves to no visible book clears it rather than storing
        # a dangling pointer (recorded as a finding in docs/e15_test_depth.md).
        settings_obj.refresh_from_db()
        settings_obj.target_portfolio = book
        settings_obj.save()
        self.client.post(
            reverse("trading:save_settings"),
            {"format": "json", "target_portfolio_id": "999999999999999999999"},
        )
        self.assertIsNone(SystemSettings.objects.get(pk=settings_obj.pk).target_portfolio_id)

    def test_hostile_digest_recipients_never_store_junk(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.digest_recipient = "ops@example.com"
        settings_obj.save()

        for raw in ("not-an-email", "a@b", "<script>", "x" * 300, "a@b.c\nBcc: evil@x.com"):
            self.client.post(
                reverse("trading:save_settings"),
                {"format": "json", "digest_recipient": raw},
            )
            fresh = SystemSettings.objects.get(pk=settings_obj.pk)
            self.assertEqual(fresh.digest_recipient, "ops@example.com", raw)

        self.client.post(
            reverse("trading:save_settings"),
            {"format": "json", "digest_recipient": ""},
        )
        self.assertEqual(SystemSettings.objects.get(pk=settings_obj.pk).digest_recipient, "")


class _ScriptedExecutor:
    """Feeds a scripted list of broker status reports, one per poll."""

    def __init__(self, steps):
        self.steps = list(steps)

    def update_trade_status(self, trade):
        if not self.steps:
            return False
        status, filled_qty, price = self.steps.pop(0)
        trade.status = status
        trade.filled_quantity = Decimal(str(filled_qty))
        trade.filled_price = Decimal(str(price))
        trade.order_value = Decimal(str(filled_qty)) * trade.filled_price
        trade.save(
            update_fields=[
                "status",
                "filled_quantity",
                "filled_price",
                "order_value",
            ]
        )
        return True

    def cancel_order(self, *args, **kwargs):
        return True


class OrderLifecyclePropertyTests(TestCase):
    """Randomized broker report sequences settle the ledger exactly once."""

    PRICE = Decimal("100.00")
    QUANTITY = 10

    def setUp(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "broker"
        settings_obj.strategy = "v8"
        settings_obj.save()
        self.portfolio = Portfolio.objects.create(
            name="Lifecycle Property Book",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")

    def _trade(self, trade_type="BUY", quantity=None):
        quantity = quantity or self.QUANTITY
        return Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.stock,
            trade_type=trade_type,
            order_type="LIMIT",
            quantity=quantity,
            price=self.PRICE,
            limit_price=self.PRICE,
            status="SUBMITTED",
            is_settled=False,
            external_order_id="e15-scripted-1",
        )

    def _evaluate(self, executor):
        router = get_order_router(self.portfolio)
        with (
            patch(
                "trading.services.order_router._is_broker_connected",
                return_value=True,
            ),
            patch(
                "trading.services.order_router._get_broker_executor",
                return_value=executor,
            ),
        ):
            return router.evaluate_pending_orders(
                self.portfolio, ticks={"QQQ": self.PRICE}
            )

    def _script(self, rng: random.Random, quantity: int):
        """Zero or more partials (non-decreasing, below the quantity), then a terminal."""
        steps = []
        filled = 0
        for _ in range(rng.randint(0, 3)):
            if quantity > 1:
                filled = rng.randint(filled, quantity - 1)
            steps.append(("PARTIALLY_FILLED", filled, str(self.PRICE)))
        terminal = rng.choice(["FILLED", "CANCELLED", "REJECTED", "EXPIRED"])
        if terminal == "FILLED":
            filled = quantity
        steps.append((terminal, filled, str(self.PRICE)))
        return steps, terminal, filled

    def test_random_broker_scripts_settle_exactly_once(self):
        for seed in SEEDS:
            rng = random.Random(seed)
            Trade.objects.all().delete()
            Position.objects.all().delete()
            Portfolio.objects.filter(pk=self.portfolio.pk).update(
                current_cash=Decimal("10000.00")
            )
            self.portfolio.refresh_from_db()

            steps, terminal, filled = self._script(rng, self.QUANTITY)
            trade = self._trade()
            executor = _ScriptedExecutor(steps)

            # Every poll before the terminal one must leave the ledger alone.
            for index in range(len(steps) - 1):
                self._evaluate(executor)
                trade.refresh_from_db()
                label = f"seed={seed} step={index} script={steps!r}"
                self.assertEqual(trade.status, "PARTIALLY_FILLED", label)
                self.assertFalse(trade.is_settled, label)
                self.assertFalse(
                    Position.objects.filter(portfolio=self.portfolio).exists(), label
                )
                self.portfolio.refresh_from_db()
                self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"), label)

            self._evaluate(executor)
            trade.refresh_from_db()
            label = f"seed={seed} script={steps!r}"
            self.assertEqual(trade.status, terminal, label)
            self.assertLessEqual(trade.filled_quantity, self.QUANTITY, label)
            # A terminal status with nothing filled has nothing to settle; a
            # terminal status with a filled slice must settle exactly once.
            self.assertEqual(trade.is_settled, filled > 0, label)

            position = Position.objects.filter(portfolio=self.portfolio).first()
            self.portfolio.refresh_from_db()
            if filled > 0:
                self.assertIsNotNone(position, label)
                self.assertEqual(position.quantity, filled, label)
                self.assertEqual(
                    self.portfolio.current_cash,
                    Decimal("10000.00") - Decimal(filled) * self.PRICE,
                    label,
                )
            else:
                self.assertIsNone(position, label)
                self.assertEqual(self.portfolio.current_cash, Decimal("10000.00"), label)

            # Re-polling a settled trade must be a no-op (idempotent).
            self._evaluate(executor)
            trade.refresh_from_db()
            self.portfolio.refresh_from_db()
            self.assertEqual(trade.status, terminal, label)
            self.assertEqual(trade.filled_quantity, filled, label)
            if filled > 0:
                self.assertEqual(
                    Position.objects.get(portfolio=self.portfolio).quantity, filled, label
                )
                self.assertEqual(
                    self.portfolio.current_cash,
                    Decimal("10000.00") - Decimal(filled) * self.PRICE,
                    label,
                )

    def test_random_buy_then_sell_sequences_conserve_cash(self):
        """A buy fill followed by a sell fill leaves cash = start - buy + sell."""
        for seed in SEEDS[:12]:
            rng = random.Random(seed)
            Trade.objects.all().delete()
            Position.objects.all().delete()
            Portfolio.objects.filter(pk=self.portfolio.pk).update(
                current_cash=Decimal("10000.00")
            )
            self.portfolio.refresh_from_db()

            buy_qty = rng.randint(1, self.QUANTITY)
            buy = self._trade(quantity=buy_qty)
            self._evaluate(_ScriptedExecutor([("FILLED", buy_qty, str(self.PRICE))]))
            buy.refresh_from_db()
            label = f"seed={seed} buy_qty={buy_qty}"
            self.assertEqual(buy.status, "FILLED", label)

            sell_qty = rng.randint(1, buy_qty)
            sell = self._trade(trade_type="SELL", quantity=sell_qty)
            self._evaluate(_ScriptedExecutor([("FILLED", sell_qty, str(self.PRICE))]))
            sell.refresh_from_db()
            self.assertEqual(sell.status, "FILLED", label)

            position = Position.objects.get(portfolio=self.portfolio)
            self.portfolio.refresh_from_db()
            self.assertEqual(position.quantity, buy_qty - sell_qty, label)
            self.assertEqual(
                self.portfolio.current_cash,
                Decimal("10000.00")
                - Decimal(buy_qty) * self.PRICE
                + Decimal(sell_qty) * self.PRICE,
                label,
            )


def _ui_routes():
    """(name, pattern, args) for every ``ui:`` URL pattern."""
    routes = []
    for pattern in ui_urls.urlpatterns:
        if not isinstance(pattern, URLPattern):
            continue
        text = str(pattern.pattern)
        args = [1] * text.count("<int:")
        routes.append((pattern.name, text, args))
    return routes


def _trading_routes():
    """(name, pattern, args) for every ``trading:`` URL pattern."""
    routes = []
    for pattern in trading_urls.urlpatterns:
        if not isinstance(pattern, URLPattern):
            continue
        text = str(pattern.pattern)
        args = []
        for chunk in text.split("<")[1:]:
            if chunk.startswith("int:"):
                args.append(1)
            elif chunk.startswith("str:"):
                args.append("QQQ")
        routes.append((pattern.name, text, args))
    return routes


#: The only routes that stay public: liveness probes and robots.txt.
PUBLIC_TRADING_ROUTES = {"ping", "api_ping", "health_check", "healthz", "api_health", "autotrader_tick"}
PUBLIC_UI_ROUTES = {"robots"}


class AnonymousRouteMatrixTests(TestCase):
    """Every route behind the login wall redirects an anonymous caller."""

    def setUp(self):
        self.anonymous = Client()
        self.portfolio = Portfolio.objects.create(
            name="Matrix Book",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def _assert_login_redirect(self, response, label):
        self.assertEqual(response.status_code, 302, label)
        self.assertIn("/accounts/login/", response["Location"], label)

    def test_every_ui_route_redirects_anonymous_get(self):
        routes = _ui_routes()
        self.assertGreaterEqual(len(routes), 30)
        for name, pattern, args in routes:
            url = reverse(f"ui:{name}", args=args)
            response = self.anonymous.get(url)
            if name in PUBLIC_UI_ROUTES:
                self.assertEqual(response.status_code, 200, f"ui:{name} {pattern}")
            else:
                self._assert_login_redirect(response, f"ui:{name} {pattern}")

    def test_every_ui_route_redirects_anonymous_post(self):
        for name, pattern, args in _ui_routes():
            url = reverse(f"ui:{name}", args=args)
            response = self.anonymous.post(url, {"name": "Hijack", "kind": "paper"})
            if name in PUBLIC_UI_ROUTES:
                self.assertIn(response.status_code, (200, 405), f"ui:{name}")
            else:
                self._assert_login_redirect(response, f"ui:{name} {pattern}")

    def test_every_trading_route_redirects_anonymous(self):
        routes = _trading_routes()
        self.assertGreaterEqual(len(routes), 40)
        for name, pattern, args in routes:
            url = reverse(f"trading:{name}", args=args)
            response = self.anonymous.get(url)
            if name in PUBLIC_TRADING_ROUTES:
                # autotrader_tick returns 401 when secret is configured but token missing/wrong.
                self.assertIn(response.status_code, (200, 401, 503), f"trading:{name}")
            else:
                self._assert_login_redirect(response, f"trading:{name} {pattern}")

    def test_anonymous_posts_change_nothing(self):
        before = {
            "portfolios": Portfolio.objects.count(),
            "trades": Trade.objects.count(),
            "logs": AutomationLog.objects.count(),
            "settings": SystemSettings.get_settings().max_capital_per_stock,
        }
        for name, pattern, args in _ui_routes():
            self.anonymous.post(
                reverse(f"ui:{name}", args=args),
                {"name": "Hijack", "kind": "paper", "initial_cash": "999999"},
            )
        for name, pattern, args in _trading_routes():
            self.anonymous.post(
                reverse(f"trading:{name}", args=args),
                {
                    "ticker": "QQQ",
                    "trade_type": "BUY",
                    "quantity": "1",
                    "max_capital_per_stock": "999999",
                    "kill_switch_active": "on",
                },
            )
        self.assertEqual(Portfolio.objects.count(), before["portfolios"])
        self.assertEqual(Trade.objects.count(), before["trades"])
        self.assertEqual(AutomationLog.objects.count(), before["logs"])
        self.assertEqual(
            SystemSettings.objects.get().max_capital_per_stock, before["settings"]
        )


class StaffOnlyGateTests(TestCase):
    """A non-staff operator can read the app but cannot touch global controls."""

    def setUp(self):
        self.operator = get_user_model().objects.create_user(
            username="plain-operator", password=None, is_staff=False
        )
        self.client = Client()
        self.client.force_login(self.operator)
        self.portfolio = Portfolio.objects.create(
            name="Own Book",
            owner=self.operator,
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def test_staff_only_posts_are_refused(self):
        settings_obj = SystemSettings.get_settings()
        settings_obj.execution_mode = "paper"
        settings_obj.max_capital_per_stock = Decimal("12345.00")
        settings_obj.save()

        cases = [
            ("ui:create_account", {"name": "Hijack", "kind": "paper"}),
            ("ui:switch_account", {"portfolio_id": self.portfolio.pk}),
            ("ui:digest_send_test", {}),
            ("ui:compare_promote", {}),
            ("ui:compare_rollback", {}),
            ("trading:save_settings", {"format": "json", "max_capital_per_stock": "999999"}),
            ("trading:clear_automation_logs", {}),
        ]
        for name, data in cases:
            args = [self.portfolio.pk] if "<int:" in name or name == "ui:switch_account" else []
            url = reverse(name, args=args)
            response = self.client.post(url, data)
            self.assertEqual(response.status_code, 403, name)

        self.assertFalse(Portfolio.objects.filter(name="Hijack").exists())
        self.assertEqual(Portfolio.objects.count(), 1)
        fresh = SystemSettings.objects.get(pk=settings_obj.pk)
        self.assertEqual(fresh.max_capital_per_stock, Decimal("12345.00"))
        self.assertEqual(fresh.execution_mode, "paper")
        self.assertFalse(AutomationLog.objects.filter(action="MODE_CHANGE").exists())

    def test_non_staff_can_still_read_the_pages(self):
        for name in (
            "ui:desk",
            "ui:signals",
            "ui:settings",
            "ui:activity",
            "ui:help",
            "ui:how",
            "ui:digest",
            "ui:compare",
        ):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
        # /accounts/ is a redirect to the desk by design (UI-NOTE).
        self.assertEqual(self.client.get(reverse("ui:accounts")).status_code, 302)

    def test_non_staff_cannot_see_another_operators_book(self):
        other = get_user_model().objects.create_user(
            username="other-operator", password=None, is_staff=True
        )
        client = Client()
        client.force_login(other)
        for name in (
            "ui:account",
            "ui:account_export_holdings",
            "ui:account_export_orders",
            "ui:account_export_fills",
        ):
            response = client.get(reverse(name, args=[self.portfolio.pk]))
            self.assertEqual(response.status_code, 404, name)
        for name in ("ui:rename_account", "ui:delete_account"):
            response = client.post(
                reverse(name, args=[self.portfolio.pk]), {"name": "Stolen"}
            )
            self.assertEqual(response.status_code, 404, name)
        response = client.post(
            reverse("trading:execute_trade", args=[self.portfolio.pk]),
            {"ticker": "QQQ", "trade_type": "BUY", "quantity": "1"},
        )
        self.assertEqual(response.status_code, 404)
        self.portfolio.refresh_from_db()
        self.assertEqual(self.portfolio.name, "Own Book")
        self.assertTrue(self.portfolio.is_active)
        self.assertFalse(Trade.objects.exists())


class NotificationEndpointIsolationTests(TestCase):
    """Notification APIs only expose the caller's visible portfolios."""

    PRICE = Decimal("100.00")

    def setUp(self):
        from trading.services.notification_queue import get_notification_bus

        self.bus = get_notification_bus()
        self.bus.reset()
        self.operator = get_user_model().objects.create_user(
            username="notify-operator", password=None, is_staff=False
        )
        self.other = get_user_model().objects.create_user(
            username="notify-other", password=None, is_staff=True
        )
        self.own = Portfolio.objects.create(
            name="Notify Own Book",
            owner=self.operator,
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.foreign = Portfolio.objects.create(
            name="Notify Foreign Book",
            owner=self.other,
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        self.stock = Stock.objects.create(ticker="QQQ", name="Invesco QQQ Trust")
        self.own_trade = self._trade(self.own, "e15-notify-own")
        self.foreign_trade = self._trade(self.foreign, "e15-notify-foreign")
        self.client = Client()
        self.client.force_login(self.operator)

    def tearDown(self):
        self.bus.reset()

    def _trade(self, portfolio, external_id):
        return Trade.objects.create(
            portfolio=portfolio,
            stock=self.stock,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=self.PRICE,
            limit_price=self.PRICE,
            status="SUBMITTED",
            is_settled=False,
            external_order_id=external_id,
        )

    def test_recent_trades_api_only_returns_visible_portfolios(self):
        response = self.client.get(reverse("trading:api_recent_trades"))
        self.assertEqual(response.status_code, 200)
        ids = {row["id"] for row in response.json()["trades"]}
        self.assertIn(self.own_trade.pk, ids)
        self.assertNotIn(self.foreign_trade.pk, ids)

        response = self.client.get(
            reverse("trading:api_recent_trades"),
            {"portfolio_id": self.foreign.pk},
        )
        self.assertEqual(response.status_code, 404)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["trades"], [])

        response = self.client.get(
            reverse("trading:api_recent_trades"),
            {"portfolio_id": self.own.pk},
        )
        self.assertEqual(response.status_code, 200)
        ids = {row["id"] for row in response.json()["trades"]}
        self.assertEqual(ids, {self.own_trade.pk})

    def test_notification_stream_rejects_invisible_portfolio(self):
        response = self.client.get(
            reverse("trading:api_notification_stream"),
            {"portfolio_id": self.foreign.pk},
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.json()["success"])

    def test_notification_stream_replays_only_visible_events(self):
        seed = self.bus.publish(
            "trade",
            {"portfolio_id": self.own.pk, "marker": "seed"},
            portfolio_id=self.own.pk,
        )
        self.bus.publish(
            "trade",
            {"portfolio_id": self.own.pk, "marker": "own"},
            portfolio_id=self.own.pk,
        )
        self.bus.publish(
            "trade",
            {"portfolio_id": self.foreign.pk, "marker": "foreign"},
            portfolio_id=self.foreign.pk,
        )
        self.bus.publish("alert", {"marker": "global"})

        response = self.client.get(
            reverse("trading:api_notification_stream"),
            {"since_id": seed.id},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")
        body = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn('"marker": "own"', body)
        self.assertNotIn('"marker": "foreign"', body)
        self.assertIn('"marker": "global"', body)
        self.assertIn(": ping", body)

        response = self.client.get(
            reverse("trading:api_notification_stream"),
            {"since_id": seed.id, "portfolio_id": self.own.pk},
        )
        self.assertEqual(response.status_code, 200)
        body = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn('"marker": "own"', body)
        self.assertNotIn('"marker": "foreign"', body)


class LoadSmokeTests(TransactionTestCase):
    """A bounded concurrent request loop over the read-only pages."""

    WORKERS = 6
    REQUESTS_PER_WORKER = 4
    PAGES = ("/", "/accounts/", "/signals/", "/settings/", "/activity/", "/help/", "/healthz/")

    def setUp(self):
        self.operator = get_user_model().objects.create_user(
            username="load-operator", password=None, is_staff=True
        )
        Portfolio.objects.create(
            name="Load Book",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        client = Client()
        client.force_login(self.operator)
        self.session_cookie = client.cookies["sessionid"].value

    def test_concurrent_reads_all_succeed(self):
        barrier = threading.Barrier(self.WORKERS)
        statuses = []
        errors = []
        retries = []
        lock = threading.Lock()

        def fetch(client, page):
            """GET with a bounded retry on SQLite shared-cache table locks.

            The test database is an in-memory SQLite shared cache, which
            serialises table access with an immediate ``database table is
            locked`` error instead of waiting.  That is a property of the
            test harness, not of the view, so a lock is retried a few times
            and counted; every other exception still fails the test.
            """
            for attempt in range(8):
                try:
                    return client.get(page), attempt
                except OperationalError as exc:
                    if "locked" not in str(exc).lower() or attempt == 7:
                        raise
                    time.sleep(0.05 * (attempt + 1))
            raise AssertionError("unreachable")  # pragma: no cover

        def worker(index):
            client = Client()
            client.cookies["sessionid"] = self.session_cookie
            try:
                barrier.wait(timeout=15)
                for step in range(self.REQUESTS_PER_WORKER):
                    page = self.PAGES[(index + step) % len(self.PAGES)]
                    response, attempts = fetch(client, page)
                    with lock:
                        statuses.append((page, response.status_code))
                        if attempts:
                            retries.append(attempts)
            except Exception as exc:  # pragma: no cover - failure path
                with lock:
                    errors.append(f"{type(exc).__name__}: {exc}")
            finally:
                connection.close()

        started = time.monotonic()
        threads = [
            threading.Thread(target=worker, args=(index,))
            for index in range(self.WORKERS)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        elapsed = time.monotonic() - started

        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(
            len(statuses), self.WORKERS * self.REQUESTS_PER_WORKER
        )
        bad = [item for item in statuses if item[1] not in (200, 302)]
        self.assertEqual(bad, [])
        # Retries are allowed but must stay rare: a lock storm means the
        # harness is thrashing, not that the pages are slow.
        self.assertLessEqual(len(retries), len(statuses) // 2)
        # A generous ceiling: this catches a pathological regression, not jitter.
        self.assertLess(elapsed, 120.0)
