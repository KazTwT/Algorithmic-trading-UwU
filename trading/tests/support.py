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


def _readline_with_timeout(stream, timeout):
    """Read one line without letting a hung child block the test forever."""
    import queue
    import threading

    result = queue.Queue(maxsize=1)

    def _reader():
        try:
            result.put(stream.readline())
        except Exception as exc:  # pragma: no cover - pipe teardown races
            result.put(exc)

    reader = threading.Thread(target=_reader, daemon=True)
    reader.start()
    reader.join(timeout)
    if reader.is_alive():
        return None
    try:
        value = result.get_nowait()
    except queue.Empty:
        return None
    if isinstance(value, BaseException):
        return None
    return value


def _terminate_child(proc, wait_timeout=15.0):
    """Kill and reap the child, then drain its pipes without blocking."""
    import subprocess

    stderr = ""
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=wait_timeout)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=wait_timeout)
        except Exception:
            pass
    except Exception:
        pass
    try:
        stderr = proc.stderr.read() or ""
    except Exception:
        pass
    _close_child_streams(proc)
    return stderr


def _close_child_streams(proc):
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        try:
            if stream is not None:
                stream.close()
        except Exception:
            pass


def _poll_lock_released(lock_path, timeout=10.0):
    """Wait for the OS to release a child-held lock after the child exits.

    Terminating a process closes its handles, but Windows can lag briefly
    before the byte-range lock is free.  Polling here makes the follow-up
    ``acquire()`` in the test deterministic instead of racy.
    """
    import time

    from trading.services.process_lock import InterProcessLock

    deadline = time.monotonic() + timeout
    while True:
        probe = InterProcessLock(str(lock_path))
        probe.path = lock_path
        if probe.acquire():
            probe.release()
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"child exited but the OS still holds lock {str(lock_path)!r}"
            )
        time.sleep(0.05)


@contextmanager
def lock_held_by_another_process(
    lock_name, attempts=3, startup_timeout=20.0, release_timeout=20.0
):
    """Hold an OS lock in a real child interpreter for a cross-process test.

    The parent resolves the exact lock path and hands it to the child, so the
    two interpreters cannot disagree about the namespace (the child has no
    Django settings/test database and previously could hash a different
    namespace on Windows).  The child releases the lock cleanly on a stdin
    signal; killing it and waiting for Windows to reclaim the byte-range lock
    was timing-sensitive.  Startup is retried because a slow interpreter is an
    environment problem, not a lock failure: the body still asserts that this
    process cannot acquire the lock.

    Yields the resolved ``Path`` so a test can verify the OS released it.
    """
    import os
    import subprocess
    import sys
    import uuid
    from pathlib import Path

    from django.conf import settings

    from trading.services.process_lock import InterProcessLock, _lock_path

    module_path = (
        Path(settings.BASE_DIR) / "trading" / "services" / "process_lock.py"
    )
    namespace = f"xproc-{uuid.uuid4().hex}"
    previous = os.environ.get("QUANTTRADER_LOCK_NAMESPACE")
    os.environ["QUANTTRADER_LOCK_NAMESPACE"] = namespace
    try:
        lock_path = _lock_path(str(lock_name))
        script = (
            "import pathlib, runpy, sys\n"
            f"ns = runpy.run_path({str(module_path)!r})\n"
            f"lock = ns['InterProcessLock']({str(lock_name)!r})\n"
            f"lock.path = pathlib.Path({str(lock_path)!r})\n"
            "if not lock.acquire():\n"
            "    sys.stderr.write('child could not acquire the lock\\n')\n"
            "    sys.exit(3)\n"
            "print('LOCKED', flush=True)\n"
            "sys.stdin.read(1)\n"
            "lock.release()\n"
            "print('RELEASED', flush=True)\n"
        )
        child_env = os.environ.copy()
        proc = None
        body_failed = False
        try:
            last_stderr = ""
            for _ in range(max(1, attempts)):
                proc = subprocess.Popen(
                    [sys.executable, "-c", script],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=child_env,
                )
                ready = _readline_with_timeout(proc.stdout, startup_timeout)
                if ready is not None and ready.strip() == "LOCKED":
                    break
                last_stderr = _terminate_child(proc)
                proc = None
            if proc is None:
                raise RuntimeError(
                    f"child lock process failed to start: {last_stderr}"
                )
            yield lock_path
        finally:
            body_failed = sys.exc_info()[0] is not None
            if proc is not None:
                released = False
                try:
                    proc.stdin.write("x")
                    proc.stdin.flush()
                    line = _readline_with_timeout(proc.stdout, release_timeout)
                    released = line is not None and line.strip() == "RELEASED"
                except Exception:
                    released = False
                if released:
                    try:
                        proc.wait(timeout=release_timeout)
                    except Exception:
                        released = False
                if not released:
                    _terminate_child(proc)
                else:
                    _close_child_streams(proc)
                try:
                    _poll_lock_released(lock_path, release_timeout)
                except Exception:
                    # Surface a release failure only when the body passed;
                    # a body failure is the more useful diagnosis.
                    if not body_failed:
                        raise
    finally:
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
