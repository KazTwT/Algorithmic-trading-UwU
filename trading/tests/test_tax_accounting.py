"""FIFO tax accounting: correctness of matching, holding period and reserve."""

from datetime import datetime, timedelta

from django.test import SimpleTestCase

from trading.services.tax_accounting import (
    after_tax_view,
    realized_gains,
    tax_summary,
)


def _fill(symbol, side, qty, price, when):
    return {"symbol": symbol, "side": side, "qty": qty, "price": price, "time": when}


class FifoMatchingTests(SimpleTestCase):
    def setUp(self):
        self.t0 = datetime(2024, 1, 2, 9, 30)

    def test_single_round_trip_is_short_term(self):
        fills = [
            _fill("AAPL", "buy", 10, 100, self.t0),
            _fill("AAPL", "sell", 10, 120, self.t0 + timedelta(days=21)),
        ]
        rows = realized_gains(fills)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].gain, 200.0)
        self.assertFalse(rows[0].long_term)

    def test_partial_sell_keeps_the_rest_of_the_lot(self):
        fills = [
            _fill("AAPL", "buy", 10, 100, self.t0),
            _fill("AAPL", "sell", 4, 80, self.t0 + timedelta(days=5)),
        ]
        rows = realized_gains(fills)
        self.assertEqual(rows[0].qty, 4)
        self.assertEqual(rows[0].gain, -80.0)

    def test_fifo_uses_the_oldest_lot_first(self):
        fills = [
            _fill("NVDA", "buy", 5, 100, self.t0),
            _fill("NVDA", "buy", 5, 110, self.t0 + timedelta(days=1)),
            _fill("NVDA", "sell", 10, 120, self.t0 + timedelta(days=10)),
        ]
        rows = realized_gains(fills)
        self.assertEqual([round(r.gain, 2) for r in rows], [100.0, 50.0])

    def test_holding_period_over_a_year_is_long_term(self):
        fills = [
            _fill("MSFT", "buy", 2, 300, self.t0),
            _fill("MSFT", "sell", 2, 400, self.t0 + timedelta(days=400)),
        ]
        rows = realized_gains(fills)
        self.assertTrue(rows[0].long_term)

    def test_sells_sort_by_time_even_if_fills_arrive_out_of_order(self):
        fills = [
            _fill("QQQ", "sell", 1, 120, self.t0 + timedelta(days=2)),
            _fill("QQQ", "buy", 1, 100, self.t0),
        ]
        rows = realized_gains(fills)
        self.assertEqual(rows[0].gain, 20.0)


class TaxSummaryTests(SimpleTestCase):
    def setUp(self):
        self.t0 = datetime(2024, 1, 2, 9, 30)

    def test_short_term_gain_is_taxed_at_the_short_rate(self):
        rows = realized_gains(
            [
                _fill("AAPL", "buy", 10, 100, self.t0),
                _fill("AAPL", "sell", 10, 110, self.t0 + timedelta(days=10)),
            ]
        )
        out = tax_summary(rows, short_rate=0.30, long_rate=0.15, state_rate=0.05)
        self.assertAlmostEqual(out["realized_short_term"], 100.0)
        self.assertAlmostEqual(out["estimated_federal_tax"], 30.0)
        self.assertAlmostEqual(out["estimated_state_tax"], 5.0)
        self.assertAlmostEqual(out["estimated_tax"], 35.0)

    def test_long_term_gain_uses_the_long_rate(self):
        rows = realized_gains(
            [
                _fill("MSFT", "buy", 1, 100, self.t0),
                _fill("MSFT", "sell", 1, 200, self.t0 + timedelta(days=400)),
            ]
        )
        out = tax_summary(rows, short_rate=0.32, long_rate=0.15, state_rate=0.0)
        self.assertAlmostEqual(out["estimated_federal_tax"], 15.0)

    def test_net_loss_creates_no_tax_and_a_carryforward(self):
        rows = realized_gains(
            [
                _fill("TSLA", "buy", 10, 200, self.t0),
                _fill("TSLA", "sell", 10, 150, self.t0 + timedelta(days=5)),
            ]
        )
        out = tax_summary(rows, short_rate=0.32, long_rate=0.15, state_rate=0.05)
        self.assertEqual(out["estimated_tax"], 0.0)
        self.assertGreater(out["loss_carryforward"], 0.0)

    def test_after_tax_view_subtracts_the_accrued_tax(self):
        summary = {"estimated_tax": 400.0}
        view = after_tax_view(107000.0, 100000.0, summary)
        self.assertEqual(view["pretax_pnl"], 7000.0)
        self.assertEqual(view["after_tax_pnl"], 6600.0)
        self.assertAlmostEqual(view["after_tax_return_pct"], 6.6)
