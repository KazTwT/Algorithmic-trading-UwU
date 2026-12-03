"""Read-only market-calendar diagnostic for operators."""

from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from trading.services.market_calendar import (
    get_eastern_time,
    get_market_close_minute,
    get_session_window,
    is_market_early_close,
    is_market_holiday,
    is_trading_day,
    next_trading_session,
    previous_trading_session,
)


class Command(BaseCommand):
    help = "Print trading-day, session-window and adjacent-session data (read-only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--date",
            default=None,
            help="Calendar date YYYY-MM-DD (defaults to today in ET).",
        )

    def handle(self, *args, **options):
        raw = options.get("date")
        if raw:
            try:
                day = date.fromisoformat(raw)
            except ValueError as exc:
                raise CommandError(f"Invalid --date {raw!r}; use YYYY-MM-DD") from exc
        else:
            day = get_eastern_time().date()

        open_minute, _close_minute = get_session_window("regular", day)
        effective_close = get_market_close_minute(day)

        def hhmm(minutes: int) -> str:
            return f"{minutes // 60:02d}:{minutes % 60:02d} ET"

        self.stdout.write(f"Date: {day.isoformat()} ({day.strftime('%A')})")
        self.stdout.write(f"Trading day: {'yes' if is_trading_day(day) else 'no'}")
        self.stdout.write(f"NYSE holiday: {'yes' if is_market_holiday(day) else 'no'}")
        self.stdout.write(
            f"Early close: {'yes' if is_market_early_close(day) else 'no'}"
        )
        self.stdout.write(
            f"Regular session: {hhmm(open_minute)} - {hhmm(effective_close)}"
        )
        self.stdout.write(
            f"Previous trading session: {previous_trading_session(day).isoformat()}"
        )
        self.stdout.write(
            f"Next trading session: {next_trading_session(day).isoformat()}"
        )
