from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from django.db import models
from django.utils import timezone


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
    sync_status = models.CharField(max_length=50, default="OK")
    is_active = models.BooleanField(default=True)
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
        return sum((p.current_value for p in self.positions.filter(quantity__gt=0)), Decimal("0.00"))

    @property
    def is_paper_broker(self) -> bool:
        if not self.snaptrade_account_id:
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
        try:
            from trading.models import TradingSignal
            TradingSignal.objects.all().delete()
        except Exception:
            pass

        try:
            import os
            from django.conf import settings
            snapshot_path = settings.BASE_DIR / "saved_portfolio_snapshot.json"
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
                    from trading.models import TradingSignal
                    TradingSignal.objects.all().delete()
                except Exception:
                    pass
                try:
                    import os
                    from django.conf import settings
                    snapshot_path = settings.BASE_DIR / "saved_portfolio_snapshot.json"
                    if os.path.exists(snapshot_path):
                        os.remove(snapshot_path)
                except Exception:
                    pass
                if self.snaptrade_user_id:
                    try:
                        from trading.services.snaptrade_client import get_trading_executor
                        executor = get_trading_executor()
                        other_ports = Portfolio.objects.filter(
                            snaptrade_user_id=self.snaptrade_user_id,
                            is_active=True
                        ).exclude(id=self.id)
                        if not other_ports.exists():
                            executor.snaptrade.authentication.delete_snap_trade_user(user_id=self.snaptrade_user_id)
                    except Exception:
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
    quantity = models.IntegerField(default=0)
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

    class Meta:
        db_table = "positions"
        unique_together = ("portfolio", "stock")
        ordering = ["-current_value"]

    from decimal import Decimal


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


    def add_shares(self, quantity, price):
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity > 0:
            total_cost = (Decimal(str(self.quantity)) * self.average_cost) + (qty * prc)
            total_shares = Decimal(str(self.quantity)) + qty
            self.average_cost = total_cost / total_shares
        else:
            self.average_cost = prc

        self.quantity = int(Decimal(str(self.quantity)) + qty)
        self.update_current_value(prc)


    def remove_shares(self, quantity, price):
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity <= 0:
            return Decimal("0")

        actual_removed = min(qty, Decimal(str(self.quantity)))
        if actual_removed >= self.quantity:
            self.quantity = 0
            self.average_cost = Decimal('0')
            self.current_value = Decimal('0')
            self.unrealized_pnl = Decimal('0')
            self.unrealized_pnl_percent = Decimal('0')
        else:
            self.quantity = int(Decimal(str(self.quantity)) - actual_removed)
            self.update_current_value(prc)
        return actual_removed


    def open_short(self, quantity, price):
        """Open or add to an authorized short position (quantity becomes negative)."""
        qty = Decimal(str(quantity))
        prc = Decimal(str(price))

        if self.quantity < 0:
            current_abs = Decimal(str(abs(self.quantity)))
            total_cost = (current_abs * self.average_cost) + (qty * prc)
            total_shares = current_abs + qty
            self.average_cost = total_cost / total_shares
            self.quantity = -int(total_shares)
        else:
            self.average_cost = prc
            self.quantity = -int(qty)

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
            self.quantity = 0
            self.average_cost = Decimal('0')
            self.current_value = Decimal('0')
            self.unrealized_pnl = Decimal('0')
            self.unrealized_pnl_percent = Decimal('0')
        else:
            self.quantity = -int(current_abs - actual_covered)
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

    portfolio = models.ForeignKey(
        Portfolio, on_delete=models.CASCADE, related_name="trades"
    )
    stock = models.ForeignKey("trading.Stock", on_delete=models.CASCADE)
    trade_type = models.CharField(max_length=4, choices=TRADE_TYPES)
    order_type = models.CharField(
        max_length=20, choices=ORDER_TYPE_CHOICES, default="MARKET", db_index=True
    )
    quantity = models.IntegerField()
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
    filled_quantity = models.IntegerField(default=0)
    filled_price = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    order_value = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING")
    external_order_id = models.CharField(max_length=100, blank=True)
    snaptrade_order_id = models.CharField(max_length=100, blank=True)
    commission = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    error_message = models.TextField(blank=True)
    is_settled = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Flag indicating whether trade shares and cash have already been applied to portfolio positions."
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    filled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trades"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["portfolio", "status"]),
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["order_type", "status"]),
        ]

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
            trade.update_position()
            return trade

        filled_trade = execute_atomic_with_retry(_record_worker)
        if filled_trade:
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

        nominal_price = price or limit_price or stop_price or stock.latest_close_price or Decimal("100.00")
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

    def update_position(self):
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
            position, _ = Position.objects.select_for_update().get_or_create(
                portfolio=portfolio,
                stock=self.stock,
                defaults={"quantity": 0, "average_cost": Decimal("0")},
            )

            if tt == "BUY":
                if position.quantity < 0:
                    # Buy to cover short position
                    actual_covered = position.cover_short(qty, price)
                    position.save()
                    cost_of_cover = actual_covered * price
                    portfolio.current_cash = max(Decimal("0"), portfolio.current_cash - (cost_of_cover + comm))
                else:
                    # Long position purchase
                    position.add_shares(qty, price)
                    position.save()
                    portfolio.current_cash = max(Decimal("0"), portfolio.current_cash - (trade_cost + comm))
            elif tt == "SELL":
                is_short_authorized = getattr(self, "is_short_authorized", False) or (self.error_message and "[SHORT]" in self.error_message)
                if position.quantity > 0:
                    # Standard long liquidation
                    actual_sold = position.remove_shares(qty, price)
                    position.save()
                    actual_proceeds = Decimal(str(actual_sold)) * Decimal(str(price))
                    portfolio.current_cash += max(Decimal("0"), actual_proceeds - comm)
                elif position.quantity < 0 or is_short_authorized:
                    # Authorized short sale
                    position.open_short(qty, price)
                    position.save()
                    portfolio.current_cash += max(Decimal("0"), trade_cost - comm)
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

            self.is_settled = True
            if self.pk:
                Trade.objects.filter(pk=self.pk).update(is_settled=True)

            # Sync caller's in-memory instance
            self.portfolio.current_cash = portfolio.current_cash
            self.portfolio.total_value = portfolio.total_value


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

    class Meta:
        db_table = "performance_metrics"
        unique_together = ("portfolio", "date")
        ordering = ["-date"]
        indexes = [
            models.Index(fields=["portfolio", "date"]),
        ]


from django.db.models.signals import post_delete
from django.dispatch import receiver


@receiver(post_delete, sender=Portfolio)
def clear_signals_on_portfolio_delete(sender, instance, **kwargs):
    try:
        from trading.models import TradingSignal
        TradingSignal.objects.filter(is_executed=False).delete()
    except Exception:
        pass
