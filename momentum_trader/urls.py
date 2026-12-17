from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include
from django.views.generic.base import RedirectView
from django.views.static import serve as static_serve

from trading.auth_views import ThrottledLoginView

# Design previews for the v12 UI revamp.  These are standalone static pages
# (own CSS/JS/fonts, no Django template tags), so they are served straight off
# disk instead of being ported into trading/templates.  Mounted at /ui/preview/
# so the pages' relative asset links (fonts/, v12.css, v12.js) resolve unchanged.
# The live UI is the Django rewrite in ``trading.ui_urls``, mounted at /ui/.
UI_PREVIEW_ROOT = settings.BASE_DIR / 'docs' / 'ui-revamp'

urlpatterns = [
    path('admin/', admin.site.urls),
    path(
        'accounts/login/',
        ThrottledLoginView.as_view(),
        name='login',
    ),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('ui/', include('trading.ui_urls')),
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