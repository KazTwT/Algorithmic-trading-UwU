"""Shared test support: authenticated operator for views that require login."""

from contextlib import contextmanager

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, TransactionTestCase


def _install_cache_isolation():
    """Clear the shared LocMem cache before and after every test.

    The test process reuses one LocMem cache and the 15-second
    ``system_settings_singleton`` entry.  A test that primes either one can
    otherwise pass or fail depending on execution order (#153).  Patch the
    Django test lifecycle hooks so subclasses that override ``setUp`` without
    calling ``super()`` are still isolated.
    """

    import inspect

    for base in (SimpleTestCase, TransactionTestCase):
        if base.__dict__.get("_cache_isolation_installed"):
            continue

        if "_pre_setup" in base.__dict__:
            original_pre = base.__dict__["_pre_setup"]
            original_pre = (
                original_pre.__func__
                if isinstance(original_pre, classmethod)
                else original_pre
            )
        else:
            original_pre = getattr(base, "_pre_setup").__func__

        original_post = base.__dict__.get("_post_teardown")
        if original_post is None:
            original_post = getattr(base, "_post_teardown")
        if inspect.ismethod(original_post):
            original_post = original_post.__func__

        @classmethod
        def _pre_setup(cls, _original=original_pre):
            cache.clear()
            from trading.services.trade_sync_status import reset_trade_sync_status
            from trading.services.cancel_status import reset_cancel_status
            from trading.services import momentum_calculator, snaptrade_client

            reset_trade_sync_status()
            reset_cancel_status()
            # A singleton calculator from an earlier test can hold a live
            # provider client and leak network work into the next test.
            momentum_calculator._calculator_instance = None
            # These process-global symbol lookups map ticker -> broker UUID for
            # the life of the process; a stale entry silently changes order
            # bodies in a later test (#248).
            snaptrade_client._UNIVERSAL_SYMBOL_CACHE.clear()
            snaptrade_client._UNIVERSAL_SYMBOL_BY_TICKER_CACHE.clear()
            _original(cls)

        def _post_teardown(self, _original=original_post):
            try:
                _original(self)
            finally:
                cache.clear()

        base._pre_setup = _pre_setup
        base._post_teardown = _post_teardown
        base._cache_isolation_installed = True

    try:
        from trading.services.process_lock import cleanup_stale_lock_files

        cleanup_stale_lock_files()
    except Exception:
        pass


_install_cache_isolation()


@contextmanager
def lock_held_by_another_process(lock_name, attempts=3):
    """Hold an OS lock in a real child interpreter for a cross-process test.

    The lock name is resolved through the same namespace override in both
    interpreters.  Startup is retried a few times because a slow or blocked
    child interpreter is an environment problem, not a lock failure: the body
    still asserts that this process cannot acquire the lock.
    """
    import os
    import subprocess
    import sys
    import uuid
    from pathlib import Path

    from django.conf import settings

    module_path = (
        Path(settings.BASE_DIR) / "trading" / "services" / "process_lock.py"
    )
    namespace = f"xproc-{uuid.uuid4().hex}"
    script = (
        "import os, runpy, sys, time\n"
        f"os.environ['QUANTTRADER_LOCK_NAMESPACE'] = {namespace!r}\n"
        f"ns = runpy.run_path({str(module_path)!r})\n"
        f"lock = ns['InterProcessLock']({str(lock_name)!r})\n"
        "if not lock.acquire():\n"
        "    sys.exit(3)\n"
        "print('LOCKED', flush=True)\n"
        "time.sleep(60)\n"
    )
    previous = os.environ.get("QUANTTRADER_LOCK_NAMESPACE")
    os.environ["QUANTTRADER_LOCK_NAMESPACE"] = namespace
    child_env = os.environ.copy()
    proc = None
    try:
        last_stderr = ""
        for _ in range(max(1, attempts)):
            proc = subprocess.Popen(
                [sys.executable, "-c", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=child_env,
            )
            ready = proc.stdout.readline().strip()
            if ready == "LOCKED":
                break
            try:
                last_stderr = proc.stderr.read()
            except Exception:
                last_stderr = ""
            try:
                proc.kill()
                proc.wait(timeout=10)
            except Exception:
                pass
            proc = None
        if proc is None:
            raise RuntimeError(
                f"child lock process failed to start: {last_stderr}"
            )
        yield
    finally:
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=15)
            except Exception:
                pass
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass
        if previous is None:
            os.environ.pop("QUANTTRADER_LOCK_NAMESPACE", None)
        else:
            os.environ["QUANTTRADER_LOCK_NAMESPACE"] = previous


class AuthenticatedTestCase(TestCase):
    """A TestCase whose client is logged in as an operator.

    Views are protected by LoginRequiredMiddleware.  Tests that exercise the
    authenticated terminal use this base; tests proving anonymous denial use a
    fresh ``django.test.Client`` explicitly.
    """

    def _pre_setup(self):
        super()._pre_setup()
        username = f"operator-{self._testMethodName}"[:150]
        # force_login does not check the password, so avoid expensive hashing
        # in every one of the hundreds of authenticated tests.
        self.operator = get_user_model().objects.create_user(
            username=username,
            password=None,
        )
        self.client.force_login(self.operator)
