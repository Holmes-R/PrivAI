"""
URL configuration for privai_django project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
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
from document_app.views import download_document
from django.contrib import admin
from django.urls import include, path

def ready(request):
    from django.http import JsonResponse
    from document_app.models import RevisionWork
    from django.conf import settings
    import requests
    try:
        RevisionWork.objects.values("state").first()
        if settings.CHROMA_HOST:
            scheme = "https" if settings.CHROMA_SSL else "http"
            requests.get(f"{scheme}://{settings.CHROMA_HOST}:{settings.CHROMA_PORT}/api/v2/heartbeat",
                         timeout=2).raise_for_status()
    except Exception:
        return JsonResponse({"ready": False}, status=503)
    return JsonResponse({"ready": True})


urlpatterns = [
    path("ready/", ready),
    path("media/<path:filename>", download_document, name="document-download"),
    path('admin/', admin.site.urls),
    path("auth/", include("auth_app.urls")),
    path("api/documents/", include("document_app.urls")),
    path("api/history/", include("feedback_app.urls")),
    path("", include("frontend_app.urls")),
]
