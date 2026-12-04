from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404
from document_app.access import accessible_documents
from document_app.models import Document


def index(request):
    """Landing page - show SaaS landing for anonymous users, redirect to documents if logged in"""
    if request.user.is_authenticated:
        return documents_page(request)
    return render(request, "saas_landing.html")


def login_page(request):
    """Sign in page with professional SaaS design"""
    if request.user.is_authenticated:
        return documents_page(request)
    return render(request, "saas_login.html")


def register_page(request):
    """Sign up page with professional SaaS design"""
    if request.user.is_authenticated:
        return documents_page(request)
    return render(request, "saas_register.html")


@login_required(login_url="/login/")
def documents_page(request):
    """Document library with global search - main SaaS interface"""
    return render(request, "saas_documents.html", {
        "cloud_enabled": settings.ALLOW_CLOUD_GENERATION
    })


@login_required(login_url="/login/")
def ask_page(request):
    """Global search page - redirect to documents page which now includes search"""
    return documents_page(request)


@login_required(login_url="/login/")
def document_ask_page(request, doc_id):
    """Document-specific Q&A page with chat interface"""
    doc = get_object_or_404(accessible_documents(request.user), pk=doc_id)
    return render(request, "saas_document_ask.html", {
        "doc_id": doc_id,
        "document_title": doc.title,
        "cloud_enabled": settings.ALLOW_CLOUD_GENERATION
    })
