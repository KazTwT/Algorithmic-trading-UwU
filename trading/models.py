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
    # Where a daily bar came from.  The strategy's edge is defined on
    # regular-session (09:30-16:00 ET) closes, so a bar that was aggregated from
    # the 23/5 night session, pre/post market, or an unfinished intraday window
    # must never be handed to the strategy as a daily close.  Rows written by
    # the legacy daily feeds predate this field and keep ``unknown``; the engine
    # treats those as RTH only for dates before the 23/5 launch (2026-12-06).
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
            "close for the strategy."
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
    # V10.1 was retired on 2026-12-25.  V8 is the production engine; V9 is the
    # paper candidate and only selectable while ``v9_enabled`` is on (see
    # ``save``).  The field keeps its CharField shape so the historical rows
    # and the migration trail stay readable.
    STRATEGY_CHOICES = [
        ("v8", "Strategy V8 (Cross-Sectional Momentum)"),
        ("v9", "Strategy V9 (Candidate — Paper)"),
    ]

    EXECUTION_MODE_CHOICES = [
        ("paper", "Paper / Simulated Ledger (Zero-risk testing)"),
        ("broker", "Live Brokerage (SnapTrade / Alpaca connected account)"),
    ]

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
        help_text=(
            "Active engine. V8 (cross-sectional momentum) is the production "
            "default; V9 is the paper candidate and needs v9_enabled."
        )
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
    slippage_alert_cap_bps = models.PositiveSmallIntegerField(
        default=25,
        help_text=(
            "Realized execution slippage above this many basis points logs an "
            "execution-quality alert. Default 25 bps; this does not change "
            "V8 signal, sizing, or cost defaults."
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
        help_text="Maximum allowable portfolio leverage / margin ceiling (e.g. 1.50 = 150% of equity)."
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
    # -- V9 paper candidate -------------------------------------------------
    # V9 is the iteration-12 GO branch (drawdown-gated correlation up-scale).
    # It is a paper candidate: the flag is off by default, it never routes to
    # a broker, and it trades its own isolated book so V8's cash, positions
    # and orders are never touched.
    v9_enabled = models.BooleanField(
        default=False,
        help_text=(
            "Feature flag for the V9 paper candidate.  Off by default: while "
            "it is off V9 cannot be selected and never runs."
        ),
    )
    v9_portfolio = models.ForeignKey(
        "portfolio.Portfolio",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        help_text=(
            "The isolated paper book V9 trades.  Must be a different row from "
            "target_portfolio and must not be broker-connected: V9 never "
            "shares cash, positions or orders with V8."
        ),
    )
    v9_last_rebalance_session = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Decision session of the last V9 rebalance.  V9 trades the same "
            "5-session grid as V8, so an off-grid or already-traded decision "
            "session is a logged no-op."
        ),
    )
    v9_forward_start = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Decision session of the first V9 paper cycle: the start of the "
            "pre-registered V9 forward test (docs/v9_forward_test.md).  "
            "Recorded once, by the autotrader, and never moved."
        ),
    )
    # -- E12: the scheduled digest -------------------------------------------
    # One email per day (or week) with equity/P&L, fills, the V8 vs V9 paper
    # comparison, the next rebalance and the errors in the window.  Off by
    # default: nothing is mailed until the operator turns it on and sets a
    # recipient.  Hours are US Eastern wall-clock hours.
    digest_enabled = models.BooleanField(
        default=False,
        help_text="Mail the scheduled digest (equity/P&L, fills, V8 vs V9, next rebalance, errors).",
    )
    digest_frequency = models.CharField(
        max_length=10,
        choices=[("daily", "Daily"), ("weekly", "Weekly")],
        default="daily",
        help_text="How often the digest is mailed.",
    )
    digest_hour_et = models.PositiveSmallIntegerField(
        default=8,
        help_text="Hour of the day (US Eastern, 0-23) the digest is due.",
    )
    digest_weekday = models.PositiveSmallIntegerField(
        default=0,
        help_text="Weekday for the weekly digest: 0 = Monday ... 6 = Sunday.",
    )
    digest_recipient = models.EmailField(
        blank=True,
        default="",
        help_text="Where the digest goes.  Blank falls back to the first superuser's email.",
    )
    digest_quiet_start_hour = models.PositiveSmallIntegerField(
        default=22,
        help_text="Quiet hours start (US Eastern hour).  A due digest waits until the window closes.",
    )
    digest_quiet_end_hour = models.PositiveSmallIntegerField(
        default=7,
        help_text="Quiet hours end (US Eastern hour).  Equal to the start means no quiet window.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    #: Columns written by the autotrader daemon or the risk manager, never by
    #: the settings form.  ``save_settings`` loads the singleton at the top of
    #: the request and writes the whole row at the end, so without a refresh
    #: these would be written back with the values read before the daemon
    #: wrote them (E11).  A lost ``v8_last_rebalance_session`` makes the grid
    #: gate rebalance the same decision session twice.
    DAEMON_OWNED_FIELDS = (
        "last_autotrade_at",
        "v8_last_rebalance_session",
        "v9_last_rebalance_session",
        "v9_forward_start",
        "circuit_breaker_triggered",
        "circuit_breaker_triggered_at",
        "manual_liquidation_at",
        "short_circuit_breaker_active",
        "kill_switch_active",
        "kill_switch_reason",
        "kill_switch_activated_at",
    )

    #: Editable settings fields exposed to the settings form, in the order they
    #: are diffed for the settings change history.  Daemon-owned columns and
    #: ``execution_mode`` are deliberately excluded: a restore must never write
    #: back daemon state or flip Paper -> Broker without the typed phrase.
    EDITABLE_FIELDS = (
        ("max_capital_per_stock", "Max capital per stock"),
        ("max_signals", "Max signals"),
        ("strategy", "Strategy"),
        ("execution_interval_minutes", "Execution interval (minutes)"),
        ("target_portfolio", "Target portfolio"),
        ("stop_loss_pct", "Stop loss %"),
        ("profit_target_pct", "Profit target %"),
        ("trailing_stop_pct", "Trailing stop %"),
        ("rapid_fire_interval_seconds", "Rapid fire interval (seconds)"),
        ("rapid_fire_mode", "Rapid fire mode"),
        ("circuit_breaker_drawdown_pct", "Circuit breaker drawdown %"),
        ("max_portfolio_margin_ratio", "Max portfolio margin ratio"),
        ("max_position_pct_portfolio", "Max position % of portfolio"),
        ("max_short_exposure_pct", "Max short exposure %"),
        ("developer_mode", "Developer mode"),
        ("short_selling_enabled", "Short selling enabled"),
        ("auto_kill_switch_on_anomaly", "Auto kill switch on anomaly"),
        ("slippage_alert_cap_bps", "Slippage alert cap (bps)"),
        ("rapid_fire_enabled", "Rapid fire enabled"),
        ("auto_trading_enabled", "Auto trading enabled"),
        ("auto_unpend_signals", "Auto unpend signals"),
        ("market_hours_only", "Market hours only"),
        ("low_bandwidth_mode", "Low bandwidth mode"),
        ("v9_enabled", "V9 enabled"),
        ("v9_portfolio", "V9 portfolio"),
        ("digest_enabled", "Digest enabled"),
        ("digest_frequency", "Digest frequency"),
        ("digest_hour_et", "Digest hour ET"),
        ("digest_weekday", "Digest weekday"),
        ("digest_quiet_start_hour", "Digest quiet start hour"),
        ("digest_quiet_end_hour", "Digest quiet end hour"),
        ("digest_recipient", "Digest recipient"),
    )

    @classmethod
    def setting_value(cls, instance, field):
        """JSON-serializable rendering of one editable field for the snapshot."""
        value = getattr(instance, field)
        if value is None:
            return None
        field_obj = instance._meta.get_field(field)
        if isinstance(value, Decimal):
            return str(value)
        if field_obj.get_internal_type() in ("DateField", "DateTimeField"):
            return value.isoformat()
        if field_obj.get_internal_type() == "ForeignKey":
            return value.pk
        return value

    class Meta:
        verbose_name = "System Settings"
        verbose_name_plural = "System Settings"

    def refresh_daemon_owned_fields(self):
        """Re-read the daemon-owned columns before a full-row save."""
        self.refresh_from_db(fields=list(self.DAEMON_OWNED_FIELDS))

    def __str__(self):
        return f"Quant Settings (Cap: ${self.max_capital_per_stock:,.0f}, Auto: {'ON' if self.auto_trading_enabled else 'OFF'})"

    def save(self, *args, **kwargs):
        if not self.strategy or self.strategy not in [c[0] for c in self.STRATEGY_CHOICES]:
            self.strategy = "v8"
        # Fail closed: the V9 candidate cannot be selected while its flag is
        # off, so a stale row can never run the paper book by accident.
        if self.strategy == "v9" and not self.v9_enabled:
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
        ("STRATEGY_SWITCH", "Strategy Switch"),
        ("MODE_CHANGE", "Execution Mode Change"),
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


class DigestDelivery(models.Model):
    """One row per digest attempt — the delivery log behind the /digest/ page.

    ``window_end`` is the scheduled slot for a daily/weekly digest (the moment
    the digest was due) and the send instant for a test.  A SENT row for a
    slot is what makes delivery idempotent: the scheduler checks it before
    mailing, and the partial unique constraint refuses a second SENT row for
    the same slot even if two ticks race.
    """

    PERIOD_CHOICES = [
        ("daily", "Daily"),
        ("weekly", "Weekly"),
        ("test", "Test"),
    ]
    STATUS_CHOICES = [
        ("SENT", "Sent"),
        ("FAILED", "Failed"),
        ("SKIPPED", "Skipped"),
    ]

    period = models.CharField(max_length=10, choices=PERIOD_CHOICES)
    window_end = models.DateTimeField(db_index=True)
    recipient = models.CharField(max_length=254, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES)
    subject = models.CharField(max_length=200, blank=True)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["period", "window_end"],
                condition=models.Q(status="SENT"),
                name="uniq_digest_sent_slot",
            )
        ]

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.period} digest {self.status} -> {self.recipient or '—'}"


class SettingsChange(models.Model):
    """One committed change to ``SystemSettings`` — the settings change history.

    ``changes`` is the list of ``{"field", "label", "before", "after"}`` dicts
    that actually moved; ``snapshot`` is the editable-field state *before* the
    change, so a restore can put it back.  Daemon-owned columns and the
    execution mode are never in the snapshot: a restore must not clear a kill
    switch or flip Paper -> Broker without the typed phrase.
    """

    SOURCE_CHOICES = [
        ("settings", "Settings save"),
        ("reset", "Reset to defaults"),
        ("restore", "Restore"),
    ]

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    source = models.CharField(max_length=16, choices=SOURCE_CHOICES, default="settings")
    changes = models.JSONField(default=list)
    snapshot = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"[{self.created_at:%Y-%m-%d %H:%M}] {self.source} ({len(self.changes)} fields)"
