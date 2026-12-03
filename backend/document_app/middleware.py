"""Record API latency without putting user or document data in labels."""

import logging
from time import monotonic

from .metrics import observe_api

logger = logging.getLogger(__name__)


class MetricsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = monotonic()
        status = 500
        try:
            response = self.get_response(request)
            if request.path.startswith(("/api/", "/media/", "/documents/", "/auth/workspaces/")):
                from django.utils.cache import add_never_cache_headers
                add_never_cache_headers(response)
            status = getattr(response, "status_code", 500)
            return response
        finally:
            if request.path.startswith("/api/"):
                match = getattr(request, "resolver_match", None)
                view = getattr(match, "view_name", None)
                try:
                    observe_api(view, request.method, status, monotonic() - started)
                except Exception:
                    logger.exception("metric recording failed")
