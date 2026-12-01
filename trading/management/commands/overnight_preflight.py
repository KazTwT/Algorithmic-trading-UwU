"""Read-only preflight for the opt-in guarded 23/5 overnight mode.

Run this before enabling ``overnight_execution_mode``.  It never places,
cancels, or modifies an order; it only answers whether the broker connection,
quote feed, current window, and the proven RTH closes the night book depends on
are in place.
"""

from __future__ import annotations

import os

from django.core.management.base import BaseCommand, CommandError

from portfolio.models import Portfolio
from trading.models import SystemSettings
from trading.services.engine_v10 import ASSET_TICKERS, V10Engine
from trading.services.market_calendar import expected_decision_session
from trading.services.overnight_policy import (
    describe_policy,
    overnight_window_state,
    resolve_config,
)


class Command(BaseCommand):
    help = (
        "Read-only check of broker, quote feed, 23/5 window, and proven RTH "
        "closes before enabling overnight execution."
    )

    def handle(self, *args, **options):
        # Read-only: never create or mutate the settings singleton.
        settings_obj = SystemSettings.objects.first() or SystemSettings()
        config = resolve_config(settings_obj)
        window = overnight_window_state(config=config)
        lines = []
        failures = []

        def record(level, name, detail, required=False):
            lines.append((level, name, detail))
            if required and level != "OK":
                failures.append(f"{name}: {detail}")

        portfolio = settings_obj.target_portfolio or (
            Portfolio.objects.filter(is_active=True).first()
        )
        record(
            "OK" if portfolio else "FAIL",
            "portfolio",
            portfolio.name if portfolio else "no active portfolio",
            required=True,
        )

        execution_mode = str(
            getattr(settings_obj, "execution_mode", "") or ""
        ).lower()
        record(
            "OK" if execution_mode == "broker" else "WARN",
            "execution_mode",
            (
                "broker (night orders can be routed)"
                if execution_mode == "broker"
                else "paper (night execution is a dry run; no real book can be verified)"
            ),
            required=True,
        )

        record(
            "OK" if config.enabled else "INFO",
            "overnight_policy",
            (
                f"{describe_policy(config)}"
                if config.enabled
                else "off (expected before opt-in; enable after this preflight passes)"
            ),
        )
        record(
            "OK",
            "overnight_window",
            f"phase={window.phase}, entry_open={window.entry_open}",
        )

        if portfolio is not None and execution_mode == "broker":
            from trading.services.order_router import (
                _get_broker_executor,
                _is_broker_connected,
            )

            connected = False
            try:
                connected = _is_broker_connected(portfolio)
            except Exception as exc:
                record("FAIL", "broker", f"connectivity check failed: {exc}", required=True)
            else:
                record(
                    "OK" if connected else "FAIL",
                    "broker",
                    "connected" if connected else "credentials missing or inactive",
                    required=True,
                )

            if connected:
                try:
                    executor = _get_broker_executor(portfolio)
                except Exception as exc:
                    record("FAIL", "quote_feed", f"executor unavailable: {exc}", required=True)
                else:
                    client = getattr(executor, "client", None)
                    if not callable(getattr(client, "get_latest_quote", None)):
                        record(
                            "FAIL",
                            "quote_feed",
                            "executor has no get_latest_quote provider",
                            required=True,
                        )
                    else:
                        feed = (
                            os.environ.get("ALPACA_OVERNIGHT_QUOTE_FEED")
                            or "overnight"
                        ).strip().lower()
                        if feed not in ("overnight", "boats"):
                            record(
                                "WARN",
                                "quote_feed",
                                (
                                    f"unknown ALPACA_OVERNIGHT_QUOTE_FEED={feed!r}; "
                                    "expected 'overnight' or 'boats'"
                                ),
                                required=True,
                            )
                        else:
                            record(
                                "OK",
                                "quote_feed",
                                f"two-sided quote provider present (feed={feed})",
                            )

        expected = expected_decision_session()
        quotes = V10Engine(portfolio=portfolio).latest_quotes() if portfolio else {}
        missing = []
        stale = []
        for ticker in sorted(ASSET_TICKERS):
            quote = quotes.get(ticker)
            if quote is None:
                missing.append(ticker)
            elif quote[0] != expected:
                stale.append(f"{ticker}@{quote[0]}")
        if missing:
            record(
                "FAIL",
                "rth_close",
                f"no proven RTH close for {', '.join(missing)}",
                required=True,
            )
        elif stale:
            record(
                "FAIL",
                "rth_close",
                f"stale verified close for {', '.join(stale)} (expected {expected})",
                required=True,
            )
        else:
            record("OK", "rth_close", f"all V10 tickers proven at {expected}")

        for level, name, detail in lines:
            self.stdout.write(f"[{level:4}] {name}: {detail}")

        if failures:
            raise CommandError(
                "overnight preflight failed: " + "; ".join(failures)
            )
        self.stdout.write(
            self.style.SUCCESS(
                "Overnight preflight passed; the night book may be enabled."
            )
        )
