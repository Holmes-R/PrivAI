"""Root URLconf for the PrivAI B2B SaaS product."""

from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from django.views.generic import RedirectView

from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from core_app.spa import spa_index


def health(request):
    """Liveness: the process is running."""
    return JsonResponse({'status': 'ok'})


def ready(request):
    """Readiness: the database is reachable and pgvector is installed."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.execute(
                "SELECT 1 FROM pg_extension WHERE extname = 'vector'"
            )
            vector_ready = cursor.fetchone() is not None
    except Exception:
        return JsonResponse(
            {'ready': False, 'database': False}, status=503
        )
    if not vector_ready:
        return JsonResponse(
            {'ready': False, 'database': True, 'pgvector': False}, status=503
        )
    return JsonResponse({'ready': True, 'database': True, 'pgvector': True})


urlpatterns = [
    path('admin/', admin.site.urls),
    path('health/', health, name='health'),
    path('ready/', ready, name='ready'),
    path('api/v2/', include('core_app.urls')),
    path('api/v2/', include('knowledge_app.urls')),
    path('api/v2/', include('support_app.urls')),
    path('api/v2/', include('billing_app.urls')),
    path('api/v2/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/v2/schema/swagger-ui/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path(
        '',
        RedirectView.as_view(url='/app/', permanent=False),
        name='app-root',
    ),
    path('app/', spa_index, name='spa'),
    path('app/<path:path>', spa_index, name='spa-route'),
]
