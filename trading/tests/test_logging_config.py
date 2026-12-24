"""The app loggers must reach the console with DEBUG off (TASKS.md item 10).

Django's DEFAULT_LOGGING wires a console handler to the ``django`` logger only,
and that handler is gated on DEBUG.  With DEBUG off (every deployment) a
``trading.*`` INFO record fell through to the root logger, which has no
handler, and logging.lastResort dropped it -- so the daemon's startup lines
(``[AutoTrader Startup] V8 panel sync``, ``[V8Panel] Daily refresh worker
started.``) never appeared in Render's log stream.
"""

import io
import logging

from django.test import SimpleTestCase, override_settings


def _effective_handlers(logger):
    """Handlers a record logged on ``logger`` actually reaches."""
    found = []
    while logger is not None:
        found.extend(logger.handlers)
        if not logger.propagate:
            break
        logger = logger.parent
    return found


class TradingLoggingConfigTests(SimpleTestCase):
    def test_trading_logger_has_a_console_handler_at_info(self):
        logger = logging.getLogger("trading")
        self.assertEqual(logger.level, logging.INFO)
        self.assertTrue(logger.handlers)
        handler = logger.handlers[0]
        self.assertIsInstance(handler, logging.StreamHandler)
        # No require_debug_true filter: the whole point is that it works with
        # DEBUG off.
        self.assertEqual(list(handler.filters), [])

    def test_child_logger_inherits_the_console_handler(self):
        child = logging.getLogger("trading.services.v8_panel")
        self.assertEqual(child.getEffectiveLevel(), logging.INFO)
        self.assertIn(
            logging.getLogger("trading").handlers[0],
            _effective_handlers(child),
        )

    def test_info_record_is_written_with_debug_off(self):
        logger = logging.getLogger("trading.services.v8_panel")
        handler = logging.getLogger("trading").handlers[0]
        buf = io.StringIO()
        old_stream = handler.stream
        handler.stream = buf
        try:
            with override_settings(DEBUG=False):
                logger.info("[V8Panel] probe")
        finally:
            handler.stream = old_stream
        self.assertIn("[V8Panel] probe", buf.getvalue())

    def test_django_loggers_keep_their_handlers(self):
        # The LOGGING dict is applied on top of DEFAULT_LOGGING; it must not
        # strip the django.* wiring.
        django_logger = logging.getLogger("django")
        self.assertTrue(django_logger.handlers)
