"""Shared test support: authenticated operator for views that require login."""

from django.contrib.auth import get_user_model
from django.test import TestCase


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
