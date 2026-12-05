"""Broker-agnostic FIFO tax accounting for realized gains.

Pure Python on purpose: the paper cycle and any broker adapter can call it
without Django. Rates are estimates, not tax advice; the caller supplies them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping

LONG_TERM_DAYS = 365


@dataclass
class Lot:
    qty: float
    price: float
    opened: datetime


@dataclass(frozen=True)
class Realized:
    ticker: str
    qty: float
    sell_price: float
    gain: float
    holding_days: int
    long_term: bool


def realized_gains(fills: Iterable[Mapping]) -> list[Realized]:
    """FIFO-match sells against buys.

    ``fills`` items need: symbol, side ("buy"/"sell"), qty, price, time
    (a datetime). Fees are ignored; US equity commissions are zero here.
    """
    lots: dict[str, list[Lot]] = {}
    out: list[Realized] = []
    for fill in sorted(fills, key=lambda item: item["time"]):
        symbol = str(fill["symbol"]).upper()
        qty = float(fill["qty"])
        price = float(fill["price"])
        when = fill["time"]
        side = str(fill["side"]).lower()
        if qty <= 0:
            continue
        if side == "buy":
            lots.setdefault(symbol, []).append(Lot(qty, price, when))
            continue
        if side != "sell":
            continue
        remaining = qty
        book = lots.setdefault(symbol, [])
        while remaining > 1e-9 and book:
            lot = book[0]
            take = min(remaining, lot.qty)
            days = max(0, (when - lot.opened).days)
            out.append(
                Realized(
                    ticker=symbol,
                    qty=take,
                    sell_price=price,
                    gain=(price - lot.price) * take,
                    holding_days=days,
                    long_term=days >= LONG_TERM_DAYS,
                )
            )
            lot.qty -= take
            remaining -= take
            if lot.qty <= 1e-9:
                book.pop(0)
    return out


def tax_summary(
    realized: Iterable[Realized],
    *,
    short_rate: float = 0.32,
    long_rate: float = 0.15,
    state_rate: float = 0.05,
) -> dict:
    """Estimate accrued tax and the reserve to keep aside.

    Losses reduce the estimate; a net loss returns zero tax and a carryforward.
    """
    rows = list(realized)
    short = sum(r.gain for r in rows if not r.long_term)
    long = sum(r.gain for r in rows if r.long_term)
    net = short + long
    federal = short * short_rate + long * long_rate
    state = net * state_rate
    total = federal + state
    carryforward = 0.0
    if total < 0:
        carryforward = -total
        total = 0.0
        federal = 0.0
        state = 0.0
    return {
        "realized_short_term": round(short, 2),
        "realized_long_term": round(long, 2),
        "realized_net": round(net, 2),
        "estimated_federal_tax": round(max(federal, 0.0), 2),
        "estimated_state_tax": round(max(state, 0.0), 2),
        "estimated_tax": round(total, 2),
        "loss_carryforward": round(carryforward, 2),
        "fills_matched": len(rows),
        "short_term_fills": sum(1 for r in rows if not r.long_term),
        "long_term_fills": sum(1 for r in rows if r.long_term),
    }


def after_tax_view(equity: float, start_equity: float, summary: Mapping) -> dict:
    """Report return before and after the accrued tax liability."""
    tax = float(summary.get("estimated_tax", 0.0))
    pre = equity - start_equity
    post = pre - tax
    return {
        "equity": round(equity, 2),
        "start_equity": round(start_equity, 2),
        "pretax_pnl": round(pre, 2),
        "estimated_tax": round(tax, 2),
        "after_tax_pnl": round(post, 2),
        "pretax_return_pct": round(100.0 * pre / start_equity, 4) if start_equity else 0.0,
        "after_tax_return_pct": round(100.0 * post / start_equity, 4) if start_equity else 0.0,
        "reserve_pct_of_equity": round(100.0 * tax / equity, 4) if equity else 0.0,
    }
