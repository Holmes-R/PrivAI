from django.contrib.auth.decorators import login_required
from django.shortcuts import render


def index(request):
    return render(request, "index.html")


def login_page(request):
    return render(request, "login.html")


def register_page(request):
    return render(request, "register.html")


@login_required(login_url="/login/")
def documents_page(request):
    return render(request, "documents.html")


@login_required(login_url="/login/")
def ask_page(request):
    return render(request, "ask.html")


@login_required(login_url="/login/")
def document_ask_page(request, doc_id):
    return render(request, "document_ask.html", {"doc_id": doc_id})
