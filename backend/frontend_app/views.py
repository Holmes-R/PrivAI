from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404
from document_app.access import accessible_documents


def index(request):
    return render(request, "index.html")


def login_page(request):
    return render(request, "login.html", {"oidc": settings.OIDC_ISSUER})


def register_page(request):
    return render(request, "register.html")


@login_required(login_url="/login/")
def documents_page(request):
    return render(request, "documents.html", {"teams": request.user.memberships.exclude(role="viewer").filter(workspace__is_personal=False).select_related("workspace"), "cloud_enabled": settings.ALLOW_CLOUD_GENERATION})


@login_required(login_url="/login/")
def ask_page(request):
    return render(request, "ask.html", {"cloud_enabled": settings.ALLOW_CLOUD_GENERATION})


@login_required(login_url="/login/")
def document_ask_page(request, doc_id):
    get_object_or_404(accessible_documents(request.user), pk=doc_id)
    return render(request, "document_ask.html", {"doc_id": doc_id, "cloud_enabled": settings.ALLOW_CLOUD_GENERATION})
