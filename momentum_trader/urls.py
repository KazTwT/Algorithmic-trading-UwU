from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path, include
from django.views.generic.base import RedirectView

from trading.auth_views import ThrottledLoginView

urlpatterns = [
    path('admin/', admin.site.urls),
    path(
        'accounts/login/',
        ThrottledLoginView.as_view(),
        name='login',
    ),
    path('accounts/logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('', include('trading.urls')),
    path('trading/', RedirectView.as_view(url='/', permanent=False)),
    path('trading/<path:subpath>', RedirectView.as_view(url='/%(subpath)s', permanent=False)),
]