"""Shared test support: authenticated operator for views that require login."""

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
            is_staff=True,
        )
        self.client.force_login(self.operator)


def enable_dev_tool(client, *names):
    """Turn developer mode and the named developer tools on for this client.

    Developer tools are off by default and each one has its own switch, so a
    test that exercises the Simulator opts in the same way the operator does
    in Settings: master switch on, then the tool's own toggle.
    """
    session = client.session
    prefs = dict(session.get("ui_prefs") or {})
    prefs["dev"] = "on"
    tools = dict(prefs.get("dev_tools") or {})
    for name in names or ("simulator",):
        tools[name] = True
    prefs["dev_tools"] = tools
    session["ui_prefs"] = prefs
    session.save()
