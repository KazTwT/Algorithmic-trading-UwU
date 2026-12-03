"""Execution-level tests for the guarded 23/5 path.

These use a synthetic plan, synthetic quotes, and a recording router.  They do
not touch a broker: the point is to prove that the service only emits bounded
limit orders, never a bracket/market order, and that a failed sell leg cannot
fund an overnight buy.
"""

import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase

from portfolio.models import Portfolio, Position, Trade
from trading.models import AutomationLog, Stock, SystemSettings
from trading.services.autotrader import AutoTraderService
from trading.services.overnight_execution import (
    OvernightExecutionService,
    quote_from_broker_payload,
)

ET = timezone(timedelta(hours=-5))
MONDAY = date(2026, 12, 7)
NOW = datetime(2026, 12, 7, 20, 5, tzinfo=ET)


class RecordingRouter:
    def __init__(
        self,
        fail_tickers=(),
        none_tickers=(),
        terminal_tickers=None,
        working_sells=False,
        cancel_result=True,
        cancel_exception=None,
        cancel_results=None,
    ):
        self.calls = []
        self.cancelled = []
        self.fail_tickers = set(fail_tickers)
        self.none_tickers = set(none_tickers)
        self.terminal_tickers = dict(terminal_tickers or {})
        self.working_sells = working_sells
        self.cancel_result = cancel_result
        self.cancel_exception = cancel_exception
        self.cancel_results = dict(cancel_results or {})

    def route_order(self, **kwargs):
        self.calls.append(kwargs)
        ticker = kwargs["stock"].ticker
        if ticker in self.fail_tickers:
            raise RuntimeError("broker rejected the order")
        if ticker in self.none_tickers:
            return None
        status = self.terminal_tickers.get(ticker)
        if status is None:
            status = (
                "SUBMITTED"
                if kwargs.get("action") == "SELL" and self.working_sells
                else "FILLED"
            )
        return SimpleNamespace(
            id=len(self.calls),
            source="manual",
            status=status,
            filled_quantity=(
                kwargs.get("quantity", 0) if status == "FILLED" else 0
            ),
        )

    def cancel_order(self, trade_id, reason=""):
        if self.cancel_exception is not None:
            raise self.cancel_exception
        self.cancelled.append((trade_id, reason))
        if trade_id in self.cancel_results:
            return self.cancel_results[trade_id]
        return self.cancel_result


def _settings(mode="guarded"):
    return SystemSettings(
        execution_mode="broker",
        overnight_execution_mode=mode,
        overnight_entry_tolerance_pct=Decimal("0.50"),
        overnight_exit_tolerance_pct=Decimal("2.00"),
        overnight_max_spread_bps=75,
        overnight_exit_max_spread_bps=300,
    )


def _quote_payload(bid="100.00", ask="100.10", size=1000):
    return {
        "bid": bid,
        "ask": ask,
        "bid_size": size,
        "ask_size": size,
        "timestamp": (NOW - timedelta(seconds=5)).isoformat(),
    }


class OvernightExecutionTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Overnight Test",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("5000.00"),
            total_value=Decimal("100000.00"),
        )
        self.tqqq = Stock.objects.create(ticker="TQQQ", name="TQQQ")
        self.bil = Stock.objects.create(ticker="BIL", name="BIL")
        Position.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            quantity=100,
            average_cost=Decimal("50.00"),
            current_price=Decimal("50.00"),
            current_value=Decimal("5000.00"),
        )
        self.plan = {
            "ready": True,
            "as_of": MONDAY,
            "regime": "CALM",
            "holdings": "BIL 100%",
            "allocations": {self.tqqq: 0, self.bil: 1000},
            "targets": [],
            "equity": Decimal("100000.00"),
            "notes": (),
        }
        self.prices = {
            "TQQQ": (MONDAY, Decimal("50.00")),
            "BIL": (MONDAY, Decimal("100.00")),
        }

    def _quotes(self, ticker):
        if ticker == "TQQQ":
            return _quote_payload(bid="50.00", ask="50.10")
        return _quote_payload(bid="99.95", ask="100.05")

    def _service(self, router=None, mode="guarded", **kwargs):
        return OvernightExecutionService(
            self.portfolio,
            settings=_settings(mode),
            now=kwargs.pop("now", NOW),
            quote_provider=kwargs.pop("quote_provider", self._quotes),
            router=router or RecordingRouter(),
            **kwargs,
        )

    def test_guarded_plan_emits_limit_only_extended_hours_orders(self):
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertTrue(result["success"])
        self.assertEqual([call["action"] for call in router.calls], ["SELL", "BUY"])
        for call in router.calls:
            self.assertEqual(call["order_type"], "LIMIT")
            self.assertTrue(call["extended_hours"])
            self.assertEqual(call["time_in_force"], "DAY")
            self.assertIsNotNone(call["limit_price"])
            self.assertNotIn("take_profit_price", call)
            # A night BUY must not bypass the router's duplicate-order guard.
            self.assertIsNot(call.get("allow_duplicate"), True)

    def test_working_sell_does_not_fund_the_buy(self):
        router = RecordingRouter(working_sells=True)
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        codes = {
            (item["action"], item["ticker"], item["code"])
            for item in result["skipped"]
        }
        self.assertIn(("BUY", "BIL", "SELL_NOT_FILLED"), codes)
        self.assertEqual(len(result["executed"]), 1)
        self.assertEqual(result["executed"][0]["action"], "SELL")
        self.assertTrue(result["success"])

    def test_off_mode_submits_nothing(self):
        router = RecordingRouter()
        result = self._service(router, mode="off").execute(
            self.plan, prices=self.prices
        )
        self.assertEqual(router.calls, [])
        self.assertTrue(result["success"])
        self.assertIn("off", result["message"])

    def test_plan_not_ready_submits_nothing(self):
        router = RecordingRouter()
        plan = dict(self.plan, ready=False, message="unverified daily close")
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(plan, prices=self.prices)
        self.assertEqual(router.calls, [])
        self.assertEqual(result["code"], "PLAN_NOT_READY")

    def test_missing_quote_skips_the_sell_and_its_funding_buy(self):
        def provider(ticker):
            if ticker == "TQQQ":
                return None
            return self._quotes(ticker)

        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router, quote_provider=provider).execute(
                self.plan, prices=self.prices
            )
        self.assertEqual(router.calls, [])
        codes = {(item["action"], item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", "TQQQ", "NO_OVERNIGHT_QUOTE"), codes)
        self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)

    def test_nan_quote_skips_the_symbol_without_aborting_the_cycle(self):
        """#300: one malformed quote must not crash the whole night cycle."""

        def provider(ticker):
            if ticker == "TQQQ":
                return _quote_payload(bid=float("nan"))
            return self._quotes(ticker)

        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router, quote_provider=provider).execute(
                self.plan, prices=self.prices
            )

        self.assertEqual(router.calls, [])
        codes = {
            (item["action"], item["ticker"], item["code"])
            for item in result["skipped"]
        }
        self.assertIn(("SELL", "TQQQ", "NO_OVERNIGHT_QUOTE"), codes)

    def test_risk_off_exit_uses_the_wide_caps(self):
        def provider(ticker):
            if ticker == "TQQQ":
                # 1.6 % below the RTH close: refused at the 0.5 % normal exit
                # floor, allowed at the 2.0 % risk-exit floor.
                return _quote_payload(bid="49.20", ask="49.30")
            return self._quotes(ticker)

        calm_router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            calm = self._service(calm_router, quote_provider=provider).execute(
                self.plan, prices=self.prices
            )
        self.assertEqual(calm_router.calls, [])
        calm_codes = {(item["ticker"], item["code"]) for item in calm["skipped"]}
        self.assertIn(("TQQQ", "OVERNIGHT_PRICE_OUTSIDE_TOLERANCE"), calm_codes)

        risk_router = RecordingRouter()
        risk_plan = dict(self.plan, regime="RISK_OFF")
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(risk_router, quote_provider=provider).execute(
                risk_plan, prices=self.prices
            )
        self.assertTrue(result["success"], result)
        self.assertEqual(risk_router.calls[0]["action"], "SELL")
        self.assertEqual(risk_router.calls[0]["limit_price"], Decimal("49.20"))

    def test_partially_filled_night_order_blocks_a_second_buy(self):
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.bil,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1000,
            filled_quantity=100,
            price=Decimal("100.00"),
            limit_price=Decimal("100.00"),
            status="PARTIALLY_FILLED",
            is_settled=False,
            is_overnight=True,
        )
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)
        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        self.assertFalse(
            any(call["action"] == "BUY" for call in router.calls), result
        )

    def test_exits_only_never_submits_the_buy_leg(self):
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router, mode="exits_only").execute(
                self.plan, prices=self.prices
            )

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        self.assertEqual(result["executed"][0]["action"], "SELL")

    def test_failed_sell_leg_blocks_the_buy_leg(self):
        router = RecordingRouter(fail_tickers={"TQQQ"})
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        codes = {(item["action"], item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", "TQQQ", "ROUTER_REJECTED"), codes)
        self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)

    def test_terminal_sell_order_does_not_fund_the_buy_leg(self):
        for status in ("REJECTED", "CANCELLED", "EXPIRED"):
            with self.subTest(status=status):
                router = RecordingRouter(terminal_tickers={"TQQQ": status})
                with patch(
                    "trading.services.order_router._is_broker_connected",
                    return_value=True,
                ):
                    result = self._service(router).execute(
                        self.plan, prices=self.prices
                    )

                # The BUY is never routed off a sell that did not place.
                self.assertEqual(
                    [call["action"] for call in router.calls], ["SELL"]
                )
                codes = {
                    (item["action"], item["ticker"], item["code"])
                    for item in result["skipped"]
                }
                self.assertIn(
                    ("SELL", "TQQQ", f"ORDER_{status}"), codes
                )
                self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)
                self.assertFalse(result["success"])

    def test_router_returning_none_is_not_treated_as_a_fill(self):
        router = RecordingRouter(none_tickers={"TQQQ"})
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)

        self.assertEqual([call["action"] for call in router.calls], ["SELL"])
        codes = {(item["action"], item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("SELL", "TQQQ", "ROUTER_RETURNED_NONE"), codes)
        self.assertIn(("BUY", "BIL", "SELL_LEG_FAILED"), codes)

    def test_paper_mode_is_a_dry_run(self):
        self.portfolio.broker_is_paper = True
        self.portfolio.save(update_fields=["broker_is_paper"])
        settings = _settings()
        settings.execution_mode = "paper"
        router = RecordingRouter()
        service = OvernightExecutionService(
            self.portfolio,
            settings=settings,
            now=NOW,
            quote_provider=self._quotes,
            router=router,
        )
        result = service.execute(self.plan, prices=self.prices)
        self.assertEqual(router.calls, [])
        self.assertEqual(result["code"], "DRY_RUN")

    def test_stale_verified_close_is_refused(self):
        self.prices["TQQQ"] = (date(2026, 12, 4), Decimal("50.00"))
        router = RecordingRouter()
        with patch(
            "trading.services.order_router._is_broker_connected", return_value=True
        ):
            result = self._service(router).execute(self.plan, prices=self.prices)
        self.assertEqual(router.calls, [])
        codes = {(item["ticker"], item["code"]) for item in result["skipped"]}
        self.assertIn(("TQQQ", "STALE_VERIFIED_CLOSE"), codes)

    def test_cutoff_cancels_only_overnight_orders(self):
        overnight = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        regular = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=1,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=False,
        )
        router = RecordingRouter()
        service = self._service(
            router, now=datetime(2026, 12, 7, 20, 31, tzinfo=ET)
        )
        result = service.maintain()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual([item[0] for item in router.cancelled], [overnight.id])
        regular.refresh_from_db()
        self.assertEqual(regular.status, "SUBMITTED")

    def test_cutoff_reports_failed_cancellations(self):
        overnight = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        router = RecordingRouter(cancel_result=False)
        service = self._service(
            router, now=datetime(2026, 12, 7, 20, 31, tzinfo=ET)
        )

        result = service.maintain()

        self.assertEqual(result["cancelled"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["failed_ids"], [overnight.id])
        self.assertFalse(result["success"])
        overnight.refresh_from_db()
        self.assertEqual(overnight.status, "SUBMITTED")
        log = (
            AutomationLog.objects.filter(action="ORDER_EXEC", status="ERROR")
            .order_by("-timestamp")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertIn("failed to cancel", log.details)
        self.assertIn(f"#{overnight.id}", log.details)

    def test_cutoff_partial_failure_is_not_reported_as_success(self):
        first = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        second = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=5,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        router = RecordingRouter(
            cancel_results={first.id: True, second.id: False}
        )
        service = self._service(
            router, now=datetime(2026, 12, 7, 20, 31, tzinfo=ET)
        )

        result = service.maintain()

        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["failed_ids"], [second.id])
        self.assertFalse(result["success"])
        self.assertEqual(
            {trade_id for trade_id, _reason in router.cancelled},
            {first.id, second.id},
        )

    def test_cutoff_reports_cancel_exceptions_without_claiming_success(self):
        Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="SELL",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="SUBMITTED",
            is_overnight=True,
        )
        router = RecordingRouter(cancel_exception=RuntimeError("broker offline"))
        service = self._service(
            router, now=datetime(2026, 12, 7, 20, 31, tzinfo=ET)
        )

        result = service.maintain()

        self.assertEqual(result["cancelled"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(result["success"])

    def test_turning_the_mode_off_cancels_an_existing_night_order(self):
        overnight = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.tqqq,
            trade_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=Decimal("50.00"),
            status="ACCEPTED",
            is_overnight=True,
        )
        router = RecordingRouter()
        service = self._service(router, mode="off")
        result = service.maintain()
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual([item[0] for item in router.cancelled], [overnight.id])

    def test_quote_payload_requires_two_sides_and_timestamp(self):
        self.assertIsNone(quote_from_broker_payload({"bid": "1.00"}))
        self.assertIsNone(
            quote_from_broker_payload(
                {"bid": "1.00", "ask": "1.01", "bid_size": 1, "ask_size": 1}
            )
        )
        parsed = quote_from_broker_payload(_quote_payload())
        self.assertEqual(parsed.bid, Decimal("100.00"))
        self.assertEqual(parsed.ask, Decimal("100.10"))


class RapidFireOvernightYieldTests(TestCase):
    def test_rapid_fire_yields_instead_of_sleeping_through_the_guarded_window(self):
        portfolio = Portfolio.objects.create(
            name="Rapid Fire Overnight Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )
        settings_obj = SystemSettings.get_settings()
        settings_obj.market_hours_only = True
        settings_obj.save(update_fields=["market_hours_only"])
        service = AutoTraderService(portfolio=portfolio)
        stop_event = threading.Event()

        def _fake_sleep(_seconds):
            stop_event.set()

        with (
            patch(
                "trading.services.market_calendar.is_market_open",
                return_value=False,
            ),
            patch.object(service, "overnight_window_active", return_value=True),
            patch.object(service, "overnight_maintenance_due", return_value=False),
            patch("trading.services.autotrader.HybridMarketStreamer"),
            patch("trading.services.autotrader.get_watchdog") as watchdog,
            patch("trading.services.watchdog.stop_watchdog"),
            patch("trading.services.autotrader.record_watchdog_stop"),
            patch(
                "trading.services.autotrader.time.sleep",
                side_effect=_fake_sleep,
            ),
        ):
            watchdog.return_value.is_alive.return_value = True
            result = service.run_rapid_fire(poll_interval=0.01, stop_event=stop_event)

        # Before the fix this slept (the fake sleep set the stop event) instead
        # of returning to the supervisor's guarded overnight branch.
        self.assertFalse(stop_event.is_set())
        self.assertEqual(result["status"], "stopped")


class OvernightCutoffRunCycleTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Cutoff Failure Portfolio",
            initial_cash=Decimal("10000.00"),
            current_cash=Decimal("10000.00"),
            total_value=Decimal("10000.00"),
            is_active=True,
        )

    def _run(self, service, maintenance):
        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(
                service,
                "maintain_overnight_window",
                return_value=maintenance,
            ),
            patch.object(service, "overnight_maintenance_due", return_value=True),
            patch(
                "trading.services.market_calendar.is_market_open",
                return_value=False,
            ),
        ):
            return service.run_cycle()

    def test_failed_night_cancel_returns_failure_not_success(self):
        service = AutoTraderService(portfolio=self.portfolio)

        result = self._run(
            service, {"cancelled": 0, "failed": 1, "failed_ids": [7]}
        )

        self.assertFalse(result["success"])
        self.assertIn("FAILED", result["message"])
        self.assertIn("may still be open", result["message"])
        self.assertIn("#7", result["message"])
        log = (
            AutomationLog.objects.filter(action="CYCLE_RUN", status="ERROR")
            .order_by("-timestamp")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertIn("FAILED", log.details)
        self.assertIn("#7", log.details)

    def test_maintenance_exception_returns_failure_not_success(self):
        service = AutoTraderService(portfolio=self.portfolio)

        with (
            patch.object(service, "should_run", return_value=True),
            patch.object(
                service,
                "maintain_overnight_window",
                side_effect=RuntimeError("broker offline"),
            ),
            patch.object(service, "overnight_maintenance_due", return_value=True),
            patch(
                "trading.services.market_calendar.is_market_open",
                return_value=False,
            ),
        ):
            result = service.run_cycle()

        self.assertFalse(result["success"])
        self.assertIn("broker offline", result["message"])
        self.assertIn("FAILED", result["message"])
