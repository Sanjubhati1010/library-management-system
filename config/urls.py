"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import include, path
from django.views.generic import TemplateView

from accounts.views import home_redirect_view


def manifest_view(request):
    """Serve the PWA web app manifest at root /manifest.json."""
    content = (settings.BASE_DIR / 'static' / 'manifest.json').read_text(encoding='utf-8')
    return HttpResponse(content, content_type='application/manifest+json')


def service_worker_view(request):
    """Serve the root-scoped PWA service worker script."""
    content = render_to_string('pwa/sw.js', request=request)
    response = HttpResponse(content, content_type='application/javascript')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache'
    return response


urlpatterns = [
    path('', home_redirect_view, name='home'),
    path('manifest.json', manifest_view, name='pwa_manifest'),
    path('sw.js', service_worker_view, name='pwa_sw'),
    path(
        'offline/',
        TemplateView.as_view(template_name='pwa/offline.html'),
        name='pwa_offline',
    ),
    path('accounts/', include('accounts.urls')),
    path('catalog/', include('catalog.urls')),
    path('circulation/', include('circulation.urls')),
    path('analytics/', include('analytics.urls')),
    path('chatbot/', include('chatbot.urls')),
    path('api/', include('api.urls')),
    path('i18n/', include('django.conf.urls.i18n')),
    path('admin/', admin.site.urls),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
