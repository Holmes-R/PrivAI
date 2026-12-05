"""Serve the built React single-page app from the same origin as the API."""

from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.http import FileResponse, HttpResponse


def spa_index(request, path=''):
    """Return ``frontend/index.html`` for any client-side route.

    Vite writes the production build to ``backend/static/frontend`` (which is
    on ``STATICFILES_DIRS``), so the same file is found in development and
    after ``collectstatic`` in production. The API and the app therefore share
    one origin and the HttpOnly session cookie.
    """
    index = finders.find('frontend/index.html')
    if not index:
        candidate = Path(settings.STATIC_ROOT) / 'frontend' / 'index.html'
        if candidate.exists():
            index = str(candidate)
    if not index:
        return HttpResponse(
            'Frontend build not found. Run `npm ci && npm run build` in '
            'frontend/ before serving the app.',
            status=503,
            content_type='text/plain',
        )
    response = FileResponse(open(index, 'rb'), content_type='text/html')
    response['Cache-Control'] = 'no-cache'
    return response
