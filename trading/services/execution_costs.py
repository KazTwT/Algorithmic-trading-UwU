"""Shared execution cost model for the V8 book.

The simulator and the live execution path both use this module so that the
"costs" line in a backtest report means the same thing as the cost estimate
attached to a live order.  All money math is ``Decimal``.

Models implemented (see docs/strategy_v10_scorecard.md, kept as a historical
research artifact):

* per-share commission with an optional minimum
* SEC Section 31 fee on sales
* FINRA TAF per share with a cap
* half-spread plus square-root market impact, both in basis points
* short borrow fee accrued on calendar days
* margin interest on a debit cash balance
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

MONEY = Decimal("0.01")
BPS = Decimal("0.0001")


def _dec(value) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _quantize_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class CostModel:
    """Configurable transaction-cost assumptions.

    Defaults are the free-brokerage, US-equity assumptions behind the V10.1
    audit.  A
    caller can raise ``commission_per_share`` or ``half_spread_bps`` to run the
    cost-sensitivity gate (G8).
    """

    commission_per_share: Decimal = Decimal("0.00")
    min_commission: Decimal = Decimal("0.00")
    sec_fee_rate: Decimal = Decimal("0.0000278")
    finra_taf_per_share: Decimal = Decimal("0.000166")
    finra_taf_cap: Decimal = Decimal("8.30")
    half_spread_bps: Decimal = Decimal("5")
    max_half_spread_bps: Decimal = Decimal("35")
    # Quoting increment the fill is rounded to.  One cent is right for a live
    # order, but a split/dividend adjusted backtest series can quote far below
    # a dollar, where a one-cent tick would inject hundreds of bps of fake
    # slippage.  Callers using an adjusted series pass a finer tick.
    price_tick: Decimal = Decimal("0.01")
    liquidity_reference_usd: Decimal = Decimal("50000000")
    impact_coefficient_bps: Decimal = Decimal("10")
    borrow_fee_default_annual: Decimal = Decimal("0.03")
    borrow_fee_accrual_days: int = 360
    margin_interest_annual: Decimal = Decimal("0.075")

    # -- spread and impact ---------------------------------------------------

    def half_spread_bps_for(self, adv_usd: Decimal) -> Decimal:
        """Wider half-spread for less liquid names, clipped to 5-35 bps."""
        adv = _dec(adv_usd)
        reference = self.liquidity_reference_usd
        if adv <= 0 or reference <= 0:
            return self.max_half_spread_bps
        liquidity = min(Decimal("1.00"), adv / reference)
        base = self.half_spread_bps
        extra = (self.max_half_spread_bps - base) * (Decimal("1.00") - liquidity)
        return base + extra

    def impact_bps(self, participation: Decimal) -> Decimal:
        """Square-root market impact in bps for a fraction of daily volume."""
        p = max(Decimal("0.00"), min(Decimal("1.00"), _dec(participation)))
        return self.impact_coefficient_bps * Decimal(str(math.sqrt(float(p))))

    def execution_price(
        self,
        reference_price: Decimal,
        *,
        is_buy: bool,
        shares: int,
        adv_usd: Decimal,
    ) -> Decimal:
        """Fill price including half-spread and impact, rounded to the cent."""
        reference = _dec(reference_price)
        if reference <= 0:
            return Decimal("0.00")
        notional = reference * Decimal(max(0, int(shares)))
        participation = (
            notional / _dec(adv_usd) if _dec(adv_usd) > 0 else Decimal("0.00")
        )
        total_bps = self.half_spread_bps_for(adv_usd) + self.impact_bps(participation)
        adjustment = reference * total_bps * BPS
        price = reference + adjustment if is_buy else reference - adjustment
        tick = _dec(self.price_tick)
        if tick > 0:
            steps = (price / tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            return max(tick, steps * tick)
        return max(
            Decimal("0.000001"),
            price.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP),
        )

    # -- explicit fees -------------------------------------------------------

    def commission(self, shares: int) -> Decimal:
        shares = max(0, int(shares))
        if shares == 0:
            return Decimal("0.00")
        per_share = self.commission_per_share * Decimal(shares)
        return _quantize_money(max(self.min_commission, per_share))

    def regulatory_fees(self, *, shares: int, price: Decimal) -> Decimal:
        """SEC + TAF, charged on sales (including opening short sales)."""
        shares = max(0, int(shares))
        if shares == 0:
            return Decimal("0.00")
        proceeds = _dec(price) * Decimal(shares)
        sec_fee = proceeds * self.sec_fee_rate
        taf = min(self.finra_taf_cap, self.finra_taf_per_share * Decimal(shares))
        return _quantize_money(sec_fee + taf)

    # -- carry ---------------------------------------------------------------

    def borrow_fee(
        self, short_notional: Decimal, calendar_days: int, annual_rate: Optional[Decimal] = None
    ) -> Decimal:
        rate = _dec(annual_rate) if annual_rate is not None else self.borrow_fee_default_annual
        notional = max(Decimal("0.00"), _dec(short_notional))
        days = max(0, int(calendar_days))
        if notional <= 0 or days == 0 or rate <= 0:
            return Decimal("0.00")
        return _quantize_money(
            notional * rate * Decimal(days) / Decimal(self.borrow_fee_accrual_days)
        )

    def margin_interest(self, debit_balance: Decimal, calendar_days: int) -> Decimal:
        debit = max(Decimal("0.00"), _dec(debit_balance))
        days = max(0, int(calendar_days))
        if debit <= 0 or days == 0:
            return Decimal("0.00")
        return _quantize_money(
            debit
            * self.margin_interest_annual
            * Decimal(days)
            / Decimal(self.borrow_fee_accrual_days)
        )

    def volume_cap(self, volume: int, max_participation: Decimal) -> int:
        """Maximum whole shares tradable in one session."""
        shares = int(max(0, int(volume)) * float(_dec(max_participation)))
        return max(0, shares)


__all__ = ["CostModel"]
