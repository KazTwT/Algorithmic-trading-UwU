from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.db import models
from django.utils import timezone


#: Ceiling for a new paper book's starting cash.  ``initial_cash`` is
#: ``max_digits=15``; a larger value overflows the column and raises
#: ``InvalidOperation`` the next time the book is read, bricking every page
#: that touches it.  Anything past this is a typo or a probe.
MAX_PAPER_CASH = Decimal("100000000")

#: ``Portfolio.name`` is a 100-char column.  A longer name saves on SQLite and
#: raises ``DataError`` on Postgres, so every write path trims to this width.
PORTFOLIO_NAME_MAX = 100


def trim_portfolio_name(name: str) -> str:
    """Trim a posted book name to the ``Portfolio.name`` column width."""
    return (name or "").strip()[:PORTFOLIO_NAME_MAX]


def unique_portfolio_name(name: str, exclude_pk: int | None = None) -> str:
    """Trim ``name`` to the column width and add a short suffix when taken."""
    name = trim_portfolio_name(name)
    taken = Portfolio.objects.filter(name=name)
    if exclude_pk is not None:
        taken = taken.exclude(pk=exclude_pk)
    if taken.exists():
        suffix = f" ({uuid.uuid4().hex[:4].upper()})"
        name = name[: PORTFOLIO_NAME_MAX - len(suffix)] + suffix
    return name


class Portfolio(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    initial_cash = models.DecimalField(max_digits=15, decimal_places=2)
    current_cash = models.DecimalField(max_digits=15, decimal_places=2)
    total_value = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    snaptrade_user_id = models.CharField(max_length=100, blank=True)
    snaptrade_account_id = models.CharField(max_length=100, blank=True)
    snaptrade_user_secret = models.CharField(max_length=200, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    broker_total_equity = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    broker_buying_power = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    # Explicit broker environment reported by the adapter.  Null means the
    # broker has not answered yet, so the legacy name/description heuristic is
    # used as a fallback.
    broker_is_paper = models.BooleanField(null=True, blank=True)
    sync_status = models.CharField(max_length=50, default="OK")
    # Why the last broker sync was partial.  Persisted (not only an in-memory
    # attribute) so a restart still explains a PARTIAL book; the health probe
    # exposes only its presence, never the raw text.
    broker_sync_error = models.TextField(blank=True, default="")
    # Last sync *attempt* (successful or not), so a failed attempt is not
    # indistinguishable from "never attempted" after a restart.
    last_sync_attempt_at = models.DateTimeField(null=True, blank=True)
    last_sync_attempt_ok = models.BooleanField(null=True, blank=True)
    last_sync_attempt_error = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)
    # The operator who owns this book.  Null = a legacy book created before
    # owners existed; it stays visible to every operator so nothing vanishes.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="portfolios",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "portfolios"
        ordering = ["name"]

    def calculate_total_value(self, positions=None):
        if positions is not None:
            positions_value = sum(
                p.current_value for p in positions if p.quantity != 0
            )
        else:
            positions_value = sum(
                position.current_value for position in self.positions.exclude(quantity=0)
            )
        computed_total = self.current_cash + positions_value

        # If live broker total equity is synced, prioritize the broker's ground truth net equity
        if self.snaptrade_account_id and self.broker_total_equity is not None and self.broker_total_equity > Decimal("0"):
            self.total_value = self.broker_total_equity
        else:
            self.total_value = computed_total
        return self.total_value

    @property
    def total_holdings_value(self) -> Decimal:
        return sum((Decimal(str(abs(p.quantity))) * Decimal(str(p.current_price or p.average_cost)) for p in self.positions.exclude(quantity=0)), Decimal("0.00"))

    @property
    def margin_debit(self) -> Decimal:
        """Returns open Reg T margin debit balance ($D = max(0, -Cash))."""
        return max(Decimal("0.00"), -self.current_cash) if self.current_cash is not None else Decimal("0.00")

    def update_current_prices(self):
        """Marks all open positions to market using the latest stock close price (Resolves BAL-05)."""
        for pos in self.positions.exclude(quantity=0).select_related("stock"):
            latest_price = pos.stock.latest_close_price
            if latest_price and latest_price > Decimal("0"):
                pos.update_current_value(latest_price)
                pos.save(update_fields=["current_price", "current_value", "unrealized_pnl", "unrealized_pnl_percent"])
        return self.calculate_total_value()

    @property
    def is_paper_broker(self) -> bool:
        # The adapter's explicit answer is authoritative.  The old name /
        # description guessing stays only as a compatibility fallback for
        # portfolios that have not synced since this field was added.
        if self.broker_is_paper is not None:
            return bool(self.broker_is_paper)
        if not self.snaptrade_account_id:
            return True
        uid = (self.snaptrade_user_id or "").lower()
        aid = (self.snaptrade_account_id or "").lower()
        if uid.startswith("mock") or uid.startswith("test") or aid.startswith("00000000") or aid.startswith("mock"):
            return True
        desc = (self.description or "").lower()
        name = (self.name or "").lower()
        import re
        if "paper" in desc or "paper" in name or "pa3" in desc or "pa3" in name or "(pa" in desc:
            return True
        if re.search(r"\bpa[0-9a-z]*\b", desc) or re.search(r"\bpa[0-9a-z]*\b", name):
            return True
        return False

    def get_current_positions(self):
        return self.positions.exclude(quantity=0).select_related("stock")

    def delete(self, *args, **kwargs):
        # TradingSignal has no portfolio FK: it is the one global strategy
        # queue.  Deleting/deactivating one portfolio must not wipe the queue
        # that other active portfolios still execute.
        try:
            import os
            from django.conf import settings
            snapshot_path = settings.DATA_DIR / "saved_portfolio_snapshot.json"
            if os.path.exists(snapshot_path):
                os.remove(snapshot_path)
        except Exception:
            pass

        try:
            from django.core.cache import cache
            cache.delete("sidebar_active_portfolios")
        except Exception:
            pass

        # Cleanup SnapTrade account / user if connected
        if self.snaptrade_user_id:
            try:
                from trading.services.snaptrade_client import get_trading_executor
                executor = get_trading_executor()

                # Try disabling/deleting connection for this account if user_secret exists
                if self.snaptrade_user_secret and hasattr(executor.snaptrade, "connections"):
                    try:
                        auths_resp = executor.snaptrade.connections.list_brokerage_authorizations(
                            user_id=self.snaptrade_user_id,
                            user_secret=self.snaptrade_user_secret,
                        )
                        auths = auths_resp.body if hasattr(auths_resp, "body") else auths_resp
                        if isinstance(auths, list):
                            for auth in auths:
                                auth_id = getattr(auth, "id", None) or (auth.get("id") if isinstance(auth, dict) else None)
                                if auth_id:
                                    try:
                                        executor.snaptrade.connections.disable_brokerage_authorization(
                                            authorization_id=str(auth_id),
                                            user_id=self.snaptrade_user_id,
                                            user_secret=self.snaptrade_user_secret,
                                        )
                                    except Exception:
                                        pass
                    except Exception:
                        pass

                other_ports = Portfolio.objects.filter(
                    snaptrade_user_id=self.snaptrade_user_id,
                    is_active=True
                ).exclude(id=self.id)
                if not other_ports.exists():
                    executor.snaptrade.authentication.delete_snap_trade_user(user_id=self.snaptrade_user_id)
            except Exception:
                pass
        return super().delete(*args, **kwargs)

    def save(self, *args, **kwargs):
        if self.pk:
            old_inst = Portfolio.objects.filter(pk=self.pk).values("is_active").first()
            if old_inst and old_inst["is_active"] and not self.is_active:
                try:
                    import os
                    from django.conf import settings
                    snapshot_path = settings.DATA_DIR / "saved_portfolio_snapshot.json"
                    if os.path.exists(snapshot_path):
                        os.remove(snapshot_path)
                except Exception:
                    pass
                # Soft-deactivation must NEVER permanently delete broker user registrations/tokens (Resolves BAL-07)
                pass
        super().save(*args, **kwargs)
        try:
            from django.core.cache import cache
            cache.delete("sidebar_active_portfolios")
        except Exception:
            pass

class Position(models.Model):
    portfolio = models.ForeignKey(
        Portfolio, on_delete=models.CASCADE, related_name="positions"
    )
    stock = models.ForeignKey("trading.Stock", on_delete=models.CASCADE)
    # Brokers allow fractional share positions.  Storing integer quantities
    # rounded 0.4 down to zero and 1.6 up to two, silently corrupting the book
    # and any sizing derived from it.
    quantity = models.DecimalField(max_digits=18, decimal_places=6, default=0)
    average_cost = models.DecimalField(max_digits=12, decimal_places=4, default=0)
    current_price = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    current_value = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    unrealized_pnl = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    unrealized_pnl_percent = models.DecimalField(
        max_digits=8, decimal_places=4, default=0
    )
    last_updated = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)
    tranches = models.JSONField(default=list, blank=True)
    # Legacy sleeve flag. The live V8 cycle never sets it.
    is_long_term = models.BooleanField(default=False)

    class Meta:
        db_table = "positions"
        unique_together = ("portfolio", "stock")
        ordering = ["-current_value"]

    from decimal import Decimal, ROUND_HALF_UP


    def update_current_value(self, current_price=None):
        if current_price is not None:
            self.current_price = Decimal(str(current_price))

        if self.current_price and self.quantity != 0:
            if self.quantity > 0:
                # Long position
                qty = Decimal(str(self.quantity))
                self.current_value = qty * self.current_price
                cost_basis = qty * self.average_cost
                self.unrealized_pnl = self.current_value - cost_basis

                if cost_basis > 0:
                    raw_pct = (self.unrealized_pnl / cost_basis) * Decimal('100')
                    self.unrealized_pnl_percent = Decimal(str(round(max(min(float(raw_pct), 9999.9999), -9999.9999), 4)))
                else:
                    self.unrealized_pnl_percent = Decimal('0.0000')
            else:
                # Short position (quantity < 0)
                qty = Decimal(str(abs(self.quantity)))
                liability = qty * self.current_price
                cost_basis = qty * self.average_cost
                # Gain when market drops below short entry price
                self.unrealized_pnl = cost_basis - liability
                # Current value on balance sheet is negative liability obligation
                self.current_value = -liability

                if cost_basis > 0:
                    raw_pct = (self.unrealized_pnl / cost_basis) * Decimal('100')
                    self.unrealized_pnl_percent = Decimal(str(round(max(min(float(raw_pct), 9999.9999), -9999.9999), 4)))
                else:
                    self.unrealized_pnl_percent = Decimal('0.0000')
        else:
            self.current_value = Decimal('0.00')
            self.unrealized_pnl = Decimal('0.00')
            self.unrealized_pnl_percent = Decimal('0.0000')


    def get_tranches(self) -> List[Dict[str, Any]]:
        """Returns the list of active tranches for this position (supports longs and shorts, Resolves PYR-06)."""
        if not self.tranches and self.quantity != 0 and self.average_cost > 0:
            cur_p = self.current_price or self.average_cost
            base_tranche = {
                "index": 1,
                "quantity": float(abs(self.quantity)),
                "entry_price": str(self.average_cost),
                "peak_price": str(cur_p),
                "trough_price": str(cur_p),
                "chandelier_stop": None,
                "created_at": self.created_at.isoformat() if getattr(self, "created_at", None) else timezone.now().isoformat(),
            }
            return [base_tranche]
        return list(self.tranches or [])

    def add_tranche(
        self,
        quantity: int,
        entry_price: Decimal,
        chandelier_stop: Optional[Decimal] = None,
        peak_price: Optional[Decimal] = None,
        trough_price: Optional[Decimal] = None,
    ) -> Dict[str, Any]:
        """
        Adds a new pyramiding tranche to the position with independent peak, trough, and Chandelier stop tracking.
        Prepares for R2 pyramiding and top-down de-leveraging (supports both long adds and short pyramiding, Resolves PYR-03).
        """
        tranches = self.get_tranches()
        next_idx = len(tranches) + 1
        entry_p = Decimal(str(entry_price))
        peak_p = Decimal(str(peak_price or entry_price))
        trough_p = Decimal(str(trough_price or entry_price))
        stop_p = Decimal(str(chandelier_stop)) if chandelier_stop is not None else None

        tranche_entry = {
            "index": next_idx,
            "quantity": int(quantity),
            "entry_price": str(entry_p),
            "peak_price": str(peak_p),
            "trough_price": str(trough_p),
            "chandelier_stop": str(stop_p) if stop_p is not None else None,
            "created_at": timezone.now().isoformat(),
        }
        tranches.append(tranche_entry)
        self.tranches = tranches

        if self.quantity < 0:
            self.open_short(abs(quantity), entry_p)
        else:
            self.add_shares(abs(quantity), entry_p)
        return tranche_entry

    def remove_top_tranche(self, current_price: Decimal) -> Optional[Dict[str, Any]]:
        """
        De-levers the top (most recent) tranche during top-down de-leveraging.
        Recalculates average_cost = sum(N_i * P_i) / sum(N_i) across remaining tranches (Resolves PYR-04).
        """
        tranches = self.get_tranches()
        if not tranches or len(tranches) <= 1:
            return None

        removed = tranches.pop()
        self.tranches = tranches

        rem_qty = sum(Decimal(str(t["quantity"])) for t in tranches)
        rem_cost = sum(Decimal(str(t["quantity"])) * Decimal(str(t["entry_price"])) for t in tranches)
        is_short = self.quantity < 0
        if rem_qty > 0:
            self.average_cost = (rem_cost / rem_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            self.quantity = -int(rem_qty) if is_short else int(rem_qty)
        else:
            self.quantity = 0
            self.average_cost = Decimal("0.00")
        self.update_current_value(current_price)
        return removed

    def update_tranche_peak(self, index: int, peak_price: Decimal) -> None:
        """Updates peak price for a specific tranche."""
        tranches = self.get_tranches()
        for t in tranches:
            if t.get("index") == index:
                cur_peak = Decimal(str(t.get("peak_price", "0")))
                if peak_price > cur_peak:
                    t["peak_price"] = str(peak_price)
        self.tranches = tranches

    def update_tranche_trough(self, index: int, trough_price: Decimal) -> None:
        """Updates trough price for a specific tranche in a short position (ratchets DOWN)."""
        tranches = self.get_tranches()
        for t in tranches:
            if t.get("index") == index:
                cur_trough = Decimal(str(t.get("trough_price") or t.get("entry_price") or "999999.99"))
                if Decimal(str(trough_price)) < cur_trough:
                    t["trough_price"] = str(trough_price)
        self.tranches = tranches

    @property
    def initial_entry_price(self) -> Decimal:
        """Returns initial breakdown price P_0 for short or initial entry price P_0 for long."""
        tranches = self.get_tranches()
        if tranches and len(tranches) > 0:
            return Decimal(str(tranches[0].get("entry_price", self.average_cost)))
        return Decimal(str(self.average_cost))

    def update_tranche_stop(self, index: int, chandelier_stop: Decimal) -> None:
        """Updates Chandelier trailing ratchet stop for a specific tranche."""
        tranches = self.get_tranches()
        for t in tranches:
            if t.get("index") == index:
                t["chandelier_stop"] = str(chandelier_stop)
        self.tranches = tranches

    def add_shares(self, quantity, price):
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity > 0:
            total_cost = (Decimal(str(self.quantity)) * self.average_cost) + (qty * prc)
            total_shares = Decimal(str(self.quantity)) + qty
            self.average_cost = (total_cost / total_shares).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        else:
            self.average_cost = prc.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

        self.quantity = (
            Decimal(str(self.quantity)) + qty
        ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        self.update_current_value(prc)

    def remove_shares(self, quantity, price):
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity <= 0:
            return Decimal("0")

        actual_removed = min(qty, Decimal(str(self.quantity)))
        if actual_removed >= Decimal(str(self.quantity)):
            self.quantity = Decimal("0")
            self.average_cost = Decimal('0')
            self.current_value = Decimal('0')
            self.unrealized_pnl = Decimal('0')
            self.unrealized_pnl_percent = Decimal('0')
            self.tranches = []
        else:
            self.quantity = (
                Decimal(str(self.quantity)) - actual_removed
            ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            # Top-down de-leveraging of tranches: LIFO tranche reduction (Resolves TST-02)
            if self.tranches:
                to_remove = actual_removed
                while to_remove > 0 and self.tranches:
                    top = self.tranches[-1]
                    top_qty = Decimal(str(top.get("quantity", 0)))
                    if top_qty <= to_remove:
                        self.tranches.pop()
                        to_remove -= top_qty
                    else:
                        top["quantity"] = float(top_qty - to_remove)
                        to_remove = Decimal("0")
                if self.tranches:
                    rem_qty = sum(Decimal(str(t["quantity"])) for t in self.tranches)
                    rem_cost = sum(Decimal(str(t["quantity"])) * Decimal(str(t["entry_price"])) for t in self.tranches)
                    if rem_qty > 0:
                        self.average_cost = (rem_cost / rem_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            self.update_current_value(prc)
        return actual_removed


    def open_short(self, quantity, price):
        """Open or add to an authorized short position (quantity becomes negative)."""
        qty = abs(Decimal(str(quantity)))
        prc = Decimal(str(price))

        if self.quantity < 0:
            current_abs = Decimal(str(abs(self.quantity)))
            total_cost = (current_abs * self.average_cost) + (qty * prc)
            total_shares = current_abs + qty
            self.average_cost = (total_cost / total_shares).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            self.quantity = -total_shares.quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )
        else:
            self.average_cost = prc.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            self.quantity = -qty.quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP
            )

        self.update_current_value(prc)


    def cover_short(self, quantity, price):
        """Cover (buy back) all or part of an open short position."""
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity >= 0:
            return Decimal("0")

        current_abs = Decimal(str(abs(self.quantity)))
        actual_covered = min(qty, current_abs)

        if actual_covered >= current_abs:
            self.quantity = Decimal("0")
            self.average_cost = Decimal('0')
            self.current_value = Decimal('0')
            self.unrealized_pnl = Decimal('0')
            self.unrealized_pnl_percent = Decimal('0')
            self.tranches = []
        else:
            self.quantity = -(
                current_abs - actual_covered
            ).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            # Top-down de-leveraging of short tranches: LIFO tranche reduction (symmetric with remove_shares)
            if self.tranches:
                to_remove = actual_covered
                while to_remove > 0 and self.tranches:
                    top = self.tranches[-1]
                    top_qty = Decimal(str(top.get("quantity", 0)))
                    if top_qty <= to_remove:
                        self.tranches.pop()
                        to_remove -= top_qty
                    else:
                        top["quantity"] = float(top_qty - to_remove)
                        to_remove = Decimal("0")
                if self.tranches:
                    rem_qty = sum(Decimal(str(t["quantity"])) for t in self.tranches)
                    rem_cost = sum(Decimal(str(t["quantity"])) * Decimal(str(t["entry_price"])) for t in self.tranches)
                    if rem_qty > 0:
                        self.average_cost = (rem_cost / rem_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            self.update_current_value(prc)

        return actual_covered


class Trade(models.Model):
    TRADE_TYPES = [
        ("BUY", "Buy"),
        ("SELL", "Sell"),
    ]

    ORDER_TYPE_CHOICES = [
        ("MARKET", "Market"),
        ("LIMIT", "Limit"),
        ("STOP", "Stop"),
        ("STOP_LIMIT", "Stop Limit"),
        ("TRAILING_STOP", "Trailing Stop"),
    ]

    TIME_IN_FORCE_CHOICES = [
        ("DAY", "Day"),
        ("GTC", "Good 'Til Cancelled"),
        ("IOC", "Immediate or Cancel"),
        ("FOK", "Fill or Kill"),
    ]

    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("SUBMITTED", "Submitted"),
        ("TRIGGERED", "Triggered"),
        ("FILLED", "Filled"),
        ("PARTIALLY_FILLED", "Partially Filled"),
        ("CANCELLED", "Cancelled"),
        ("REJECTED", "Rejected"),
        ("EXPIRED", "Expired"),
    ]

    SOURCE_CHOICES = [
        ("manual", "Manual order"),
        # Retired engines: kept so historical rows keep their provenance, but
        # neither can be selected or run any more.
        ("v10", "Legacy automated (retired)"),
        ("v8", "V8 automated"),
        ("v9", "V9 automated (paper candidate)"),
        ("multi_slot", "Legacy automated (retired)"),
        ("risk", "Risk exit"),
    ]

    portfolio = models.ForeignKey(
        Portfolio, on_delete=models.CASCADE, related_name="trades"
    )
    stock = models.ForeignKey("trading.Stock", on_delete=models.CASCADE)
    trade_type = models.CharField(max_length=4, choices=TRADE_TYPES)
    order_type = models.CharField(
        max_length=20, choices=ORDER_TYPE_CHOICES, default="MARKET", db_index=True
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=6)
    price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    limit_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    stop_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    trail_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    trail_amount = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    peak_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Watermark peak high (or trough low for short covers) for trailing stop orders.",
    )
    time_in_force = models.CharField(
        max_length=10, choices=TIME_IN_FORCE_CHOICES, default="DAY"
    )
    parent_trade = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="child_trades",
    )
    filled_quantity = models.DecimalField(
        max_digits=18, decimal_places=6, default=0
    )
    filled_price = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    order_value = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING")
    source = models.CharField(
        max_length=20, choices=SOURCE_CHOICES, default="manual", db_index=True
    )
    external_order_id = models.CharField(max_length=100, blank=True)
    snaptrade_order_id = models.CharField(max_length=100, blank=True)
    commission = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    error_message = models.TextField(blank=True)
    is_settled = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Flag indicating whether trade shares and cash have already been applied to portfolio positions."
    )
    is_overnight = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "True for a guarded 23/5 night-session order. These are "
            "limit-only, never bracket/OCO, and are cancelled at 20:30 ET."
        ),
    )
    # -- execution quality (realized slippage) ------------------------------
    # The V8 decision is made at a completed RTH close and executed at the
    # next open.  These columns record the three prices that make the hidden
    # cost measurable instead of guessed:
    #
    #   decision_reference_price -> the RTH close the signal used (or the
    #                               submit-time quote, explicitly labelled),
    #   submit_reference_price   -> the limit/market reference sent to broker,
    #   filled_price             -> the broker's actual average fill.
    #
    # ``slippage_bps`` is NULL when no reference exists.  It is never 0 as a
    # placeholder: an unmeasured fill is reported as "unknown".
    decision_reference_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text=(
            "Price the signal decided against (normally the verified RTH "
            "close). Null when the reference was not available."
        ),
    )
    decision_reference_source = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text=(
            "Provenance of decision_reference_price: rth_close, "
            "submit_quote, or blank/unknown."
        ),
    )
    submit_reference_price = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text=(
            "Limit price (or market reference) sent to the broker at submit "
            "time. Null when the router could not record one."
        ),
    )
    decision_slippage_bps = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Side-aware fill-vs-decision-reference slippage in basis points.",
    )
    submit_slippage_bps = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Side-aware fill-vs-submit-reference slippage in basis points.",
    )
    slippage_bps = models.DecimalField(
        max_digits=12,
        decimal_places=4,
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "Primary realized slippage in basis points. Positive is cost. "
            "Null means unknown (no reference), never zero."
        ),
    )
    slippage_source = models.CharField(
        max_length=16,
        blank=True,
        default="",
        help_text="Which reference produced slippage_bps: decision, submit, or unknown.",
    )
    slippage_session = models.CharField(
        max_length=16,
        blank=True,
        default="",
        db_index=True,
        help_text="Session window the fill belongs to: regular or overnight.",
    )
    slippage_alerted = models.BooleanField(
        default=False,
        help_text="True once a cap-breach alert was emitted for this fill.",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    filled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "trades"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["portfolio", "status"]),
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["order_type", "status"]),
        ]

    def save(self, *args, **kwargs):
        if (not self.order_value or self.order_value <= Decimal("0")) and self.quantity:
            eff_p = self.filled_price or self.price or self.limit_price or Decimal("0")
            if eff_p > Decimal("0"):
                self.order_value = (Decimal(str(self.quantity)) * eff_p).quantize(Decimal("0.01"))
                update_fields = kwargs.get("update_fields")
                if update_fields is not None and "order_value" not in update_fields:
                    kwargs["update_fields"] = list(update_fields) + ["order_value"]
        if self.error_message:
            # Broker/driver text can embed credentials.  Redact at the single
            # persistence boundary so every caller (paper fills, broker
            # reconciliation, OCO expiry, manual cancel) is covered.
            from trading.services.redaction import redact_secrets

            redacted = redact_secrets(self.error_message)
            if redacted != self.error_message:
                self.error_message = redacted
                update_fields = kwargs.get("update_fields")
                if update_fields is not None and "error_message" not in update_fields:
                    kwargs["update_fields"] = list(update_fields) + ["error_message"]
        super().save(*args, **kwargs)

    @property
    def source_label(self) -> str:
        return dict(self.SOURCE_CHOICES).get(self.source, "Manual order")

    @classmethod
    def record_filled_trade(
        cls,
        portfolio,
        stock,
        trade_type: str,
        quantity: int,
        price: Decimal,
        external_order_id: str = "",
        commission: Decimal = Decimal("0"),
        is_short_authorized: bool = False,
        error_message: str = "",
        order_type: str = "MARKET",
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        parent_trade: Optional["Trade"] = None,
        enforce_cash: bool = False,
    ) -> "Trade":
        """
        Atomically records a filled trade and immediately synchronizes the portfolio position and cash ledger.
        Guarantees that Trade creation, Position updates, and Portfolio balances commit atomically
        without SQLite lock timeouts.
        """
        from trading.services.db_concurrency import execute_atomic_with_retry

        order_val = Decimal(str(quantity)) * Decimal(str(price))
        ext_id = external_order_id or f"ORD-{uuid.uuid4().hex[:8].upper()}"
        if is_short_authorized:
            if not error_message or "[SHORT]" not in error_message:
                error_message = f"[SHORT] {error_message}".strip()

        def _record_worker():
            trade = cls(
                portfolio=portfolio,
                stock=stock,
                trade_type=trade_type.upper().strip(),
                order_type=order_type.upper().strip() if order_type else "MARKET",
                quantity=quantity,
                price=price,
                limit_price=limit_price,
                stop_price=stop_price,
                trail_percent=trail_percent,
                trail_amount=trail_amount,
                peak_price=price,
                time_in_force=time_in_force,
                parent_trade=parent_trade,
                order_value=order_val,
                filled_quantity=quantity,
                filled_price=price,
                status="FILLED",
                external_order_id=ext_id,
                commission=commission,
                error_message=error_message,
                filled_at=timezone.now(),
            )
            if is_short_authorized:
                trade.is_short_authorized = True
            trade.save()
            trade.update_position(enforce_cash=enforce_cash)
            TradeFill.objects.create(
                trade=trade,
                timestamp=timezone.now(),
                fill_price=price,
                fill_quantity=quantity,
                commission=commission,
                external_fill_id=ext_id,
            )
            return trade

        filled_trade = execute_atomic_with_retry(_record_worker)
        if filled_trade:
            try:
                from trading.services.trade_audit_logger import append_trade_audit_log
                append_trade_audit_log(
                    trade_id=filled_trade.id,
                    ticker=stock.ticker,
                    action=filled_trade.trade_type,
                    quantity=filled_trade.filled_quantity or filled_trade.quantity,
                    fill_price=filled_trade.filled_price or filled_trade.price,
                    order_type=filled_trade.order_type,
                    broker_order_id=filled_trade.external_order_id or filled_trade.snaptrade_order_id,
                    portfolio_id=portfolio.id if portfolio else None,
                )
            except Exception:
                pass
            try:
                from trading.services.notification_service import get_notification_publisher
                get_notification_publisher().publish_trade(filled_trade)
            except Exception:
                pass
        return filled_trade

    @classmethod
    def create_pending_order(
        cls,
        portfolio,
        stock,
        trade_type: str,
        quantity: int,
        order_type: str = "LIMIT",
        price: Optional[Decimal] = None,
        limit_price: Optional[Decimal] = None,
        stop_price: Optional[Decimal] = None,
        trail_percent: Optional[Decimal] = None,
        trail_amount: Optional[Decimal] = None,
        time_in_force: str = "DAY",
        is_short_authorized: bool = False,
        parent_trade: Optional["Trade"] = None,
        external_order_id: str = "",
        snaptrade_order_id: str = "",
        error_message: str = "",
    ) -> "Trade":
        """
        Creates an open pending order in the order book (Limit, Stop, StopLimit, TrailingStop).
        Initializes peak/trough watermarks for trailing stop tracking.
        """
        from trading.services.db_concurrency import execute_atomic_with_retry

        nominal_price = price or limit_price or stop_price or stock.latest_close_price
        if nominal_price is None or nominal_price <= 0:
            raise ValueError(
                f"Cannot create a pending order for {stock.ticker} without a usable market price."
            )
        order_val = Decimal(str(quantity)) * Decimal(str(nominal_price))
        ext_id = external_order_id or f"ORD-{uuid.uuid4().hex[:8].upper()}"
        if is_short_authorized:
            if not error_message or "[SHORT]" not in error_message:
                error_message = f"[SHORT] {error_message}".strip()

        def _create_worker():
            trade = cls(
                portfolio=portfolio,
                stock=stock,
                trade_type=trade_type.upper().strip(),
                order_type=order_type.upper().strip(),
                quantity=quantity,
                price=nominal_price,
                limit_price=limit_price,
                stop_price=stop_price,
                trail_percent=trail_percent,
                trail_amount=trail_amount,
                peak_price=nominal_price,
                time_in_force=time_in_force,
                parent_trade=parent_trade,
                order_value=order_val,
                status="PENDING",
                external_order_id=ext_id,
                snaptrade_order_id=snaptrade_order_id,
                error_message=error_message,
                submitted_at=timezone.now(),
            )
            if is_short_authorized:
                trade.is_short_authorized = True
            trade.save()
            return trade

        return execute_atomic_with_retry(_create_worker)

    def update_position(self, enforce_cash: bool = False):
        """Update portfolio position and cash balances when a trade is filled."""
        qty = self.filled_quantity or self.quantity
        if qty <= 0:
            return

        price = self.filled_price or self.price or Decimal("0")
        comm = self.commission or Decimal("0")
        trade_cost = Decimal(str(qty)) * Decimal(str(price))
        tt = (self.trade_type or "").strip().upper()

        from trading.services.db_concurrency import atomic_transaction

        with atomic_transaction():
            # Guarantee Idempotency: skip if already settled
            if self.pk:
                current_trade = Trade.objects.select_for_update().get(pk=self.pk)
                if current_trade.is_settled:
                    return
            elif getattr(self, "is_settled", False):
                return

            # Refresh portfolio and position inside locked transaction to prevent lost updates
            portfolio = Portfolio.objects.select_for_update().get(pk=self.portfolio_id)
            if (
                enforce_cash
                and tt == "BUY"
                and not getattr(self, "is_short_authorized", False)
                and portfolio.current_cash < (trade_cost + comm)
            ):
                # The pre-trade risk check may have read cash before a
                # concurrent fill committed.  The locked row is authoritative.
                raise ValueError(
                    "Insufficient settled cash for this paper fill: "
                    f"need {trade_cost + comm}, available {portfolio.current_cash}."
                )
            position, _ = Position.objects.select_for_update().get_or_create(
                portfolio=portfolio,
                stock=self.stock,
                defaults={"quantity": 0, "average_cost": Decimal("0")},
            )

            if tt == "BUY":
                if position.quantity < 0:
                    current_short_qty = Decimal(str(abs(position.quantity)))
                    if qty > current_short_qty:
                        # Position flip: Short-to-Long (Resolves FLAW-01)
                        covered_qty = current_short_qty
                        long_qty = qty - current_short_qty
                        position.cover_short(covered_qty, price)
                        position.add_shares(long_qty, price)
                        cost_total = (qty * price) + comm
                        portfolio.current_cash -= cost_total
                    else:
                        actual_covered = position.cover_short(qty, price)
                        cost_of_cover = (actual_covered * price) + comm
                        portfolio.current_cash -= cost_of_cover
                    position.save()
                else:
                    # Long position purchase
                    position.add_shares(qty, price)
                    position.save()
                    portfolio.current_cash -= (trade_cost + comm)
            elif tt == "SELL":
                is_short_authorized = getattr(self, "is_short_authorized", False) or (self.error_message and "[SHORT]" in str(self.error_message))
                if position.quantity > 0:
                    current_long_qty = Decimal(str(position.quantity))
                    if qty > current_long_qty and is_short_authorized:
                        # Position flip: Long-to-Short (Resolves FLAW-01)
                        sold_qty = current_long_qty
                        short_qty = qty - current_long_qty
                        position.remove_shares(sold_qty, price)
                        position.open_short(short_qty, price)
                        position.save()
                        proceeds_total = (qty * price) - comm
                        portfolio.current_cash += proceeds_total
                    else:
                        actual_sold = position.remove_shares(qty, price)
                        position.save()
                        actual_proceeds = (Decimal(str(actual_sold)) * Decimal(str(price))) - comm
                        portfolio.current_cash += actual_proceeds
                elif position.quantity < 0 or is_short_authorized:
                    # Authorized short sale
                    position.open_short(qty, price)
                    position.save()
                    portfolio.current_cash += (trade_cost - comm)
                else:
                    # Unauthorized short sell attempt! Blocked.
                    import logging
                    logger = logging.getLogger(__name__)
                    logger.warning(
                        f"[RISK CONTROL] Blocked unauthorized short sell: Portfolio '{portfolio.name}' owns 0 shares "
                        f"of {self.stock.ticker}. Sell trade {self.id} rejected."
                    )
                    self.status = "REJECTED"
                    self.error_message = f"Unauthorized short sell blocked: 0 shares of {self.stock.ticker} owned."
                    self.save(update_fields=["status", "error_message"])
                    return

            portfolio.calculate_total_value()
            portfolio.save(update_fields=["current_cash", "total_value", "updated_at"])
            try:
                EquitySnapshot.maybe_record_snapshot(
                    portfolio, source="trade_fill"
                )
            except Exception:
                pass

            self.is_settled = True
            if self.pk:
                Trade.objects.filter(pk=self.pk).update(is_settled=True)

            # Sync caller's in-memory instance
            self.portfolio.current_cash = portfolio.current_cash
            self.portfolio.total_value = portfolio.total_value

    def ensure_fill_record(
        self,
        *,
        fill_quantity=None,
        fill_price=None,
        commission=Decimal("0.00"),
        external_fill_id: str = "",
        exchange: str = "",
        raw_response=None,
    ):
        """Create the granular fill row for a broker-imported FILLED trade.

        Broker sync historically created/reconciled ``Trade`` rows directly,
        bypassing ``record_filled_trade``.  Without a ``TradeFill`` the hash
        audit never emits ``FILL_EXECUTED`` and offline replay reports the
        trade with zero fills.  Idempotent: one broker fill per trade.
        """
        if self.status != "FILLED" or not self.pk:
            return None
        if self.fills.exists():
            return None

        qty = fill_quantity if fill_quantity is not None else (
            self.filled_quantity or self.quantity
        )
        price = fill_price if fill_price is not None else (
            self.filled_price or self.price or self.limit_price or self.stop_price
        )
        try:
            qty = Decimal(str(qty))
            price = Decimal(str(price))
            commission = Decimal(str(commission or "0.00"))
        except Exception:
            return None
        if qty <= 0 or price <= 0:
            return None

        return TradeFill.record_fill(
            trade=self,
            fill_price=price,
            fill_quantity=qty,
            commission=commission,
            exchange=exchange or "",
            external_fill_id=external_fill_id or "",
            raw_response=raw_response or {},
        )


class PerformanceMetric(models.Model):
    portfolio = models.ForeignKey(
        Portfolio, on_delete=models.CASCADE, related_name="performance_metrics"
    )
    date = models.DateField()
    total_value = models.DecimalField(max_digits=15, decimal_places=2)
    cash_value = models.DecimalField(max_digits=15, decimal_places=2)
    positions_value = models.DecimalField(max_digits=15, decimal_places=2)
    daily_return = models.DecimalField(
        max_digits=8, decimal_places=6, null=True, blank=True
    )
    cumulative_return = models.DecimalField(
        max_digits=8, decimal_places=6, null=True, blank=True
    )
    total_trades = models.IntegerField(default=0)
    winning_trades = models.IntegerField(default=0)
    losing_trades = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    @classmethod
    def record_daily(cls, portfolio, when=None):
        """Create/update the daily baseline row used by the circuit breaker.

        Nothing used to write this table, so a live account had no previous-day
        value and the daily-drawdown breaker could never trip.  The autotrader
        calls this each cycle; later cycles on the same day refresh the row.
        """
        from trading.services.market_calendar import get_eastern_time, is_trading_day

        day = when or get_eastern_time().date()
        if not is_trading_day(day):
            return None
        total_value = portfolio.calculate_total_value()
        positions_value = sum(
            (p.current_value for p in portfolio.positions.exclude(quantity=0)),
            Decimal("0.00"),
        )
        metric, _created = cls.objects.update_or_create(
            portfolio=portfolio,
            date=day,
            defaults={
                "total_value": total_value,
                "cash_value": portfolio.current_cash,
                "positions_value": positions_value,
            },
        )
        return metric

    class Meta:
        db_table = "performance_metrics"
        unique_together = ("portfolio", "date")
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["portfolio", "date"]),
        ]


class EquitySnapshot(models.Model):
    """Continuous high-resolution equity curve snapshots for real-time risk, drawdown, and recovery."""
    portfolio = models.ForeignKey(
        Portfolio, on_delete=models.CASCADE, related_name="equity_snapshots"
    )
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    total_equity = models.DecimalField(max_digits=15, decimal_places=2)
    cash_balance = models.DecimalField(max_digits=15, decimal_places=2)
    positions_value = models.DecimalField(max_digits=15, decimal_places=2)
    margin_debit = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))
    buying_power = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    unrealized_pnl = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))
    realized_pnl = models.DecimalField(max_digits=15, decimal_places=2, default=Decimal("0.00"))
    drawdown_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    source = models.CharField(max_length=50, default="system")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "equity_snapshots"
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["portfolio", "-timestamp"]),
        ]

    def __str__(self):
        return f"[{self.timestamp:%Y-%m-%d %H:%M:%S}] {self.portfolio.name} Equity: ${self.total_equity:,.2f} (Source: {self.source})"

    SNAPSHOT_MIN_INTERVAL_SECONDS = 60
    SNAPSHOT_RETENTION_DAYS = 90
    #: Rows written by the broker-history backfill.  They are daily, low
    #: resolution and the only long curve the desk hero has, so the retention
    #: prune keeps them instead of trimming the history back to a quarter.
    BACKFILL_SOURCE = "backfill"

    @classmethod
    def maybe_record_snapshot(
        cls,
        portfolio: Portfolio,
        source: str = "system",
        metadata: Optional[Dict[str, Any]] = None,
        min_interval_seconds: int = SNAPSHOT_MIN_INTERVAL_SECONDS,
    ) -> Optional["EquitySnapshot"]:
        """Write at most one snapshot per interval instead of one per fill.

        The equity curve does not need fill-level resolution, and each write
        previously ran a full-table MAX.  Repeated fills now reuse the recent
        snapshot; the (portfolio, -timestamp) index makes the check cheap.
        """
        latest = (
            cls.objects.filter(portfolio=portfolio)
            .order_by("-timestamp")
            .first()
        )
        if latest is not None:
            age = (timezone.now() - latest.timestamp).total_seconds()
            if age < min_interval_seconds:
                return latest
        return cls.record_snapshot(portfolio, source=source, metadata=metadata)

    @classmethod
    def record_snapshot(
        cls,
        portfolio: Portfolio,
        source: str = "system",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> "EquitySnapshot":
        from trading.services.db_concurrency import execute_atomic_with_retry

        def _worker():
            total_val = portfolio.calculate_total_value()
            holdings = portfolio.total_holdings_value
            margin_deb = portfolio.margin_debit
            unrealized = sum((p.unrealized_pnl for p in portfolio.positions.all()), Decimal("0.00"))

            # Carry the high-watermark forward from the newest snapshot
            # instead of scanning the whole table for MAX(total_equity).
            latest = (
                cls.objects.filter(portfolio=portfolio)
                .order_by("-timestamp")
                .first()
            )
            prev_peak = Decimal("0.00")
            if latest is not None:
                latest_meta = latest.metadata or {}
                if "peak_equity" in latest_meta:
                    prev_peak = Decimal(str(latest_meta["peak_equity"] or 0))
                else:
                    # Legacy snapshots predate the carried peak.  Fall back to
                    # the historical maximum once so a drawdown is not reset.
                    legacy_max = cls.objects.filter(
                        portfolio=portfolio
                    ).aggregate(models.Max("total_equity"))["total_equity__max"]
                    prev_peak = Decimal(str(legacy_max or 0))
                prev_peak = max(prev_peak, latest.total_equity)
            peak = max(prev_peak, total_val)
            drawdown = Decimal("0.00")
            if peak > Decimal("0.00") and total_val < peak:
                drawdown = ((peak - total_val) / peak * Decimal("100.00")).quantize(Decimal("0.01"))

            snapshot_meta = dict(metadata or {})
            snapshot_meta["peak_equity"] = str(peak)
            snapshot = cls.objects.create(
                portfolio=portfolio,
                timestamp=timezone.now(),
                total_equity=total_val,
                cash_balance=portfolio.current_cash,
                positions_value=holdings,
                margin_debit=margin_deb,
                buying_power=portfolio.broker_buying_power,
                unrealized_pnl=unrealized,
                drawdown_pct=drawdown,
                source=source,
                metadata=snapshot_meta,
            )
            # Bounded retention: keep roughly a quarter of the curve.  The
            # broker-history backfill is exempt: it is daily, not fill-level,
            # and pruning it would delete the only long curve the hero has.
            cutoff = timezone.now() - timedelta(
                days=cls.SNAPSHOT_RETENTION_DAYS
            )
            cls.objects.filter(
                portfolio=portfolio, timestamp__lt=cutoff
            ).exclude(source=cls.BACKFILL_SOURCE).delete()
            return snapshot

        return execute_atomic_with_retry(_worker)


class TradeFill(models.Model):
    """Granular execution slice for partial and complete order fills."""
    trade = models.ForeignKey(Trade, on_delete=models.CASCADE, related_name="fills")
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    fill_price = models.DecimalField(max_digits=12, decimal_places=4)
    fill_quantity = models.DecimalField(max_digits=18, decimal_places=6)
    commission = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    liquidity = models.CharField(max_length=20, default="TAKER")
    exchange = models.CharField(max_length=50, blank=True)
    external_fill_id = models.CharField(max_length=100, blank=True)
    raw_response = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "trade_fills"
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["trade", "-timestamp"]),
        ]

    def __str__(self):
        return f"Fill #{self.id} for Trade #{self.trade_id}: {self.fill_quantity} @ {self.fill_price}"

    @classmethod
    def record_fill(
        cls,
        trade: Trade,
        fill_price: Decimal,
        fill_quantity: int,
        commission: Decimal = Decimal("0.00"),
        liquidity: str = "TAKER",
        exchange: str = "",
        external_fill_id: str = "",
        raw_response: Optional[Dict[str, Any]] = None,
    ) -> "TradeFill":
        from trading.services.db_concurrency import execute_atomic_with_retry

        def _worker():
            return cls.objects.create(
                trade=trade,
                timestamp=timezone.now(),
                fill_price=fill_price,
                fill_quantity=fill_quantity,
                commission=commission,
                liquidity=liquidity,
                exchange=exchange,
                external_fill_id=external_fill_id,
                raw_response=raw_response or {},
            )

        return execute_atomic_with_retry(_worker)


try:
    import trading.services.audit_logger  # noqa: F401 (Registers automatic trade execution audit signal hooks)
except Exception:
    pass


