from django.core.cache import cache


class AdminLoginThrottleMiddleware:
    """Apply the operator login throttle to Django's /admin/login/ view.

    ``ThrottledLoginView`` only covers ``/accounts/login/``; the same operator
    account is a superuser, so the admin login form was an unlimited guessing
    path.  This middleware shares the exact cache keys and audit events.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.http import HttpResponse
        from django.urls import reverse

        from trading import auth_views

        try:
            admin_login_path = reverse("admin:login")
        except Exception:
            admin_login_path = "/admin/login/"
        if request.method != "POST" or request.path_info != admin_login_path:
            return self.get_response(request)

        account_key = auth_views._account_key(request)
        address_key = auth_views._address_key(request)
        account_attempts = auth_views._reserve_attempt(account_key)
        address_attempts = auth_views._reserve_attempt(address_key)
        if (
            account_attempts > auth_views.MAX_ATTEMPTS_PER_ACCOUNT
            or address_attempts > auth_views.MAX_ATTEMPTS_PER_ADDRESS
        ):
            auth_views._audit_security_event(
                request,
                "login_lockout",
                account_attempts,
                address_attempts,
            )
            return HttpResponse(
                "Too many failed sign-in attempts. Try again in a few minutes.",
                status=429,
                content_type="text/plain",
            )

        response = self.get_response(request)
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            cache.delete(account_key)
            cache.delete(address_key)
        else:
            auth_views._audit_security_event(
                request,
                "login_failed",
                account_attempts,
                address_attempts,
            )
        return response


class PrivateSurfaceNoIndexMiddleware:
    """Keep crawlers off the operator-only surfaces.

    ``/robots.txt`` already disallows everything, but a crawler that ignores it
    (or a link shared with a preview bot) should still see ``noindex`` on the
    Django admin and the static design previews.
    """

    PREFIXES = ("/admin/", "/ui/preview/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.path_info.startswith(self.PREFIXES):
            response["X-Robots-Tag"] = "noindex, nofollow"
        return response


