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
from django.db import DatabaseError, connection
from django.http import HttpResponse, HttpResponseServerError, JsonResponse
from django.template import loader
from django.template.loader import render_to_string
from django.urls import include, path
from django.views.generic import TemplateView

from accounts.views import help_faq_view, home_redirect_view


def manifest_view(request):
    """Serve the PWA web app manifest at root /manifest.json."""
    content = (settings.BASE_DIR / 'static' / 'manifest.json').read_text(encoding='utf-8')
    return HttpResponse(content, content_type='application/manifest+json')


def service_worker_view(request):
    """Serve the root-scoped PWA service worker script with versioned cache headers."""
    content = render_to_string(
        'pwa/sw.js',
        {'sw_cache_version': getattr(settings, 'SW_CACHE_VERSION', 'libraryhub-archive-v2')},
        request=request,
    )
    response = HttpResponse(content, content_type='application/javascript')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response


def custom_500_view(request):
    """Render context-safe themed internal server error page without triggering DB/auth processors."""
    template = loader.get_template('500.html')
    return HttpResponseServerError(template.render({}))


def health_check_view(request):
    """Lightweight readiness probe verifying database connectivity for Render health checks."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
    except DatabaseError:
        resp = JsonResponse({'status': 'error', 'database': 'unavailable'}, status=503)
    else:
        resp = JsonResponse(
            {'status': 'ok', 'database': 'ok', 'debug': settings.DEBUG},
            status=200,
        )
    resp['Cache-Control'] = 'no-store'
    return resp


urlpatterns = [
    path('', home_redirect_view, name='home'),
    path('health/', health_check_view, name='health_check'),
    path('help/', help_faq_view, name='help_faq'),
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

if settings.DEBUG and not getattr(settings, 'TESTING', False):
    import debug_toolbar

    urlpatterns = [path('__debug__/', include(debug_toolbar.urls))] + urlpatterns

handler500 = 'config.urls.custom_500_view'

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
