from django.contrib import admin
from django.urls import path, include
from django.views.generic.base import RedirectView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('trading.urls')),
    path('trading/', RedirectView.as_view(url='/', permanent=False)),
    path('trading/<path:subpath>', RedirectView.as_view(url='/%(subpath)s', permanent=False)),
]