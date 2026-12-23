"""Login throttling for the public operator sign-in form.

The deployment has a single operator account, so unlimited password guesses are
a direct takeover path.  Failed attempts are counted per client address and
username in the cache; a short lockout returns HTTP 429 without hashing another
password.
"""

from __future__ import annotations

import hashlib
import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
)
from django.contrib.auth.views import (
    LoginView,
    PasswordChangeView,
    PasswordResetConfirmView,
    PasswordResetView,
)
from django.core.cache import cache

logger = logging.getLogger(__name__)

MAX_ATTEMPTS_PER_ACCOUNT = 5
MAX_ATTEMPTS_PER_ADDRESS = 20
LOCKOUT_SECONDS = 300
AUDIT_THROTTLE_SECONDS = 60
# The reset form is anonymous and sends mail to the operator's address, so a
# POST loop is an inbox-spam path.  Same counter as the login throttle, a
# separate key and a longer window.
RESET_MAX_PER_ADDRESS = 5
RESET_WINDOW_SECONDS = 900


def _client_address(request) -> str:
    forwarded = [
        part.strip()
        for part in (request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")
        if part.strip()
    ]
    # Use the address appended by the trusted proxy (the last hop), not a
    # client-supplied prefix, so rotating X-Forwarded-For cannot bypass the
    # per-address lockout.
    if forwarded:
        return forwarded[-1]
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()


def _account_key(request) -> str:
    username = (request.POST.get("username") or "").strip().lower()
    return f"login_fail:account:{_client_address(request)}:{username}"


def _address_key(request) -> str:
    return f"login_fail:address:{_client_address(request)}"


def _hashed_address(request) -> str:
    raw = _client_address(request)
    digest = hashlib.sha256(
        f"{settings.SECRET_KEY}:{raw}".encode("utf-8")
    ).hexdigest()
    return digest[:16]


def _audit_security_event(
    request, event: str, account_attempts: int, address_attempts: int
) -> None:
    """Record brute-force bursts with a hashed address, at a bounded rate."""

    hashed = _hashed_address(request)
    logger.warning(
        "Login security event %s address=%s account=%s address_count=%s",
        event,
        hashed,
        account_attempts,
        address_attempts,
    )
    if not cache.add(
        f"login_audit:{event}:{hashed}", 1, AUDIT_THROTTLE_SECONDS
    ):
        return
    try:
        from trading.models import AutomationLog

        AutomationLog.objects.create(
            action="AUTH_SECURITY",
            status="WARNING",
            details=(
                f"{event}: hashed_address={hashed} "
                f"account_attempts={account_attempts} "
                f"address_attempts={address_attempts}"
            ),
        )
    except Exception:
        logger.exception("Could not persist login security event")


def _reserve_attempt(key: str, ttl: int = LOCKOUT_SECONDS) -> int:
    """Atomically reserve one attempt before the password is hashed.

    ``cache.get`` then ``cache.set`` let concurrent POSTs all read the same
    pre-threshold value, so an eight-thread burst was recorded as one attempt
    and every thread still reached the password check.  ``incr`` is atomic for
    the deployed LocMem backend; a new key is created with ``add``.
    """

    for _ in range(3):
        try:
            return int(cache.incr(key))
        except ValueError:
            if cache.add(key, 1, ttl):
                return 1
    return int(
        cache.get(key, MAX_ATTEMPTS_PER_ACCOUNT + 1)
        or (MAX_ATTEMPTS_PER_ACCOUNT + 1)
    )


class InstrumentAuthenticationForm(AuthenticationForm):
    """The stock form with the v12 input class on both fields.

    ``AuthenticationForm`` renders bare ``<input>`` elements; the shell styles
    every control through ``.input``, so without this the login card would be
    the one page in the product with unstyled fields.
    """

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        for name in ("username", "password"):
            self.fields[name].widget.attrs["class"] = "input"


class InstrumentAdminAuthenticationForm(AdminAuthenticationForm):
    """The admin login form with the v12 input class on both fields."""

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        for name in ("username", "password"):
            self.fields[name].widget.attrs["class"] = "input"


class InstrumentPasswordResetForm(PasswordResetForm):
    """The stock reset form with the v12 input class on the email field."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].widget.attrs["class"] = "input"


class InstrumentSetPasswordForm(SetPasswordForm):
    """SetPasswordForm with the v12 input class on both password fields."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("new_password1", "new_password2"):
            self.fields[name].widget.attrs["class"] = "input"


class InstrumentPasswordChangeForm(PasswordChangeForm):
    """PasswordChangeForm with the v12 input class on all three fields."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("old_password", "new_password1", "new_password2"):
            self.fields[name].widget.attrs["class"] = "input"


class ThrottledPasswordResetView(PasswordResetView):
    """PasswordResetView with a per-address cap on reset emails."""

    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    form_class = InstrumentPasswordResetForm

    def post(self, request, *args, **kwargs):
        key = f"password_reset:{_client_address(request)}"
        attempts = _reserve_attempt(key, ttl=RESET_WINDOW_SECONDS)
        if attempts > RESET_MAX_PER_ADDRESS:
            form = self.get_form()
            form.add_error(
                None,
                "Too many reset requests. Try again in a few minutes.",
            )
            return self.render_to_response(
                self.get_context_data(form=form), status=429
            )
        return super().post(request, *args, **kwargs)


class InstrumentPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    form_class = InstrumentSetPasswordForm


class InstrumentPasswordChangeView(PasswordChangeView):
    template_name = "registration/password_change_form.html"
    form_class = InstrumentPasswordChangeForm


class ThrottledLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = InstrumentAuthenticationForm
    # An operator who is already signed in gets sent on instead of being shown
    # a form that would immediately be discarded.
    redirect_authenticated_user = True

    def get_success_url(self):
        """Never redirect back to the login page itself.

        ``redirect_authenticated_user`` raises ValueError when the resolved
        target equals the current path, and a stale ``?next=/accounts/login/``
        bookmark is exactly that.  Fall back to the default landing page.
        """
        url = super().get_success_url()
        if urlsplit(url).path.rstrip("/") == self.request.path.rstrip("/"):
            return self.get_default_redirect_url()
        return url

    def post(self, request, *args, **kwargs):
        account_key = _account_key(request)
        address_key = _address_key(request)
        # Reserve before hashing so every concurrent request consumes a slot.
        account_attempts = _reserve_attempt(account_key)
        address_attempts = _reserve_attempt(address_key)
        if (
            account_attempts > MAX_ATTEMPTS_PER_ACCOUNT
            or address_attempts > MAX_ATTEMPTS_PER_ADDRESS
        ):
            _audit_security_event(
                request,
                "login_lockout",
                account_attempts,
                address_attempts,
            )
            form = self.get_form()
            form.add_error(
                None,
                "Too many failed sign-in attempts. Try again in a few minutes.",
            )
            return self.render_to_response(
                self.get_context_data(form=form), status=429
            )

        response = super().post(request, *args, **kwargs)

        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            cache.delete(account_key)
            cache.delete(address_key)
        else:
            _audit_security_event(
                request,
                "login_failed",
                account_attempts,
                address_attempts,
            )
        return response
