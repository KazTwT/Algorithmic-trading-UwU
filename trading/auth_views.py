"""Login throttling for the public operator sign-in form.

The deployment has a single operator account, so unlimited password guesses are
a direct takeover path.  Failed attempts are counted per client address and
username in the cache; a short lockout returns HTTP 429 without hashing another
password.
"""

from __future__ import annotations

from django.contrib.auth.views import LoginView
from django.core.cache import cache

MAX_ATTEMPTS_PER_ACCOUNT = 5
MAX_ATTEMPTS_PER_ADDRESS = 20
LOCKOUT_SECONDS = 300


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


class ThrottledLoginView(LoginView):
    template_name = "registration/login.html"

    def post(self, request, *args, **kwargs):
        account_key = _account_key(request)
        address_key = _address_key(request)
        account_attempts = int(cache.get(account_key, 0) or 0)
        address_attempts = int(cache.get(address_key, 0) or 0)
        if (
            account_attempts >= MAX_ATTEMPTS_PER_ACCOUNT
            or address_attempts >= MAX_ATTEMPTS_PER_ADDRESS
        ):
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
            cache.set(account_key, account_attempts + 1, LOCKOUT_SECONDS)
            cache.set(address_key, address_attempts + 1, LOCKOUT_SECONDS)
        return response
