from django.conf import settings
from django.db import models
from django.utils import timezone
import logging
import threading
from datetime import timedelta
from decimal import Decimal


# Per-request memo for ``SystemSettings.get_settings()``.  ``active`` is only
# set by the request_started signal (see trading.apps), so code outside a
# request (tests, management commands, the autotrader thread) never reads it.
_settings_memo = threading.local()

# Per-request memo for ``market_regime.get_display_regime()``.  It lives here
# rather than in market_regime so the request_started handler can arm it
# without importing numpy on every worker's first request.
_display_regime_memo = threading.local()


class Stock(models.Model):
    ticker = models.CharField(max_length=10, unique=True, db_index=True)
    name = models.CharField(max_length=255, blank=True)
    sector = models.CharField(max_length=100, blank=True)
    market_cap = models.BigIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.ticker} - {self.name or self.ticker}"

    @property
    def symbol(self) -> str:
        """Alias for ticker for compatibility with SnapTrade/broker integrations."""
        return self.ticker

    @property
    def company_name(self) -> str:
        """Alias for name."""
        return self.name or self.ticker

    @property
    def formatted_market_cap(self) -> str:
        if self.market_cap and self.market_cap > 0:
            mc = float(self.market_cap)
            if mc >= 1e12:
                return f"${mc / 1e12:.2f}T"
            elif mc >= 1e9:
                return f"${mc / 1e9:.2f}B"
            elif mc >= 1e6:
                return f"${mc / 1e6:.2f}M"
            return f"${mc:,.0f}"
        if self.ticker in ("SPY", "SPCX", "KORU", "QQQ", "TQQQ", "QLD", "BIL", "IWM", "DIA", "VTI"):
            return "ETF Fund"
        # Never invent a market cap for a ticker that has no real metadata.
        return "—"


    @property
    def latest_close_price(self):
        if hasattr(self, "_cached_latest_close"):
            return self._cached_latest_close
        latest = self.price_data.order_by("-date").first()
        self._cached_latest_close = latest.close if latest else None
        return self._cached_latest_close

    @latest_close_price.setter
    def latest_close_price(self, value):
        self._cached_latest_close = value


class PriceData(models.Model):
    # Where a daily bar came from.  V10.1's edge is defined on regular-session
    # (09:30-16:00 ET) closes, so a bar that was aggregated from the 23/5 night
    # session, pre/post market, or an unfinished intraday window must never be
    # handed to the strategy as a daily close.  Rows written by the legacy
    # daily feeds predate this field and keep ``unknown``; the engine treats
    # those as RTH only for dates before the 23/5 launch (2026-12-06).
    SESSION_UNKNOWN = "unknown"
    SESSION_RTH = "rth"
    SESSION_EXTENDED = "extended"
    SESSION_OVERNIGHT = "overnight"
    SESSION_PARTIAL = "partial"
    SESSION_CHOICES = [
        (SESSION_RTH, "Regular session (09:30-16:00 ET)"),
        (SESSION_EXTENDED, "Pre/post market only"),
        (SESSION_OVERNIGHT, "23/5 night session"),
        (SESSION_PARTIAL, "Unfinished intraday bar"),
        (SESSION_UNKNOWN, "Unknown provenance (legacy row)"),
    ]

    stock = models.ForeignKey(
        Stock, on_delete=models.CASCADE, related_name="price_data"
    )
    date = models.DateField(db_index=True)
    open_price = models.DecimalField(max_digits=12, decimal_places=4)
    high = models.DecimalField(max_digits=12, decimal_places=4)
    low = models.DecimalField(max_digits=12, decimal_places=4)
    close = models.DecimalField(max_digits=12, decimal_places=4)
    volume = models.BigIntegerField()
    adjusted_close = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True
    )
    session_kind = models.CharField(
        max_length=16,
        choices=SESSION_CHOICES,
        default=SESSION_UNKNOWN,
        db_index=True,
        help_text=(
            "Session the bar was aggregated from. Only an rth bar is a daily "
            "close for Strategy V10.1."
        ),
    )
    close_minute_et = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Minutes after midnight ET at which the bar closed (960 = 16:00, "
            "780 = 13:00 early close). Null when the legacy feed did not "
            "record it."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trading_pricedata"
        indexes = [
            models.Index(fields=["stock", "-date"]),
            models.Index(fields=["stock", "date"]),
        ]
        unique_together = ("stock", "date")


class IndexMembership(models.Model):
    """One index-membership window for a ticker (the V8 survivorship mask).

    ``data/refs/membership.csv`` says which names were in the index between
    ``start_date`` and ``end_date``.  The V8 backtest masks the cross-section
    with it so a name that was not yet listed (or had already been removed)
    cannot be picked.  The live engine reads the same mask out of this table so
    the wired-in replay is the one the published headline was measured on.
    """

    ticker = models.CharField(max_length=16, db_index=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)

    class Meta:
        db_table = "trading_indexmembership"
        unique_together = ("ticker", "start_date")

    def __str__(self):
        return f"{self.ticker} {self.start_date}..{self.end_date or 'open'}"


class MomentumScore(models.Model):
    stock = models.ForeignKey(
        Stock, on_delete=models.CASCADE, related_name="momentum_scores"
    )
    calculation_date = models.DateField(db_index=True)
    momentum_score = models.DecimalField(max_digits=10, decimal_places=6)
    rank = models.IntegerField(null=True, blank=True)
    quintile = models.IntegerField(null=True, blank=True)
    is_top_quintile = models.BooleanField(default=False)
    period_start = models.DateField()
    period_end = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["stock", "calculation_date"],
                name="uniq_momentum_stock_date",
            ),
        ]

    @classmethod
    def calculate_quintiles_for_date(cls, calculation_date=None):
        if calculation_date is None:
            calculation_date = timezone.now().date()

        # Get all momentum scores for the calculation date
        scores = list(
            cls.objects.filter(calculation_date=calculation_date).order_by(
                "-momentum_score"
            )
        )

        if not scores:
            return

        total_stocks = len(scores)
        quintile_size = total_stocks // 5

        # Update quintiles and rankings
        for i, score in enumerate(scores):
            score.rank = i + 1
            quintile = min(5, (i // quintile_size) + 1) if quintile_size > 0 else 1
            score.quintile = quintile
            score.is_top_quintile = score.quintile == 1

        cls.objects.bulk_update(scores, ["rank", "quintile", "is_top_quintile"])


class TradingSignal(models.Model):
    SIGNAL_TYPES = [
        ("BUY", "Buy"),
        ("SELL", "Sell"),
        ("HOLD", "Hold"),
    ]

    stock = models.ForeignKey(
        Stock, on_delete=models.CASCADE, related_name="trading_signals"
    )
    signal_date = models.DateField(db_index=True)
    signal_type = models.CharField(max_length=4, choices=SIGNAL_TYPES)
    momentum_score = models.ForeignKey(
        MomentumScore, on_delete=models.CASCADE, null=True
    )
    target_quantity = models.IntegerField(null=True, blank=True)
    target_value = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    order_type = models.CharField(
        max_length=20,
        default="MARKET",
        choices=[
            ("MARKET", "Market"),
            ("LIMIT", "Limit"),
            ("STOP", "Stop"),
            ("STOP_LIMIT", "Stop Limit"),
            ("TRAILING_STOP", "Trailing Stop"),
        ],
    )
    limit_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    stop_price = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    trail_percent = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    time_in_force = models.CharField(max_length=10, default="DAY")
    reason = models.TextField(blank=True)
    is_executed = models.BooleanField(default=False)
    executed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "trading_signals"
        ordering = ["-signal_date", "-created_at"]
        indexes = [
            models.Index(fields=["signal_date", "signal_type"]),
            models.Index(fields=["is_executed"]),
        ]

    @property
    def display_score(self):
        if hasattr(self, "_display_score"):
            return self._display_score
        try:
            if self.momentum_score_id and self.momentum_score:
                return getattr(self.momentum_score, "momentum_score", 75)
        except Exception:
            pass
        return 75

    @display_score.setter
    def display_score(self, value):
        self._display_score = value


class RebalanceEvent(models.Model):
    date = models.DateField(db_index=True)
    total_stocks_analyzed = models.IntegerField()
    buy_signals_generated = models.IntegerField()
    sell_signals_generated = models.IntegerField()
    total_portfolio_value = models.DecimalField(
        max_digits=15, decimal_places=2, null=True, blank=True
    )
    execution_status = models.CharField(
        max_length=20,
        choices=[
            ("PENDING", "Pending"),
            ("IN_PROGRESS", "In Progress"),
            ("COMPLETED", "Completed"),
            ("FAILED", "Failed"),
        ],
        default="PENDING",
    )
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)


class SystemSettings(models.Model):
    """Global system configuration for quant trading, position sizing, auto-execution, and risk rules."""
    # V10.1 was retired on 2026-12-25.  V8 is the only engine that can be
    # selected; the field keeps its CharField shape so the historical rows and
    # the migration trail stay readable.
    STRATEGY_CHOICES = [
        ("v8", "Strategy V8 (Cross-Sectional Momentum)"),
    ]

    EXECUTION_MODE_CHOICES = [
        ("paper", "Paper / Simulated Ledger (Zero-risk testing)"),
        ("broker", "Live Brokerage (SnapTrade / Alpaca connected account)"),
    ]

    SLOT_MODE_CHOICES = [
        ("v10_single", "Strategy V10.1 (single leveraged ETF)"),
        ("multi_slot", "Multi-Slot (5 core + 20 active equities)"),
    ]

    slot_mode = models.CharField(
        max_length=20, choices=SLOT_MODE_CHOICES, default="v10_single",
        help_text="V10.1 single-fund rotation (default) or the opt-in 5+20 equity slot allocator."
    )
    core_slots = models.PositiveSmallIntegerField(
        default=5,
        help_text="Long-term core slots held through regime changes in multi-slot mode."
    )
    active_slots = models.PositiveSmallIntegerField(
        default=20,
        help_text="Active rotation slots in multi-slot mode."
    )
    slot_max_weight = models.DecimalField(
        max_digits=6, decimal_places=4, default=Decimal("0.0400"),
        help_text="Maximum fraction of equity per slot (0.04 = 4%). Hard-capped at 95% / total slots."
    )
    core_keep_rank = models.PositiveSmallIntegerField(
        default=10,
        help_text="Keep an existing core holding while it stays inside this momentum rank."
    )
    active_keep_rank = models.PositiveSmallIntegerField(
        default=40,
        help_text="Keep an existing active holding while it stays inside this momentum rank."
    )
    active_min_hold_days = models.PositiveSmallIntegerField(
        default=3,
        help_text="Minimum hold before an active slot can be rotated out."
    )
    active_max_changes = models.PositiveSmallIntegerField(
        default=5,
        help_text="Maximum new active slots opened per rebalance (turnover guard)."
    )

    max_capital_per_stock = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("300000.00"),
        help_text="Hard dollar cap per single stock position to eliminate concentration risk."
    )
    max_signals = models.IntegerField(
        default=10,
        help_text="Maximum number of active buy signals to generate per cycle."
    )
    strategy = models.CharField(
        max_length=50, choices=STRATEGY_CHOICES, default="v8",
        help_text="Active engine. V8 (cross-sectional momentum) is the only selectable strategy."
    )
    developer_mode = models.BooleanField(
        default=False,
        help_text="Developer Mode enabled for experimental features and debugging."
    )
    auto_trading_enabled = models.BooleanField(
        default=False,
        help_text="Master switch to automatically generate and execute trades at periodic intervals."
    )
    execution_interval_minutes = models.IntegerField(
        default=15,
        help_text="Interval in minutes between automated signal refresh and trade executions."
    )
    rapid_fire_enabled = models.BooleanField(
        default=False,
        help_text="Continuous rapid-fire loop for real-time risk reactions."
    )
    rapid_fire_interval_seconds = models.IntegerField(
        default=3,
        help_text="Interval in seconds between rapid-fire risk checks."
    )
    rapid_fire_mode = models.CharField(
        max_length=20,
        default="hybrid",
        choices=[
            ("hybrid", "Hybrid (WebSockets with Async Polling fallback)"),
            ("polling", "Async Polling Only"),
            ("websocket", "WebSockets Streaming Only"),
        ],
        help_text="Real-time data transport for rapid-fire execution engine."
    )
    execution_mode = models.CharField(
        max_length=20, choices=EXECUTION_MODE_CHOICES, default="broker",
        help_text="Order destination: paper simulation ledger or live broker integration."
    )
    target_portfolio = models.ForeignKey(
        "portfolio.Portfolio", on_delete=models.SET_NULL, null=True, blank=True, related_name="auto_trading_settings",
        help_text="Selected portfolio account for automated trading execution."
    )
    stop_loss_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("4.50"),
        help_text="Stop-loss percentage to exit losing positions immediately (e.g. 4.50%)."
    )
    profit_target_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("12.00"),
        help_text="Take-profit percentage target to lock in gains on winning positions (e.g. 12.00%)."
    )
    trailing_stop_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("3.50"),
        help_text="Trailing stop percentage below peak price to protect profits."
    )
    auto_unpend_signals = models.BooleanField(
        default=True,
        help_text="Automatically cancel/unpend pending signals if market conditions change."
    )
    market_hours_only = models.BooleanField(
        default=True,
        help_text="Restrict automated order execution to official US equity market hours (9:30 AM - 4:00 PM ET). Prevents off-hours order accumulation."
    )
    OVERNIGHT_MODE_CHOICES = [
        ("off", "Off (regular session only)"),
        ("exits_only", "Exits only (risk reduction before 09:30)"),
        ("guarded", "Guarded (entries and exits 20:00-20:30 ET)"),
        (
            "guarded_entries",
            "Guarded entries (buy the drift; rotation sells at 09:30)",
        ),
    ]
    overnight_execution_mode = models.CharField(
        max_length=16,
        choices=OVERNIGHT_MODE_CHOICES,
        default="off",
        help_text=(
            "23/5 guarded execution policy. Off by default; 'guarded' submits "
            "limit-only day orders in the 20:00-20:30 ET window with strict "
            "price/spread/top-of-book gates, then cancels at 20:30 and re-arms "
            "for the 09:30 regular session. 'guarded_entries' additionally "
            "defers every non-risk rotation SELL to 09:30 while still allowing "
            "guarded BUY legs and wide-cap RISK_OFF exits."
        ),
    )
    overnight_entry_tolerance_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.50"),
        help_text="Maximum entry limit premium over the last verified RTH close, in percent.",
    )
    overnight_exit_tolerance_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("2.00"),
        help_text="Maximum exit limit discount to the last verified RTH close, in percent.",
    )
    overnight_max_spread_bps = models.PositiveSmallIntegerField(
        default=75,
        help_text="Maximum quoted bid/ask spread for an overnight entry, in basis points.",
    )
    overnight_exit_max_spread_bps = models.PositiveSmallIntegerField(
        default=300,
        help_text="Maximum quoted bid/ask spread for an overnight risk exit, in basis points.",
    )
    slippage_alert_cap_bps = models.PositiveSmallIntegerField(
        default=25,
        help_text=(
            "Realized execution slippage above this many basis points logs an "
            "execution-quality alert. Default 25 bps; this does not change "
            "V10.1 signal, sizing, or the 23/5 policy defaults."
        ),
    )
    low_bandwidth_mode = models.BooleanField(
        default=True,
        help_text="Aggressively prioritize local SQLite cached data to minimize internet and API consumption."
    )

    # Risk Guardrail & Circuit Breaker Configurations
    circuit_breaker_drawdown_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("10.00"),
        help_text=(
            "Single-day drawdown percentage that halts all BUY orders "
            "(default 10.00%).  Sized for the leveraged books: the V8 "
            "headline series has 2.05% daily vol, so 5% was a 2.4-sigma day "
            "(34 of 2260 sessions) while 10% is 4.9-sigma (2 of 2260)."
        )
    )
    circuit_breaker_triggered = models.BooleanField(
        default=False,
        help_text="Flag indicating if the hard circuit breaker is currently tripped."
    )
    circuit_breaker_triggered_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Timestamp when circuit breaker was tripped."
    )
    kill_switch_active = models.BooleanField(
        default=False,
        help_text="Master emergency kill-switch halting all order emission immediately."
    )
    kill_switch_reason = models.TextField(
        blank=True,
        help_text="Reason why the kill-switch was activated."
    )
    kill_switch_activated_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Timestamp when the kill-switch was engaged."
    )
    max_portfolio_margin_ratio = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("1.00"),
        help_text="Maximum allowable portfolio leverage / margin ceiling (e.g. 1.50 = 150% of equity). V10.1 is enforced at 1.00."
    )
    manual_liquidation_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Timestamp of the last manual emergency liquidation; automated re-entry pauses briefly afterwards."
    )
    max_position_pct_portfolio = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("30.00"),
        help_text="Maximum single stock position size as a percentage of total portfolio value."
    )
    short_selling_enabled = models.BooleanField(
        default=False,
        help_text="Allow short-selling strategies. If False, all naked shorts are strictly prohibited."
    )
    max_short_exposure_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("20.00"),
        help_text="Maximum total short exposure as percentage of portfolio equity."
    )
    short_stop_loss_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("4.00"),
        help_text="Hard stop-loss percentage on short positions to prevent squeeze exposure."
    )
    max_short_drawdown_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("10.00"),
        help_text="Maximum drawdown percentage for short strategy before triggering hard circuit breaker."
    )
    max_short_capital_per_stock = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("15000.00"),
        help_text="Hard dollar cap per single short position."
    )
    max_concurrent_shorts = models.IntegerField(
        default=3,
        help_text="Maximum number of simultaneous open short positions."
    )
    short_circuit_breaker_active = models.BooleanField(
        default=False,
        help_text="Circuit breaker active flag for short strategy."
    )
    auto_kill_switch_on_anomaly = models.BooleanField(
        default=True,
        help_text="Automatically trip the emergency kill-switch when order anomaly or runaway loops are detected."
    )

    last_autotrade_at = models.DateTimeField(null=True, blank=True)
    v8_last_rebalance_session = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Decision session of the last V8 rebalance.  V8 trades the "
            "backtest's rebalance grid (every 5 sessions), so a cycle whose "
            "decision session is off the grid -- or was already traded -- is "
            "skipped instead of rebalancing on every execution interval."
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "System Settings"
        verbose_name_plural = "System Settings"

    def __str__(self):
        return f"Quant Settings (Cap: ${self.max_capital_per_stock:,.0f}, Auto: {'ON' if self.auto_trading_enabled else 'OFF'})"

    def save(self, *args, **kwargs):
        if not self.strategy or self.strategy not in [c[0] for c in self.STRATEGY_CHOICES]:
            self.strategy = "v8"
        from django.core.cache import cache
        cache.delete("system_settings_singleton")
        _settings_memo.value = None
        super().save(*args, **kwargs)

    @classmethod
    def get_settings(cls):
        from django.core.cache import cache
        # A page render reads the singleton dozens of times (chrome, views,
        # helpers) and every call below costs a version-check query.  Inside a
        # request the answer is memoised for the life of that request; the
        # memo is only armed by the request_started signal (trading.apps), so
        # tests and background threads keep the exact version-check semantics.
        if getattr(_settings_memo, "active", False):
            memo = getattr(_settings_memo, "value", None)
            if memo is not None:
                return memo
        cached = cache.get("system_settings_singleton")
        if cached is not None:
            # A cached instance can outlive a TestCase rollback or another
            # process's edit.  Only reuse it while the row's version stamp is
            # unchanged; otherwise fetch fresh values.
            current_updated = (
                cls.objects.filter(pk=cached.pk)
                .values_list("updated_at", flat=True)
                .first()
            )
            if current_updated is not None and current_updated == cached.updated_at:
                if getattr(_settings_memo, "active", False):
                    _settings_memo.value = cached
                return cached
        obj = cls.objects.select_related("target_portfolio").first()
        if not obj:
            obj, _ = cls.objects.get_or_create(id=1)
        cache.set("system_settings_singleton", obj, 15)
        if getattr(_settings_memo, "active", False):
            _settings_memo.value = obj
        return obj


class AutomationLog(models.Model):
    """Audit log of automated trading cycles, signals generated, and orders executed."""
    ACTION_CHOICES = [
        ("CYCLE_RUN", "Automation Cycle Run"),
        ("SIGNAL_GEN", "Signal Generation"),
        ("ORDER_EXEC", "Order Execution"),
        ("STOP_LOSS", "Stop-Loss Triggered"),
        ("TAKE_PROFIT", "Take-Profit Triggered"),
        ("UNPEND", "Signals Unpended"),
        ("ERROR", "Execution Error"),
        ("CIRCUIT_BREAKER", "Circuit Breaker Tripped"),
        ("KILL_SWITCH", "Kill-Switch Engaged"),
        ("RISK_REJECTION", "Risk Guardrail Rejection"),
        ("BROKER_SYNC", "Broker Balance & Positions Sync"),
        ("AUTH_SECURITY", "Authentication Security Event"),
        ("STRATEGY_V5", "Strategy V5 Execution"),
        ("ADVANCED_ORDER", "Advanced Order Placed/Triggered"),
    ]

    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    status = models.CharField(max_length=20, default="SUCCESS")  # SUCCESS, WARNING, ERROR, INFO
    details = models.TextField(blank=True)
    signals_count = models.IntegerField(default=0)
    trades_count = models.IntegerField(default=0)
    total_value = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    ROUTINE_ACTIONS = ("BROKER_SYNC", "CYCLE_RUN")
    ROUTINE_RETENTION_DAYS = 2
    ROUTINE_MAX_ROWS = 2000
    AUDIT_RETENTION_DAYS = 365

    @property
    def redacted_details(self) -> str:
        """Serialize details without embedding broker/driver credentials.

        Legacy rows and ``bulk_create`` bypass ``save``; read paths use this
        property so the activity UI/API never echoes a stale raw secret.
        """
        from trading.services.redaction import redact_secrets

        return redact_secrets(self.details or "")

    def save(self, *args, **kwargs):
        if self.details:
            from trading.services.redaction import redact_secrets

            redacted = redact_secrets(self.details)
            if redacted != self.details:
                self.details = redacted
                update_fields = kwargs.get("update_fields")
                if update_fields is not None and "details" not in update_fields:
                    kwargs["update_fields"] = list(update_fields) + ["details"]
        super().save(*args, **kwargs)

    @classmethod
    def prune(cls) -> int:
        """Prune noisy routine rows without evicting the trading audit trail.

        BROKER_SYNC runs every few minutes and CYCLE_RUN every interval; an
        undifferentiated row cap let those bury order/risk history.  Routine
        rows get a short age/row bound, while execution, risk, kill-switch and
        error records are retained for a year.
        """
        now = timezone.now()
        routine_cutoff = now - timedelta(days=cls.ROUTINE_RETENTION_DAYS)
        audit_cutoff = now - timedelta(days=cls.AUDIT_RETENTION_DAYS)

        routine = cls.objects.filter(
            models.Q(action="BROKER_SYNC")
            | models.Q(action="CYCLE_RUN", status__in=("SUCCESS", "INFO"))
        )
        deleted = routine.filter(timestamp__lt=routine_cutoff).delete()[0]

        routine_count = routine.count()
        if routine_count > cls.ROUTINE_MAX_ROWS:
            excess = routine_count - cls.ROUTINE_MAX_ROWS
            oldest_ids = list(
                routine.order_by("timestamp")[:excess].values_list("id", flat=True)
            )
            deleted += cls.objects.filter(id__in=oldest_ids).delete()[0]

        deleted += cls.objects.filter(
            timestamp__lt=audit_cutoff
        ).exclude(
            models.Q(action="BROKER_SYNC")
            | models.Q(action="CYCLE_RUN", status__in=("SUCCESS", "INFO"))
        ).delete()[0]
        return deleted

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"[{self.timestamp:%Y-%m-%d %H:%M:%S}] {self.action} ({self.status})"


class SimulationRun(models.Model):
    """Saved historical simulation runs for strategy accuracy testing."""
    KEEP_LATEST = 10
    # The operator who saved this run.  Null = a legacy run saved before owners
    # existed; it stays visible to every operator so nothing vanishes.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="simulation_runs",
    )
    name = models.CharField(max_length=120)
    strategy = models.CharField(max_length=50)
    start_date = models.DateField(db_index=True)
    end_date = models.DateField()
    duration_days = models.IntegerField(default=60)
    initial_capital = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("100000.00"))
    final_equity = models.DecimalField(max_digits=14, decimal_places=2)
    total_return_pct = models.DecimalField(max_digits=8, decimal_places=2)
    benchmark_return_pct = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    win_rate_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    total_trades = models.IntegerField(default=0)
    winning_trades = models.IntegerField(default=0)
    losing_trades = models.IntegerField(default=0)
    max_drawdown_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    equity_curve_json = models.TextField(help_text="JSON serialized equity curve points")
    trade_log_json = models.TextField(help_text="JSON serialized trade executions log")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Sim {self.name}: {self.total_return_pct:+,.2f}% ({self.start_date} to {self.end_date})"

    @classmethod
    def visible_to(cls, user):
        """Runs this operator may see: legacy (owner=None) or their own."""
        if user is None or not getattr(user, "is_authenticated", False):
            return cls.objects.none()
        return cls.objects.filter(models.Q(owner__isnull=True) | models.Q(owner=user))

    @classmethod
    def prune_old_runs(cls, keep: int = KEEP_LATEST, owner_id=None) -> int:
        """Delete older runs (and their full JSON payloads) beyond the cap.

        The cap is per owner: one operator's simulations must never evict
        another's.  ``owner_id=None`` prunes the legacy (unowned) bucket.
        """
        keep = max(1, int(keep))
        scoped = cls.objects.filter(owner_id=owner_id)
        keep_ids = list(
            scoped.order_by("-created_at", "-id")
            .values_list("id", flat=True)[:keep]
        )
        if not keep_ids:
            return 0
        deleted, _ = scoped.exclude(id__in=keep_ids).delete()
        return deleted

    def save(self, *args, **kwargs):
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding:
            type(self).prune_old_runs(owner_id=self.owner_id)


class StrategyHeartbeat(models.Model):
    """Persistent heartbeat telemetry for strategy engine and background workers."""
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    source = models.CharField(max_length=50, default="autotrader")
    status = models.CharField(max_length=20, default="HEALTHY")
    stage = models.CharField(max_length=50, default="idle")
    mode = models.CharField(max_length=30, default="hybrid")
    pid = models.IntegerField(default=0)
    loop_count = models.BigIntegerField(default=0)
    consecutive_errors = models.IntegerField(default=0)
    last_error = models.TextField(blank=True)
    uptime_seconds = models.FloatField(default=0.0)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "trading_strategyheartbeat"
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["source", "-timestamp"]),
            models.Index(fields=["status", "-timestamp"]),
        ]

    def __str__(self):
        return f"[{self.timestamp:%Y-%m-%d %H:%M:%S}] {self.source} - {self.status} (loop: {self.loop_count})"

    @classmethod
    def record_pulse(
        cls,
        source: str = "autotrader",
        status: str = "HEALTHY",
        stage: str = "idle",
        mode: str = "hybrid",
        pid=None,
        loop_count: int = 0,
        consecutive_errors: int = 0,
        last_error: str = "",
        uptime_seconds: float = 0.0,
        metadata=None,
    ) -> "StrategyHeartbeat":
        import os
        from trading.services.db_concurrency import execute_atomic_with_retry

        def _worker():
            return cls.objects.create(
                timestamp=timezone.now(),
                source=source,
                status=status,
                stage=stage,
                mode=mode,
                pid=pid or os.getpid(),
                loop_count=loop_count,
                consecutive_errors=consecutive_errors,
                last_error=last_error or "",
                uptime_seconds=uptime_seconds,
                metadata=metadata or {},
            )

        return execute_atomic_with_retry(_worker)

    @classmethod
    def get_latest(cls, source=None):
        qs = cls.objects.all()
        if source:
            qs = qs.filter(source=source)
        return qs.order_by("-timestamp").first()

    @classmethod
    def is_healthy(cls, source: str = "autotrader", max_age_seconds: float = 60.0) -> bool:
        latest = cls.get_latest(source=source)
        if not latest:
            return False
        age = (timezone.now() - latest.timestamp).total_seconds()
        return age <= max_age_seconds and latest.status not in ("DEAD", "ERROR")


