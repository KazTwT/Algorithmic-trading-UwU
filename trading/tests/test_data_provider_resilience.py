"""E10: provider redundancy, cache freshness and the stale-panel alert.

The Yahoo downloader retries a throttled/failing edge with backoff, then the
other Yahoo edge, then the configured Polygon/Massive key.  A panel refresh
must make the new bar visible immediately (latest-close cache, simulator
panel), and a panel that stays stale must raise one alert per session.
"""

from __future__ import annotations

import json
import urllib.error
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from trading.models import PriceData, Stock
from trading.services import v8_panel, v8_simulator, yahoo_bars
from trading.services.v8_panel import refresh_v8_panel, refresh_v8_panel_if_stale
from trading.views import get_latest_close_prices

D3 = date(2026, 12, 16)
D4 = date(2026, 12, 17)
D5 = date(2026, 12, 18)
VOLUME = 1_000_000


def _bar(day, close, *, kind=PriceData.SESSION_RTH, minute=960):
    """An adjusted-scale bar in the shape ``fetch_adjusted`` returns."""

    return (
        day,
        close * 0.99,
        close * 1.01,
        close * 0.98,
        close,
        VOLUME,
        kind,
        minute,
    )


def _write(ticker, day, close):
    stock, _ = Stock.objects.get_or_create(ticker=ticker, defaults={"name": ticker})
    PriceData.objects.create(
        stock=stock,
        date=day,
        open_price=Decimal(str(close)),
        high=Decimal(str(close)),
        low=Decimal(str(close)),
        close=Decimal(str(close)),
        adjusted_close=Decimal(str(close)),
        volume=VOLUME,
        session_kind=PriceData.SESSION_RTH,
        close_minute_et=960,
    )
    return stock


def _stamp(day):
    """09:30 ET on ``day`` -- the start of the Yahoo daily aggregation window."""

    return int(
        datetime(day.year, day.month, day.day, 9, 30, tzinfo=ZoneInfo("America/New_York")).timestamp()
    )


def _payload(day, close=100.0, adj=None):
    return {
        "chart": {
            "result": [
                {
                    "timestamp": [_stamp(day)],
                    "indicators": {
                        "quote": [
                            {
                                "open": [close],
                                "high": [close * 1.01],
                                "low": [close * 0.99],
                                "close": [close],
                                "volume": [VOLUME],
                            }
                        ],
                        "adjclose": [{"adjclose": [close if adj is None else adj]}],
                    },
                }
            ],
            "error": None,
        }
    }


def _http_error(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return urllib.error.HTTPError(
        "https://example.invalid", code, "error", headers, None
    )


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Opener:
    """A urlopen stand-in that replays a scripted list of outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append(req.full_url)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeResponse(outcome)


def _no_fallback(ticker, start, end):
    raise RuntimeError("no fallback configured")


class YahooRetryTests(SimpleTestCase):
    def test_a_429_is_retried_then_succeeds(self):
        opener = _Opener([_http_error(429), _http_error(429), _payload(D4)])
        sleeps = []
        bars = yahoo_bars.fetch(
            "AAA",
            D3,
            D4,
            opener=opener,
            sleep=sleeps.append,
            hosts=("h1",),
            fallback=_no_fallback,
        )
        self.assertEqual(len(opener.calls), 3)
        self.assertEqual(sleeps, [0.5, 1.5])
        self.assertEqual(bars[0][0], D4)

    def test_retry_after_is_honoured_and_capped(self):
        opener = _Opener([_http_error(429, retry_after="120"), _payload(D4)])
        sleeps = []
        yahoo_bars.fetch(
            "AAA",
            D3,
            D4,
            opener=opener,
            sleep=sleeps.append,
            hosts=("h1",),
            fallback=_no_fallback,
        )
        self.assertEqual(sleeps, [yahoo_bars.RETRY_AFTER_CAP_SECONDS])

    def test_a_404_is_not_retried(self):
        opener = _Opener([_http_error(404)])
        sleeps = []
        with self.assertRaises(RuntimeError):
            yahoo_bars.fetch(
                "AAA",
                D3,
                D4,
                opener=opener,
                sleep=sleeps.append,
                hosts=("h1",),
                fallback=_no_fallback,
            )
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual(sleeps, [])

    def test_the_second_host_is_tried_when_the_first_fails(self):
        opener = _Opener(
            [_http_error(503), _http_error(503), _http_error(503), _payload(D4)]
        )
        bars = yahoo_bars.fetch(
            "AAA",
            D3,
            D4,
            opener=opener,
            sleep=lambda _: None,
            hosts=("h1", "h2"),
            fallback=_no_fallback,
        )
        self.assertEqual(len(opener.calls), 4)
        self.assertIn("h2", opener.calls[-1])
        self.assertEqual(bars[0][0], D4)

    def test_the_fallback_provider_serves_when_both_hosts_fail(self):
        opener = _Opener([_http_error(503)] * 6)
        calls = []

        def fallback(ticker, start, end):
            calls.append((ticker, start, end))
            return [_bar(D4, 12.0)]

        bars = yahoo_bars.fetch(
            "AAA",
            D3,
            D4,
            opener=opener,
            sleep=lambda _: None,
            hosts=("h1", "h2"),
            fallback=fallback,
        )
        self.assertEqual(calls, [("AAA", D3, D4)])
        self.assertEqual(bars[0][0], D4)

    def test_no_provider_raises(self):
        opener = _Opener([_http_error(503)] * 6)
        with self.assertRaises(RuntimeError) as ctx:
            yahoo_bars.fetch(
                "AAA",
                D3,
                D4,
                opener=opener,
                sleep=lambda _: None,
                hosts=("h1", "h2"),
                fallback=_no_fallback,
            )
        self.assertIn("AAA", str(ctx.exception))

    def test_a_chart_error_payload_falls_through_to_the_fallback(self):
        error_payload = {
            "chart": {
                "result": None,
                "error": {"code": "Not Found", "description": "No data found"},
            }
        }
        opener = _Opener([error_payload, error_payload])
        bars = yahoo_bars.fetch(
            "AAA",
            D3,
            D4,
            opener=opener,
            sleep=lambda _: None,
            hosts=("h1", "h2"),
            fallback=lambda t, s, e: [_bar(D4, 12.0)],
        )
        self.assertEqual(bars[0][0], D4)

    def test_parse_payload_marks_a_0930_stamp_as_rth(self):
        bars = yahoo_bars._parse_payload(_payload(D4))
        day, _o, _h, _l, _c, _v, _adj, kind, minute = bars[0]
        self.assertEqual(day, D4)
        self.assertEqual(kind, PriceData.SESSION_RTH)
        self.assertEqual(minute, 960)


class MassiveFallbackTests(SimpleTestCase):
    def test_polygon_aggregates_become_rth_bars(self):
        class _Agg:
            def __init__(self, ts, close):
                self.timestamp = ts
                self.open = close
                self.high = close
                self.low = close
                self.close = close
                self.volume = 1000

        class _Client:
            def list_aggs(self, *args, **kwargs):
                return [
                    _Agg(
                        int(
                            datetime(
                                D4.year, D4.month, D4.day, tzinfo=dt_timezone.utc
                            ).timestamp()
                            * 1000
                        ),
                        10.0,
                    ),
                    # A Saturday stamp is not a session and must be dropped.
                    _Agg(
                        int(
                            datetime(
                                2026, 12, 19, tzinfo=dt_timezone.utc
                            ).timestamp()
                            * 1000
                        ),
                        11.0,
                    ),
                ]

        class _Massive:
            client = _Client()

            def _rate_limit(self):
                pass

        with patch(
            "trading.services.massive_client.MassiveAPIClient",
            return_value=_Massive(),
        ):
            bars = yahoo_bars._massive_fallback("AAA", D3, D4)
        self.assertEqual([bar[0] for bar in bars], [D4])
        self.assertEqual(bars[0][7], PriceData.SESSION_RTH)
        self.assertEqual(bars[0][8], 960)

    def test_no_key_raises(self):
        class _Massive:
            client = None

        with patch(
            "trading.services.massive_client.MassiveAPIClient",
            return_value=_Massive(),
        ):
            with self.assertRaises(RuntimeError):
                yahoo_bars._massive_fallback("AAA", D3, D4)


class PanelCacheFreshnessTests(TestCase):
    def setUp(self):
        cache.clear()
        v8_simulator.invalidate_db_panel_cache()
        self.addCleanup(v8_simulator.invalidate_db_panel_cache)

    def test_panel_refresh_makes_the_new_close_visible_immediately(self):
        stock = _write("AAA", D3, 10)
        self.assertEqual(
            get_latest_close_prices([stock.id])[stock.id], Decimal("10")
        )
        result = refresh_v8_panel(
            fetcher=lambda t, s, e: [_bar(D3, 20.0), _bar(D4, 24.0)],
            expected=D4,
            tickers=["AAA"],
        )
        self.assertEqual(result["written"], 1)
        self.assertEqual(
            get_latest_close_prices([stock.id])[stock.id], Decimal("12")
        )

    def test_panel_refresh_invalidates_the_simulator_panel_cache(self):
        _write("AAA", D3, 10)
        panel, _ = v8_simulator._db_panel()
        self.assertEqual(panel.dates[-1].date(), D3)
        refresh_v8_panel(
            fetcher=lambda t, s, e: [_bar(D3, 20.0), _bar(D4, 24.0)],
            expected=D4,
            tickers=["AAA"],
        )
        panel, _ = v8_simulator._db_panel()
        self.assertEqual(panel.dates[-1].date(), D4)

    def test_a_new_bar_is_visible_without_waiting_for_the_ttl(self):
        _write("AAA", D3, 10)
        panel, _ = v8_simulator._db_panel()
        self.assertEqual(panel.dates[-1].date(), D3)
        _write("AAA", D4, 11)
        panel, _ = v8_simulator._db_panel()
        self.assertEqual(panel.dates[-1].date(), D4)

    def test_unchanged_data_still_hits_the_cache(self):
        from trading.services.engine_v8 import V8Engine

        _write("AAA", D3, 10)
        calls = []
        original = V8Engine.load_panel

        def counting(engine):
            calls.append(1)
            return original(engine)

        with patch.object(V8Engine, "load_panel", counting):
            v8_simulator._db_panel()
            v8_simulator._db_panel()
        self.assertEqual(len(calls), 1)


class StalePanelAlertTests(TestCase):
    def setUp(self):
        cache.clear()
        v8_panel._LAST_STALE_ALERT = None
        v8_panel._LAST_REFRESH_ATTEMPT = None
        v8_panel._LAST_REFRESH_RESULT = None
        self.addCleanup(setattr, v8_panel, "_LAST_STALE_ALERT", None)

    def _publisher(self, published):
        return SimpleNamespace(publish_alert=lambda **kw: published.append(kw))

    def test_alert_is_published_once_per_expected_session(self):
        _write("AAA", D3, 10)
        published = []
        with patch(
            "trading.services.notification_service.get_notification_publisher",
            return_value=self._publisher(published),
        ):
            self.assertTrue(v8_panel.alert_stale_panel(D4))
            self.assertFalse(v8_panel.alert_stale_panel(D4))
            self.assertTrue(v8_panel.alert_stale_panel(D5))
        self.assertEqual(len(published), 2)
        self.assertIn("stale", published[0]["title"].lower())
        self.assertEqual(
            published[0]["details"]["expected_session"], D4.isoformat()
        )
        self.assertEqual(published[0]["details"]["last_session"], D3.isoformat())

    def test_refresh_if_stale_alerts_when_the_panel_stays_stale(self):
        _write("AAA", D3, 10)
        published = []
        with patch(
            "trading.services.notification_service.get_notification_publisher",
            return_value=self._publisher(published),
        ), patch.object(
            v8_panel,
            "refresh_v8_panel",
            return_value={"attempted": True, "failed": ["AAA"]},
        ):
            v8_panel.refresh_v8_panel_if_stale(expected=D4)
        self.assertEqual(len(published), 1)
        self.assertEqual(published[0]["details"]["failed"], ["AAA"])

    def test_no_alert_when_the_refresh_brings_the_panel_current(self):
        _write("AAA", D3, 10)
        published = []
        with patch(
            "trading.services.notification_service.get_notification_publisher",
            return_value=self._publisher(published),
        ):
            result = refresh_v8_panel_if_stale(
                expected=D4,
                fetcher=lambda t, s, e: [_bar(D3, 20.0), _bar(D4, 24.0)],
            )
        self.assertTrue(result["attempted"])
        self.assertEqual(published, [])

    def test_up_to_date_panel_raises_no_alert(self):
        _write("AAA", D4, 10)
        published = []
        with patch(
            "trading.services.notification_service.get_notification_publisher",
            return_value=self._publisher(published),
        ):
            result = refresh_v8_panel_if_stale(expected=D4)
        self.assertFalse(result["attempted"])
        self.assertEqual(published, [])
