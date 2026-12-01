"""Data-integrity guards for V10.1 prices and broker fills.

All fixtures are synthetic.  No historical split/dividend file and no broker
network call is used.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from portfolio.models import Portfolio, Trade, TradeFill
from trading.models import PriceData, Stock
from trading.services.data_integrity import (
    BrokerFill,
    analyze_price_series,
    audit_price_history,
    reconcile_fills,
)
from trading.services.engine_v10 import V10Engine
from trading.services.market_calendar import is_trading_day


def _weekdays_ending(end: date, count: int):
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5 and is_trading_day(cursor):
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _series(days, base: float, drift: float, wobble: float = 0.0015):
    return [
        base
        * ((1.0 + drift) ** index)
        * (1.0 + (wobble if index % 2 else -wobble))
        for index in range(len(days))
    ]


class _SyntheticV10Book(TestCase):
    """260 sessions of QQQ/TQQQ/QLD/BIL ending before the 23/5 launch."""

    def setUp(self):
        self.days = _weekdays_ending(date(2023, 12, 29), 260)
        self.split_index = 200
        self.portfolio = Portfolio.objects.create(
            name="Data Integrity Portfolio",
            initial_cash=Decimal("250000.00"),
            current_cash=Decimal("250000.00"),
            total_value=Decimal("250000.00"),
        )

    def write_ticker(self, ticker, raw, adjusted=None):
        stock, _ = Stock.objects.get_or_create(
            ticker=ticker, defaults={"name": ticker}
        )
        adjusted = adjusted if adjusted is not None else raw
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=day,
                    open_price=Decimal(str(round(raw_price, 4))),
                    high=Decimal(str(round(raw_price * 1.01, 4))),
                    low=Decimal(str(round(raw_price * 0.99, 4))),
                    close=Decimal(str(round(raw_price, 4))),
                    adjusted_close=Decimal(str(round(adj_price, 4))),
                    volume=1_000_000,
                )
                for day, raw_price, adj_price in zip(self.days, raw, adjusted)
            ]
        )
        return stock

    def write_basket(self, *, qqq_raw=None, qqq_adjusted=None):
        self.write_ticker(
            "QQQ",
            qqq_raw or _series(self.days, 300.0, 0.0008),
            qqq_adjusted,
        )
        self.write_ticker("TQQQ", _series(self.days, 50.0, 0.0024))
        self.write_ticker("QLD", _series(self.days, 70.0, 0.0016))
        self.write_ticker("BIL", [100.0] * len(self.days))

    def engine(self):
        return V10Engine(
            portfolio=self.portfolio, decision_date=self.days[-1]
        )


class SplitContinuityTests(_SyntheticV10Book):
    def test_two_for_one_split_has_continuous_adjusted_sma(self):
        adjusted = _series(self.days, 300.0, 0.0008)
        raw = list(adjusted)
        for index in range(self.split_index, len(raw)):
            raw[index] = adjusted[index] / 2.0
        self.write_basket(qqq_raw=raw, qqq_adjusted=adjusted)

        report = audit_price_history(
            "QQQ", start=self.days[0], end=self.days[-1]
        )

        self.assertFalse(report["suspect"], report["suspect_reasons"])
        splits = [
            finding
            for finding in report["findings"]
            if finding["code"] == "split"
        ]
        self.assertEqual(len(splits), 1)
        self.assertEqual(splits[0]["day"], self.days[self.split_index])
        self.assertAlmostEqual(splits[0]["implied_factor"], 2.0, places=4)

        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])
        expected_sma = sum(round(price, 4) for price in adjusted[-200:]) / 200.0
        self.assertAlmostEqual(plan["qqq_sma200"], expected_sma, places=3)

    def test_split_not_reflected_in_adjusted_series_fails_closed(self):
        adjusted = _series(self.days, 300.0, 0.0008)
        raw = list(adjusted)
        for index in range(self.split_index, len(raw)):
            raw[index] = adjusted[index] / 2.0
        # The split was applied to the raw series but the adjusted column still
        # repeats the jump, so the adjusted series is not continuous.
        self.write_basket(qqq_raw=raw, qqq_adjusted=raw)

        report = audit_price_history(
            "QQQ", start=self.days[0], end=self.days[-1]
        )
        self.assertTrue(report["suspect"])
        self.assertFalse(
            any(item["code"] == "split" for item in report["findings"])
        )

        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("suspect price history", plan["message"])
        self.assertIn("QQQ", plan["message"])
        self.assertIn("fail closed", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_forty_percent_gap_without_a_split_fails_closed(self):
        base = _series(self.days, 300.0, 0.0008)
        gap = list(base)
        for index in range(self.split_index, len(gap)):
            gap[index] = base[index] * 0.60
        # No adjustment: both raw and adjusted move by the same one-day 40% gap.
        self.write_basket(qqq_raw=gap, qqq_adjusted=gap)

        report = audit_price_history(
            "QQQ", start=self.days[0], end=self.days[-1]
        )
        self.assertTrue(report["suspect"])
        self.assertTrue(
            any(
                item["code"] == "discontinuity"
                for item in report["findings"]
            )
        )
        self.assertFalse(
            any(item["code"] == "split" for item in report["findings"])
        )

        plan = self.engine().plan()
        self.assertFalse(plan["ready"])
        self.assertIn("suspect price history", plan["message"])
        self.assertIn("QQQ", plan["message"])
        self.assertEqual(plan["allocations"], {})

    def test_dividend_is_not_misclassified_as_a_split(self):
        raw = _series(self.days, 300.0, 0.0008)
        adjusted = list(raw)
        # A $1.50 ex-dividend on a ~$300 fund: adjusted closes are lower from
        # the ex-date onward, while the raw close has no jump.
        dividend_factor = 1.0 - (1.50 / raw[self.split_index])
        for index in range(self.split_index, len(raw)):
            adjusted[index] = raw[index] * dividend_factor
        self.write_basket(qqq_raw=raw, qqq_adjusted=adjusted)

        report = audit_price_history(
            "QQQ", start=self.days[0], end=self.days[-1]
        )

        self.assertFalse(report["suspect"], report["suspect_reasons"])
        self.assertTrue(
            any(item["code"] == "dividend" for item in report["findings"])
        )
        self.assertFalse(
            any(item["code"] == "split" for item in report["findings"])
        )

        plan = self.engine().plan()
        self.assertTrue(plan["ready"], plan["message"])


class FillReconciliationTests(TestCase):
    def setUp(self):
        self.portfolio = Portfolio.objects.create(
            name="Reconcile Portfolio",
            initial_cash=Decimal("100000.00"),
            current_cash=Decimal("100000.00"),
            total_value=Decimal("100000.00"),
        )
        self.qqq = Stock.objects.create(ticker="QQQ", name="QQQ")

    def _broker_fill(self, **overrides):
        values = dict(
            broker="alpaca",
            order_id="broker-1",
            ticker="QQQ",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("100.00"),
        )
        values.update(overrides)
        return BrokerFill(**values)

    def test_broker_fill_missing_locally_is_reported_not_created(self):
        report = reconcile_fills(
            self.portfolio, [self._broker_fill()]
        )

        self.assertFalse(report["ok"])
        self.assertEqual(Trade.objects.count(), 0)
        self.assertEqual(TradeFill.objects.count(), 0)
        codes = [finding["code"] for finding in report["findings"]]
        self.assertIn("missing_local_fill", codes)
        self.assertIn("no Trade was created", report["findings"][0]["message"])

    def test_raw_alpaca_order_shape_is_normalized(self):
        report = reconcile_fills(
            self.portfolio,
            [
                {
                    "id": "alp-1",
                    "client_order_id": "alp-1",
                    "symbol": "QQQ",
                    "side": "buy",
                    "filled_qty": "5",
                    "filled_avg_price": "100.25",
                }
            ],
        )

        self.assertEqual(report["broker_fills"], 1)
        self.assertEqual(report["findings"][0]["code"], "missing_local_fill")
        self.assertEqual(report["findings"][0]["broker_quantity"], Decimal("5"))

    def test_wrong_local_quantity_and_price_are_reported(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="MARKET",
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            price=Decimal("100.00"),
            filled_price=Decimal("100.00"),
            status="FILLED",
            external_order_id="broker-2",
            is_settled=True,
        )
        TradeFill.objects.create(
            trade=trade,
            timestamp=datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc),
            fill_price=Decimal("100.00"),
            fill_quantity=Decimal("10"),
            external_fill_id="fill-2",
        )

        report = reconcile_fills(
            self.portfolio,
            [
                self._broker_fill(
                    order_id="broker-2",
                    fill_id="fill-2",
                    quantity=Decimal("12"),
                    price=Decimal("100.50"),
                )
            ],
        )

        self.assertFalse(report["ok"])
        codes = [finding["code"] for finding in report["findings"]]
        self.assertIn("quantity_mismatch", codes)
        self.assertIn("price_mismatch", codes)
        # Reconciliation is evidence-only: the local rows are unchanged.
        trade.refresh_from_db()
        self.assertEqual(trade.filled_quantity, Decimal("10"))
        self.assertEqual(trade.filled_price, Decimal("100.00"))
        self.assertEqual(Trade.objects.count(), 1)

    def test_wrong_fill_row_price_is_reported(self):
        trade = Trade.objects.create(
            portfolio=self.portfolio,
            stock=self.qqq,
            trade_type="BUY",
            order_type="MARKET",
            quantity=Decimal("10"),
            filled_quantity=Decimal("10"),
            price=Decimal("100.00"),
            filled_price=Decimal("100.00"),
            status="FILLED",
            external_order_id="broker-3",
            is_settled=True,
        )
        TradeFill.objects.create(
            trade=trade,
            timestamp=datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc),
            fill_price=Decimal("101.00"),
            fill_quantity=Decimal("10"),
            external_fill_id="fill-3",
        )

        report = reconcile_fills(
            self.portfolio,
            [self._broker_fill(order_id="broker-3", fill_id="fill-3")],
        )

        codes = [finding["code"] for finding in report["findings"]]
        self.assertIn("price_mismatch", codes)

    def test_cash_drift_is_reported(self):
        report = reconcile_fills(
            self.portfolio,
            [self._broker_fill()],
            broker_cash=Decimal("99995.00"),
        )

        codes = [finding["code"] for finding in report["findings"]]
        self.assertIn("cash_drift", codes)
        self.assertEqual(report["cash"]["drift"], Decimal("5.00"))


class DataIntegrityReportCommandTests(TestCase):
    def test_command_reports_suspect_history_without_writing(self):
        day = date(2023, 12, 29)
        days = _weekdays_ending(day, 260)
        stock, _ = Stock.objects.get_or_create(ticker="QQQ", defaults={"name": "QQQ"})
        prices = _series(days, 300.0, 0.0008)
        for index in range(200, len(prices)):
            prices[index] *= 0.60
        PriceData.objects.bulk_create(
            [
                PriceData(
                    stock=stock,
                    date=session,
                    open_price=Decimal(str(round(price, 4))),
                    high=Decimal(str(round(price, 4))),
                    low=Decimal(str(round(price, 4))),
                    close=Decimal(str(round(price, 4))),
                    adjusted_close=Decimal(str(round(price, 4))),
                    volume=1000,
                )
                for session, price in zip(days, prices)
            ]
        )

        out = StringIO()
        call_command(
            "data_integrity_report",
            "--tickers",
            "QQQ",
            "--date",
            day.isoformat(),
            "--json",
            stdout=out,
        )
        payload = json.loads(out.getvalue())

        self.assertIn("QQQ", payload["suspect_histories"])
        self.assertEqual(Trade.objects.count(), 0)
