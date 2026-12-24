"""Research-only multi-slot equity allocator.

Neither live engine (V8, V10.1) dispatches to it.  This module keeps the
experimental five-core plus twenty-active rotation sleeve available for
backtests and research, but the daemon never dispatches to it: a legacy
``slot_mode="multi_slot"`` row is reset to ``v10_single`` before planning.

Selection uses the existing momentum-score table.  There is no new data feed and
no network call: if the table has no usable scores or prices, the engine returns
``ready: False`` and the caller refuses to trade.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Set

from django.utils import timezone

from portfolio.models import Portfolio
from trading.models import MomentumScore, PriceData, Stock, SystemSettings
from trading.services.engine_v10 import ASSET_TICKERS

CASH_CUSHION = Decimal("0.95")
DEFAULT_SLOT_WEIGHT = 0.04


def _as_int(value: Any, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _latest_prices(stock_ids: Sequence[int]) -> Dict[int, Decimal]:
    """Latest usable close per stock, preferring the last two weeks."""

    if not stock_ids:
        return {}
    cutoff = timezone.now().date() - timedelta(days=14)
    prices: Dict[int, Decimal] = {}
    for sid, close in (
        PriceData.objects.filter(stock_id__in=stock_ids, date__gte=cutoff)
        .order_by("stock_id", "-date")
        .values_list("stock_id", "close")
    ):
        if sid not in prices and close and close > 0:
            prices[sid] = close
    missing = [sid for sid in stock_ids if sid not in prices]
    if missing:
        for sid, close in (
            PriceData.objects.filter(stock_id__in=missing)
            .order_by("stock_id", "-date")
            .values_list("stock_id", "close")
        ):
            if sid not in prices and close and close > 0:
                prices[sid] = close
    return prices


class MultiSlotEngine:
    """5 long-term core + 20 active equity slots, equal-weight and cash-capped."""

    def __init__(
        self,
        portfolio: Optional[Portfolio] = None,
        settings: Optional[SystemSettings] = None,
    ):
        self.portfolio = portfolio
        self.settings = settings or SystemSettings.get_settings()

    def _not_ready(self, message: str) -> Dict[str, Any]:
        return {
            "ready": False,
            "message": message,
            "strategy": "MULTI_SLOT",
            "mode": "multi_slot",
            "regime": "MULTI_SLOT",
            "holdings": "",
            "targets": [],
            "allocations": {},
            "equity": Decimal("0.00"),
            "as_of": None,
            "notes": (),
        }

    def plan(self) -> Dict[str, Any]:
        if self.portfolio is None:
            return self._not_ready("multi-slot engine has no portfolio")

        core_slots = max(1, _as_int(getattr(self.settings, "core_slots", 5), 5))
        active_slots = max(1, _as_int(getattr(self.settings, "active_slots", 20), 20))
        core_keep_rank = max(core_slots, _as_int(getattr(self.settings, "core_keep_rank", 10), 10))
        active_keep_rank = max(active_slots, _as_int(getattr(self.settings, "active_keep_rank", 40), 40))
        active_max_changes = max(0, _as_int(getattr(self.settings, "active_max_changes", 5), 5))
        active_min_hold_days = max(0, _as_int(getattr(self.settings, "active_min_hold_days", 3), 3))

        latest = (
            MomentumScore.objects.order_by("-calculation_date")
            .values_list("calculation_date", flat=True)
            .first()
        )
        if latest is None:
            return self._not_ready("no momentum scores available for multi-slot selection")
        if (timezone.now().date() - latest).days > 7:
            return self._not_ready(
                f"momentum scores are stale ({latest}); run update_momentum_scores"
            )

        scores = list(
            MomentumScore.objects.filter(
                calculation_date=latest,
                stock__is_active=True,
                momentum_score__gt=0,
            )
            .select_related("stock")
            .order_by("-momentum_score")
        )
        scores = [s for s in scores if s.stock.ticker.upper() not in ASSET_TICKERS]
        if not scores:
            return self._not_ready("no positive momentum scores outside the V10 ETF basket")

        rank = {score.stock_id: idx + 1 for idx, score in enumerate(scores)}
        prices = _latest_prices([score.stock_id for score in scores])

        held = {
            pos.stock_id: pos
            for pos in self.portfolio.positions.filter(quantity__gt=0).select_related("stock")
        }

        core: List[Stock] = []
        core_ids: Set[int] = set()
        for sid, pos in held.items():
            if pos.is_long_term and rank.get(sid, 10**9) <= core_keep_rank and sid in prices:
                core.append(pos.stock)
                core_ids.add(sid)
        for score in scores:
            if len(core) >= core_slots:
                break
            if score.stock_id in core_ids or score.stock_id not in prices:
                continue
            core.append(score.stock)
            core_ids.add(score.stock_id)
        core.sort(key=lambda stock: rank.get(stock.id, 10**9))
        core = core[:core_slots]
        core_ids = {stock.id for stock in core}

        active: List[Stock] = []
        active_ids: Set[int] = set()
        now = timezone.now()
        held_active_positions = [
            pos for pos in held.values() if not pos.is_long_term
        ]
        for sid, pos in held.items():
            if pos.is_long_term or sid in core_ids:
                continue
            rank_val = rank.get(sid)
            held_days = (now - pos.created_at).days if pos.created_at else 10**6
            if rank_val is not None and sid in prices:
                if rank_val <= active_keep_rank or held_days < active_min_hold_days:
                    active.append(pos.stock)
                    active_ids.add(sid)

        active.sort(key=lambda stock: rank.get(stock.id, 10**9))
        active = active[:active_slots]
        active_ids = {stock.id for stock in active}

        # Cap replacements, not the initial fill.  A flat book gets its full
        # active sleeve; an existing book only swaps up to active_max_changes.
        new_quota = (
            active_slots
            if not held_active_positions
            else min(active_slots - len(active), active_max_changes)
        )
        new_additions = 0
        for score in scores:
            if len(active) >= active_slots or new_additions >= new_quota:
                break
            if score.stock_id in core_ids or score.stock_id in active_ids:
                continue
            if score.stock_id not in prices:
                continue
            active.append(score.stock)
            active_ids.add(score.stock_id)
            new_additions += 1

        if not core and not active:
            return self._not_ready("multi-slot selection produced no priced candidates")

        equity = self.portfolio.calculate_total_value()
        if equity <= 0:
            return self._not_ready("portfolio equity is zero")

        total_slots = core_slots + active_slots
        configured_max = Decimal(str(getattr(self.settings, "slot_max_weight", DEFAULT_SLOT_WEIGHT) or DEFAULT_SLOT_WEIGHT))
        slot_weight = min(configured_max, CASH_CUSHION / Decimal(total_slots))
        budget = equity * CASH_CUSHION

        allocations: Dict[Stock, int] = {}
        targets: List[Dict[str, Any]] = []
        for stock in core + active:
            price = prices.get(stock.id)
            if not price or price <= 0:
                continue
            notional = min(equity * slot_weight, budget)
            quantity = int(notional / price)
            if quantity <= 0:
                continue
            allocations[stock] = quantity
            budget -= Decimal(quantity) * price
            targets.append(
                {
                    "ticker": stock.ticker,
                    "weight": float(slot_weight),
                    "quantity": quantity,
                    "price": float(price),
                    "slot": "core" if stock.id in core_ids else "active",
                }
            )

        if not allocations:
            return self._not_ready("cannot afford one share of any multi-slot candidate")

        selected_ids = {stock.id for stock in allocations}
        for pos in self.portfolio.positions.exclude(quantity=0).select_related("stock"):
            if pos.stock_id not in selected_ids:
                allocations[pos.stock] = 0

        holdings = f"{len(core)} core / {len(active)} active"
        return {
            "ready": True,
            "message": f"Multi-Slot 5+20: target {holdings}",
            "strategy": "MULTI_SLOT",
            "mode": "multi_slot",
            "regime": "MULTI_SLOT",
            "holdings": holdings,
            "targets": targets,
            "allocations": allocations,
            "equity": equity,
            "as_of": latest,
            "notes": ("multi_slot", f"score_date={latest.isoformat()}"),
            "weight_gross": round(sum(t["weight"] for t in targets), 4),
            "core_ids": sorted(core_ids),
            "active_ids": sorted(active_ids),
            "score_date": latest.isoformat(),
        }


def is_multi_slot_enabled(settings: Optional[SystemSettings] = None) -> bool:
    """True only for a legacy research row; never a live-strategy dispatch."""

    cfg = settings or SystemSettings.get_settings()
    return str(getattr(cfg, "slot_mode", "v10_single")).lower() == "multi_slot"


__all__ = ["CASH_CUSHION", "MultiSlotEngine", "is_multi_slot_enabled"]
