from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.templatetags.static import static
from django.urls import path, include
from django.views.generic.base import RedirectView
from django.views.static import serve as static_serve

from trading.auth_views import (
    InstrumentPasswordChangeView,
    InstrumentPasswordResetConfirmView,
    ThrottledLoginView,
    ThrottledPasswordResetView,
)

# Design previews for the v12 UI revamp.  These are standalone static pages
# (own CSS/JS/fonts, no Django template tags), so they are served straight off
# disk instead of being ported into trading/templates.  Mounted at /ui/preview/
# so the pages' relative asset links (fonts/, v12.css, v12.js) resolve unchanged.
# The live UI is the Django rewrite in ``trading.ui_urls``, mounted at the root.
UI_PREVIEW_ROOT = settings.BASE_DIR / 'docs' / 'ui-revamp'

urlpatterns = [
    path('admin/', admin.site.urls),
    path(
        'accounts/login/',
        ThrottledLoginView.as_view(),
        name='login',
    ),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),
    # Self-service password reset (anonymous) and change (signed in).  The
    # names are Django's defaults so the reset email's {% url %} and the
    # views' default success_url resolve without extra wiring.
    path(
        'accounts/password-reset/',
        ThrottledPasswordResetView.as_view(),
        name='password_reset',
    ),
    path(
        'accounts/password-reset/done/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='registration/password_reset_done.html'
        ),
        name='password_reset_done',
    ),
    path(
        'accounts/reset/<uidb64>/<token>/',
        InstrumentPasswordResetConfirmView.as_view(),
        name='password_reset_confirm',
    ),
    path(
        'accounts/reset/done/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='registration/password_reset_complete.html'
        ),
        name='password_reset_complete',
    ),
    path(
        'accounts/password-change/',
        InstrumentPasswordChangeView.as_view(),
        name='password_change',
    ),
    path(
        'accounts/password-change/done/',
        auth_views.PasswordChangeDoneView.as_view(
            template_name='registration/password_change_done.html'
        ),
        name='password_change_done',
    ),
    # Browsers ask for /favicon.ico by convention.  The file lives with the other
    # v12 assets so WhiteNoise serves it from the same static tree; without this
    # route the request fell through to the 404 handler on every cold load.
    # login_not_required: LoginRequiredMiddleware would otherwise answer the
    # browser's anonymous icon request with a redirect to the login page.
    path(
        'favicon.ico',
        login_not_required(
            RedirectView.as_view(url=static('ui/favicon.ico'), permanent=False)
        ),
    ),
    # The Instrument v12 UI owns the site root.  It is included first so its
    # pages win over the pre-v12 routes in ``trading.urls`` (which now live
    # under /legacy/).  The /ui/ mount is kept so old bookmarks still resolve;
    # it gets its own namespace because two mounts of one urlconf would
    # otherwise collide on ``ui`` (urls.W005).
    path('', include('trading.ui_urls')),
    path('ui/', include(('trading.ui_urls', 'ui'), namespace='ui_alias')),
    path(
        'ui/preview/',
        RedirectView.as_view(url='/ui/preview/demo.html', permanent=False),
    ),
    path(
        'ui/preview/<path:path>',
        static_serve,
        {'document_root': str(UI_PREVIEW_ROOT)},
        name='ui-preview',
    ),
    path('', include('trading.urls')),
    path('trading/', RedirectView.as_view(url='/', permanent=False)),
    path('trading/<path:subpath>', RedirectView.as_view(url='/%(subpath)s', permanent=False)),
]

# The styled 404 renders without the shell's context, so it never runs the
# market-status context processor (see trading.ui_views.not_found).
handler404 = 'trading.ui_views.not_found'