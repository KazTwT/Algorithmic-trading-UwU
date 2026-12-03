"""#191: concurrent prefetches must not bypass Massive's per-minute limit."""

import threading
from unittest.mock import patch

from django.test import SimpleTestCase

from trading.services.massive_client import MassiveAPIClient


class RateLimitConcurrencyTests(SimpleTestCase):
    def test_concurrent_workers_share_one_rate_window(self):
        client = MassiveAPIClient.__new__(MassiveAPIClient)
        client.requests_per_minute = 5
        client.request_times = []
        client._rate_lock = threading.Lock()

        clock = {"now": 0.0}
        clock_lock = threading.Lock()
        sleeps = []

        def fake_time():
            with clock_lock:
                return clock["now"]

        def fake_sleep(seconds):
            with clock_lock:
                clock["now"] += seconds
                sleeps.append(seconds)

        workers = 10
        barrier = threading.Barrier(workers)

        def call_rate_limit():
            barrier.wait(timeout=5)
            client._rate_limit()

        with (
            patch("trading.services.massive_client.time.time", side_effect=fake_time),
            patch(
                "trading.services.massive_client.time.sleep",
                side_effect=fake_sleep,
            ),
        ):
            threads = [
                threading.Thread(target=call_rate_limit) for _ in range(workers)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        self.assertFalse(any(thread.is_alive() for thread in threads))
        # The limiter keeps at most one window's worth of requests.  Before the
        # lock every worker saw an empty list and all ten appends landed at
        # t=0 with no sleep; that left an over-full window forever.
        self.assertLessEqual(len(client.request_times), 5)
        self.assertTrue(sleeps)
        self.assertGreaterEqual(sum(sleeps), 60)
